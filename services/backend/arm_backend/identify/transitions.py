"""The job status a decision leads to, and the review tracks and flags that come with it.

Only a job that has not started ripping moves; a later decision (placement, an operator edit) on a job past that
point changes its identity, not its status, except that a rip which finished unidentified takes a named work: its
unidentified flags go and a ripped placeholder becomes RIPPED. A hold that comes only from placement (an episode
guess, a conflict) never moves the job either: the episodes stay suggestions and the job unsure. An applied decision
leaves an identified job where it is. A held job that applies is not released while ripping is paused (un-pause
stamps the countdowns) nor when it waited for the operator to start it (a blocked miss): it stays on its card for
Start. While paused no review countdown starts."""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal

from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from arm_common import Config, Job, JobStatus, RipPreset, Track
from arm_common.enums import POST_RIP_JOB_STATUSES, VIDEO_DISC_TYPES, MediaType, MissTitlesKept
from arm_common.schemas import flag_is_set, with_flags, without_flags
from arm_common.schemas.ripper import ScanResult

from arm_common.schemas.identify import HoldReason

from arm_backend.identify.decide import WORK_HOLDS, IdentifyDecision, IdentifyDecisionKind
from arm_backend.identify.resolve.apply import apply_job_winner
from arm_backend.identify.resolve.claims import preferred_titles, record_preset, record_preset_job
from arm_backend.identify.resolve.precedence import PRESET
from arm_backend.identify.resolve.resolver import WinningClaim
from arm_backend.rip_preset_resolution import RipPresetUnavailable, resolve_rip_preset_for_job
from arm_backend.title_map_service import rippable_refs, stored_scan
from arm_backend.track_selection import DiscBackupNeedsBluray, select_tracks_for_review, select_tracks_on_miss
from arm_backend.version_policy import SelectionPolicy, adopt_session_versions, selection_policy

logger = logging.getLogger(__name__)

# Statuses a decision may move a job out of: identified or waiting, not yet ripping.
SETTLEABLE: frozenset[JobStatus] = frozenset(
    {JobStatus.CREATED, JobStatus.IDENTIFIED, JobStatus.AWAITING_REVIEW, JobStatus.AWAITING_USER_ID}
)

TrackSet = Literal["review", "miss"]


@dataclass(frozen=True)
class TransitionTarget:
    """Where a decision puts the job: its status, whether the review countdown runs, which titles are kept as
    tracks, and the miss flags."""

    status: JobStatus
    countdown: bool = False
    tracks: TrackSet | None = None
    unidentified: bool = False
    blocked_miss: bool = False
    # The job keeps its status and countdown exactly as they are.
    preserve: bool = False


_HELD = TransitionTarget(JobStatus.AWAITING_REVIEW, tracks="review")
# A job waiting for its title map whose work missed: held, with the titles a miss keeps.
_WAITING_MISS = TransitionTarget(JobStatus.AWAITING_REVIEW, tracks="miss")
_PLACEMENT_HOLDS = frozenset({HoldReason.EPISODE_HOLD, HoldReason.PLACEMENT_CONFLICT})
# Where a finished rip goes once its work is named.
_NAMED_AFTER_RIP: Mapping[JobStatus, JobStatus] = {JobStatus.RIPPED_AWAITING_IDENTIFY: JobStatus.RIPPED}


def _miss_target(job: Job, decision: IdentifyDecision) -> TransitionTarget:
    """A video disc keeps its titles for review; a blocked one waits for the operator with no countdown. Any other
    disc waits for identification when blocked, else rips flagged unidentified (an audio CD always does)."""
    video = job.disc_type in VIDEO_DISC_TYPES
    if decision.miss_mode == "block":
        if video:
            return TransitionTarget(JobStatus.AWAITING_REVIEW, tracks="miss", unidentified=True, blocked_miss=True)
        return TransitionTarget(JobStatus.AWAITING_USER_ID)
    if decision.miss_mode == "park" and video:
        status = JobStatus.AWAITING_REVIEW if decision.review_countdown else JobStatus.IDENTIFIED
        return TransitionTarget(status, countdown=decision.review_countdown, tracks="miss", unidentified=True)
    return TransitionTarget(JobStatus.IDENTIFIED, unidentified=True)


