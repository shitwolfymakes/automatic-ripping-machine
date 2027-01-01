"""Identity, match, pin and episode-browse endpoints.

`/identity` is a read-shaped view of the stored `identity_claims`.
`/identity/match` runs the episode matcher on demand: `apply=False` is a pure
preview (nothing written) with the output names the result would give; `apply=True` follows the placement runner's
two-phase, no-stale-write discipline -- compute from a snapshot, then
re-select the job fresh (`with_for_update` + `populate_existing`) before
writing, so a slow provider round-trip can never clobber a concurrent
PATCH/resolve with stale outcomes. Asked for the disc-map provider, it previews
or pins the stored disc map placement instead (no lookup). `/identity/pin` clears the operator's
pinned episode source. `/identity/episodes` browses one season of a
provider's episode list, using the SAME providers (rate limits, caches, TVDB
login token) as placement.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from arm_backend.auth import require_jwt, require_writer
from arm_backend.db import get_session
from arm_backend.external_http import LookupError, LookupMiss
from arm_backend.identify.facts.model import DiscFacts
from arm_backend.identify.orchestrator import (
    IdentifyOrchestrator,
    JobBusy,
    NoStoredScan,
    assess,
)
from arm_backend.identify.place import episode_runtime
from arm_backend.identify.place.context import build_context, job_facts
from arm_backend.identify.place.episode_runtime import EpisodeRuntimePlacer
from arm_backend.identify.place.model import PlacementContext, PlacementResult
from arm_backend.identify.place.runner import PlacementRunner, held_for_operator, placement_claims, places_episodes
from arm_backend.identify.resolve.claims import (
    PLACEMENT_PIN,
    claims_of,
    clear_pin,
    forget_placements,
    put_source,
    record_manual_job,
    set_pin,
)
from arm_backend.identify.resolve.fields import IDENTITY_JOB_FIELDS, current_value
from arm_backend.identify.resolve.apply import apply_identity
from arm_backend.identify.resolve.precedence import DISC_MAP_PREFIX
from arm_backend.identify.resolve.resolver import PlacementConflict
from arm_backend.identify.settings import DISC_MAP
from arm_backend.identify.stored import job_tracks, load_config, load_verdict, stored_call, stored_report
from arm_backend.identity.episodes.model import Episode
from arm_backend.identity.episodes.source import EpisodeSource
from arm_backend.identify.resolve.ids import (
    current_ids,
    merge_new_ids,
    resolve_show_ids,
    scrub_movie_ids,
    usable_listers,
)
from arm_backend.metadata.providers.registry import ProviderSpec, episode_source, has_capability
from arm_backend.output_preview import session_outputs
from arm_backend.routers._deps import get_identify, get_placement
from arm_backend.path_template import TemplateValidationError
from arm_backend.routers._params import JobIdParam
from arm_backend.version_policy import effective_session
from arm_common import Config, Job, User
from arm_common.models import Track
from arm_common.schemas import ExternalIds
from arm_common.schemas.identity import SourceClaims
from arm_common.schemas.identity_api import (
    EpisodeListView,
    SeasonListView,
    EpisodeSummary,
    FieldProvenance,
    IdentityView,
    MatchEntryView,
    MatchOutcomeView,
    MatchPreview,
    MatchRequest,
    PlacedTrackView,
    PlacementConflictView,
    ReidentifyRequest,
    SourceSummary,
    TrackIdentityView,
)

logger = logging.getLogger("arm_backend.routers.identity")

router = APIRouter(prefix="/api/jobs", tags=["identity"])


async def _get_job(db: AsyncSession, job_id: str, *, for_update: bool = False) -> Job:
    stmt = select(Job).where(col(Job.id) == job_id)
    if for_update:
        stmt = stmt.with_for_update()
    job = (await db.execute(stmt)).scalar_one_or_none()
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"unknown job_id: {job_id}")
    return job


def _field_provenance(job: Job) -> dict[str, FieldProvenance]:
    """Each job identity field's current value with the source that set it."""
    provenance = job.identity_provenance or {}
    return {
        name: FieldProvenance(value=current_value(job, name), source=provenance.get(name))
        for name in IDENTITY_JOB_FIELDS
    }


