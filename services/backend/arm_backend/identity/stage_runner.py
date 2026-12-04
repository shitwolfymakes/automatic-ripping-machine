"""Background runner for the episode stage. It runs off the request path, so
identify / resolve / PATCH never block on a provider round-trip.

`EpisodeStageRunner.schedule(job_id)` is the only trigger surface routers
use. It is idempotent while a run for that job is pending or in flight: a
second `schedule` call for a run that has actually started marks "run again
once" so the operator's latest edit is never lost to an in-flight run
started on stale inputs, without ever running the stage twice concurrently
for the same job or piling up more than one extra run. A second call for a
run that is merely queued (not yet started) is a no-op.

Each run splits fetch from apply across two sessions.
Phase 1 loads a snapshot (job + tracks + config) and runs the network phase
(`compute_episode_claims`) against it, all on one session that is then
closed with no further query, flush, or commit — so any in-memory mutation
`compute_episode_claims` made to the snapshot (`resolve_show_ids` may cache
a newly resolved show id onto it) is discarded on close rather than ever
reaching the DB. A single shared session for fetch-then-apply is not safe:
autoflush would otherwise write that stale mutation as a full-row UPDATE
the moment the apply phase's own re-select ran on the same session,
clobbering whatever a concurrent PATCH/resolve committed meanwhile.
Phase 2 opens a fresh session, re-selects
the job (`with_for_update` + `populate_existing`), folds in only the show
ids phase 1 newly resolved (`merge_new_ids`, never overwriting a field the
fresh row already has), then applies outcomes, commits, and emits. If the
job vanished, or another `schedule()` for it arrived while phase 1 was in
flight, phase 2 writes, commits and emits nothing and lets the queued
rerun-once apply fresh outcomes instead.

The per-service `ExternalHttp` handlers are built once at startup and shared
with the metadata dispatcher (`_services`): that is where rate limits, TTL
caches and backoff state live, and TVDB's login token lives on the
*provider* instance built from them — rebuilding providers on every run
would re-login every time. Providers are rebuilt only when the Config
values they were built from (the TMDb / TVDB API keys) change.
"""

from __future__ import annotations

import asyncio
import logging
from functools import partial
from collections.abc import Callable
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlmodel import col, select

from arm_backend.identity.episode_stage import (
    SourceOutcome,
    StageOptions,
    compute_episode_claims,
    is_tv_candidate,
)
from arm_backend.identity.episodes.providers.base import EpisodeListProvider
from arm_backend.identity.episodes.providers.tmdb import TmdbEpisodes
from arm_backend.identity.episodes.providers.tvdb import TvdbEpisodes
from arm_backend.metadata.tvdb_session import TvdbSessions
from arm_backend.identity.episodes.providers.tvmaze import TvmazeEpisodes
from arm_backend.identity.events import apply_outcomes_and_emit
from arm_backend.external_http import ExternalHttp
from arm_backend.identity.ids import current_ids, merge_new_ids
from arm_backend.identity.proposals import claims_of
from arm_backend.identity.sources.registry import EPISODE_SOURCE_IDS
from arm_backend.constants import CONFIG_SINGLETON_ID
from arm_backend.rip_outcome import kept_tracks
from arm_backend.ws import WSHub
from arm_common import Config, ExternalService, Job, JobStatus, Track
from arm_common.logging import with_log_context
from arm_common.schemas import ExternalIds

logger = logging.getLogger("arm_backend.identity.stage_runner")

# Maximum number of jobs whose episode stage computes and applies at once;
# bounds provider load and DB connections when many jobs are scheduled together
# (e.g. the startup sweep).
MAX_CONCURRENT_RUNS = 2

# Statuses `sweep_startup` considers: a job that has been
# identified but never had a chance to run the episode stage in-process
# (e.g. the backend restarted between identify and the runner picking it
# up, or the stage is first enabled on a deployment with jobs already sitting here).
# RIPPING covers a restart mid-rip: the run rip-start scheduled is lost, and
# crash recovery keeps the job RIPPING. RIPPED is left out on purpose: it is
# terminal, so including it would match every already-ripped TV job on upgrade.
_SWEEP_STATUSES: frozenset[JobStatus] = frozenset(
    {JobStatus.IDENTIFIED, JobStatus.AWAITING_REVIEW, JobStatus.AWAITING_USER_ID, JobStatus.RIPPING}
)