def _review_kept(job: Job, keep_review: bool) -> bool:
    """A job held for review (not a blocked miss) whose hold and countdown stay as they are."""
    return (
        keep_review and job.status == JobStatus.AWAITING_REVIEW and not flag_is_set(job.metadata_json, "blocked_miss")
    )


def _apply_target(job: Job, decision: IdentifyDecision, keep_held: bool, keep_review: bool) -> TransitionTarget:
    """An identified job stays; a disc waiting for identification (awaiting_user_id) is released to rip; a review
    hold kept by the caller stays as it is; otherwise the review countdown, or a hold kept while paused or for
    Start, or release."""
    if job.status in (JobStatus.IDENTIFIED, JobStatus.AWAITING_USER_ID):
        return TransitionTarget(JobStatus.IDENTIFIED)
    if _review_kept(job, keep_review):
        return TransitionTarget(JobStatus.AWAITING_REVIEW, preserve=True)
    if decision.review_countdown:
        return TransitionTarget(JobStatus.AWAITING_REVIEW, countdown=True, tracks="review")
    if keep_held and job.status == JobStatus.AWAITING_REVIEW:
        return TransitionTarget(JobStatus.AWAITING_REVIEW)
    return TransitionTarget(JobStatus.IDENTIFIED)


def target(
    job: Job, decision: IdentifyDecision, *, paused: bool = False, keep_review: bool = False
) -> TransitionTarget | None:
    """Where `decision` puts `job`: a work or previously-ripped hold (and a wait for the title map, with the miss
    titles when its work missed) parks it for review with no countdown; None for a hold that comes only from
    placement, which leaves the job where it is.
    An applied job held for review stays held while `paused`; with `keep_review` (a resolve) a blocked miss stays
    on its card for Start and any other review hold keeps its status and countdown. An accept releases a blocked
    miss like any hold."""
    if decision.status is IdentifyDecisionKind.APPLY:
        held = paused or (keep_review and flag_is_set(job.metadata_json, "blocked_miss"))
        return _apply_target(job, decision, held, keep_review)
    if decision.status is IdentifyDecisionKind.MISS:
        return _miss_target(job, decision)
    if decision.status is IdentifyDecisionKind.WAIT and decision.miss_tracks:
        return _WAITING_MISS
    if decision.status is IdentifyDecisionKind.HOLD and all(r in _PLACEMENT_HOLDS for r in decision.reasons):
        return None
    return _HELD


def _set_status(job: Job, status: JobStatus, countdown: bool) -> None:
    """Move the job; a job already there with the same countdown keeps its countdown anchor."""
    if job.status == status and (job.wait_start_time is not None) == countdown:
        return
    job.status = status
    job.wait_start_time = datetime.now(UTC) if countdown else None


Selector = Callable[[RipPreset, SelectionPolicy], list[Track]]


def _selector(job: Job, scan: ScanResult, kind: TrackSet, cfg: Config) -> Selector:
    preferred = preferred_titles(job)
    rippable = rippable_refs(scan)
    if kind == "review":
        return lambda preset, policy: select_tracks_for_review(
            job.id, scan, preset, preferred=preferred, rippable=rippable, **policy
        )
    kept = cfg.miss_titles_kept
    return lambda preset, policy: select_tracks_on_miss(
        job.id, scan, preset, kept, preferred=preferred, rippable=rippable, **policy
    )