async def _identity_response(db: AsyncSession, job: Job) -> IdentityView:
    """The job's identity view with the placement conflicts the resolver finds on its stored claims."""
    tracks = await job_tracks(db, job.id)
    cfg = await load_config(db)
    identity = assess(job, tracks, cfg, load_verdict(job), stored_call(job)).identity
    return _identity_view(job, tracks, identity.conflicts, cfg)


def _unusable_reason(source_id: str, cfg: Config) -> str | None:
    """Why the provider behind episode source `source_id` cannot be asked under `cfg`; None when it can, and for
    any other source."""
    provider = episode_source(episode_runtime.provider_of(source_id) or "")
    return provider.unusable_reason(cfg) if provider is not None else None


def _identity_view(
    job: Job, tracks: Sequence[Track], conflicts: Sequence[PlacementConflict], cfg: Config
) -> IdentityView:
    claims = claims_of(job)
    report = stored_report(job)
    sources = {
        source_id: SourceSummary(
            status=c.status,
            detail=c.detail,
            run_at=c.run_at,
            suggestion=c.suggestion,
            inputs=c.inputs,
            alternatives=c.alternatives,
            extra=c.extra,
            unusable_reason=_unusable_reason(source_id, cfg),
        )
        for source_id, c in claims.sources.items()
    }
    track_views = [
        TrackIdentityView(
            track_id=t.id,
            source_ref=t.source_ref,
            role=t.role,
            title=t.title,
            season=t.season,
            episode_number=t.episode_number,
            episode_number_end=t.episode_number_end,
            episode_name=t.episode_name,
            custom_filename=t.custom_filename,
            excluded=t.excluded,
            identity_provenance=t.identity_provenance,
            proposals={
                source_id: c.tracks[t.source_ref] for source_id, c in claims.sources.items() if t.source_ref in c.tracks
            },
        )
        for t in sorted(tracks, key=lambda t: t.index)
    ]
    return IdentityView(
        fields=_field_provenance(job),
        report=report,
        placements=report.placements if report is not None else [],
        sources=sources,
        pin=claims.pin,
        tracks=track_views,
        conflicts=[
            PlacementConflictView(track_ref=c.track_ref, scan_source=c.scan_source, post_rip_source=c.post_rip_source)
            for c in conflicts
        ],
    )


def _match_entries(claims: SourceClaims) -> list[MatchEntryView]:
    return [
        MatchEntryView(
            source_ref=ref,
            season=c.season,
            episode=c.episode,
            episode_end=c.episode_end,
            episode_name=c.episode_name,
            confidence=c.confidence,
        )
        for ref, c in claims.tracks.items()
        if c.episode is not None
    ]


def _mean_confidence(claims: SourceClaims) -> float | None:
    confidences = [c.confidence for c in claims.tracks.values() if c.confidence is not None]
    if not confidences:
        return None
    return sum(confidences) / len(confidences)


def _outcome_view(source_id: str, claims: SourceClaims) -> MatchOutcomeView:
    return MatchOutcomeView(
        source_id=source_id,
        status=claims.status,
        detail=claims.detail,
        suggestion=claims.suggestion,
        coverage=claims.extra.get("coverage"),
        score=_mean_confidence(claims),
        matches=_match_entries(claims),
        alternatives=claims.alternatives,
    )


@router.get("/{job_id}/identity", response_model=IdentityView)
async def get_identity(
    job_id: JobIdParam,
    _: User = Depends(require_jwt),
    db: AsyncSession = Depends(get_session),
) -> IdentityView:
    job = await _get_job(db, job_id)
    return await _identity_response(db, job)


