import asyncio
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request, Response, status
from fastapi.exceptions import RequestValidationError
from sqlalchemy import ColumnElement, func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from arm_backend.job_views import job_view
from arm_backend.auth import require_jwt, require_writer
from arm_backend.auto_session import (
    SessionNotFoundError,
    apply_session_internal,
    job_tracks,
    refresh_version_ticks,
)
from arm_backend.config import settings, staging_root
from arm_backend.db import get_session
from arm_backend.identify_flow import pause_refuses_new_jobs
from arm_backend.identify.orchestrator import IdentifyOrchestrator
from arm_backend.identify.stored import load_config
from arm_backend.identify.resolve.manual_edits import apply_manual_edits
from arm_backend.metadata.providers.id_keys import IdsInvalid, checked_ids
from arm_backend.metadata.providers.registry import title_provider
from arm_backend.identify.resolve.operator import (
    accepted_identity,
    apply_operator_identity,
    accepted_record,
    resolved_identity,
)
from arm_backend.identify.report import candidate_result
from arm_backend.identify.stored import stored_report
from arm_backend.job_abandon import abandon_job_transition
from arm_backend.job_events import log_job_transcodes_cancelled, log_track_rip_cancelled
from arm_backend.job_files import delete_media_outputs, remove_job_raw_dir, remove_staging_dir
from arm_backend.job_transcode_tasks import apps_and_tasks_for
from arm_backend.job_events import log_job_abandoned, log_titles_retry
from arm_backend.job_failure import scan_failure_text
from arm_backend.title_map_service import clear_makemkv_failure, makemkv_failure
from arm_backend.job_views import job_detail_view, job_list_views
from arm_backend.log_reader import per_job_log_path
from arm_backend.partial_outputs import job_tasks, remove_partial_outputs
from arm_backend.path_template import TemplateValidationError
from arm_backend.raw_cleanup_settings import resolve_delete_raw
from arm_backend.ripper_commands import emit_ripper_command
from arm_backend.routers._deps import get_hub, get_identify, require_transcode_dispatcher
from arm_backend.routers._drive_checks import require_ripper_online
from arm_backend.rip_item_cancel import command_drop, rip_cancellable
from arm_backend.rip_preset_resolution import resolve_min_length_override
from arm_backend.rip_snapshot import freeze_rip_plan
from arm_backend.routers._params import JobIdParam, TrackIdParam
from arm_backend.session_drain import cancel_parked_applications, settle_cancelled_application
from arm_backend.session_raw_cleanup import remove_raw_after_sessions
from arm_backend.transcode_apply import emit_session_outcome
from arm_backend.constants import CONFIG_SINGLETON_ID
from arm_backend.stager import cancel_job_staging, wake_active_stager
from arm_backend.staging import StageNotRetryable, retry_failed_stage, stage_for_track
from arm_backend.task_cancel import delete_task_row
from arm_backend.task_stop import StoppedTask, after_stop_commit, mark_task_stopped
from arm_backend.transcode_dispatcher import TranscodeDispatcher
from arm_backend.whole_disc_rip import WholeDiscSessionMissing, switch_to_whole_disc
from arm_backend.ws import WSHub
from arm_common import (
    Config,
    DiscFingerprint,
    Drive,
    DriveMediaStatus,
    Job,
    JobStatus,
    Session,
    SessionApplicationStatus,
    TrackStage,
    TrackStatus,
    TranscodeTaskStatus,
    User,
)
from arm_common.enums import (
    NON_TERMINAL_JOB_STATUSES,
    POST_RIP_JOB_STATUSES,
    RESOLVABLE_JOB_STATUSES,
    TERMINAL_JOB_STATUSES,
    VIDEO_DISC_TYPES,
    transcode_task_blocks_job_delete,
)
from arm_common.models import SessionApplication, Track, TranscodeTask
from arm_common.models._columns import enum_value_str
from arm_common.schemas import (
    AbandonJobRequest,
    ApplySessionRequest,
    ApplySessionResponse,
    BulkDeleteJobsRequest,
    BulkDeleteJobsResponse,
    JobDetailView,
    JobStatsResponse,
    JobUpdateRequest,
    JobView,
    ManualTriggerRequest,
    ManualTriggerResponse,
    AcceptIdentityRequest,
    ResolveRequest,
    ResolveResponse,
    RipAgainResponse,
    SessionApplicationView,
    TrackStageView,
    TrackView,
    TranscodeTaskView,
    WholeDiscRipRequest,
)
from arm_common.schemas.identify import HoldReason, IdentifyReport
from arm_common.schemas.job_metadata import (
    no_countdown_reason,
    previously_ripped_job_id,
    with_flags,
    without_flags,
)


logger = logging.getLogger("arm_backend.routers.jobs")

router = APIRouter(prefix="/api/jobs", tags=["jobs"])


# Manual-trigger pre-check on the drive's media status, read from the heartbeat that just passed
# `require_ripper_online`: it catches tray-open/no-disc clicks made seconds after the ripper noticed.
_MEDIA_STATUS_READY: frozenset[DriveMediaStatus] = frozenset({DriveMediaStatus.LOADED, DriveMediaStatus.UNKNOWN})
_MEDIA_STATUS_DETAIL: dict[DriveMediaStatus, str] = {
    DriveMediaStatus.NO_DISC: "no disc loaded in the drive",
    DriveMediaStatus.TRAY_OPEN: "the drive tray is open; close it before starting a rip",
    DriveMediaStatus.NOT_READY: "the drive is busy or spinning up; try again in a moment",
    DriveMediaStatus.DETACHED: "the drive is detached; reconnect it before starting a rip",
    DriveMediaStatus.UNAVAILABLE: (
        "the drive node exists but could not be opened; check the device cgroup rule and CDROM_GID"
    ),
}


def _require_disc_ready(drive: Drive) -> None:
    """Refuse a command the drive's ripper cannot act on: 409 for a detached drive or a ripper that has stopped
    beating, 400 when its last heartbeat (fresh) says no disc is ready in the tray."""
    require_ripper_online(drive)
    # Fast-fail when the user clicks without a disc loaded. The reading is from the heartbeat that just passed the
    # freshness check.
    if drive.media_status is not None and drive.media_status not in _MEDIA_STATUS_READY:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=_MEDIA_STATUS_DETAIL[drive.media_status])


_LIST_JOBS_RESPONSES: dict[int | str, dict[str, Any]] = {
    200: {
        "headers": {
            "X-Total-Count": {
                "description": "Number of jobs matching the filters, before limit/offset.",
                "schema": {"type": "integer"},
            }
        }
    }
}


