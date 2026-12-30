"""The operator naming a job's work: a manual resolve (the identify dialog) or the accept of a candidate the identify
report offers. Both write the operator's choice as `manual` claims, settle the job through the orchestrator (which
decides its status) and then run the pass a just-identified job gets: the after-rip pass or the parked-application
fan-out, and the `identify.resolved` events."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from typing import Any, Literal

from sqlalchemy.ext.asyncio import AsyncSession

from arm_common import Job, JobStatus, MediaType, with_log_context
from arm_common.enums import POST_RIP_JOB_STATUSES, DiscType
from arm_common.schemas import (
    ExternalIds,
    MusicMeta,
    ResolveFanOutOutcomeView,
    ResolveMatch,
    ResolveRequest,
    ResolveResponse,
)
from arm_common.schemas.identify import ReportCandidate
from arm_common.schemas.job_metadata import IdentityFacts, flag_is_set
from arm_common.schemas.video_extension import VideoExtension

from arm_backend.job_views import job_view
from arm_backend.identify.orchestrator import IdentifyOrchestrator
from arm_backend.identify.report import candidate_record, with_pick
from arm_backend.identify.resolve.claims import (
    claims_of,
    forget_show_ids,
    forget_work_ids,
    record_manual_job,
    state_manual_job,
)
from arm_backend.identify.resolve.precedence import MANUAL
from arm_backend.identify.resolve.show_ids import accepted_ids, cleared_keys, edited_ids, picked_ids
from arm_backend.identify.stored import REPORT_KEY, stored_report
from arm_backend.identify.work.pick import refetch_record
from arm_backend.identify.work.provider_calls import ProviderCalls
from arm_backend.identify.resolve.ids import current_ids
from arm_backend.log_safely import log_safely_sync
from arm_backend.ripper_commands import emit_ripper_command
from arm_backend.metadata.base import ProviderRecord, ProviderRef, music_extension, video_extension
from arm_backend.metadata.providers.id_keys import well_formed
from arm_backend.session_drain import (
    ResolveFanOutOutcome,
    after_rip,
    fan_out_waiting_identify_applications,
    log_queued_applications,
)
from arm_backend.title_map_service import recompute_version_ticks
from arm_backend.version_policy import adopt_session_versions
from arm_backend.ws import WSHub

logger = logging.getLogger(__name__)

OperatorTrigger = Literal["accept", "resolve"]
# The record kinds a resolve's media type names; any other files the record as a movie.
_RECORD_KINDS: Mapping[MediaType | None, Literal["movie", "tv", "music"]] = {
    MediaType.MOVIE: "movie",
    MediaType.TV: "tv",
    MediaType.MUSIC: "music",
}
# Fields a resolve edits only when it sends them: omitted keeps the value, null clears the operator's.
_DISC_FIELDS = ("disc_number", "disc_total", "season")


@dataclass(frozen=True)
class PosterOverride:
    """The operator's poster URL override (a Job column, not an identity field); None clears it."""

    url: str | None


@dataclass(frozen=True)
class OperatorIdentity:
    """What an operator's resolve or accept states. `stated` are manual job claims stored exactly as given (None is
    the operator stating a field empty); `edited` are the disc and season fields, recorded only when they change the
    job (None hands the field back to the other sources). `record` is the provider record of the chosen work,
    `show_changed` whether it names another show, `cleared` the id keys the operator explicitly cleared, `picked`
    the report candidate an accept applied, and the rest are non-identity extras."""

    stated: Mapping[str, Any]
    edited: Mapping[str, Any] = field(default_factory=dict)
    record: ProviderRecord | None = None
    show_changed: bool = False
    cleared: frozenset[str] = frozenset()
    poster_override: PosterOverride | None = None
    music: MusicMeta | None = None
    # The report candidate an accept applied; None for a resolve.
    picked: int | None = None


# -- what an accept states -----------------------------------------------------------------------------------------