@router.post("/{job_id}/identity/reidentify", response_model=IdentityView)
async def reidentify(
    job_id: JobIdParam,
    req: ReidentifyRequest,
    _: User = Depends(require_writer),
    db: AsyncSession = Depends(get_session),
    orchestrator: IdentifyOrchestrator = Depends(get_identify),
) -> IdentityView:
    """Identify the job again from its stored scan. The operator's own claims and hand-placed tracks stay unless
    `discard_manual`. 409 while the job rips; 422 when it has no stored scan."""
    # Lock the job row before the identity write (lock order: job, then tracks).
    job = await _get_job(db, job_id, for_update=True)
    try:
        await orchestrator.reidentify(db, job, discard_manual=req.discard_manual)
    except JobBusy as e:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"job {job_id} is ripping") from e
    except NoStoredScan as e:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="no stored scan to re-identify"
        ) from e
    await db.refresh(job)
    return await _identity_response(db, job)


def _episode_source(source: str) -> ProviderSpec:
    """The registered episode source `source`; a 422 naming it otherwise."""
    found = episode_source(source)
    if found is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=f"source: no episode source {source}"
        )
    return found


def _require_placement(placement: PlacementRunner | None) -> PlacementRunner:
    if placement is None:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="episode matching not available")
    return placement


@router.post("/{job_id}/identity/match", response_model=MatchPreview)
async def match_identity(
    job_id: JobIdParam,
    req: MatchRequest,
    _: User = Depends(require_writer),
    db: AsyncSession = Depends(get_session),
    orchestrator: IdentifyOrchestrator = Depends(get_identify),
    placement: PlacementRunner | None = Depends(get_placement),
) -> MatchPreview:
    """Match the job's titles to episodes by runtime, with the operator's provider, season, disc and tolerance.
    `apply=False` previews, with the output names the first outcome would give; `apply=True` stores the results as
    that provider's placement, the season and disc as the operator's claims and the named provider as the pinned
    one, then settles the job. The disc-map provider previews or pins its stored placement instead. Works on any
    job."""
    if req.source is not None and has_capability(req.source, DISC_MAP):
        return await _disc_map_match(db, job_id, req, orchestrator)
    if req.source is not None:
        _episode_source(req.source)
    job = await _get_job(db, job_id)
    runner = _require_placement(placement)
    if not req.apply:
        results, ids = await _run_match(db, job, req, runner)
        now = datetime.now(UTC)
        outcomes = [(r.source, placement_claims(r, run_at=now)) for r in results]
        return await _preview(db, job, outcomes, lambda copied: _store_applied(copied, req, results, ids))
    # An in-flight background run's outcome is dropped before the provider round-trip, so it cannot clobber the
    # write below; its rerun waits for the release after the commit.
    runner.invalidate(job_id)
    try:
        return await _apply_match(db, job, req, runner, orchestrator)
    finally:
        runner.release(job_id)


# The disc map outcome of a job whose disc map never ran.
_DISC_MAP_NOT_RUN = SourceClaims(status="skipped", detail="not run for this disc")


async def _disc_map_match(
    db: AsyncSession, job_id: str, req: MatchRequest, orchestrator: IdentifyOrchestrator
) -> MatchPreview:
    """The stored disc map placement as a match outcome. An apply pins it and settles the job; 409 when the disc
    map placed no episode (never ran, no entry, failed, or extras only), the runner's own test. Nothing is looked
    up, and season, disc and tolerance do not apply."""
    if not req.apply:
        job = await _get_job(db, job_id)
        return await _preview(db, job, [(DISC_MAP_PREFIX, _stored_disc_map(job))], _pin_disc_map)
    # Lock the job row before the identity write (lock order: job, then tracks).
    job = await _get_job(db, job_id, for_update=True)
    if not _pin_disc_map(job):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=f"job {job_id} has no disc map episode placement"
        )
    db.add(job)
    await orchestrator.settle(db, job, "episode_match")
    await db.commit()
    return MatchPreview(outcomes=[_outcome_view(DISC_MAP_PREFIX, _stored_disc_map(job))])


def _stored_disc_map(job: Job) -> SourceClaims:
    return claims_of(job).sources.get(DISC_MAP_PREFIX) or _DISC_MAP_NOT_RUN


def _pin_disc_map(job: Job) -> bool:
    """Pin the disc map as the job's placement. False, with nothing pinned, when it placed no episode (never ran,
    no entry, failed, or extras only), the runner's own test."""
    stored = claims_of(job).sources.get(DISC_MAP_PREFIX)
    if stored is None or not places_episodes(stored.status, stored.tracks):
        return False
    set_pin(job, PLACEMENT_PIN, DISC_MAP_PREFIX)
    return True