def _job_filters(status_filter: JobStatus | None, drive_id: str | None) -> list[ColumnElement[bool]]:
    """The optional status and drive filters of the job list, in query order."""
    filters: list[ColumnElement[bool]] = []
    if status_filter is not None:
        filters.append(col(Job.status) == status_filter)
    if drive_id is not None:
        filters.append(col(Job.drive_id) == drive_id)
    return filters


async def _total_count(
    session: AsyncSession, jobs: list[Job], filters: list[ColumnElement[bool]], *, limit: int, offset: int
) -> int:
    """The number of jobs matching the filters, before limit/offset."""
    # A short page already pins the total (the poll's common case), so the
    # COUNT round trip runs only for a full page or one past the end.
    if len(jobs) < limit and (jobs or offset == 0):
        return offset + len(jobs)
    return (await session.execute(select(func.count()).select_from(Job).where(*filters))).scalar_one()


@router.get("", response_model=list[JobView], responses=_LIST_JOBS_RESPONSES)
async def list_jobs(
    response: Response,
    _: User = Depends(require_jwt),
    session: AsyncSession = Depends(get_session),
    status_filter: JobStatus | None = Query(default=None, alias="status"),
    drive_id: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> list[JobView]:
    """One page of jobs, newest first with a stable `id` tiebreak so a page
    does not shuffle between polls. The filtered total rides in the
    `X-Total-Count` header; the body stays a plain `JobView[]`."""
    filters = _job_filters(status_filter, drive_id)
    stmt = (
        select(Job).where(*filters).order_by(col(Job.created_at).desc(), col(Job.id).desc()).limit(limit).offset(offset)
    )
    result = await session.execute(stmt)
    jobs = list(result.scalars().all())
    total = await _total_count(session, jobs, filters, limit=limit, offset=offset)
    response.headers["X-Total-Count"] = str(total)
    return await job_list_views(session, jobs)


@router.get("/stats", response_model=JobStatsResponse)
async def job_stats(
    _: User = Depends(require_jwt),
    session: AsyncSession = Depends(get_session),
) -> JobStatsResponse:
    """Dashboard aggregates. Full-scan + count in Python (mirrors the
    dispatcher pattern) so the in-memory FakeSession stays sufficient;
    job counts are small at the hobbyist scale this serves."""
    jobs = list((await session.execute(select(Job))).scalars().all())
    by_status: dict[str, int] = {}
    by_type: dict[str, int] = {}
    for j in jobs:
        skey = j.status.value if hasattr(j.status, "value") else str(j.status)
        by_status[skey] = by_status.get(skey, 0) + 1
        tkey = j.disc_type.value if hasattr(j.disc_type, "value") else str(j.disc_type)
        by_type[tkey] = by_type.get(tkey, 0) + 1
    return JobStatsResponse(total=len(jobs), by_status=by_status, by_type=by_type)


@router.get("/{job_id}", response_model=JobDetailView)
async def get_job_detail(
    job_id: JobIdParam,
    _: User = Depends(require_jwt),
    session: AsyncSession = Depends(get_session),
) -> JobDetailView:
    job = (await session.execute(select(Job).where(col(Job.id) == job_id))).scalar_one_or_none()
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"unknown job_id: {job_id}")
    return await job_detail_view(session, job)


@router.post("/{job_id}/tracks/{track_id}/stage/retry", response_model=TrackStageView)
async def retry_track_stage(
    job_id: JobIdParam,
    track_id: TrackIdParam,
    _: User = Depends(require_writer),
    db: AsyncSession = Depends(get_session),
    hub: WSHub = Depends(get_hub),
) -> TrackStage:
    """Re-queue a FAILED staging copy with a fresh attempt budget and wake the stager."""
    stage = await stage_for_track(db, track_id)
    if stage is None or stage.job_id != job_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"no stage for track_id: {track_id}")
    try:
        await retry_failed_stage(db, hub, stage)
    except StageNotRetryable as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=f"only a failed stage can be retried, got {exc}"
        ) from exc
    await db.commit()
    wake_active_stager()
    logger.info("stage retry job_id=%s track_id=%s", job_id, track_id)
    return stage


@router.post("/{job_id}/abandon", response_model=JobView)
async def abandon_job(
    job_id: JobIdParam,
    req: AbandonJobRequest | None = None,
    _: User = Depends(require_writer),
    db: AsyncSession = Depends(get_session),
    hub: WSHub = Depends(get_hub),
) -> JobView:
    """Move a non-terminal job to `abandoned` and tell the ripper to clean up.

    Two cases the ripper handles via the `job.abandoned` WS command:
      * AWAITING_USER_ID — the ripper is parked in `_await_resolution`;
        the waiter polls, sees the non-IDENTIFIED status, exits cleanly.
      * RIPPING — the ripper has an active scan/identify/rip pipeline. The
        WS handler cancels the asyncio task, which kills the makemkvcon
        subprocess so file handles release on `/raw/<id>/`.

    `delete_raw` in the body decides whether `/raw/<id>/` is wiped; left
    out, the `remove_raw_on_abandon` setting decides. Even when there's no
    active task, the ripper still runs the rmtree against any orphaned
    partial-rip directory.
    """
    job = (await db.execute(select(Job).where(col(Job.id) == job_id))).scalar_one_or_none()
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"unknown job_id: {job_id}")
    if job.status not in NON_TERMINAL_JOB_STATUSES:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"job already in terminal status {enum_value_str(job.status)}",
        )

    delete_raw = await abandon_job_transition(db, hub, job, delete_raw=req.delete_raw if req else None)
    await db.commit()
    await db.refresh(job)
    log_job_abandoned(job, delete_raw)

    logger.info("abandon job_id=%s delete_raw=%s", job.id, delete_raw)
    return job_view(job)


def _classify_live_tasks(tasks: list[TranscodeTask]) -> tuple[list[TranscodeTask], list[TranscodeTask]]:
    """The job's running tasks (in progress, or queued and spawned) and the queued ones the dispatcher still holds."""
    running = [t for t in tasks if transcode_task_blocks_job_delete(t.status, spawned=t.pool is not None)]
    running_ids = {t.id for t in running}
    held = [t for t in tasks if t.status == TranscodeTaskStatus.QUEUED and t.id not in running_ids]
    return running, held