async def persist_tracks(session: AsyncSession, job: Job, kind: TrackSet, cfg: Config) -> bool:
    """Persist the stored scan's titles that the job's routed rip preset keeps as Track rows, recording the
    preset's keep/drop choice as its claim. Idempotent on `source_ref`. Returns whether any row was added."""
    scan = stored_scan(job)
    if scan is None:
        return False
    try:
        preset = await resolve_rip_preset_for_job(session, job)
        selected = _selector(job, scan, kind, cfg)(preset, await selection_policy(session, job))
    except (RipPresetUnavailable, DiscBackupNeedsBluray) as exc:
        logger.warning("skipping %s tracks for job_id=%s: %s", kind, job.id, exc)
        return False
    rows = await session.execute(select(Track).where(col(Track.job_id) == job.id))
    existing = {t.source_ref for t in rows.scalars().all()}
    added = [t for t in selected if t.source_ref not in existing]
    for track in added:
        session.add(track)
    if added:
        record_preset(job, added, now=datetime.now(UTC))
    await session.flush()
    return bool(added)


def _route_miss(job: Job, cfg: Config) -> None:
    """Give a missed disc with no media type the configured miss type, as the preset's claim: its tracks route by
    it, so it is on the job before they are kept."""
    media_type = MediaType(cfg.miss_media_type)
    record_preset_job(job, {"media_type": media_type}, now=datetime.now(UTC))
    apply_job_winner(job, "media_type", WinningClaim(media_type, PRESET))


def _prepare_miss(job: Job, cfg: Config) -> None:
    """Before a missed disc's titles are kept: route it (`_route_miss`) when it has no media type, and record
    whether every film is kept, so a later recompute ticks as the miss did (`version_policy.keeps_every_title`)."""
    if job.media_type is None:
        _route_miss(job, cfg)
    job.metadata_json = with_flags(job.metadata_json, keeps_every_title=cfg.miss_titles_kept == MissTitlesKept.ALL)


def _set_flags(job: Job, aim: TransitionTarget) -> None:
    job.metadata_json = with_flags(job.metadata_json, unidentified=aim.unidentified, blocked_miss=aim.blocked_miss)


def names_work(decision: IdentifyDecision) -> bool:
    """The decision names the job's work: it applies, or holds only for placement or an earlier rip."""
    named = decision.status in (IdentifyDecisionKind.APPLY, IdentifyDecisionKind.HOLD)
    return named and not any(r in WORK_HOLDS for r in decision.reasons)


def _settle_after_rip(job: Job, decision: IdentifyDecision) -> None:
    """A finished rip whose work is now named: the unidentified flags go and a ripped placeholder becomes RIPPED."""
    if job.status not in POST_RIP_JOB_STATUSES or not names_work(decision):
        return
    job.status = _NAMED_AFTER_RIP.get(job.status, job.status)
    job.metadata_json = without_flags(job.metadata_json, "unidentified", "blocked_miss")


async def transition(
    session: AsyncSession,
    job: Job,
    decision: IdentifyDecision,
    cfg: Config,
    *,
    keep_review: bool = False,
    adopt_versions: bool = False,
) -> bool:
    """Move a job that has not started ripping to where `decision` puts it, persisting the titles it keeps. A
    missed video disc is routed and marked first (`_prepare_miss`).
    A finished rip only takes a named work (`_settle_after_rip`). `keep_review` leaves an applied review hold as it
    is (an operator naming the work, which is not Start). `adopt_versions` (an identify) takes the job's versions
    default from its session once its kind is set. Returns whether track rows were added."""
    if job.status not in SETTLEABLE:
        _settle_after_rip(job, decision)
        return False
    paused = bool(cfg.ripping_paused)
    aim = target(job, decision, paused=paused, keep_review=keep_review)
    if aim is None:
        return False
    _set_flags(job, aim)
    if aim.tracks == "miss":
        _prepare_miss(job, cfg)
    if adopt_versions:
        # The job's kind is set by now, so the session a route keys on it is the one whose versions default the
        # rows below tick by; with no review gate the tracks come at rip-start, which reads the policy from the job.
        await adopt_session_versions(session, job)
    added = await persist_tracks(session, job, aim.tracks, cfg) if aim.tracks is not None else False
    if not aim.preserve:
        _set_status(job, aim.status, aim.countdown and not paused)
    return added