def _after_apply(
    job: Job, tracks: Sequence[Track], cfg: Config, store: Callable[[Job], object]
) -> tuple[Job, list[Track]]:
    """Transient copies of `job` and `tracks` as an apply would leave them: `store` writes the apply's claims on
    the job copy, then the resolver's identity is applied to the copies, as a settle does (`assess`,
    `apply_identity`). Nothing the session holds is touched."""
    job_after = Job(**job.model_dump())
    tracks_after = [Track(**t.model_dump()) for t in tracks]
    store(job_after)
    identity = assess(job_after, tracks_after, cfg, load_verdict(job_after), stored_call(job_after)).identity
    apply_identity(job_after, tracks_after, identity, provider_record=None)
    return job_after, tracks_after


def _placed(track: Track) -> PlacedTrackView:
    return PlacedTrackView(
        role=track.role,
        season=track.season,
        episode_number=track.episode_number,
        episode_number_end=track.episode_number_end,
        episode_name=track.episode_name,
    )


async def _preview(
    db: AsyncSession, job: Job, outcomes: Sequence[tuple[str, SourceClaims]], store: Callable[[Job], object]
) -> MatchPreview:
    """A preview of `outcomes` (source id, claims) with what the apply would leave: each track's placement and
    output name, read off copies of the job and its tracks (`_after_apply`; `store` is what the apply stores).
    Writes nothing."""
    cfg = await load_config(db)
    job_after, tracks_after = _after_apply(job, await job_tracks(db, job.id), cfg, store)
    return MatchPreview(
        outcomes=[_outcome_view(source_id, claims) for source_id, claims in outcomes],
        names=await _output_names(db, job_after, tracks_after),
        placements={t.id: _placed(t) for t in tracks_after},
    )


async def _output_names(db: AsyncSession, job: Job, tracks: Sequence[Track]) -> dict[str, str]:
    """Each track's output path, by track id, under the session that will process the job (`effective_session`);
    empty when none with an output template will, or its template cannot name the tracks."""
    session = await effective_session(db, job)
    if session is None or not session.output_path_template:
        return {}
    try:
        resolved = await session_outputs(db, job, session, tracks)
    except TemplateValidationError:
        return {}
    return {r.track_id: r.output_path for r in resolved}


def _requested(ctx: PlacementContext, req: MatchRequest) -> PlacementContext:
    """The placement context with the operator's choices: one provider, the season (none to scan every season),
    the disc number and the tolerance; a choice left out keeps the job's own."""
    season = None if req.scan_seasons else req.season if req.season is not None else ctx.season
    return replace(
        ctx,
        only_source=req.source,
        season=season,
        disc_number=req.disc_number if req.disc_number is not None else ctx.disc_number,
        tolerance_override=req.tolerance if req.tolerance is not None else ctx.tolerance_override,
    )


def _facts_or_409(job: Job, cfg: Config) -> DiscFacts:
    facts = job_facts(job, cfg, now=datetime.now(UTC))
    if facts is None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"job {job.id} has no disc scan to match")
    return facts


async def _run_match(
    db: AsyncSession, job: Job, req: MatchRequest, runner: PlacementRunner
) -> tuple[tuple[PlacementResult, ...], ExternalIds]:
    """The episode matcher's results for the operator's request (held for confirmation when `episode_auto_apply`
    is off) and the show ids they were matched with: each asked provider's missing show id is looked up first.
    Writes nothing."""
    cfg = await load_config(db)
    facts = _facts_or_409(job, cfg)
    tracks = await job_tracks(db, job.id)
    providers = runner.providers(cfg)
    ctx = await build_context(db, job, tracks, cfg, facts=facts, providers=providers)
    # End the read transaction before the (possibly slow) provider round-trips. A commit, not a rollback: nothing
    # is dirty, and with `expire_on_commit=False` the loaded `job` stays readable afterwards.
    await db.commit()
    ids = await resolve_show_ids(job, usable_listers(providers, cfg, only=req.source))
    results = await EpisodeRuntimePlacer().run(facts, load_verdict(job), replace(_requested(ctx, req), show_ids=ids))
    return tuple(held_for_operator(r, cfg) for r in results), ids


