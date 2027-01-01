"""Background runner for placement. It runs off the request path, so identify and operator edits never wait on a
provider round-trip.

`PlacementRunner.schedule(job_id, reason=...)` is the trigger surface. It is idempotent while a run for that job is
pending or in flight: a second call for a run that has started marks "run again once", so the latest state is never
lost to a run computed from a stale snapshot; a second call for a run still queued is a no-op.

Each run splits compute from apply across two sessions. The snapshot phase loads the job, its tracks and the
config, reads the disc facts back from the stored scan, builds the `PlacementContext` and runs the media profile's
placers, all on one session that is closed with no write. When an episode placer is to run, each provider it asks
is first asked for a show id the job does not hold yet. The apply phase opens a fresh session, locks the job row,
claims the show ids that lookup found, stores each result as a placement claim set and settles the job (resolve and
decide), then commits. If
the job vanished, or another `schedule` for it arrived while the snapshot phase was computing, the apply phase
writes nothing and the queued rerun applies results from the current state instead.

A structure-scan Blu-ray whose title map has not arrived yet is not placed: its refs are re-keyed when the map
lands, and that schedules placement again.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlmodel import col, select

from arm_common import Config, Job, JobStatus, Track, TrackRole
from arm_common.logging import with_log_context
from arm_common.schemas import ExternalIds
from arm_common.schemas.identify import HoldReason
from arm_common.schemas.identity import JobClaim, SourceClaims, TrackClaim

from arm_backend.identify.decide import IdentifyDecision
from arm_backend.identify.facts.model import DiscFacts
from arm_backend.identify.place import episode_runtime
from arm_backend.identify.place.context import build_context, job_facts
from arm_backend.identify.place.disc_map import DiscMapPlacer
from arm_backend.identify.place.episode_runtime import EpisodeRuntimePlacer
from arm_backend.identify.place.feature_classes import FeatureClassesPlacer
from arm_backend.identify.place.model import PlacementContext, Placer, PlacementResult, TrackPlacement
from arm_backend.identify.place.track_listing import TrackListingPlacer
from arm_backend.identify.profiles import PROFILES, IdentifyProfileId, candidate_profiles, episode_auto_apply
from arm_backend.identify.resolve.claims import claims_of, put_source
from arm_backend.identify.resolve.ids import merge_new_ids, resolve_show_ids, usable_listers
from arm_backend.identify.resolve.precedence import DISC_MAP_PREFIX, PLACEMENT_PREFIX
from arm_backend.identify.settings import disc_map_rank, episode_sources_setting
from arm_backend.identify.stored import job_profile, job_tracks, load_config, waits_for_title_map
from arm_backend.identify.work.model import WorkVerdict
from arm_backend.identity.episodes.source import EpisodeSource

logger = logging.getLogger(__name__)

# Jobs whose placement computes and applies at once; bounds provider load and DB connections when many jobs are
# scheduled together (the startup sweep).
MAX_CONCURRENT_RUNS = 2

# The trigger a placement run settles the job with.
SETTLE_TRIGGER = "placement"

# Statuses the startup sweep considers: identified but never placed in-process (the backend restarted between
# identify and the run). RIPPING covers a restart mid-rip; RIPPED is terminal and left out.
_SWEEP_STATUSES: frozenset[JobStatus] = frozenset(
    {JobStatus.IDENTIFIED, JobStatus.AWAITING_REVIEW, JobStatus.AWAITING_USER_ID, JobStatus.RIPPING}
)

# Placers that place episodes; not run once the disc map's episodes settle the placement (`_disc_map_settles`).
_EPISODE_PLACERS = frozenset({episode_runtime.METHOD_ID})
Settle = Callable[[AsyncSession, Job, str], Awaitable[IdentifyDecision]]
VerdictLoader = Callable[[Job], WorkVerdict | None]
ProvidersFactory = Callable[[Config], Mapping[str, EpisodeSource]]


@dataclass(frozen=True)
class Placed:
    """What one snapshot run computed: the placers' results and the show ids they were matched with."""

    results: tuple[PlacementResult, ...] = ()
    show_ids: ExternalIds = field(default_factory=dict)


def default_placers() -> dict[str, Placer]:
    """Every placer a profile can name, by id."""
    placers: tuple[Placer, ...] = (
        DiscMapPlacer(),
        EpisodeRuntimePlacer(),
        FeatureClassesPlacer(),
        TrackListingPlacer(),
    )
    return {placer.id: placer for placer in placers}


def _present(fields: dict[str, object]) -> dict[str, object]:
    """The decided fields only: an absent claim field means no opinion."""
    return {name: value for name, value in fields.items() if value is not None}