async def _cancel_live_work(
    db: AsyncSession, hub: WSHub, job: Job, running: list[TranscodeTask], held: list[TranscodeTask], stopped_by: str
) -> tuple[list[StoppedTask], list[SessionApplication]]:
    """Delete the held tasks, stop the running ones and withdraw the parked sessions, in the caller's transaction.

    Held first: a delete settles nothing while a running task remains, and a stop settles the application only
    once no live task is left, so the last stop carries the final outcome and its settle hooks run once. Stopped
    first, the stop's aggregate still saw the held task and the hooks never ran. A held task an earlier attempt
    left a partial output for loses it with its row."""
    media_root = Path(settings.MEDIA_ROOT)
    for task in held:
        await delete_task_row(db, hub, task, media_root)
    stopped = [await mark_task_stopped(db, hub, t, stopped_by) for t in running]
    # A session parked on the job would start transcoding later: it is withdrawn too, CANCELLED.
    parked = await cancel_parked_applications(db, job)
    for application in parked:
        await emit_session_outcome(hub, db, application, "session.cancelled")
    if parked:
        await _follow_withdrawn_session(db, hub, job)
    return stopped, parked


async def _follow_withdrawn_session(db: AsyncSession, hub: WSHub, job: Job) -> None:
    """Before the rip, a parked session was the transcode signal of the 2D/3D pick: once one is withdrawn the
    version ticks follow what is left."""
    await refresh_version_ticks(db, hub, job, await job_tracks(db, job))


async def _after_cancel_commit(
    db: AsyncSession, dispatcher: TranscodeDispatcher | None, stopped: list[StoppedTask]
) -> None:
    """The committed stops' settle hooks, then the end of their transcoders."""
    for one in stopped:
        await after_stop_commit(db, one)
    if dispatcher is not None:
        for one in stopped:
            dispatcher.stop_in_background(one.task.id)


@router.post("/{job_id}/cancel-transcodes", response_model=JobView)
async def cancel_job_transcodes(
    job_id: JobIdParam,
    request: Request,
    user: User = Depends(require_writer),
    db: AsyncSession = Depends(get_session),
    hub: WSHub = Depends(get_hub),
) -> JobView:
    """Cancel every queued or running transcode task of the job. A running one (in progress, or queued and spawned)
    is stopped and kept as CANCELLED, as `POST /api/transcodes/{id}/stop` does; a queued one the dispatcher holds
    has no transcoder and is deleted (`task_cancel.delete_task_row`, which settles its application). A session
    parked on the job (waiting for identify) is withdrawn as CANCELLED, as the withdraw route does. 409 when there
    is nothing to cancel; 503 when a running task cannot be stopped for want of a dispatcher."""
    job = (await db.execute(select(Job).where(col(Job.id) == job_id))).scalar_one_or_none()
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"unknown job_id: {job_id}")
    tasks = (await apps_and_tasks_for(db, [job.id], lock_tasks=True))[1].get(job.id, [])
    running, held = _classify_live_tasks(tasks)
    dispatcher = require_transcode_dispatcher(request) if running else None
    stopped, parked = await _cancel_live_work(db, hub, job, running, held, user.username)
    if not running and not held and not parked:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="job has no running or queued transcodes")
    await db.commit()
    await _after_cancel_commit(db, dispatcher, stopped)
    if parked:
        await remove_raw_after_sessions(db, job.id)
    await db.refresh(job)
    log_job_transcodes_cancelled(job, len(running) + len(held), withdrawn=len(parked))
    return (await job_list_views(db, [job]))[0]


@router.post("/{job_id}/tracks/{track_id}/cancel-rip", response_model=TrackView, status_code=status.HTTP_202_ACCEPTED)
async def cancel_track_rip(
    job_id: JobIdParam,
    track_id: TrackIdParam,
    _: User = Depends(require_writer),
    db: AsyncSession = Depends(get_session),
    hub: WSHub = Depends(get_hub),
) -> TrackView:
    """Cancel one title's rip. The drive's ripper stops the title's makemkvcon in a per-title rip, skips a
    title it has not reached, or, in a rip that reads every title in one run, lets the run finish and discards the
    title's output; it then marks the track cancelled. 409 unless the job is ripping and the title has not settled.
    Accepted, not done: the returned track is as it stands until the ripper acts."""
    job = (await db.execute(select(Job).where(col(Job.id) == job_id))).scalar_one_or_none()
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"unknown job_id: {job_id}")
    tracks = (await db.execute(select(Track).where(col(Track.job_id) == job.id))).scalars().all()
    track = next((t for t in tracks if t.id == track_id), None)
    if track is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=f"unknown track_id {track_id} for job {job_id}"
        )
    if not rip_cancellable(job.status, track.status) or job.drive_id is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"only a title still to be ripped can be cancelled while the job rips "
                f"(job {enum_value_str(job.status)}, track {enum_value_str(track.status)})"
            ),
        )
    await command_drop(db, hub, job, track.id, TrackStatus.CANCELLED)
    await db.commit()
    log_track_rip_cancelled(job, track, tracks)
    view = TrackView.model_validate(track)
    view.can_cancel_rip = True
    return view


@router.post("/{job_id}/rip-start-review", response_model=JobView)
async def rip_start_review(
    job_id: JobIdParam,
    _: User = Depends(require_writer),
    db: AsyncSession = Depends(get_session),
    hub: WSHub = Depends(get_hub),
) -> JobView:
    """Operator Start for a disc held in the timed review gate.

    Transitions AWAITING_REVIEW -> RIPPING here (the backend owns the transition;
    rip-start then tolerates already-RIPPING) and emits the `rip.start` WS command
    so the parked ripper unblocks. Operator-initiated, so JWT-authed on the jobs
    router — NOT the ripper's service-token rip-start path. Pre-flight: at least
    one kept (non-excluded) track, else 422 (don't let it fail deep in the ripper).
    """
    job = (await db.execute(select(Job).where(col(Job.id) == job_id))).scalar_one_or_none()
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"unknown job_id: {job_id}")
    if job.status != JobStatus.AWAITING_REVIEW:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"rip-start-review only valid for awaiting_review, got {enum_value_str(job.status)}",
        )
    failure = makemkv_failure(job)
    if failure is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=scan_failure_text(failure))
    await _start_held_job(db, hub, job)
    await db.refresh(job)
    logger.info("rip-start-review job_id=%s -> ripping", job.id)
    return job_view(job)