def _store_match(job: Job, req: MatchRequest, results: Sequence[PlacementResult]) -> None:
    """The operator's season and disc as their claims (pinned even when an automatic source already set them), the
    named provider as the pinned placement, and every result as its provider's placement."""
    choices = {
        attr: value for attr, value in (("season", req.season), ("disc_number", req.disc_number)) if value is not None
    }
    if choices:
        record_manual_job(job, choices, keep_restated=True)
    if req.source is not None:
        set_pin(job, PLACEMENT_PIN, episode_runtime.source_id(req.source))
    run_at = datetime.now(UTC)
    for result in results:
        put_source(job, result.source, placement_claims(result, run_at=run_at))


def _store_applied(job: Job, req: MatchRequest, results: Sequence[PlacementResult], ids: ExternalIds) -> None:
    """What applying a match stores on `job`: the show ids the match looked up (claimed, never over an id a
    concurrent edit set), then the match itself (`_store_match`)."""
    merge_new_ids(job, ids, now=datetime.now(UTC))
    _store_match(job, req, results)


async def _apply_match(
    db: AsyncSession, job: Job, req: MatchRequest, runner: PlacementRunner, orchestrator: IdentifyOrchestrator
) -> MatchPreview:
    job_id = job.id
    results, ids = await _run_match(db, job, req, runner)
    # Re-read the job fresh and locked, so the write never diffs against a copy loaded before the round-trip. The
    # expiry makes every attribute of `job` a synchronous reload, so only `job_id` is read after it.
    db.expire_all()
    fresh = (
        await db.execute(
            select(Job).where(col(Job.id) == job_id).with_for_update().execution_options(populate_existing=True)
        )
    ).scalar_one()
    _store_applied(fresh, req, results, ids)
    db.add(fresh)
    await orchestrator.settle(db, fresh, "episode_match")
    await db.commit()
    stored = claims_of(fresh).sources
    return MatchPreview(outcomes=[_outcome_view(r.source, stored[r.source]) for r in results])


@router.delete("/{job_id}/identity/match", response_model=IdentityView)
async def clear_episode_match(
    job_id: JobIdParam,
    _: User = Depends(require_writer),
    db: AsyncSession = Depends(get_session),
    orchestrator: IdentifyOrchestrator = Depends(get_identify),
    placement: PlacementRunner | None = Depends(get_placement),
) -> IdentityView:
    """Clear episodes: forget every episode-matcher result and the operator's source choice, then settle so the
    placements come off the tracks. The disc map's placements, hand-placed tracks and show ids stay. An in-flight
    background run is invalidated first so its outcome cannot land after the clear, with no rerun after it (that
    would put the placements straight back), and the startup sweep leaves a cleared job alone."""
    if placement is not None:
        placement.invalidate(job_id)
    try:
        # Lock the job row before the identity write (lock order: job, then tracks).
        job = await _get_job(db, job_id, for_update=True)
        forget_placements(job, episode_runtime.SOURCE_PREFIX)
        db.add(job)
        await orchestrator.settle(db, job, "episode_clear")
        await db.commit()
    finally:
        if placement is not None:
            placement.release(job_id, rerun=False)
    await db.refresh(job)
    return await _identity_response(db, job)


@router.delete("/{job_id}/identity/pin", response_model=IdentityView)
async def clear_identity_pin(
    job_id: JobIdParam,
    _: User = Depends(require_writer),
    db: AsyncSession = Depends(get_session),
    orchestrator: IdentifyOrchestrator = Depends(get_identify),
) -> IdentityView:
    """Forget the operator's pinned episode source and settle the job on the remaining order."""
    # Lock the job row before the identity write (lock order: job, then tracks).
    job = await _get_job(db, job_id, for_update=True)
    clear_pin(job, PLACEMENT_PIN)
    db.add(job)
    await orchestrator.settle(db, job, "pin_clear")
    await db.commit()
    await db.refresh(job)
    return await _identity_response(db, job)


