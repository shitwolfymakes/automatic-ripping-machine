"""Post-rip lifecycle of parked session applications.

Promotes them once the rip lands, redrains them once they can encode, or
cancels them when the rip never lands.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from collections.abc import Sequence
from typing import NamedTuple

from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from arm_backend import job_events
from arm_backend.auto_session import (
    ApplySessionOutcome,
    SkippedReason,
    encode_gate_refusal,
    encode_refusal_detail,
    fan_out_tasks_for_application,
    job_tracks,
    load_rip_preset,
    load_transcode_preset,
    maybe_auto_apply_session,
    media_mismatch_detail,
    record_parked_reason,
)
from arm_backend.log_safely import log_safely_sync
from arm_backend.path_template import TemplateValidationError
from arm_backend.ws import WSHub
from arm_common import Job, Session, SessionApplication, SessionApplicationStatus, Track, TranscodeTask
from arm_common.enums import POST_RIP_JOB_STATUSES, REDRAIN_JOB_STATUSES
from arm_common.schemas import ParkedDetail, ParkedMissing

logger = logging.getLogger(__name__)


_NO_TRACKS_DETAIL = "not ripped yet: the application fans out when the rip completes"
_NO_OUTPUTS_DETAIL = (
    "tracks exist but none resolved an output for this session (excluded, or none match its "
    "media_type/track routing); the application stays parked"
)

# Drain outcomes that keep the operator's pre-rip application as this disc's
# choice: promoted now, or held until it can encode (transcoding switched back
# on, or a GPU usable for its pinned encoder) and redrained then.
_OPERATOR_CHOICE_STANDS: frozenset[SkippedReason | None] = frozenset(
    {None, "transcode_disabled", "encoder_unavailable"}
)


class ResolveFanOutOutcome(NamedTuple):
    """One waiting_identify application's outcome from resolve's fan-out pass.

    `skipped_reason=None` means the application was promoted to QUEUED and
    `tasks` lists the newly-created TranscodeTask rows. A non-None reason
    means the application stays in WAITING_IDENTIFY and `error_detail`
    carries a human-readable explanation for the response body / UI.
    """

    application: SessionApplication
    tasks: list[TranscodeTask]
    skipped_reason: SkippedReason | None
    error_detail: str | None
    session_name: str | None = None  # the applied session's name when the application queued tasks


def settle_cancelled_application(application: SessionApplication) -> None:
    """End a parked application as CANCELLED. Intentional ends are never FAILED
    or deleted; the caller adds the row and commits."""
    application.status = SessionApplicationStatus.CANCELLED
    application.completed_at = datetime.now(timezone.utc)


async def cancel_parked_applications(db: AsyncSession, job: Job) -> list[SessionApplication]:
    """Cancel the job's WAITING_IDENTIFY applications: the rip failed, the job
    was abandoned or the operator cancelled its transcodes, so the drain that
    would fill them never runs. Leaves the commit to the caller. Returns the
    applications cancelled."""
    parked = (
        (
            await db.execute(
                select(SessionApplication)
                .where(col(SessionApplication.job_id) == job.id)
                .where(col(SessionApplication.status) == SessionApplicationStatus.WAITING_IDENTIFY)
            )
        )
        .scalars()
        .all()
    )
    for application in parked:
        settle_cancelled_application(application)
        db.add(application)
    if parked:
        logger.info("cancelled %d parked session application(s) job_id=%s", len(parked), job.id)
    return list(parked)


def _to_resolve_fan_out_outcome(
    app: SessionApplication, job: Job, sess: Session, outcome: ApplySessionOutcome
) -> ResolveFanOutOutcome:
    """Map a fan-out's ApplySessionOutcome to the outcome resolve reports for that application."""
    if outcome.skipped_reason == "collisions":
        return ResolveFanOutOutcome(
            application=app,
            tasks=[],
            skipped_reason="collisions",
            error_detail=f"output path collisions: {len(outcome.collisions)} path(s) already claimed",
        )

    if outcome.skipped_reason == "no_tracks":
        return ResolveFanOutOutcome(
            application=app,
            tasks=[],
            skipped_reason="no_tracks",
            error_detail=_NO_TRACKS_DETAIL,
        )

    if outcome.skipped_reason == "media_mismatch":
        return ResolveFanOutOutcome(
            application=app,
            tasks=[],
            skipped_reason="media_mismatch",
            error_detail=outcome.error_detail or media_mismatch_detail(job, sess),
        )

    if outcome.skipped_reason == "no_outputs":
        return ResolveFanOutOutcome(
            application=app,
            tasks=[],
            skipped_reason="no_outputs",
            error_detail=_NO_OUTPUTS_DETAIL,
        )

    assert outcome.application is not None
    return ResolveFanOutOutcome(
        application=outcome.application,
        tasks=outcome.tasks,
        skipped_reason=None,
        error_detail=None,
        session_name=sess.name,
    )