async def _start_held_job(db: AsyncSession, hub: WSHub, job: Job) -> None:
    """AWAITING_REVIEW -> RIPPING, plus the `rip.start` command that unblocks
    the parked ripper. The rip method and the ticks pick the invocation here, and in a per-title rip the unticked
    titles become SKIPPED: the ticks freeze at Start. Commits. 422 when every track is
    excluded. Starting a missed video disc counts it as matched and releases a
    blocked miss, so the `unidentified` flag and the blocked-miss marker go and
    auto-apply runs once the rip finishes. A missed CD keeps its flags: it rips
    as the placeholder it is."""
    tracks = list((await db.execute(select(Track).where(col(Track.job_id) == job.id))).scalars().all())
    if tracks and all(t.excluded for t in tracks):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="at least one track must be kept (not excluded) to start the rip",
        )

    await freeze_rip_plan(db, job, await resolve_min_length_override(db, job))
    job.status = JobStatus.RIPPING
    job.started_at = datetime.now(timezone.utc)
    if job.disc_type in VIDEO_DISC_TYPES:
        job.metadata_json = without_flags(job.metadata_json, "unidentified", "blocked_miss")
    db.add(job)
    await db.flush()

    payload = {"job_id": job.id, "drive_id": job.drive_id}
    await emit_ripper_command(hub, db, job.drive_id, "rip.start", payload, job_id=job.id)
    await hub.emit(
        topic="ripper.events",
        event_type="rip.started",
        payload=payload,
        job_id=job.id,
        session=db,
    )
    await db.commit()


# A failed title read can be retried while the ripper holds the disc parked for the operator.
async def _locked_job(db: AsyncSession, job_id: str) -> Job:
    """The job, its row locked for this request; 404 when there is none."""
    job = (await db.execute(select(Job).where(col(Job.id) == job_id).with_for_update())).scalar_one_or_none()
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"unknown job_id: {job_id}")
    return job


async def _drive_of(db: AsyncSession, job: Job) -> Drive:
    """The job's drive row; 409 when it no longer exists."""
    drive = (await db.execute(select(Drive).where(col(Drive.id) == job.drive_id))).scalar_one_or_none()
    if drive is None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="the job's drive no longer exists")
    return drive


def _require_titles_failed(job: Job, action: str) -> None:
    """409 unless MakeMKV's title read of the job's disc has failed: the outcomes below exist only for that."""
    if makemkv_failure(job) is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"{action} is only offered once MakeMKV has failed to read the disc",
        )


@router.post("/{job_id}/titles/retry", response_model=JobView)
async def retry_titles_read(
    job_id: JobIdParam,
    _: User = Depends(require_writer),
    db: AsyncSession = Depends(get_session),
    hub: WSHub = Depends(get_hub),
) -> JobView:
    """Run MakeMKV's title read again for a disc it could not read.

    The failure is cleared (the card reads "pending" again, Start waiting for the titles) and the `titles.retry`
    command tells the drive's ripper to read the disc again, on the same drive with the minimum title length its
    scan recorded. A second press finds the read pending and is refused, so two reads never run at once. Refused
    when the drive is gone or its last heartbeat says the disc is not in the tray.

    Offered while the disc waits for review only: a job whose pipeline has ended is re-adopted by the ripper as a
    held review disc, and that re-adoption waits on the review gate alone, so a retry from any other hold would
    start a read its pipeline then gives up on.
    """
    job = await _locked_job(db, job_id)
    if job.status != JobStatus.AWAITING_REVIEW:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"the title read can only be retried while the disc waits for review, got {enum_value_str(job.status)}",
        )
    _require_titles_failed(job, "retrying the title read")
    _require_disc_ready(await _drive_of(db, job))
    clear_makemkv_failure(job)
    # No countdown runs while the disc is read again: the ripper's re-adopted review wait reads a null
    # `wait_start_time` as none, where one that has run out would end the wait, and the read with it.
    job.wait_start_time = None
    db.add(job)
    # The ripper reads the job back when the command lands, and starts the read only if no failure is recorded:
    # the cleared failure is committed before the command goes out. The command's own event row commits next.
    await db.commit()
    payload = {"job_id": job.id, "drive_id": job.drive_id}
    await emit_ripper_command(hub, db, job.drive_id, "titles.retry", payload, job_id=job.id)
    await db.commit()
    await db.refresh(job)
    log_titles_retry(job)
    return job_view(job)


@router.post("/{job_id}/rip-whole-disc", response_model=JobView)
async def rip_whole_disc(
    job_id: JobIdParam,
    req: WholeDiscRipRequest,
    _: User = Depends(require_writer),
    db: AsyncSession = Depends(get_session),
    hub: WSHub = Depends(get_hub),
) -> JobView:
    """Rip a disc MakeMKV could not read as a whole-disc dump: `data` the way a data disc rips (Data: Copy),
    `iso` as a full-disc image (ISO dump). The job is routed through that built-in session, its titles become the
    one dump, and the rip starts as Start starts it. dd copies what the drive returns, so a disc MakeMKV could
    not decrypt may copy still encrypted. Refused, like Retry, when the drive is gone or holds no disc."""
    job = await _locked_job(db, job_id)
    if job.status != JobStatus.AWAITING_REVIEW:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"rip-whole-disc only valid for awaiting_review, got {enum_value_str(job.status)}",
        )
    _require_titles_failed(job, "a whole-disc rip")
    _require_disc_ready(await _drive_of(db, job))
    try:
        await switch_to_whole_disc(db, job, req.copy_as)
    except WholeDiscSessionMissing as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=f"built-in session {exc} is not seeded"
        ) from exc
    await _start_held_job(db, hub, job)
    await db.refresh(job)
    logger.info("rip-whole-disc job_id=%s copy_as=%s -> ripping", job.id, req.copy_as)
    return job_view(job)


@router.post("/{job_id}/rip-again", response_model=RipAgainResponse)
async def rip_again(
    job_id: JobIdParam,
    _: User = Depends(require_writer),
    db: AsyncSession = Depends(get_session),
    hub: WSHub = Depends(get_hub),
) -> RipAgainResponse:
    """Operator "Rip again" on a ripped job (on_previously_ripped hold/reject).

    If a copy of this disc is held right now (a previously-ripped hold sharing
    a fingerprint with this job, whichever earlier rip it names), start that
    one. Otherwise flag this job so the next identify of the disc skips the
    previously-ripped check once.
    """
    job = (await db.execute(select(Job).where(col(Job.id) == job_id))).scalar_one_or_none()
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"unknown job_id: {job_id}")
    if job.status not in POST_RIP_JOB_STATUSES:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"rip-again only valid for a ripped job, got {enum_value_str(job.status)}",
        )
    held = (
        (await db.execute(select(Job).where(col(Job.status) == JobStatus.AWAITING_REVIEW).order_by(col(Job.id))))
        .scalars()
        .all()
    )
    held = [h for h in held if previously_ripped_job_id(h.metadata_json) is not None]
    same_disc: set[str] = set()
    if held:
        fps = {
            (fp.algo, fp.value)
            for fp in (await db.execute(select(DiscFingerprint).where(col(DiscFingerprint.job_id) == job.id)))
            .scalars()
            .all()
        }
        if fps:
            held_fps = (
                (
                    await db.execute(
                        select(DiscFingerprint).where(col(DiscFingerprint.job_id).in_(tuple(h.id for h in held)))
                    )
                )
                .scalars()
                .all()
            )
            same_disc = {fp.job_id for fp in held_fps if (fp.algo, fp.value) in fps}
    copy = next(
        (h for h in held if h.id in same_disc or previously_ripped_job_id(h.metadata_json) == job.id),
        None,
    )
    if copy is not None:
        await _start_held_job(db, hub, copy)
        logger.info("rip-again job_id=%s: started held copy job_id=%s", job.id, copy.id)
        return RipAgainResponse(started_job_id=copy.id)
    job.metadata_json = with_flags(job.metadata_json, rerip_allowed=True)
    db.add(job)
    await db.commit()
    logger.info("rip-again job_id=%s: next identify of this disc may rip it", job.id)
    return RipAgainResponse(armed=True)


