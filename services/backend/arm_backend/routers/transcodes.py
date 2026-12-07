"""Transcode-task list, stop, retry + delete.

`POST /api/transcodes/{id}/stop` stops a running task and keeps its row:
it is marked CANCELLED with who stopped it, its slot is freed and its
session application settled at once, then `stop_running` (WS cancel +
grace + docker-stop fallback) ends its transcoder. The transcoder's late
/fail or /complete is refused, as the task is no longer in progress.

`DELETE /api/transcodes/{id}` is a true delete: the row vanishes from
the DB whatever its prior state. For `IN_PROGRESS` we first kick off
`cancel_running` (WS cancel + grace + docker-stop fallback) so the
spawned container actually dies; the dispatcher's tail then deletes
the row instead of marking it FAILED. For other states the delete is
synchronous. In every case we emit `task.deleted` over WS so the UI
removes the row immediately, and the task's session application is
settled at once (`task_cancel.delete_task_row`).
"""

import asyncio
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from arm_backend.auth import require_jwt, require_writer
from arm_backend.live_slots import claims_per_gpu, slots_per_pool
from arm_backend.gpu_claim import release_gpu_for_task
from arm_backend.session_raw_cleanup import remove_raw_when_session_settled
from arm_backend.task_cancel import delete_task_row
from arm_backend.transcode_apply import (
    aggregate_session_application,
    emit_session_outcome,
    log_session_settled,
    reopen_session_application,
)
from arm_backend.transcode_queue import count_queued_encode_tasks, live_slots, pool_limits
from arm_backend.db import get_session
from arm_backend.log_reader import LOG_DIR, LogReadTimeout, effective_cap, file_log_slice, read_file_log, zip_entries
from arm_backend.transcode_container_spec import task_container_name
from arm_backend.ws.topics import TRANSCODE_EVENTS_TOPIC
from arm_common import Gpu, SessionApplication, Track, TranscodePool, TranscodeTaskStatus, User
from arm_common.enums import transcode_task_blocks_job_delete
from arm_common.encoders import gpu_is_usable
from arm_common.models import TranscodeTask
from arm_common.schemas import TranscodeStatsView, TranscodeTaskView, TranscodeWorkerView

router = APIRouter(prefix="/api/transcodes", tags=["transcodes"])

_DISABLED_TRACK_DETAIL = "the task's track is disabled; enable it to transcode it again"


def _transcode_log_path(task_id: str) -> Path:
    # Each task's container logs under its ARM_SERVICE_NAME. LOG_DIR is read
    # at call time so tests can monkeypatch it.
    return LOG_DIR / f"{task_container_name(task_id)}.log"


def _zip_transcode_log(path: Path) -> bytes | None:
    """The task's log as an in-memory zip of one entry, or None when there is no log file. Blocking."""
    if not path.is_file():
        return None
    return zip_entries([(path.name, file_log_slice(path))])


async def _require_task(db: AsyncSession, task_id: str, *, lock: bool = False) -> TranscodeTask:
    query = select(TranscodeTask).where(col(TranscodeTask.id) == task_id)
    if lock:
        query = query.with_for_update()
    row = (await db.execute(query)).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"unknown transcode_task_id: {task_id}")
    return row


@router.get("", response_model=list[TranscodeTaskView])
async def list_transcodes(
    status_filter: TranscodeTaskStatus | None = Query(default=None, alias="status"),
    session_application_id: str | None = Query(default=None),
    _: User = Depends(require_jwt),
    db: AsyncSession = Depends(get_session),
) -> list[TranscodeTaskView]:
    stmt = select(TranscodeTask).order_by(col(TranscodeTask.created_at).desc())
    if status_filter is not None:
        stmt = stmt.where(col(TranscodeTask.status) == status_filter)
    if session_application_id is not None:
        stmt = stmt.where(col(TranscodeTask.session_application_id) == session_application_id)
    tasks = list((await db.execute(stmt)).scalars().all())

    # Resolve each task's job_id via its SessionApplication (single-table select,
    # FakeSession-safe — no JOIN).
    sa_ids = {t.session_application_id for t in tasks}
    job_by_sa: dict[str, str] = {}
    if sa_ids:
        sas = list(
            (await db.execute(select(SessionApplication).where(col(SessionApplication.id).in_(tuple(sa_ids)))))
            .scalars()
            .all()
        )
        job_by_sa = {sa.id: sa.job_id for sa in sas}

    def _view(t: TranscodeTask) -> TranscodeTaskView:
        tv = TranscodeTaskView.model_validate(t)
        tv.job_id = job_by_sa.get(t.session_application_id)
        return tv

    return [_view(t) for t in tasks]