async def accepted_record(providers: ProviderCalls, candidate: ReportCandidate, job_id: str) -> ProviderRecord:
    """The record an accept applies: the candidate's full record from its provider (one `details` call; a music
    layout row is asked by its release id), else (no provider record, the provider down) the fields the report
    stored for it."""
    found = await refetch_record(providers, candidate.kind, candidate.provider, candidate.provider_ref, candidate.ids)
    if found is not None:
        return found
    logger.warning(
        "accept job_id=%s: no provider record for %r; applying the stored candidate", job_id, candidate.title
    )
    return candidate_record(candidate)


def _end_year(facts: IdentityFacts | None) -> int | None:
    return facts.end_year if facts is not None else None


def _record_facts(record: ProviderRecord) -> IdentityFacts | None:
    video = video_extension(record)
    return video.facts if video is not None else None


def _poster(record: ProviderRecord) -> dict[str, Any]:
    """The record's poster; none stated when it has none, so a later source's poster can still stand."""
    return {"poster_url": record.poster_url} if record.poster_url is not None else {}


def _medium(job: Job, record: ProviderRecord) -> dict[str, Any]:
    """A music release's medium position names a disc that has none yet."""
    release = music_extension(record)
    if release is None or job.disc_number is not None or release.disc_number is None:
        return {}
    return {"disc_number": release.disc_number}


def accepted_identity(job: Job, record: ProviderRecord, picked: int) -> OperatorIdentity:
    """The accepted record (report candidate `picked`) as the operator's choice: its title, year, end year, kind,
    poster (when it has one) and ids (merged by `accepted_ids`; a malformed provider id is left out rather than
    failing the accept), and a music release's medium as the disc number."""
    sent, dropped = well_formed(record.ids)
    if dropped:
        logger.warning("accept job_id=%s: malformed ids left out: %s", job.id, ", ".join(dropped))
    ids, show_changed = accepted_ids(current_ids(job), sent)
    stated = {
        "title": record.title,
        "year": record.year,
        "end_year": _end_year(_record_facts(record)),
        "media_type": MediaType(record.kind),
        "external_ids": ids,
        **_poster(record),
        **_medium(job, record),
    }
    return OperatorIdentity(stated, record=replace(record, ids=ids), show_changed=show_changed, picked=picked)


# -- what a resolve states -----------------------------------------------------------------------------------------


def _match_record(req: ResolveRequest, match: ResolveMatch, ids: ExternalIds) -> ProviderRecord:
    """The picked search result as a provider record: its provider, ids, overview and, for a film or show, its
    facts."""
    facts = match.facts
    kind = _RECORD_KINDS.get(req.media_type, "movie")
    return ProviderRecord(
        title=req.title,
        year=req.year,
        kind=kind,
        ids=ids,
        poster_url=match.poster_url,
        overview=match.overview,
        extension=VideoExtension(kind="video", facts=facts) if facts is not None and kind != "music" else None,
        ref=ProviderRef(provider=match.provider),
    )


def _poster_override(match: ResolveMatch) -> PosterOverride | None:
    """A picked match with an edited poster sets the override; one with its own poster clears it."""
    if match.poster_is_manual:
        return PosterOverride(match.poster_url_manual)
    return PosterOverride(None) if match.poster_url is not None else None


def _with_match(job: Job, req: ResolveRequest, match: ResolveMatch, stated: dict[str, Any]) -> OperatorIdentity:
    """A resolve that picked a search result: the result states the whole show. Its poster becomes the automatic
    one; a match with no poster keeps the stored one unless that belongs to the old show."""
    sent = {key: value for key, value in (req.external_ids or {}).items() if value is not None}
    ids, show_changed = picked_ids(current_ids(job), sent)
    stated["external_ids"] = ids
    stated["end_year"] = _end_year(match.facts)
    if match.poster_url is not None or show_changed:
        stated["poster_url"] = match.poster_url
    return OperatorIdentity(
        stated,
        edited=_edited_fields(req),
        record=_match_record(req, match, ids),
        show_changed=show_changed,
        poster_override=_poster_override(match),
        music=req.music,
    )