def placement_claims(result: PlacementResult, *, run_at: datetime) -> SourceClaims:
    """The claim set a placement result is stored as. Undecided fields stay absent; the result's request becomes
    the inputs and its evidence (less what the inputs already hold), with the hold reasons, the extra. A held
    result is a suggestion."""
    inputs = dict(result.inputs)
    evidence = {key: value for key, value in result.evidence.items() if key not in inputs}
    detail = evidence.pop("detail", None)
    return SourceClaims(
        run_at=run_at,
        status=result.status,
        suggestion=bool(result.hold_reasons),
        detail=detail,
        margin=result.margin,
        round=result.round,
        inputs=inputs,
        job=JobClaim.model_validate(_present(asdict(result.job))),
        tracks={ref: TrackClaim.model_validate(_present(asdict(p))) for ref, p in result.tracks.items()},
        alternatives=[dict(alternative) for alternative in result.alternatives],
        extra={**evidence, "hold_reasons": list(result.hold_reasons)},
    )


def places_episodes(status: str, tracks: Mapping[str, TrackPlacement | TrackClaim]) -> bool:
    """The source answered and placed at least one episode (a result's tracks, or a stored claim's)."""
    return status == "ok" and any(t.role == TrackRole.EPISODE for t in tracks.values())


def _disc_map_placed_episodes(results: Sequence[PlacementResult]) -> bool:
    """The disc map answered and placed at least one episode."""
    return any(r.source == DISC_MAP_PREFIX and places_episodes(r.status, r.tracks) for r in results)


def _disc_map_leads(ctx: PlacementContext) -> bool:
    """The operator's TV shows list holds the disc map above every episode provider that would be asked."""
    order = episode_sources_setting(ctx.cfg)
    lead = disc_map_rank(order)
    return lead is not None and all(i > lead for i, p in enumerate(order) if p in ctx.episode_providers)


def _disc_map_settles(results: Sequence[PlacementResult], ctx: PlacementContext) -> bool:
    """Whether the disc map's episodes stand without asking the episode providers: it placed episodes, it ranks
    above every provider that would be asked, and the operator pinned none."""
    return ctx.pinned is None and _disc_map_placed_episodes(results) and _disc_map_leads(ctx)


async def _run_placer(
    placer: Placer, facts: DiscFacts, work: WorkVerdict | None, ctx: PlacementContext
) -> tuple[PlacementResult, ...]:
    """The placer's results; none when it does not apply or fails (one placer failing never fails the run)."""
    try:
        reason = placer.applies_to(facts, work, ctx)
        if reason is not None:
            logger.debug("placer %s skipped job_id=%s: %s", placer.id, ctx.job_id, reason)
            return ()
        return await placer.run(facts, work, ctx)
    except Exception:
        logger.exception("placer %s failed job_id=%s", placer.id, ctx.job_id)
        return ()


async def run_placements(
    placers: Sequence[Placer], facts: DiscFacts, work: WorkVerdict | None, ctx: PlacementContext
) -> tuple[PlacementResult, ...]:
    """Every result of `placers`, run in order. Once the disc map's episodes settle the placement
    (`_disc_map_settles`), the other episode placers are not run. With `episode_auto_apply` off every episode
    result is held (`held_for_operator`)."""
    results: list[PlacementResult] = []
    for placer in placers:
        if placer.id in _EPISODE_PLACERS and _disc_map_settles(results, ctx):
            logger.debug("placer %s skipped job_id=%s: the disc map placed the episodes", placer.id, ctx.job_id)
            continue
        results.extend(await _run_placer(placer, facts, work, ctx))
    return tuple(held_for_operator(r, ctx.cfg) for r in results)


async def with_show_ids(
    job: Job, placers: Sequence[Placer], facts: DiscFacts, work: WorkVerdict | None, ctx: PlacementContext
) -> PlacementContext:
    """`ctx` with the show id looked up for each usable provider the episode matcher asks that the job holds none
    for, when an episode placer of `placers` applies to the disc. `ctx` as it is otherwise, and when the lookup
    fails: the placers still run on the ids the job holds."""
    if not any(p.id in _EPISODE_PLACERS and p.applies_to(facts, work, ctx) is None for p in placers):
        return ctx
    asked = {pid: ctx.episode_providers[pid] for pid in episode_runtime.ordered_ids(ctx)}
    try:
        ids = await resolve_show_ids(job, usable_listers(asked, ctx.cfg))
    except Exception:
        logger.exception("placement: show id lookup failed job_id=%s", ctx.job_id)
        return ctx
    return replace(ctx, show_ids=ids)


def held_for_operator(result: PlacementResult, cfg: Config) -> PlacementResult:
    """An episode result held with `auto_apply_off` when `episode_auto_apply` is off: it is stored as a suggestion
    for the operator to confirm. Any other result is returned unchanged."""
    held = HoldReason.AUTO_APPLY_OFF
    if result.method not in _EPISODE_PLACERS or episode_auto_apply(cfg) or held in result.hold_reasons:
        return result
    return replace(result, hold_reasons=(*result.hold_reasons, held))