def _count_by_status(tasks: Sequence[TranscodeTask]) -> dict[str, int]:
    by_status: dict[str, int] = {}
    for t in tasks:
        key = t.status.value if hasattr(t.status, "value") else str(t.status)
        by_status[key] = by_status.get(key, 0) + 1
    return by_status


@dataclass(frozen=True)
class _GpuCapacity:
    """Over the usable devices (enabled, probed, an encoder verified): how many have a free slot, and their
    slots in all."""

    available: int
    slots_total: int


def _gpu_capacity(gpus: Sequence[Gpu], live_claims: Mapping[str, int]) -> _GpuCapacity:
    usable = [g for g in gpus if gpu_is_usable(g)]
    return _GpuCapacity(
        available=sum(1 for g in usable if live_claims.get(g.id, 0) < g.max_concurrent_tasks),
        slots_total=sum(g.max_concurrent_tasks for g in usable),
    )


@router.get("/stats", response_model=TranscodeStatsView)
async def transcode_stats(
    _: User = Depends(require_jwt),
    db: AsyncSession = Depends(get_session),
) -> TranscodeStatsView:
    tasks = list((await db.execute(select(TranscodeTask))).scalars().all())
    by_status = _count_by_status(tasks)
    gpus = list((await db.execute(select(Gpu))).scalars().all())
    slots = await live_slots(db)
    in_use = slots_per_pool(slots)
    capacity = _gpu_capacity(gpus, claims_per_gpu(slots))
    limits = await pool_limits(db)
    return TranscodeStatsView(
        tasks_by_status=by_status,
        total_tasks=len(tasks),
        gpus_total=len(gpus),
        gpus_available=capacity.available,
        gpu_slots_in_use=in_use[TranscodePool.GPU],
        gpu_slots_total=capacity.slots_total,
        cpu_in_use=in_use[TranscodePool.CPU],
        max_parallel_cpu=limits.cpu,
        audio_in_use=in_use[TranscodePool.AUDIO],
        max_parallel_audio=limits.audio,
        max_parallel=limits.total,
        queued_encode_tasks=await count_queued_encode_tasks(db) if by_status.get("queued") else 0,
    )


@router.get("/workers", response_model=list[TranscodeWorkerView])
async def transcode_workers(
    _: User = Depends(require_jwt),
    db: AsyncSession = Depends(get_session),
) -> list[TranscodeWorkerView]:
    in_progress = list(
        (await db.execute(select(TranscodeTask).where(col(TranscodeTask.status) == TranscodeTaskStatus.IN_PROGRESS)))
        .scalars()
        .all()
    )
    return [
        TranscodeWorkerView(
            task_id=t.id,
            claimed_by=t.claimed_by,
            progress_pct=t.progress_pct,
            claim_heartbeat_at=t.claim_heartbeat_at,
            gpu_id=t.gpu_id,
            pool=t.pool,
            source_track_id=t.source_track_id,
            output_path=t.output_path,
        )
        for t in in_progress
    ]


_RETRYABLE_STATES = (TranscodeTaskStatus.FAILED, TranscodeTaskStatus.CANCELLED)


@router.post("/{task_id}/stop", response_model=TranscodeTaskView)
async def stop_transcode(
    task_id: str,
    request: Request,
    user: User = Depends(require_writer),
    db: AsyncSession = Depends(get_session),
) -> TranscodeTaskView:
    """Stop a running task (in progress, or queued and spawned) and keep it as CANCELLED.

    The row is locked first, so a transcoder's /complete that commits DONE meanwhile is either seen (the stop is
    refused) or refused itself (it finds the row CANCELLED); neither overwrites the other."""
    row = await _require_task(db, task_id, lock=True)
    if not transcode_task_blocks_job_delete(row.status, spawned=row.pool is not None):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"only a running task can be stopped; task is {row.status.value}",
        )
    dispatcher = getattr(request.app.state, "transcode_dispatcher", None)
    if dispatcher is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="transcode dispatcher unavailable; cannot stop a running task",
        )
    row.status = TranscodeTaskStatus.CANCELLED
    row.last_error = f"Stopped by {user.username}"
    row.claimed_by = None
    row.claim_heartbeat_at = None
    await release_gpu_for_task(db, row.id)
    application = (
        await db.execute(select(SessionApplication).where(col(SessionApplication.id) == row.session_application_id))
    ).scalar_one_or_none()
    job_id = application.job_id if application is not None else None
    hub = getattr(request.app.state, "ws_hub", None)
    if hub is not None:
        await hub.emit(
            topic="transcode.events",
            event_type="task.cancelled",
            payload={
                "task_id": row.id,
                "session_application_id": row.session_application_id,
                "last_error": row.last_error,
            },
            job_id=job_id,
            track_id=row.source_track_id,
            session=db,
        )
    outcome = await aggregate_session_application(db, application) if application is not None else None
    if hub is not None and application is not None and outcome is not None and outcome.event_type is not None:
        await emit_session_outcome(hub, db, application, outcome.event_type)
    await db.commit()
    await db.refresh(row)
    if application is not None and outcome is not None:
        await log_session_settled(db, application, outcome)
        await remove_raw_when_session_settled(db, application, outcome)
    dispatcher.stop_in_background(row.id)
    view = TranscodeTaskView.model_validate(row)
    view.job_id = job_id
    return view