def log_queued_applications(job: Job, outcomes: Sequence[ResolveFanOutOutcome]) -> None:
    """Log `session.applied` for each promoted application that queued tasks; parked ones log nothing.

    A parked application is promoted by the operator's earlier manual apply, so its source is manual.
    """
    for outcome in outcomes:
        if outcome.skipped_reason is None:
            job_events.log_session_applied(
                job,
                outcome.session_name or outcome.application.session_id,
                "manual",
                len(outcome.tasks),
                session_application_id=outcome.application.id,
            )


async def _fan_out_waiting_application(
    db: AsyncSession,
    app: SessionApplication,
    job: Job,
    tracks: list[Track],
    hub: WSHub | None,
) -> ResolveFanOutOutcome:
    """Try to promote one waiting_identify application to queued and return its outcome.

    Records why it stays parked (`record_parked_reason`), and clears a reason
    an earlier drain left.
    """
    record_parked_reason(app, None)
    return await _try_fan_out_waiting_application(db, app, job, tracks, hub)


def _session_missing(app: SessionApplication, missing: ParkedMissing, error_detail: str) -> ResolveFanOutOutcome:
    """Park `app` because `missing` (its session, or one of the session's presets) was deleted."""
    record_parked_reason(app, "session_missing", ParkedDetail(missing=missing))
    return ResolveFanOutOutcome(application=app, tasks=[], skipped_reason="session_missing", error_detail=error_detail)


async def _try_fan_out_waiting_application(
    db: AsyncSession,
    app: SessionApplication,
    job: Job,
    tracks: list[Track],
    hub: WSHub | None,
) -> ResolveFanOutOutcome:
    """The fan-out behind `_fan_out_waiting_application`. Records the reasons found here (deleted session or
    preset, encode gate, collisions); the shared fan-out records the template, media mismatch and no-outputs ones.

    An encode-gate reason is recorded only once the job is ripped: the note promises the redrain, which lists
    ripped jobs only, and a pre-rip drain (resolve before the rip) is re-checked at rip-complete anyway. The
    overwrite a parked application carries was consented before the rip against paths on disk, so it clears
    only those: a task the job's other session queued since blocks (`evict_tasks=False`).
    """
    sess = (await db.execute(select(Session).where(col(Session.id) == app.session_id))).scalar_one_or_none()
    if sess is None:
        return _session_missing(app, "session", f"session {app.session_id} no longer exists")

    rip_preset = await load_rip_preset(db, sess)
    if rip_preset is None:
        return _session_missing(app, "rip_preset", f"rip_preset {sess.rip_preset_id} no longer exists")

    transcode_preset = await load_transcode_preset(db, sess)
    if sess.transcode_preset_id is not None and transcode_preset is None:
        return _session_missing(
            app, "transcode_preset", f"transcode_preset {sess.transcode_preset_id} no longer exists"
        )

    refusal = await encode_gate_refusal(db, transcode_preset)
    if refusal is not None:
        if job.status in POST_RIP_JOB_STATUSES:
            record_parked_reason(app, refusal.skipped_reason, encode_refusal_detail(refusal))
        return ResolveFanOutOutcome(
            application=app, tasks=[], skipped_reason=refusal.skipped_reason, error_detail=refusal.error_detail
        )

    try:
        outcome = await fan_out_tasks_for_application(
            db,
            application=app,
            job=job,
            sess=sess,
            rip_preset=rip_preset,
            transcode_preset=transcode_preset,
            tracks=tracks,
            hub=hub,
            source="manual",
            overwrite=app.overwrite,
            created_by_user_id=None,
            evict_tasks=False,
        )
    except TemplateValidationError as exc:
        return ResolveFanOutOutcome(
            application=app,
            tasks=[],
            skipped_reason="template",
            error_detail=str(exc),
        )

    if outcome.skipped_reason == "collisions":
        record_parked_reason(app, "collisions", ParkedDetail(collisions=outcome.collisions))
    return _to_resolve_fan_out_outcome(app, job, sess, outcome)


async def fan_out_waiting_identify_applications(
    db: AsyncSession,
    *,
    job: Job,
    hub: WSHub | None,
) -> list[ResolveFanOutOutcome]:
    """For each waiting_identify application on `job`, attempt to promote it to queued.

    Called from the resolve router after `job.status` is set to IDENTIFIED.
    Per-application failures (missing session/preset, template error,
    collision) are captured in the returned outcomes rather than raised —
    identifying a disc should succeed even if downstream session fan-out
    has problems. Caller is responsible for the commit.
    """
    apps = list(
        (
            await db.execute(
                select(SessionApplication)
                .where(col(SessionApplication.job_id) == job.id)
                .where(col(SessionApplication.status) == SessionApplicationStatus.WAITING_IDENTIFY)
                .order_by(col(SessionApplication.created_at).asc())
            )
        )
        .scalars()
        .all()
    )
    if not apps:
        return []

    tracks = await job_tracks(db, job)

    return [await _fan_out_waiting_application(db, app, job, tracks, hub) for app in apps]