def _profile(job: Job, facts: DiscFacts, verdict: WorkVerdict | None) -> IdentifyProfileId | None:
    """The profile whose placements run: the job's (`job_profile`), else the disc's most likely one."""
    return job_profile(job, verdict) or next(iter(candidate_profiles(facts)), None)


def _sweep_due(job: Job, tracks: Sequence[Track]) -> bool:
    """A job with a stored scan that holds no placement claims yet, is not waiting for its title map, and whose
    placements the operator did not clear."""
    claims = claims_of(job)
    if claims.episodes_cleared or any(source.startswith(PLACEMENT_PREFIX) for source in claims.sources):
        return False
    return (job.metadata_json or {}).get("scan_result") is not None and not waits_for_title_map(job, tracks)


class PlacementRunner:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        settle: Settle,
        verdict_loader: VerdictLoader,
        episode_providers: ProvidersFactory,
        placers: Mapping[str, Placer] | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._settle = settle
        self._verdict_loader = verdict_loader
        self._providers_factory = episode_providers
        self._placers: Mapping[str, Placer] = placers if placers is not None else default_placers()
        self._providers: Mapping[str, EpisodeSource] | None = None
        self._providers_key: str | None = None
        self._pending: dict[str, asyncio.Task[None]] = {}
        # Jobs whose current run has started; only these need a rerun when scheduled again.
        self._started: set[str] = set()
        self._rerun: set[str] = set()
        # Jobs whose current run's outcome is dropped with no rerun after it (`release(rerun=False)`).
        self._discarded: set[str] = set()
        # Jobs a caller is about to write (`invalidate` .. `release`), with how many callers hold each.
        self._held: dict[str, int] = {}
        self._shutdown = False
        self._run_slots = asyncio.Semaphore(MAX_CONCURRENT_RUNS)

    def providers(self, cfg: Config) -> Mapping[str, EpisodeSource]:
        """The episode providers by provider id, rebuilt only when the provider settings they were built from
        change."""
        key = json.dumps(cfg.provider_settings or {}, sort_keys=True, default=str)
        if self._providers is None or self._providers_key != key:
            self._providers = self._providers_factory(cfg)
            self._providers_key = key
        return self._providers

    # -- trigger ----------------------------------------------------------

    def schedule(self, job_id: str, *, reason: str) -> None:
        """Place `job_id` in the background. A second call while a started run is in flight marks one rerun; a
        call for a run still queued is a no-op; a call while a caller holds the job runs once it releases. A no-op
        after `shutdown`. `reason` names the trigger in the log."""
        if self._shutdown:
            return
        logger.debug("placement scheduled job_id=%s reason=%s", job_id, reason)
        if job_id in self._held:
            self._rerun.add(job_id)
            return
        if job_id in self._pending:
            if job_id in self._started:
                self._rerun.add(job_id)
            return
        task = asyncio.create_task(self._run_once(job_id))
        self._pending[job_id] = task
        task.add_done_callback(lambda _done: self._finished(job_id))

    def _finished(self, job_id: str) -> None:
        # A done-callback rather than `finally` in `_run_once`: a task cancelled before its first step never
        # enters the coroutine, and would otherwise never clear `_pending`.
        self._pending.pop(job_id, None)
        self._started.discard(job_id)
        self._discarded.discard(job_id)
        if job_id in self._rerun and job_id not in self._held and not self._shutdown:
            self._rerun.discard(job_id)
            self.schedule(job_id, reason="rerun")

    def invalidate(self, job_id: str) -> None:
        """Hold `job_id` while a caller writes its identity: a pending run (started or queued) writes nothing and
        reruns once, and no run starts until the caller's `release`, which the caller must call in a `finally`.
        A no-op after `shutdown`."""
        if self._shutdown:
            return
        self._held[job_id] = self._held.get(job_id, 0) + 1
        if job_id in self._pending:
            self._rerun.add(job_id)

    def release(self, job_id: str, rerun: bool = True) -> None:
        """End an `invalidate` hold once the caller's write has committed (or failed), running the deferred rerun
        once no caller still holds the job. With `rerun=False` the rerun is dropped and an in-flight run still
        writes nothing: the caller's write stands."""
        if not rerun:
            self._rerun.discard(job_id)
            if job_id in self._pending:
                self._discarded.add(job_id)
        holders = self._held.get(job_id, 0) - 1
        if holders > 0:
            self._held[job_id] = holders
            return
        self._held.pop(job_id, None)
        if job_id in self._rerun and job_id not in self._pending and not self._shutdown:
            self._rerun.discard(job_id)
            self.schedule(job_id, reason="released")

    async def drain(self) -> None:
        """Wait for every scheduled run to finish, reruns included. Tests only."""
        while self._pending:
            # Only live tasks: gather can resolve a done task ahead of its own done-callback.
            live = [t for t in self._pending.values() if not t.done()]
            await asyncio.gather(*live, return_exceptions=True)
            # Let a finished task's done-callback run before `_pending` is checked again.
            await asyncio.sleep(0)

    async def shutdown(self) -> None:
        """Cancel every in-flight run. `schedule` is a no-op after this."""
        self._shutdown = True
        tasks = list(self._pending.values())
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._pending.clear()
        self._started.clear()
        self._rerun.clear()
        self._discarded.clear()

    # -- one run ------------------------------------------------------------

    async def _run_once(self, job_id: str) -> None:
        # A run waiting for a slot has not started: a `schedule` meanwhile stays a no-op.
        async with self._run_slots:
            self._started.add(job_id)
            await self._run_body(job_id)

    async def _run_body(self, job_id: str) -> None:
        with with_log_context(job_id=job_id):
            try:
                placed = await self._snapshot_phase(job_id)
                if placed.results:
                    await self._apply_phase(job_id, placed)
            except Exception:
                # One job's failure must not take down every other job's placement.
                logger.exception("placement: background run failed job_id=%s", job_id)

    def _profile_placers(self, job: Job, facts: DiscFacts, verdict: WorkVerdict | None) -> list[Placer]:
        profile = _profile(job, facts, verdict)
        if profile is None:
            return []
        placements = PROFILES[profile].placements
        missing = [m for m in placements if m not in self._placers]
        if missing:
            logger.warning("placement: profile %s names unregistered placers %s job_id=%s", profile, missing, job.id)
        return [self._placers[m] for m in placements if m in self._placers]

    async def _snapshot_phase(self, job_id: str) -> Placed:
        """The placement results computed from a snapshot of the job, with the show ids they were matched with; no
        results when there is nothing to place. The session is closed without a write, so nothing a placer does to
        the snapshot reaches the database."""
        async with self._session_factory() as session:
            job = (await session.execute(select(Job).where(col(Job.id) == job_id))).scalar_one_or_none()
            if job is None:
                return Placed()
            tracks = await job_tracks(session, job_id)
            if waits_for_title_map(job, tracks):
                logger.debug("placement skipped job_id=%s: waiting for the title map", job_id)
                return Placed()
            cfg = await load_config(session)
            facts = job_facts(job, cfg, now=datetime.now(UTC))
            if facts is None:
                return Placed()
            verdict = self._verdict_loader(job)
            placers = self._profile_placers(job, facts, verdict)
            if not placers:
                return Placed()
            ctx = await build_context(session, job, tracks, cfg, facts=facts, providers=self.providers(cfg))
            ctx = await with_show_ids(job, placers, facts, verdict, ctx)
            return Placed(await run_placements(placers, facts, verdict, ctx), ctx.show_ids)

    async def _apply_phase(self, job_id: str, placed: Placed) -> None:
        """Claim the show ids `placed` looked up and store its results on the freshly locked job row, then settle
        it, unless the job vanished or this run's outcome was superseded or dropped. `settle` resolves, decides and
        emits; the commit follows it."""
        async with self._session_factory() as session:
            job = (
                await session.execute(
                    select(Job).where(col(Job.id) == job_id).with_for_update().execution_options(populate_existing=True)
                )
            ).scalar_one_or_none()
            if job is None or job_id in self._rerun or job_id in self._discarded:
                return
            run_at = datetime.now(UTC)
            # Never over an id an edit set since the snapshot: `merge_new_ids` claims only the keys the job lacks.
            merge_new_ids(job, placed.show_ids, now=run_at)
            for result in placed.results:
                put_source(job, result.source, placement_claims(result, run_at=run_at))
            session.add(job)
            await self._settle(session, job, SETTLE_TRIGGER)
            await session.commit()

    # -- startup sweep --------------------------------------------------

    async def sweep_startup(self) -> int:
        """Schedule every job in a sweep status that has a stored scan and no placement claims yet (and was not
        cleared by the operator, nor waits for its title map). Returns how many were scheduled."""
        async with self._session_factory() as session:
            jobs = list(
                (await session.execute(select(Job).where(col(Job.status).in_(tuple(_SWEEP_STATUSES))))).scalars().all()
            )
            tracks_by_job: dict[str, list[Track]] = {}
            if jobs:
                rows = await session.execute(select(Track).where(col(Track.job_id).in_([j.id for j in jobs])))
                for track in rows.scalars().all():
                    tracks_by_job.setdefault(track.job_id, []).append(track)
        due = [job.id for job in jobs if _sweep_due(job, tracks_by_job.get(job.id, []))]
        for job_id in due:
            self.schedule(job_id, reason="startup")
        return len(due)