def _edited_fields(req: ResolveRequest) -> dict[str, Any]:
    return {name: getattr(req, name) for name in _DISC_FIELDS if name in req.model_fields_set}


def resolved_identity(job: Job, req: ResolveRequest) -> OperatorIdentity:
    """The resolve as the operator's choice. Title and year are always stated; the kind only when sent (null
    clears it). Sent ids overlay the stored ones (`edited_ids`); a picked match states the whole show."""
    stated: dict[str, Any] = {"title": req.title, "year": req.year}
    if "media_type" in req.model_fields_set:
        stated["media_type"] = req.media_type
    if req.match is not None:
        return _with_match(job, req, req.match, stated)
    show_changed = False
    cleared: frozenset[str] = frozenset()
    if req.external_ids is not None:
        stated["external_ids"], show_changed = edited_ids(current_ids(job), req.external_ids)
        cleared = cleared_keys(req.external_ids)
    return OperatorIdentity(
        stated, edited=_edited_fields(req), show_changed=show_changed, cleared=cleared, music=req.music
    )


# -- applying it ---------------------------------------------------------------------------------------------------


def rip_waited_for_identity(job: Job) -> bool:
    """Whether the job's rip finished before its identity landed: a ripped placeholder, or a ripped (or partial)
    video job still flagged `unidentified`. Its auto-apply waited for a match, so naming it runs the after-rip pass.
    An unidentified CD was applied at once, so it already had that pass."""
    if job.status == JobStatus.RIPPED_AWAITING_IDENTIFY:
        return True
    return (
        job.status in POST_RIP_JOB_STATUSES
        and job.disc_type != DiscType.CD
        and flag_is_set(job.metadata_json, "unidentified")
    )


def identity_snapshot(job: Job) -> tuple[Any, ...]:
    """The identity fields placement works from: title, year, kind, show ids, season and disc. An operator's
    choice places the job again only when one of them changed."""
    return (job.title, job.year, job.media_type, current_ids(job), job.season, job.disc_number)


def _mark_picked(job: Job, picked: int | None) -> None:
    """Store which report candidate the operator accepted (None after a resolve)."""
    report = stored_report(job)
    if report is not None:
        job.metadata_json = {**(job.metadata_json or {}), REPORT_KEY: with_pick(report, picked).model_dump(mode="json")}


def _cleared_ids(job: Job, ids: ExternalIds, cleared: frozenset[str]) -> list[str] | None:
    """The id keys the operator has cleared: those cleared before and those `cleared` now, less any `ids` sets
    again. Only explicit clears count."""
    manual = claims_of(job).sources.get(MANUAL)
    before = set((manual.job.cleared_ids or ()) if manual is not None else ())
    return sorted((before | cleared) - ids.keys()) or None


def _with_cleared_ids(job: Job, change: OperatorIdentity) -> Mapping[str, Any]:
    """The stated fields with the id keys the operator has cleared, when they state ids."""
    ids = change.stated.get("external_ids")
    if ids is None:
        return change.stated
    return {**change.stated, "cleared_ids": _cleared_ids(job, ids, change.cleared)}


def _write_claims(job: Job, change: OperatorIdentity) -> None:
    """Store the operator's claims and the non-identity extras on the job (not yet settled)."""
    state_manual_job(job, _with_cleared_ids(job, change))
    if change.edited:
        record_manual_job(job, dict(change.edited))
    if change.show_changed:
        # The stored placements were matched against the previous show: forgetting their show id means no
        # keep-path can hold them. The work's ids describe the previous show too: the operator's ids stand alone.
        forget_show_ids(job)
        forget_work_ids(job)
    if change.poster_override is not None:
        job.poster_url_manual = change.poster_override.url
    if change.music is not None:
        job.metadata_json = {
            **(job.metadata_json or {}),
            "music": change.music.model_dump(mode="json", exclude_unset=True),
        }
    _mark_picked(job, change.picked)