@router.post("/{job_id}/review-pause", response_model=JobView)
async def review_pause(
    job_id: JobIdParam,
    paused: bool = True,
    _: User = Depends(require_writer),
    db: AsyncSession = Depends(get_session),
    hub: WSHub = Depends(get_hub),
) -> JobView:
    """Pause/resume ONE held disc's review countdown (per-job pause).

    `?paused=true` freezes this disc's auto-start countdown (waits indefinitely
    for Start) while other discs keep counting; `?paused=false` resumes with a
    FRESH countdown (new wait_start_time) so it doesn't auto-rip instantly on a
    long-paused disc. Only valid for AWAITING_REVIEW. Emits a WS command so the
    parked ripper re-evaluates the countdown on its next poll.
    """
    job = (await db.execute(select(Job).where(col(Job.id) == job_id))).scalar_one_or_none()
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"unknown job_id: {job_id}")
    if job.status != JobStatus.AWAITING_REVIEW:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"review-pause only valid for awaiting_review, got {enum_value_str(job.status)}",
        )
    no_countdown = no_countdown_reason(job.metadata_json)
    if no_countdown is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"{no_countdown}; it has no countdown to pause",
        )
    job.manual_pause = paused
    if not paused:
        job.wait_start_time = datetime.now(timezone.utc)  # fresh countdown on resume
    db.add(job)
    await db.flush()
    await emit_ripper_command(
        hub,
        db,
        job.drive_id,
        "review.pause",
        {"job_id": job.id, "drive_id": job.drive_id, "paused": paused},
        job_id=job.id,
    )
    await db.commit()
    await db.refresh(job)
    logger.info("review-pause job_id=%s paused=%s", job.id, paused)
    return job_view(job)


async def _resolve_media_outputs(db: AsyncSession, job_id: str) -> list[Path]:
    """Return absolute paths of every finished transcode output recorded
    against this job's tracks. `output_path` is relative; join to MEDIA_ROOT.

    Only DONE tasks count: `output_path` is recorded at fan-out, before the
    output lands, so a queued, running, or failed task's path can name a file
    or folder this job never wrote. A disc backup whose move was refused
    because the destination already existed ends FAILED naming that folder,
    which belongs to another job or the user."""
    media_root = Path(settings.MEDIA_ROOT)
    rows = (
        await db.execute(
            select(TranscodeTask.output_path)
            .join(Track, col(TranscodeTask.source_track_id) == col(Track.id))
            .where(col(Track.job_id) == job_id)
            .where(col(TranscodeTask.status) == TranscodeTaskStatus.DONE)
            .where(col(TranscodeTask.output_path).is_not(None))
        )
    ).all()
    return [media_root / r[0] for r in rows]


def _delete_per_job_log(job_id: str) -> None:
    """Best-effort removal of `/logs/jobs/{job_id}.log`. Logged-but-swallowed
    on any error — DB delete already succeeded by the time we reach here,
    so a stale log file is far better than aborting the user's delete."""
    path = per_job_log_path(job_id)
    try:
        path.unlink(missing_ok=True)
    except OSError as exc:
        logger.warning("per-job log delete failed job_id=%s path=%s err=%s", job_id, path, exc)


def _bulk_delete_status(req: BulkDeleteJobsRequest) -> JobStatus | None:
    """The status filter of a bulk delete; 400 when it is not a JobStatus."""
    if not req.status:
        return None
    try:
        return JobStatus(req.status)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"invalid status: {req.status}") from exc


def _bulk_delete_candidates(
    rows: Sequence[Job], req: BulkDeleteJobsRequest, target_status: JobStatus | None
) -> list[Job]:
    """The jobs a bulk delete targets: `job_ids` wins over `status`, else all."""
    if req.job_ids:
        wanted = set(req.job_ids)
        return [j for j in rows if j.id in wanted]
    if target_status is not None:
        return [j for j in rows if j.status == target_status]
    return list(rows)


async def _jobs_with_active_transcodes(db: AsyncSession, job_ids: Sequence[str]) -> set[str]:
    """The ids among `job_ids` with a task that `transcode_task_blocks_job_delete`:
    in progress, or queued and spawned (its pool set, in any pool).

    Such a job is not deleted: the cascade would remove the task under its
    transcoder (whose final report then 404s) and `delete_raw` would remove
    the input it is reading. A queued task the dispatcher holds has no pool
    and does not block.

    The tasks are read under their row locks, held until the delete commits.
    A dispatcher tick spawning one of them holds its lock until the task's
    pool and device commit, so the check waits for it and then reads them.
    """
    _, tasks_by_job = await apps_and_tasks_for(db, job_ids, lock_tasks=True)
    return {
        job_id
        for job_id, tasks in tasks_by_job.items()
        if any(transcode_task_blocks_job_delete(t.status, spawned=t.pool is not None) for t in tasks)
    }


def _empty_delete_counters() -> dict[str, int]:
    return {"raw_dir_removed": 0, "media_files_removed": 0, "media_dirs_pruned": 0}


async def _drop_job_staging(job_id: str, staging: Path) -> int:
    """Stop the job's staging and remove its staged copies, which nothing reads once the job is gone.

    The copy stops first, so it cannot recreate files inside the folder. Returns 1 when the folder went."""
    await cancel_job_staging(job_id)
    return await asyncio.to_thread(remove_staging_dir, job_id, staging)