async def _browse_show_id(provider: EpisodeSource, cfg: Config, job: Job, source: ProviderSpec) -> str:
    """The show id the browse endpoints use, or the HTTPException that says
    why there is none."""
    # Distinguish "not usable at all" (409 / 503) from "no show id" (404)
    # from a transient provider failure resolving that id (502) -- the
    # multi-provider `resolve_show_ids` wrapper swallows LookupError/LookupMiss
    # around `resolve_show_id` for its own (best-effort, try-the-next-provider)
    # purposes, which would otherwise flatten all three into the same 404.
    reason = source.unusable_reason(cfg)
    if reason is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"{source.id}: {reason}")
    if provider.http.backing_off():
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=provider.http.backing_off_detail())

    ids = scrub_movie_ids(current_ids(job))  # a kind-scoped movie id is not a show id
    show_id = ids.get(source.id_key) if source.id_key is not None else None
    if show_id is None:
        try:
            show_id = await provider.resolve_show_id(ids)
        except LookupMiss:
            show_id = None
        except LookupError as e:
            raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=f"{source.id}: {e}") from e
    if not show_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"no {source.id} show id known for job {job.id}",
        )
    return str(show_id)


async def _browse_season(
    provider: EpisodeSource, cfg: Config, job: Job, source: ProviderSpec, season: int
) -> tuple[str, list[Episode]]:
    """The show id and one season's episodes for `/identity/episodes`, or the
    HTTPException that says why not."""
    show_id = await _browse_show_id(provider, cfg, job, source)
    try:
        episodes = await provider.season(show_id, season)
    except LookupMiss as e:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"{source.id}: season {season} not found",
        ) from e
    except LookupError as e:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"{source.id}: {e}",
        ) from e

    return show_id, episodes


@router.get("/{job_id}/identity/episodes", response_model=EpisodeListView)
async def browse_episodes(
    job_id: JobIdParam,
    source: str,
    season: int = Query(..., ge=0),
    _: User = Depends(require_jwt),
    db: AsyncSession = Depends(get_session),
    placement: PlacementRunner | None = Depends(get_placement),
) -> EpisodeListView:
    found = _episode_source(source)
    job = await _get_job(db, job_id)
    runner = _require_placement(placement)
    cfg = await load_config(db)
    provider = runner.providers(cfg)[source]
    source_id = episode_runtime.source_id(source)

    try:
        show_id, episodes = await _browse_season(provider, cfg, job, found, season)
    except HTTPException:
        raise
    except Exception as e:
        # A provider bug or an unmapped failure is the upstream's fault,
        # not a server error of ours.
        logger.exception("episodes browse: source %s raised job_id=%s", source_id, job_id)
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=f"{source}: unexpected error") from e

    return EpisodeListView(
        source_id=source_id,
        show_id=show_id,
        season=season,
        episodes=[
            EpisodeSummary(number=e.number, name=e.name, runtime_s=e.runtime_s, special=e.special) for e in episodes
        ],
    )


@router.get("/{job_id}/identity/seasons", response_model=SeasonListView)
async def browse_seasons(
    job_id: JobIdParam,
    source: str,
    _: User = Depends(require_jwt),
    db: AsyncSession = Depends(get_session),
    placement: PlacementRunner | None = Depends(get_placement),
) -> SeasonListView:
    found = _episode_source(source)
    job = await _get_job(db, job_id)
    runner = _require_placement(placement)
    cfg = await load_config(db)
    provider = runner.providers(cfg)[source]
    source_id = episode_runtime.source_id(source)

    try:
        show_id = await _browse_show_id(provider, cfg, job, found)
        seasons = await provider.seasons(show_id)
    except HTTPException:
        raise
    except LookupMiss as e:
        # A stale cached show id: the provider no longer knows the show.
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"{source}: show not found") from e
    except LookupError as e:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=f"{source}: {e}") from e
    except Exception as e:
        logger.exception("seasons browse: source %s raised job_id=%s", source_id, job_id)
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=f"{source}: unexpected error") from e

    return SeasonListView(source_id=source_id, show_id=show_id, seasons=seasons)