@router.post("/{task_id}/retry", response_model=TranscodeTaskView)
async def retry_transcode(
    task_id: str,
    request: Request,
    _: User = Depends(require_writer),
    db: AsyncSession = Depends(get_session),
) -> TranscodeTask:
    row = await _require_task(db, task_id)
    if row.status not in _RETRYABLE_STATES:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"only failed or stopped tasks can be retried; task is {row.status.value}",
        )
    track = (await db.execute(select(Track).where(col(Track.id) == row.source_track_id))).scalar_one_or_none()
    if track is not None and track.excluded:
        # Disabling a track cancels its work; a retry would queue a task (and a stage) nothing may run.
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=_DISABLED_TRACK_DETAIL)
    row.status = TranscodeTaskStatus.QUEUED
    row.progress_pct = 0
    row.last_error = None
    row.claimed_by = None
    row.claim_heartbeat_at = None
    row.started_at = None  # set again at the next claim; the UI's "Took" reads it
    # attempts intentionally preserved (audit trail); the dispatcher's QUEUED
    # spawn loop picks the task up on its next tick — no dispatcher change here.
    # The application was settled when this task failed or stopped; reopen it so the job
    # reads as transcoding again, not "done" while the retry runs.
    application = (
        await db.execute(select(SessionApplication).where(col(SessionApplication.id) == row.session_application_id))
    ).scalar_one_or_none()
    if application is not None:
        reopen_session_application(application)
    hub = getattr(request.app.state, "ws_hub", None)
    if hub is not None:
        await hub.emit(
            topic=TRANSCODE_EVENTS_TOPIC,
            event_type="task.retried",
            payload={"task_id": row.id, "session_application_id": row.session_application_id},
            job_id=application.job_id if application is not None else None,
            track_id=row.source_track_id,
            session=db,
        )
    await db.commit()
    await db.refresh(row)
    return row


@router.get("/{task_id}/log.zip")
async def download_transcode_log_zip(
    task_id: str,
    _: User = Depends(require_jwt),
    db: AsyncSession = Depends(get_session),
) -> Response:
    await _require_task(db, task_id)
    # /logs is often a network share: the stat, the read and the zip run in a
    # worker thread so a slow share never stalls the event loop.
    body = await asyncio.to_thread(_zip_transcode_log, _transcode_log_path(task_id))
    if body is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"no transcoder log for task {task_id}")
    return Response(
        content=body,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{task_container_name(task_id)}.zip"',
            "Content-Length": str(len(body)),
        },
    )


@router.get("/{task_id}/log")
async def stream_transcode_log(
    task_id: str,
    limit: int | None = Query(default=None, ge=0),
    _: User = Depends(require_jwt),
    db: AsyncSession = Depends(get_session),
) -> Response:
    """NDJSON body of the transcoder's log for the task. The read runs in a worker thread and answers 503 when it
    runs past `LOG_READ_TIMEOUT_SECONDS`."""
    await _require_task(db, task_id)
    # Give the connection back before the read, which can be slow on a network share (see auth._end_lookup).
    await db.commit()
    try:
        body = await read_file_log(_transcode_log_path(task_id), effective_cap(limit))
    except LogReadTimeout as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    if body is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"no transcoder log for task {task_id}")
    return Response(content=body, media_type="application/x-ndjson")


@router.delete("/{task_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_transcode(
    task_id: str,
    request: Request,
    _: User = Depends(require_writer),
    db: AsyncSession = Depends(get_session),
) -> None:
    row = (await db.execute(select(TranscodeTask).where(col(TranscodeTask.id) == task_id))).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"unknown transcode_task_id: {task_id}")

    if row.status == TranscodeTaskStatus.IN_PROGRESS:
        dispatcher = getattr(request.app.state, "transcode_dispatcher", None)
        if dispatcher is None:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="transcode dispatcher unavailable; cannot stop a running task",
            )
        # Non-blocking. cancel_running's tail deletes the row + emits
        # task.deleted; we return 204 right away so the UI updates fast.
        dispatcher.cancel_in_background(task_id)
        return

    # QUEUED or terminal (DONE/FAILED): delete synchronously and emit.
    await delete_task_row(db, getattr(request.app.state, "ws_hub", None), row)
    await db.commit()