async def _clean_up_job_files(
    db: AsyncSession, job_id: str, *, delete_raw: bool, delete_media: bool, raw_root: Path, media_root: Path
) -> dict[str, int]:
    """Delete a job's raw dir and/or its recorded media outputs. Returns the counters.

    The file work runs in a worker thread: over a slow mount an rmtree takes minutes, and on the event loop it would
    stall every other request (the UI, live updates, the rippers' reports) until it finished."""
    counters = _empty_delete_counters()
    if delete_raw:
        counters["raw_dir_removed"] = await asyncio.to_thread(remove_job_raw_dir, job_id, raw_root)
    if delete_media:
        media_outputs = await _resolve_media_outputs(db, job_id)
        counters.update(await asyncio.to_thread(delete_media_outputs, media_outputs, media_root=media_root))
    return counters


async def _delete_job_logs(job_ids: Sequence[str]) -> None:
    """Remove the deleted jobs' per-job logs, in a worker thread like the rest of the file cleanup."""
    for job_id in job_ids:
        await asyncio.to_thread(_delete_per_job_log, job_id)


def _log_delete_summary(
    job_id: str, staging_dir_removed: int, delete_raw: bool, delete_media: bool, counters: dict[str, int]
) -> None:
    """Log the one-line summary of a single job delete."""
    logger.info(
        "delete job_id=%s delete_raw=%s delete_media=%s raw_dir_removed=%d staging_dir_removed=%d "
        "media_files_removed=%d media_dirs_pruned=%d",
        job_id,
        delete_raw,
        delete_media,
        counters["raw_dir_removed"],
        staging_dir_removed,
        counters["media_files_removed"],
        counters["media_dirs_pruned"],
    )


def _log_bulk_delete_summary(
    deleted: int, skipped: int, staging_dirs: int, delete_raw: bool, delete_media: bool, totals: dict[str, int]
) -> None:
    """Log the one-line summary of a bulk delete."""
    logger.info(
        "delete-all jobs deleted=%d skipped=%d delete_raw=%s delete_media=%s raw_dirs=%d staging_dirs=%d "
        "media_files=%d media_dirs_pruned=%d",
        deleted,
        skipped,
        delete_raw,
        delete_media,
        totals["raw_dir_removed"],
        staging_dirs,
        totals["media_files_removed"],
        totals["media_dirs_pruned"],
    )


@router.delete("/{job_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_job(
    job_id: JobIdParam,
    delete_raw: bool | None = Query(default=None),
    delete_media: bool = Query(default=False),
    _: User = Depends(require_writer),
    db: AsyncSession = Depends(get_session),
) -> None:
    """Hard-delete a Job. Tracks, fingerprints, session_applications,
    transcode_tasks, and events cascade via Postgres FK ondelete=CASCADE.

    Refuses non-terminal jobs (CREATED / AWAITING_USER_ID / IDENTIFIED /
    RIPPING) — caller must `POST /abandon` first if they want a job in
    flight gone. This keeps the active-rip cancel logic in one place.
    Likewise refuses a job with a running transcode (in progress, or queued
    and spawned in any pool): its tasks are cancelled through
    `/api/transcodes/{id}`, which stops the container. A queued task the
    dispatcher holds does not block the delete.

    `delete_raw` decides whether `/raw/{job_id}/` is rmtree'd; left out,
    the `remove_raw_on_delete` setting decides. `delete_media=true` also
    unlinks every transcode output recorded for the job; nothing else ever
    removes library files. Backend mounts both bind paths directly, so the
    cleanup runs here, in a worker thread — no WS roundtrip, no dependency on the
    ripper container being up. Per-file unlink for media (sibling re-rips
    share the `media/<Title>/` parent dir); empty parents are pruned after
    the unlink phase.

    The job's staging is stopped and `<staging>/{job_id}/` removed either way.
    """
    job = (await db.execute(select(Job).where(col(Job.id) == job_id))).scalar_one_or_none()
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"unknown job_id: {job_id}")
    if job.status not in TERMINAL_JOB_STATUSES:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"job in non-terminal status {enum_value_str(job.status)}; abandon it first",
        )
    if await _jobs_with_active_transcodes(db, [job.id]):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="job is still transcoding; cancel its transcodes first",
        )

    staging_dir_removed = await _drop_job_staging(job.id, staging_root(settings))
    remove_raw = await resolve_delete_raw(db, delete_raw, "remove_raw_on_delete")
    counters = await _clean_up_job_files(
        db,
        job.id,
        delete_raw=remove_raw,
        delete_media=delete_media,
        raw_root=Path(settings.RAW_ROOT),
        media_root=Path(settings.MEDIA_ROOT),
    )
    # A queued or failed task's partial output has no owner once the cascade takes its row.
    await remove_partial_outputs(db, Path(settings.MEDIA_ROOT), await job_tasks(db, job.id))

    await db.delete(job)
    await db.commit()
    await _delete_job_logs([job_id])
    _log_delete_summary(job_id, staging_dir_removed, remove_raw, delete_media, counters)


@router.delete("", response_model=BulkDeleteJobsResponse)
async def delete_all_jobs(
    delete_raw: bool | None = Query(default=None),
    delete_media: bool = Query(default=False),
    req: BulkDeleteJobsRequest | None = Body(default=None),
    _: User = Depends(require_writer),
    db: AsyncSession = Depends(get_session),
) -> BulkDeleteJobsResponse:
    """Hard-delete terminal jobs. An optional body filters the set:
    `job_ids` (only those), `status` (only that JobStatus), or neither
    (all terminal jobs — legacy). `job_ids` wins over `status`. Non-terminal
    jobs and jobs still transcoding are always skipped and reported in
    `skipped_non_terminal`.

    `delete_raw` (left out: the `remove_raw_on_delete` setting) rmtrees
    each deleted job's raw dir; `delete_media=true` unlinks its recorded
    media outputs and prunes emptied parents. Cleanups are independent — a
    failure on one job is logged and the next continues.
    Each deleted job's staged copies go either way.
    """
    req = req or BulkDeleteJobsRequest()
    remove_raw = await resolve_delete_raw(db, delete_raw, "remove_raw_on_delete")

    target_status = _bulk_delete_status(req)

    rows = (await db.execute(select(Job))).scalars().all()
    candidates = _bulk_delete_candidates(rows, req, target_status)
    transcoding = await _jobs_with_active_transcodes(db, [j.id for j in candidates])

    raw_root = Path(settings.RAW_ROOT)
    media_root = Path(settings.MEDIA_ROOT)
    staging = staging_root(settings)
    deleted_ids: list[str] = []
    skipped: list[str] = []
    totals = _empty_delete_counters()
    staging_dirs = 0
    for job in candidates:
        if job.status not in TERMINAL_JOB_STATUSES or job.id in transcoding:
            skipped.append(job.id)
            continue
        staging_dirs += await _drop_job_staging(job.id, staging)
        counters = await _clean_up_job_files(
            db, job.id, delete_raw=remove_raw, delete_media=delete_media, raw_root=raw_root, media_root=media_root
        )
        for k, v in counters.items():
            totals[k] += v
        await remove_partial_outputs(db, media_root, await job_tasks(db, job.id))
        await db.delete(job)
        deleted_ids.append(job.id)

    await db.commit()
    await _delete_job_logs(deleted_ids)
    _log_bulk_delete_summary(len(deleted_ids), len(skipped), staging_dirs, remove_raw, delete_media, totals)
    return BulkDeleteJobsResponse(deleted_ids=deleted_ids, skipped_non_terminal=skipped)