async def _emit_identify_resolved(session: AsyncSession, hub: WSHub, job: Job) -> None:
    payload = {"job_id": job.id, "drive_id": job.drive_id, "title": job.title, "year": job.year}
    await emit_ripper_command(hub, session, job.drive_id, "identify.resolved", payload, job_id=job.id)
    await hub.emit(
        topic="ripper.events", event_type="rip.identify_resolved", payload=payload, job_id=job.id, session=session
    )


async def _run_identified_pass(
    session: AsyncSession, job: Job, hub: WSHub, rip_waited: bool
) -> list[ResolveFanOutOutcome]:
    """The pass a just-identified job gets: after-rip (drain the parked applications, then the auto-apply hook that
    waited on the identity; it commits its own work and never raises) or the parked-application fan-out, then the
    `identify.resolved` events and their commit. The identity itself is already committed."""
    if rip_waited:
        outcomes = await after_rip(session, job, hub)
        unlogged: list[ResolveFanOutOutcome] = []
    else:
        outcomes = await fan_out_waiting_identify_applications(session, job=job, hub=hub)
        unlogged = outcomes
    logger.info("resolve -> identified title=%s fan_out=%d", job.title, len(outcomes))
    await _emit_identify_resolved(session, hub, job)
    await session.commit()
    await session.refresh(job)
    for outcome in outcomes:
        await session.refresh(outcome.application)
    log_safely_sync("session.applied", log_queued_applications, job, unlogged)
    return outcomes


def _response(job: Job, outcomes: list[ResolveFanOutOutcome]) -> ResolveResponse:
    return ResolveResponse(
        job=job_view(job),
        fan_out=[
            ResolveFanOutOutcomeView(
                session_application_id=o.application.id,
                session_id=o.application.session_id,
                status=o.application.status,
                task_count=len(o.tasks),
                skipped_reason=o.skipped_reason,
                error_detail=o.error_detail,
            )
            for o in outcomes
        ],
    )


async def _readopt_versions(
    session: AsyncSession, job: Job, orchestrator: IdentifyOrchestrator, change: OperatorIdentity
) -> None:
    """A stated kind can route another session, with another versions default: the job takes it (the operator's own
    choice stays), the preset's ticks are recomputed and settled onto the tracks before the commit."""
    if "media_type" not in change.stated:
        return
    if await adopt_session_versions(session, job) and await recompute_version_ticks(session, job, withdraw=False):
        await orchestrator.settle(session, job, "operator_versions")


async def apply_operator_identity(
    session: AsyncSession,
    job: Job,
    change: OperatorIdentity,
    *,
    orchestrator: IdentifyOrchestrator,
    hub: WSHub,
    trigger: OperatorTrigger,
) -> ResolveResponse:
    """Write `change` as the operator's claims, settle and commit the job through the orchestrator (which moves its
    status), place it again when its identity changed, then run the identified pass. A resolve names the work
    without starting the rip: a review hold stays as it is. Everything it logs carries the job's id."""
    with with_log_context(job_id=job.id):
        rip_waited = rip_waited_for_identity(job)
        before = identity_snapshot(job)
        _write_claims(job, change)
        session.add(job)
        # A season or disc edit is new facts about the disc: the job is placed again for it.
        placed_for = "operator_disc" if change.edited else trigger
        await orchestrator.replace(
            session,
            job,
            trigger=placed_for,
            record=change.record,
            keep_review=trigger == "resolve",
            before_commit=lambda: _readopt_versions(session, job, orchestrator, change),
            place_when=lambda: identity_snapshot(job) != before,
        )
        await session.refresh(job)
        outcomes = await _run_identified_pass(session, job, hub, rip_waited)
        return _response(job, outcomes)