async def after_rip(db: AsyncSession, job: Job, hub: WSHub) -> list[ResolveFanOutOutcome]:
    """Everything that happens once a job's rip is done:
    drain parked applications, then the auto-apply hook. Two callers —
    `rip-complete`, and `resolve` when a ripped job that was still
    unidentified (a `ripped_awaiting_identify` placeholder, or a ripped job
    flagged `unidentified`) gains its identity. Never raises; returns the
    drain's outcomes so resolve can report them.

    An application the operator applied before the rip wins over the drive
    default, so the auto-apply is skipped when the drain promoted one to
    QUEUED-with-tasks, or held one only because it cannot encode yet
    (transcoding off, or no GPU for its pinned encoder): the redrain promotes
    that application once it can (`redrain_parked_applications`), and an
    auto-apply parked beside it
    would queue a second encode of the same disc. Without this, a disc with
    both a parked session (explicit, pre-rip apply) and a drive default
    (auto_transcode_on_idle) would fan out tasks for both.
    """
    outcomes = await drain_parked_applications_after_rip(db, job, hub)
    if any(outcome.skipped_reason in _OPERATOR_CHOICE_STANDS for outcome in outcomes):
        return outcomes
    await maybe_auto_apply_session(db, job, hub)
    return outcomes


async def drain_parked_applications_after_rip(
    db: AsyncSession,
    job: Job,
    hub: WSHub | None,
    *,
    trigger: str = "after-rip",
) -> list[ResolveFanOutOutcome]:
    """First half of `after_rip`.

    A session applied (or resolved) before the rip completes parks as
    `waiting_identify` with no tasks, even when review Track rows already
    exist (held discs): nothing has been ripped yet. Now that the rip has
    landed, promote every parked application on the job. Per-application problems stay parked and
    log at WARN; nothing here may break the caller.

    Also reused by `redrain_parked_applications` (`trigger` labels the log
    lines): encode applications that hit this drain while they could not
    encode stayed parked with reason `transcode_disabled` or
    `encoder_unavailable`.
    """
    # Read before the try: a rollback expires every loaded instance, and an
    # expired attribute cannot lazy-load on an AsyncSession (MissingGreenlet).
    job_id = job.id
    try:
        outcomes = await fan_out_waiting_identify_applications(db, job=job, hub=hub)
        if not outcomes:
            return []
        await db.commit()
    except Exception:  # noqa: BLE001 - hook must never break rip-complete
        await db.rollback()
        logger.exception("%s: draining parked session_applications failed job_id=%s", trigger, job_id)
        try:
            # Reload the job the rollback expired, so the caller (after_rip's
            # auto-apply half) can keep reading it.
            await db.refresh(job)
        except Exception:  # noqa: BLE001
            logger.warning("%s: reloading job_id=%s after a failed drain failed", trigger, job_id, exc_info=True)
        return []
    log_safely_sync("session.applied", log_queued_applications, job, outcomes)
    for outcome in outcomes:
        if outcome.skipped_reason is not None:
            logger.warning(
                "%s: parked session_application=%s job_id=%s stays parked reason=%s: %s",
                trigger,
                outcome.application.id,
                job_id,
                outcome.skipped_reason,
                outcome.error_detail,
            )
    return outcomes


async def redrain_parked_applications(db: AsyncSession, hub: WSHub | None, *, trigger: str) -> int:
    """Promote encode applications parked because they could not encode.

    Callers run it once encoding may have become possible: transcoding
    switched back on, a GPU enabled or verified by a probe, and once at boot.
    Reuses the after-rip drain, which re-checks the encode gate (a job still
    blocked stays parked), commits per job and never raises; a listing
    failure here is logged and swallowed, so the caller's own commit always
    stands. `trigger` labels the log lines. Returns how many jobs were
    listed for the drain.
    """
    try:
        parked_job_ids = {
            app.job_id
            for app in (
                await db.execute(
                    select(SessionApplication).where(
                        col(SessionApplication.status) == SessionApplicationStatus.WAITING_IDENTIFY
                    )
                )
            )
            .scalars()
            .all()
        }
        if not parked_job_ids:
            return 0
        job_ids = [
            job.id
            for job in (
                await db.execute(
                    select(Job)
                    .where(col(Job.id).in_(sorted(parked_job_ids)))
                    .where(col(Job.status).in_(list(REDRAIN_JOB_STATUSES)))
                )
            )
            .scalars()
            .all()
        ]
    except Exception:  # noqa: BLE001 - the redrain must never fail its caller
        logger.warning("%s: listing parked session_applications failed", trigger, exc_info=True)
        return 0
    for job_id in job_ids:
        # Load each job fresh: a failed drain rolls the session back, which
        # expires every job loaded before it.
        try:
            job = (
                await db.execute(select(Job).where(col(Job.id) == job_id).execution_options(populate_existing=True))
            ).scalar_one_or_none()
            if job is not None:
                await drain_parked_applications_after_rip(db, job, hub, trigger=trigger)
        except Exception:  # noqa: BLE001 - one job must not stop the rest
            await db.rollback()
            logger.warning("%s: re-draining job_id=%s failed", trigger, job_id, exc_info=True)
    return len(job_ids)
