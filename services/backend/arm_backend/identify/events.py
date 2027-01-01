"""What a settled job tells the UI (identity, track and held events) and its job log (the identify outcome line)."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from types import MappingProxyType

from sqlalchemy.ext.asyncio import AsyncSession

from arm_common import Job, JobStatus
from arm_common.schemas import flag_is_set, previously_ripped_job_id
from arm_common.schemas.identify import HoldReason, IdentifyReport, ReportCall, ReportCandidate

from arm_backend import job_events
from arm_backend.identify.decide import IdentifyDecision, IdentifyDecisionKind
from arm_backend.identify.resolve.claims import claims_of
from arm_backend.identify.resolve.precedence import MANUAL
from arm_backend.metadata.base import ProviderRecord, music_extension
from arm_backend.metadata.providers.registry import spec
from arm_backend.identify.profiles import RETRIEVAL
from arm_backend.title_map_service import stored_scan
from arm_backend.ws import WSHub

TOPIC = "ripper.events"
_HELD_STATUSES = frozenset({JobStatus.AWAITING_REVIEW, JobStatus.AWAITING_USER_ID})

# How a work strategy found its match, in the identified line's words.
_METHODS: Mapping[str, str] = MappingProxyType(
    {
        "weighted_search": "title",
        "fingerprint": "fingerprint",
        "music_disc_id": "disc_id",
        "music_track_layout": "disc_id",
    }
)

# --- UI events -----------------------------------------------------------------------------------------------------


async def emit_identity(session: AsyncSession, hub: WSHub, job: Job, *, changed: int, track_ids: Iterable[str]) -> None:
    """`job.identity_updated` (with each source's status) when anything changed, then one `track.updated` per
    changed track."""
    if changed:
        sources = {sid: source.status for sid, source in claims_of(job).sources.items()}
        await hub.emit(
            topic=TOPIC,
            event_type="job.identity_updated",
            payload={"job_id": job.id, "sources": sources},
            job_id=job.id,
            session=session,
        )
    for track_id in sorted(track_ids):
        await hub.emit(
            topic=TOPIC,
            event_type="track.updated",
            payload={"track_id": track_id, "job_id": job.id},
            job_id=job.id,
            track_id=track_id,
            session=session,
        )


def held_event_type(job: Job, decision: IdentifyDecision) -> str:
    """A disc waiting for the operator to identify it (awaiting_user_id, a blocked video miss) needs their input;
    any other hold is a review hold."""
    if job.status == JobStatus.AWAITING_USER_ID or decision.miss_mode == "block":
        return "rip.needs_user_input"
    return "rip.awaiting_review"


async def emit_held(
    session: AsyncSession, hub: WSHub, job: Job, decision: IdentifyDecision, *, prior_status: JobStatus
) -> None:
    """The held event, only when the job has just moved into a held status."""
    if job.status not in _HELD_STATUSES or job.status == prior_status:
        return
    scan = stored_scan(job)
    payload: dict[str, object] = {
        "job_id": job.id,
        "drive_id": job.drive_id,
        "volume_label": scan.volume_label if scan is not None else None,
        "disc_type": job.disc_type.value,
    }
    previous = previously_ripped_job_id(job.metadata_json)
    if previous is not None:
        payload["previous_job_id"] = previous
    await hub.emit(
        topic=TOPIC, event_type=held_event_type(job, decision), payload=payload, job_id=job.id, session=session
    )


# --- job log -------------------------------------------------------------------------------------------------------


def outcome_phrase(job: Job) -> str:
    """What happens next to a job that was not applied, as its status says."""
    if job.status == JobStatus.AWAITING_USER_ID:
        return job_events.MISS_WAITS_FOR_IDENTIFICATION
    if job.status != JobStatus.AWAITING_REVIEW:
        return job_events.MISS_RIPS_UNIDENTIFIED
    if job.wait_start_time is None:
        return job_events.MISS_WAITS_FOR_REVIEW
    return job_events.MISS_RIPS_AFTER_COUNTDOWN


def _top(report: IdentifyReport) -> ReportCandidate | None:
    return report.candidates[0] if report.candidates else None


def _searched(report: IdentifyReport) -> str | None:
    return report.queries[0] if report.queries else None


def attempt_cause(attempt: ReportCall | None) -> tuple[str | None, str]:
    """The provider and reason of the provider call a miss ended on; no call means no source answered."""
    if attempt is None:
        return None, "no source answered"
    if attempt.status == "miss" and attempt.query:
        return attempt.provider, f"no match for {attempt.query}"
    return attempt.provider, attempt.error or attempt.status


def miss_cause(job: Job, report: IdentifyReport) -> tuple[str | None, str]:
    """Why nothing was identified: the deadline, else the title search's verdict, else the last provider call."""
    if flag_is_set(job.metadata_json, "dispatch_timeout"):
        return None, f"lookup took longer than {RETRIEVAL.inline_seconds:g} s"
    if report.queries:
        return job_events.searched_miss_cause(_searched(report), _top(report))
    return attempt_cause(report.attempts[-1] if report.attempts else None)


def _holds_disc_maps(provider: str) -> bool:
    """Whether `provider` is one whose disc maps name releases (its records are the releases themselves)."""
    found = spec(provider)
    return found is not None and found.disc_map is not None


def identified_by(job: Job, report: IdentifyReport, record: ProviderRecord | None) -> tuple[str, str]:
    """The provider and method the identified line names: the operator for a title they set, else the provider of
    the applied record and the way its strategy found it."""
    if (job.identity_provenance or {}).get("title") == MANUAL:
        return "operator", "edit"
    top = _top(report)
    provider = (record.ref.provider if record is not None else None) or (top.provider if top else None) or "unknown"
    if report.strategy == "thediscdb":
        return provider, "release" if _holds_disc_maps(provider) else "imdb"
    return provider, _METHODS.get(report.strategy or "", "release")


def _artist(record: ProviderRecord | None) -> str | None:
    """The artist of a music record; None for any other record or none."""
    release = music_extension(record) if record is not None else None
    return release.music.artist if release is not None and release.music is not None else None


def _log_apply(job: Job, decision: IdentifyDecision, report: IdentifyReport, record: ProviderRecord | None) -> None:
    provider, method = identified_by(job, report, record)
    job_events.log_identified(job, provider, method, _artist(record))


def _held_hit(job: Job, report: IdentifyReport, *, ambiguous_toc: bool) -> None:
    top = _top(report)
    if top is None:
        job_events.log_identify_held(job, "auto-apply off")
        return
    job_events.log_identify_held(job, job_events.held_hit_reason(top.kind, top.title, ambiguous_toc))


def _close(job: Job, report: IdentifyReport) -> None:
    job_events.log_close_candidates(job, len(report.candidates), _searched(report), _top(report), outcome_phrase(job))


def _previously_ripped(job: Job, report: IdentifyReport) -> None:
    previous = str(previously_ripped_job_id(job.metadata_json))
    job_events.log_identify_held(job, job_events.previously_ripped_reason(previous))


_HOLD_LINES: Mapping[HoldReason, Callable[[Job, IdentifyReport], None]] = MappingProxyType(
    {
        HoldReason.CLOSE: _close,
        HoldReason.AUTO_APPLY_OFF: lambda job, report: _held_hit(job, report, ambiguous_toc=False),
        HoldReason.AMBIGUOUS_TOC: lambda job, report: _held_hit(job, report, ambiguous_toc=True),
        HoldReason.PREVIOUSLY_RIPPED: _previously_ripped,
        HoldReason.EPISODE_HOLD: lambda job, _r: job_events.log_identify_held(job, "episode placement needs review"),
        HoldReason.PLACEMENT_CONFLICT: lambda job, _r: job_events.log_identify_held(
            job, "placements disagree on some tracks"
        ),
    }
)


def _log_hold(job: Job, decision: IdentifyDecision, report: IdentifyReport, record: ProviderRecord | None) -> None:
    for reason in decision.reasons:
        _HOLD_LINES[reason](job, report)


def _log_miss(job: Job, decision: IdentifyDecision, report: IdentifyReport, record: ProviderRecord | None) -> None:
    if HoldReason.CLOSE in decision.reasons:
        _close(job, report)
        return
    provider, reason = miss_cause(job, report)
    job_events.log_not_identified(job, provider, reason, outcome_phrase(job))


def _log_wait(job: Job, decision: IdentifyDecision, report: IdentifyReport, record: ProviderRecord | None) -> None:
    job_events.log_identify_held(job, "waiting for the disc's title list")


_OUTCOME_LINES: Mapping[
    IdentifyDecisionKind, Callable[[Job, IdentifyDecision, IdentifyReport, ProviderRecord | None], None]
] = MappingProxyType(
    {
        IdentifyDecisionKind.APPLY: _log_apply,
        IdentifyDecisionKind.HOLD: _log_hold,
        IdentifyDecisionKind.MISS: _log_miss,
        IdentifyDecisionKind.WAIT: _log_wait,
    }
)


def log_outcome(job: Job, decision: IdentifyDecision, report: IdentifyReport, record: ProviderRecord | None) -> None:
    """The job log line(s) an identify outcome writes, worded as the job's new status says."""
    _OUTCOME_LINES[decision.status](job, decision, report, record)