@router.post("/manual", response_model=ManualTriggerResponse, status_code=status.HTTP_202_ACCEPTED)
async def manual_trigger(
    req: ManualTriggerRequest,
    _: User = Depends(require_writer),
    db: AsyncSession = Depends(get_session),
    hub: WSHub = Depends(get_hub),
) -> ManualTriggerResponse:
    """Kick the ripper to run a job on a drive that already has a disc in
    the tray. The ripper handles the WS command, scans the disc, and
    threads `pending_session_id` through identify so the resulting Job's
    `pending_session_id` column carries it. `rip-complete` then auto-applies
    that session.
    """
    drive = (await db.execute(select(Drive).where(col(Drive.id) == req.drive_id))).scalar_one_or_none()
    if drive is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"unknown drive_id: {req.drive_id}")

    cfg = (await db.execute(select(Config).where(col(Config.id) == CONFIG_SINGLETON_ID))).scalar_one_or_none()
    if pause_refuses_new_jobs(cfg):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="ripping is paused; no new jobs accepted",
        )

    # The ripper drops a trigger while it owns any job, and no ripper acts on
    # one for a detached drive or after it stopped beating. Refuse those here,
    # in the DriveCard's order and wording, so the click gets a reason
    # it can show instead of a 202 nothing follows. The card gates the first
    # two itself; heartbeat age it cannot judge against the browser clock.
    live = (
        (
            await db.execute(
                select(Job)
                .where(col(Job.drive_id) == req.drive_id)
                .where(col(Job.status).in_(NON_TERMINAL_JOB_STATUSES))
                .limit(1)
            )
        )
        .scalars()
        .first()
    )
    if live is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"the drive already has a job in progress ({enum_value_str(live.status)})",
        )
    _require_disc_ready(drive)

    if req.session_id is not None:
        sess = (await db.execute(select(Session).where(col(Session.id) == req.session_id))).scalar_one_or_none()
        if sess is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"unknown session_id: {req.session_id}",
            )

    await emit_ripper_command(hub, db, req.drive_id, "manual.trigger", {"session_id": req.session_id})
    await db.commit()
    logger.info("manual trigger drive_id=%s session_id=%s", req.drive_id, req.session_id)
    return ManualTriggerResponse(drive_id=req.drive_id, session_id=req.session_id)


@router.patch("/{job_id}", response_model=JobView)
async def update_job(
    job_id: JobIdParam,
    req: JobUpdateRequest,
    _: User = Depends(require_writer),
    db: AsyncSession = Depends(get_session),
    hub: WSHub = Depends(get_hub),
    orchestrator: IdentifyOrchestrator = Depends(get_identify),
) -> JobView:
    """Edit user-controlled fields on a Job + optional per-track operator edits.
    Job title/year stay behind identify/resolve; track `status` stays ripper-owned
    (not in TrackEditRequest)."""
    # Lock the job row (then its tracks) so a concurrent identity write
    # (a placement run's apply, /identity/match) serializes with this one.
    job = (await db.execute(select(Job).where(col(Job.id) == job_id).with_for_update())).scalar_one_or_none()
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"unknown job_id: {job_id}")
    await apply_manual_edits(db, job, req, orchestrator=orchestrator, hub=hub)
    return job_view(job)


async def _resolvable_job(session: AsyncSession, job_id: str) -> Job:
    """The job row, locked before the identity write (lock order: job, then tracks); 404 when unknown."""
    job = (await session.execute(select(Job).where(col(Job.id) == job_id).with_for_update())).scalar_one_or_none()
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"unknown job_id: {job_id}")
    return job


def _require_resolvable(job: Job) -> None:
    if job.status not in RESOLVABLE_JOB_STATUSES:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"job {job.id} is in status {enum_value_str(job.status)}, not in an identify-resolvable status",
        )


def _value_error(loc: tuple[str, ...], why: str, value: Any) -> dict[str, Any]:
    return {"type": "value_error", "loc": loc, "msg": f"Value error, {why}", "input": value}


def _check_match_provider(req: ResolveRequest) -> None:
    """A picked match names a registered title provider; a 422 naming `provider` otherwise."""
    if req.match is not None and title_provider(req.match.provider) is None:
        why = f"no title provider {req.match.provider}"
        raise RequestValidationError([_value_error(("body", "match", "provider"), why, req.match.provider)])


def _with_checked_ids(req: ResolveRequest) -> ResolveRequest:
    """`req` with its ids normalised to their formats; a 422 naming each unknown id key and malformed id, like any
    other invalid field of the body."""
    if req.external_ids is None:
        return req
    try:
        ids = checked_ids(req.external_ids)
    except IdsInvalid as e:
        errors = [
            _value_error(("body", "external_ids", key), why, req.external_ids.get(key))
            for key, why in e.problems.items()
        ]
        raise RequestValidationError(errors) from e
    return req.model_copy(update={"external_ids": ids})


@router.post("/{job_id}/resolve", response_model=ResolveResponse)
async def resolve(
    job_id: JobIdParam,
    req: ResolveRequest,
    _: User = Depends(require_writer),
    session: AsyncSession = Depends(get_session),
    hub: WSHub = Depends(get_hub),
    orchestrator: IdentifyOrchestrator = Depends(get_identify),
) -> ResolveResponse:
    """The operator names the work (the identify dialog): stored as their claims and settled."""
    _check_match_provider(req)
    req = _with_checked_ids(req)
    job = await _resolvable_job(session, job_id)
    _require_resolvable(job)
    change = resolved_identity(job, req)
    return await apply_operator_identity(session, job, change, orchestrator=orchestrator, hub=hub, trigger="resolve")


