"""Cancel one transcode task: the logic behind `DELETE /api/transcodes/{id}`
and `POST /api/jobs/{id}/cancel-transcodes`.

A cancel is a delete. An `IN_PROGRESS` task is handed to the dispatcher's
`cancel_running` (WS cancel, grace, docker-stop fallback), whose tail deletes
the row and emits `task.deleted`. Any other task is deleted here and the event
emitted. The caller commits.
"""

import asyncio

from fastapi import HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from arm_backend.gpu_claim import release_gpu_for_task
from arm_common import SessionApplication, TranscodeTaskStatus
from arm_common.models import TranscodeTask


async def cancel_transcode_task(db: AsyncSession, request: Request, row: TranscodeTask) -> None:
    task_id = row.id
    if row.status == TranscodeTaskStatus.IN_PROGRESS:
        dispatcher = getattr(request.app.state, "transcode_dispatcher", None)
        if dispatcher is None:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="transcode dispatcher unavailable; cannot stop a running task",
            )
        # Non-blocking. cancel_running's tail deletes the row + emits
        # task.deleted; the caller answers right away so the UI updates fast.
        asyncio.create_task(dispatcher.cancel_running(task_id))
        return

    # QUEUED or terminal (DONE/FAILED): delete synchronously and emit.
    application = (
        await db.execute(select(SessionApplication).where(col(SessionApplication.id) == row.session_application_id))
    ).scalar_one_or_none()
    job_id = application.job_id if application is not None else None
    track_id = row.source_track_id
    application_id = row.session_application_id

    # A QUEUED task may already hold a GPU (claimed at spawn, before the
    # transcoder's /claim); the FK only nulls the claim, so release it.
    await release_gpu_for_task(db, task_id)
    await db.delete(row)

    hub = getattr(request.app.state, "ws_hub", None)
    if hub is not None:
        await hub.emit(
            topic="transcode.events",
            event_type="task.deleted",
            payload={"task_id": task_id, "session_application_id": application_id},
            job_id=job_id,
            track_id=track_id,
            session=db,
        )