def build_providers(
    services: dict[ExternalService, ExternalHttp], cfg: Config, tvdb_sessions: TvdbSessions
) -> list[EpisodeListProvider]:
    """One provider per episode service, wired to that service's shared
    `ExternalHttp` (`services`, built once at startup) and this Config's API
    keys; TVDB goes through the session shared with the title-search client."""
    return [
        TmdbEpisodes(services[ExternalService.TMDB], cfg.tmdb_api_key),
        TvmazeEpisodes(services[ExternalService.TVMAZE]),
        TvdbEpisodes(
            services[ExternalService.TVDB],
            tvdb_sessions.for_key(cfg.tvdb_api_key) if cfg.tvdb_api_key else None,
        ),
    ]


def _new_ids(before: dict[str, Any], job: Job) -> ExternalIds:
    """The show ids on `job` that differ from `before`: new ones, or a movie
    TMDb id swapped for a show's."""
    return ExternalIds(
        **{
            field: value
            for field, value in current_ids(job).model_dump(exclude_none=True).items()
            if before.get(field) != value  # new, or a movie TMDb id swapped for a show's
        }
    )


class EpisodeStageRunner:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        services: dict[ExternalService, ExternalHttp],
        hub: WSHub,
        *,
        tvdb_sessions: TvdbSessions | None = None,
        providers_factory: Callable[[dict[ExternalService, ExternalHttp], Config], list[EpisodeListProvider]]
        | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._hub = hub
        # The holder the metadata dispatcher also uses (main passes the one
        # instance to both), so the TVDB login is shared.
        sessions = tvdb_sessions or TvdbSessions(services[ExternalService.TVDB])
        self._providers_factory = providers_factory or partial(build_providers, tvdb_sessions=sessions)
        # Shared with the dispatcher and kept for the runner's lifetime: state
        # (rate limit, cache, backoff) is per-instance and must survive runs.
        self._services = services
        self._providers: list[EpisodeListProvider] | None = None
        self._providers_key: tuple[str | None, str | None] | None = None
        self._pending: dict[str, asyncio.Task[None]] = {}
        # job ids whose current run has actually started (past the top of
        # `_run_once`) — only these need a rerun-once when re-scheduled; a
        # job still sitting in `_pending` but not yet started will pick up
        # the latest state on its own once it does start.
        self._started: set[str] = set()
        self._rerun: set[str] = set()
        # Jobs whose current run's outcome is dropped with no rerun after it
        # (`release(rerun=False)`): Clear episodes must not be undone by a run
        # that computed before it.
        self._discarded: set[str] = set()
        # Jobs a caller is about to write (`invalidate` .. `release`), with how
        # many callers hold each (two identity writes can overlap): no run may
        # start for them until the last caller's write has landed.
        self._held: dict[str, int] = {}
        self._shutdown = False
        self._run_slots = asyncio.Semaphore(MAX_CONCURRENT_RUNS)

    def _providers_for(self, cfg: Config) -> list[EpisodeListProvider]:
        key = (cfg.tmdb_api_key, cfg.tvdb_api_key)
        if self._providers is None or self._providers_key != key:
            self._providers = self._providers_factory(self._services, cfg)
            self._providers_key = key
        return self._providers

    def providers(self, cfg: Config) -> list[EpisodeListProvider]:
        """The current provider list for `cfg` (controller ruling 1): the
        identity router's `/identity/match` and `/identity/episodes` take
        providers from here rather than building their own, so rate limits,
        TTL caches and the TVDB login token stay shared with the background
        stage."""
        return self._providers_for(cfg)

    # -- trigger ----------------------------------------------------------

    def schedule(self, job_id: str) -> None:
        """Run the episode stage for `job_id` in the background. Idempotent
        while a run for this job is already pending/running: a second call
        for a run that has actually started marks "run again once" (never
        queues more than one extra run); a second call for a run that is
        merely queued (its task hasn't started yet) is a pure no-op — that
        run will read the current state once it starts, so a rerun would
        just be a wasted extra pass. A no-op once `shutdown` has been
        called."""
        if self._shutdown:
            return
        if job_id in self._held:
            # A caller is mid-write for this job; run once it releases.
            self._rerun.add(job_id)
            return
        if job_id in self._pending:
            if job_id in self._started:
                self._rerun.add(job_id)
            return
        task = asyncio.create_task(self._run_once(job_id))
        self._pending[job_id] = task

        def _done(done: asyncio.Task[None]) -> None:
            # A done-callback rather than `finally` inside `_run_once`: a
            # task cancelled before its first step never enters the
            # coroutine at all, and would otherwise never clear `_pending`.
            self._pending.pop(job_id, None)
            self._started.discard(job_id)
            self._discarded.discard(job_id)
            if job_id in self._rerun and job_id not in self._held and not self._shutdown:
                self._rerun.discard(job_id)
                self.schedule(job_id)

        task.add_done_callback(_done)

    def invalidate(self, job_id: str) -> None:
        """Discard an in-flight background run's about-to-be-stale outcome
        for `job_id`: a caller about to commit its own identity
        write for this job (the identity router's `apply=True` path, before
        it computes) calls this first, so a run that already computed
        against pre-write state writes nothing when it reaches its apply
        phase instead of clobbering the write that's about to land.

        Reuses `schedule`'s rerun-once bookkeeping: any pending run,
        started or still queued behind the concurrency cap, gets marked for
        exactly one rerun. A queued run must be marked too: it can take
        its slot and compute while the caller is still computing, then apply
        after the caller commits.

        It also holds the job until the caller calls `release`: the rerun,
        and any `schedule` that arrives meanwhile, waits for it. Starting the
        rerun as soon as the invalidated run finished would snapshot the job
        before the caller's commit and then overwrite that write.
        The caller must `release` in a `finally`. A no-op after `shutdown`."""
        if self._shutdown:
            return
        self._held[job_id] = self._held.get(job_id, 0) + 1
        if job_id in self._pending:
            self._rerun.add(job_id)

    def release(self, job_id: str, rerun: bool = True) -> None:
        """End an `invalidate` hold once the caller's write has committed (or
        failed): run the rerun it deferred, if any, against the current
        state, once no other caller still holds the job. With `rerun=False`
        the deferred rerun is dropped and an in-flight run still writes
        nothing: the caller's write is meant to stand (Clear episodes)."""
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
            self.schedule(job_id)

    async def drain(self) -> None:
        """Wait for every scheduled run to finish, including any
        re-run-once each triggers. Tests only."""
        while self._pending:
            # Gather only the *live* tasks — as of 3.14, `gather()` can
            # resolve an already-done task's future eagerly inside its own
            # constructor, ahead of that same task's *other* done-callback
            # (the one above that updates `_pending`/`_rerun`) getting its
            # turn on the ready queue. Handing it an already-done task risks
            # exactly that race. `gather()` with an empty list (every
            # pending task already done, awaiting only its own callback)
            # just resolves immediately — never re-triggers it.
            live = [t for t in self._pending.values() if not t.done()]
            await asyncio.gather(*live, return_exceptions=True)
            # Yielding once here lets a just-finished task's own done-
            # callback run before we re-check `_pending` — without it, a
            # fast rerun-once can live-lock this loop forever.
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
        # At most MAX_CONCURRENT_RUNS jobs compute and apply at a time. A
        # run waiting for a slot has not started: a `schedule` for it meanwhile
        # stays a no-op, since the run reads the current state once it starts.
        async with self._run_slots:
            self._started.add(job_id)
            await self._run_body(job_id)

    async def _compute_phase(self, job_id: str) -> tuple[list[SourceOutcome], ExternalIds] | None:
        """Phase 1 (fetch): the outcomes and newly found show ids for
        `job_id`, or None when there is nothing to apply."""
        # Phase 1: load the snapshot and run the network phase
        # against ONE session, held open only for this session's own
        # queries — the job/tracks/config load, then compute's own
        # sibling/track reads, all of which happen before any provider
        # is even tried. Nothing queries, flushes or commits this
        # session again afterward, so `job`'s in-memory mutation (a
        # newly resolved show id `compute_episode_claims` may cache via
        # `resolve_show_ids` — see `ids.py`) is simply discarded when
        # the session closes below (a rollback, never a write): it can
        # NEVER reach the DB from here, regardless of what a concurrent
        # PATCH/resolve commits while we're waiting on providers. This
        # is the invariant: sharing this session with the apply phase's
        # own re-select would autoflush that mutation as a stale
        # full-row UPDATE before returning the fresh row.
        async with self._session_factory() as compute_session:
            job = (await compute_session.execute(select(Job).where(col(Job.id) == job_id))).scalar_one_or_none()
            if job is None:
                # Vanished (deleted) between scheduling and running.
                return None
            tracks = list(
                (await compute_session.execute(select(Track).where(col(Track.job_id) == job_id))).scalars().all()
            )
            if not is_tv_candidate(job, kept_tracks(tracks)):
                return None
            cfg = (
                await compute_session.execute(select(Config).where(col(Config.id) == CONFIG_SINGLETON_ID))
            ).scalar_one()
            providers = self._providers_for(cfg)
            ids_before = current_ids(job).model_dump(exclude_none=True)
            outcomes = await compute_episode_claims(compute_session, job, providers, cfg, StageOptions())
            if not outcomes:
                # Nothing to match yet (no eligible titles): no lock,
                # no resolve, no event.
                return None
            # Only the ids this compute newly found. An id the
            # snapshot already had may since have been cleared on the
            # fresh row (e.g. /resolve with a different show) and must
            # not come back.
            found = _new_ids(ids_before, job)
            return outcomes, found

    async def _apply_phase(self, job_id: str, outcomes: list[SourceOutcome], found: ExternalIds) -> None:
        """Phase 2 (apply): fold `found` into the freshly locked job row and
        apply `outcomes`, unless the job vanished or this run's outcome was
        superseded or dropped."""
        # Phase 2: a fresh session. The snapshot `job` is detached now
        # (its own session closed above without a commit/flush) — never
        # written anywhere itself; only the NEW show ids it resolved
        # (if any) are folded into the fresh row below.
        async with self._session_factory() as apply_session:
            fresh_job = (
                await apply_session.execute(
                    select(Job).where(col(Job.id) == job_id).with_for_update().execution_options(populate_existing=True)
                )
            ).scalar_one_or_none()
            if fresh_job is None or job_id in self._rerun or job_id in self._discarded:
                # Vanished meanwhile, another `schedule()` for this job
                # arrived while we were waiting on providers, or a caller
                # dropped this run's outcome: write nothing, commit
                # nothing, emit nothing. The queued rerun-once (if any)
                # will apply fresh outcomes against the current state
                # instead.
                return

            merge_new_ids(fresh_job, found)
            await apply_outcomes_and_emit(apply_session, fresh_job, outcomes, self._hub)

    async def _run_body(self, job_id: str) -> None:
        with with_log_context(job_id=job_id):
            try:
                computed = await self._compute_phase(job_id)
                if computed is None:
                    return
                outcomes, found = computed
                await self._apply_phase(job_id, outcomes, found)
            except Exception:
                # Never crash the loop: a provider outage or a DB hiccup on one
                # job must not take down every other job's background stage.
                logger.exception("episode stage: background run failed job_id=%s", job_id)

    # -- startup sweep --------------------------------------------------

    async def sweep_startup(self) -> int:
        """Schedule every eligible job once: identified / awaiting review /
        awaiting user id, a TV candidate, with no episode source entry at
        all yet in its identity claims and not one the
        operator cleared (Clear episodes). Returns how many were scheduled."""
        count = 0
        async with self._session_factory() as session:
            jobs = list(
                (await session.execute(select(Job).where(col(Job.status).in_(tuple(_SWEEP_STATUSES))))).scalars().all()
            )
            job_ids = [j.id for j in jobs]
            tracks_by_job: dict[str, list[Track]] = {}
            if job_ids:
                rows = (await session.execute(select(Track).where(col(Track.job_id).in_(job_ids)))).scalars().all()
                for t in rows:
                    tracks_by_job.setdefault(t.job_id, []).append(t)
            for job in jobs:
                if not is_tv_candidate(job, tracks_by_job.get(job.id, [])):
                    continue
                claims = claims_of(job)
                if claims.episodes_cleared or any(source_id in claims.sources for source_id in EPISODE_SOURCE_IDS):
                    continue
                self.schedule(job.id)
                count += 1
        return count