def _offered_rows(report: IdentifyReport) -> tuple[int, bool]:
    """How many of the report's candidates an accept may pick from, and whether it must pick one: a close shortlist
    offers its rows and needs a pick, an ambiguous CD layout offers every release it fits (the held one first), any
    other held match only itself."""
    if HoldReason.CLOSE in report.hold_reasons:
        return report.shortlist, True
    if HoldReason.AMBIGUOUS_TOC in report.hold_reasons:
        return len(report.candidates), False
    return 0, False


def _accepted_index(report: IdentifyReport, alternative: int | None) -> int:
    """The candidate an accept applies (422 for a pick the report does not offer)."""
    offered, pick_required = _offered_rows(report)
    if alternative is None and not pick_required:
        return 0
    if not offered and alternative is not None:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="this match has no alternatives")
    if alternative is None or alternative >= offered:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="pick one of the shortlisted titles (alternative)"
        )
    return alternative


def _held_report(job: Job) -> IdentifyReport:
    """The job's identify report while it holds a candidate for the operator; 409 otherwise."""
    report = stored_report(job)
    if report is None or report.held is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=f"job {job.id} has no identity suggestion to accept"
        )
    return report


@router.post("/{job_id}/identity/accept", response_model=ResolveResponse)
async def accept_identity_suggestion(
    job_id: JobIdParam,
    req: AcceptIdentityRequest | None = None,
    _: User = Depends(require_writer),
    session: AsyncSession = Depends(get_session),
    hub: WSHub = Depends(get_hub),
    orchestrator: IdentifyOrchestrator = Depends(get_identify),
) -> ResolveResponse:
    """Confirm a match identify held for the operator: the held one (auto-apply off), one row of a close shortlist
    (`alternative`, required), or one release of an ambiguous CD layout (`alternative`, the held one by default).
    The candidate's full record is asked of its provider once (the report's stored fields stand in when the provider
    has none) and applied as the operator's choice. The job's status follows from that: released, counting down,
    still held as previously ripped, or a finished placeholder made ripped. Then the resolve pass runs (fan-out,
    `identify.resolved`, placement)."""
    alternative = req.alternative if req is not None else None
    job = await _resolvable_job(session, job_id)
    report = _held_report(job)
    _require_resolvable(job)
    index = _accepted_index(report, alternative)
    candidate = candidate_result(report, index)
    cfg = await load_config(session)
    record = await accepted_record(orchestrator.providers(cfg), candidate, job.id)
    logger.info("accept job_id=%s: %s %r applied", job.id, record.kind, record.title)
    change = accepted_identity(job, record, index)
    return await apply_operator_identity(session, job, change, orchestrator=orchestrator, hub=hub, trigger="accept")


@router.post("/{job_id}/transcode", response_model=ApplySessionResponse)
async def apply_session(
    job_id: JobIdParam,
    req: ApplySessionRequest,
    user: User = Depends(require_writer),
    db: AsyncSession = Depends(get_session),
    hub: WSHub = Depends(get_hub),
) -> ApplySessionResponse:
    job = (await db.execute(select(Job).where(col(Job.id) == job_id))).scalar_one_or_none()
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"unknown job_id: {job_id}")

    try:
        outcome = await apply_session_internal(
            db,
            job=job,
            session_id=req.session_id,
            overwrite=req.overwrite,
            replace_job_ids=req.replace_job_ids,
            created_by_user_id=user.id,
            source="manual",
            hub=hub,
        )
    except SessionNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"unknown session_id: {req.session_id}",
        ) from exc
    except TemplateValidationError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="concurrent application detected; another session already claims one of these paths",
        ) from exc

    if outcome.skipped_reason == "collisions":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "message": "output_path collisions detected",
                "collisions": [c.model_dump(mode="json") for c in outcome.collisions],
            },
        )

    if outcome.skipped_reason == "media_mismatch":
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=outcome.error_detail or "session media type is not compatible with job media type",
        )

    if outcome.skipped_reason == "transcode_disabled":
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=outcome.error_detail or "transcoding is disabled",
        )

    if outcome.skipped_reason == "encoder_unavailable":
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=outcome.error_detail or "no enabled device has verified this encoder",
        )

    if outcome.skipped_reason == "schema_pending":
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=outcome.error_detail or "waiting for the HandBrake schema",
        )

    if outcome.skipped_reason == "ten_bit_unavailable":
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=outcome.error_detail or "no enabled device has verified 10-bit for this encoder",
        )

    assert outcome.application is not None
    return ApplySessionResponse(
        session_application=SessionApplicationView.model_validate(outcome.application),
        tasks=[TranscodeTaskView.model_validate(t) for t in outcome.tasks],
        # On a park, the paths its outputs would collide with: a warning, not a refusal.
        collisions=outcome.collisions,
        idempotent=outcome.idempotent,
    )


def cancel_refusal(application: SessionApplication, task_count: int) -> str | None:
    """Why a parked application cannot be withdrawn, or None when it can."""
    if application.status != SessionApplicationStatus.WAITING_IDENTIFY:
        return f"session application is {application.status.value}, not waiting"
    if task_count:
        return "session application already has transcode tasks"
    return None


@router.post("/{job_id}/transcode/{application_id}/cancel", response_model=SessionApplicationView)
async def cancel_session_application(
    job_id: JobIdParam,
    application_id: str,
    _user: User = Depends(require_writer),
    db: AsyncSession = Depends(get_session),
    hub: WSHub = Depends(get_hub),
) -> SessionApplicationView:
    """Withdraw a session parked on the job; it ends CANCELLED, never deleted. A withdrawal settles the row, so
    the raw folder a finished session asked to remove, and this row kept, goes now."""
    application = (
        await db.execute(
            select(SessionApplication)
            .where(col(SessionApplication.id) == application_id)
            .where(col(SessionApplication.job_id) == job_id)
        )
    ).scalar_one_or_none()
    if application is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"unknown session application on job {job_id}: {application_id}",
        )
    task_ids = (
        (await db.execute(select(TranscodeTask.id).where(col(TranscodeTask.session_application_id) == application.id)))
        .scalars()
        .all()
    )
    refusal = cancel_refusal(application, len(task_ids))
    if refusal is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=refusal)
    settle_cancelled_application(application)
    db.add(application)
    await emit_session_outcome(hub, db, application, "session.cancelled")
    job = (await db.execute(select(Job).where(col(Job.id) == job_id))).scalar_one_or_none()
    if job is not None:
        await _follow_withdrawn_session(db, hub, job)
    await db.commit()
    await db.refresh(application)
    logger.info("cancelled parked session application %s job_id=%s", application.id, job_id)
    withdrawn = SessionApplicationView.model_validate(application)
    await remove_raw_after_sessions(db, job_id)
    return withdrawn
