"""Stopping a running transcode task and keeping its row as CANCELLED: `POST /api/transcodes/{id}/stop` and the
job page's cancel-transcodes both stop a task this way.

`mark_task_stopped` marks the task, frees its slot and settles its session application (joining the caller's
transaction); once the caller has committed, `after_stop_commit` runs the settle hooks and the dispatcher's
`stop_in_background` ends the transcoder. Its late /fail or /complete is refused: the task is no longer in progress.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from arm_backend.gpu_claim import release_gpu_for_task
from arm_backend.session_raw_cleanup import remove_raw_when_session_settled
from arm_backend.transcode_apply import (
    AggregateOutcome,
    aggregate_session_application,
    emit_session_outcome,
    log_session_settled,
)
from arm_common import SessionApplication, TranscodeTaskStatus
from arm_common.models import TranscodeTask

if TYPE_CHECKING:
    from arm_backend.ws import WSHub


@dataclass(frozen=True)
class StoppedTask:
    """A task `mark_task_stopped` marked, with its application and that application's outcome."""

    task: TranscodeTask
    job_id: str | None
    application: SessionApplication | None
    outcome: AggregateOutcome | None


async def mark_task_stopped(db: AsyncSession, hub: WSHub | None, row: TranscodeTask, stopped_by: str) -> StoppedTask:
    """Mark a running task CANCELLED (stopped by `stopped_by`), release its GPU, announce `task.cancelled` and
    settle its application. The caller has locked the row and checked it is running; it commits."""
    row.status = TranscodeTaskStatus.CANCELLED
    row.last_error = f"Stopped by {stopped_by}"
    row.claimed_by = None
    row.claim_heartbeat_at = None
    await release_gpu_for_task(db, row.id)
    application = (
        await db.execute(select(SessionApplication).where(col(SessionApplication.id) == row.session_application_id))
    ).scalar_one_or_none()
    job_id = application.job_id if application is not None else None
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
    return StoppedTask(task=row, job_id=job_id, application=application, outcome=outcome)


async def after_stop_commit(db: AsyncSession, stopped: StoppedTask) -> None:
    """The settle hooks of a committed stop: log the settled session and remove raw files it no longer needs."""
    if stopped.application is not None and stopped.outcome is not None:
        await log_session_settled(db, stopped.application, stopped.outcome)
        await remove_raw_when_session_settled(db, stopped.application, stopped.outcome)
