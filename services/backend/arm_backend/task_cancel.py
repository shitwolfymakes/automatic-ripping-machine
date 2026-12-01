"""Cancelling transcode work: deleting a task row, and cancelling everything a disabled (excluded) track queued.

`DELETE /api/transcodes/{id}`, `TranscodeDispatcher.cancel_running` and the exclude hook
(`early_staging.stage_selection_change`) all delete a task through `delete_task_row`."""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from arm_backend.gpu_claim import release_gpu_for_task
from arm_backend.staging import release_excluded_stage
from arm_backend.ws.topics import TRANSCODE_EVENTS_TOPIC
from arm_common import SessionApplication, SessionApplicationStatus, Track, TranscodeTask, TranscodeTaskStatus

if TYPE_CHECKING:
    from arm_backend.ws.hub import WSHub

logger = logging.getLogger("arm_backend.task_cancel")

_LIVE_TASK_STATUSES = (TranscodeTaskStatus.QUEUED, TranscodeTaskStatus.IN_PROGRESS)
# A disabled track's tasks that are deleted at once; an IN_PROGRESS one is cancelled through the dispatcher.
_DELETED_ON_EXCLUDE = (TranscodeTaskStatus.QUEUED, TranscodeTaskStatus.FAILED)
# Applications a cancel never settles: a parked one has no tasks yet, and CANCELLED is final.
_NOT_SETTLED = (SessionApplicationStatus.WAITING_IDENTIFY, SessionApplicationStatus.CANCELLED)
_CANCELLED_EVENT = "session.cancelled"


async def _application(db: AsyncSession, application_id: str) -> SessionApplication | None:
    return (
        await db.execute(select(SessionApplication).where(col(SessionApplication.id) == application_id))
    ).scalar_one_or_none()


async def delete_task_row(db: AsyncSession, hub: WSHub | None, task: TranscodeTask) -> None:
    """Delete a task that is not running: release a GPU it holds (a QUEUED task claims one at spawn, before
    its transcoder's /claim, and the FK only nulls the claim), delete the row and announce `task.deleted`.

    Joins the caller's transaction."""
    application = await _application(db, task.session_application_id)
    task_id, track_id, application_id = task.id, task.source_track_id, task.session_application_id
    await release_gpu_for_task(db, task_id)
    await db.delete(task)
    if hub is not None:
        await hub.emit(
            topic=TRANSCODE_EVENTS_TOPIC,
            event_type="task.deleted",
            payload={"task_id": task_id, "session_application_id": application_id},
            job_id=application.job_id if application is not None else None,
            track_id=track_id,
            session=db,
        )


async def settle_after_cancel(db: AsyncSession, hub: WSHub | None, application_id: str) -> None:
    """Settle an application whose task a disabled track cancelled, instead of leaving it to the orphan sweep.

    A live task left settles it when it ends. Only terminal tasks left: the shared aggregate settles it. No
    task left (every track it covered was disabled): CANCELLED, not the sweep's FAILED. A terminal outcome is
    announced on `hub`. Joins the caller's transaction (flush first, so the deletes are seen)."""
    from arm_backend.transcode_apply import aggregate_session_application, emit_session_outcome

    application = await _application(db, application_id)
    if application is None or application.status in _NOT_SETTLED:
        return
    statuses = [
        t.status
        for t in (
            await db.execute(select(TranscodeTask).where(col(TranscodeTask.session_application_id) == application_id))
        )
        .scalars()
        .all()
    ]
    if any(s in _LIVE_TASK_STATUSES for s in statuses):
        return
    event_type: str | None
    if statuses:
        event_type = (await aggregate_session_application(db, application)).event_type
    else:
        application.status = SessionApplicationStatus.CANCELLED
        application.completed_at = datetime.now(UTC)
        event_type = _CANCELLED_EVENT
        logger.info("session_application cancelled: every track it covered was disabled sap=%s", application_id)
    if hub is not None and event_type is not None:
        await emit_session_outcome(hub, db, application, event_type)


async def cancel_excluded_track_tasks(db: AsyncSession, hub: WSHub | None, track_id: str) -> list[str]:
    """Cancel the work of a track that was just disabled: delete its QUEUED and FAILED tasks and settle their
    applications. Returns the ids of its IN_PROGRESS tasks, which the caller hands to the dispatcher's
    `cancel_running` once the change committed. DONE tasks stay. Joins the caller's transaction."""
    tasks = list(
        (await db.execute(select(TranscodeTask).where(col(TranscodeTask.source_track_id) == track_id))).scalars().all()
    )
    deleted = [t for t in tasks if t.status in _DELETED_ON_EXCLUDE]
    applications = {t.session_application_id for t in deleted}
    for task in deleted:
        await delete_task_row(db, hub, task)
    if deleted:
        await db.flush()
    for application_id in sorted(applications):
        await settle_after_cancel(db, hub, application_id)
    return [t.id for t in tasks if t.status == TranscodeTaskStatus.IN_PROGRESS]


async def finish_excluded_cancel(db: AsyncSession, hub: WSHub | None, track_id: str, application_id: str) -> list[Path]:
    """After `cancel_running` deleted a task: when its track is disabled, settle the task's application and
    release the stage nothing reads any more; returns the staged files to unlink once the caller commits.

    Nothing for an enabled track (the UI deleting a running task). Joins the caller's transaction."""
    track = (await db.execute(select(Track).where(col(Track.id) == track_id))).scalar_one_or_none()
    if track is None or not track.excluded:
        return []
    await db.flush()
    await settle_after_cancel(db, hub, application_id)
    return await release_excluded_stage(db, track_id, hub=hub)
