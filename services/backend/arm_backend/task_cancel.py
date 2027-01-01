"""Cancelling transcode work: deleting a task row, and cancelling everything a disabled (excluded) track queued.

`DELETE /api/transcodes/{id}`, `TranscodeDispatcher.cancel_running` and the exclude hook
(`early_staging.stage_selection_change`) all delete a task through `delete_task_row`, which settles the
task's application at once: a deliberate cancel never ends as the orphan sweep's FAILED husk, which stays
for genuine crashes.

While `cancel_running` cancels a running task it holds the task in `cancelling`. A failure the cancel
itself causes (the transcoder's `/fail`, the passthrough's stopped copy) checks `cancel_requested` and records
the task FAILED silently, and the shared aggregate counts a held task as neither done nor failed (a
sibling ending in the window settles without it), leaving its settle and announcement to the cancel's delete."""

from __future__ import annotations

import logging
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from arm_backend.gpu_claim import release_gpu_for_task
from arm_backend.partial_outputs import remove_partial_outputs
from arm_backend.ws.topics import TRANSCODE_EVENTS_TOPIC
from arm_common import SessionApplication, SessionApplicationStatus, TranscodeTask, TranscodeTaskStatus

if TYPE_CHECKING:
    from arm_backend.ws.hub import WSHub

logger = logging.getLogger("arm_backend.task_cancel")

_LIVE_TASK_STATUSES = (TranscodeTaskStatus.QUEUED, TranscodeTaskStatus.IN_PROGRESS)
# A disabled track's tasks that are deleted at once; an IN_PROGRESS one is cancelled through the dispatcher.
_DELETED_ON_EXCLUDE = (TranscodeTaskStatus.QUEUED, TranscodeTaskStatus.FAILED)
# Applications a cancel never settles: a parked one has no tasks yet, and CANCELLED is final.
_NOT_SETTLED = (SessionApplicationStatus.WAITING_IDENTIFY, SessionApplicationStatus.CANCELLED)
_CANCELLED_EVENT = "session.cancelled"

# Running tasks `cancel_running` is cancelling now. Process-local: the backend runs as a single replica
# (see `passthrough_executor.IN_PROCESS_CLAIMANT`), so every `/fail` and passthrough sees the same counts.
# A count, not a set: overlapping cancels of one task each hold the mark until their own block ends.
_cancel_requested: Counter[str] = Counter()


@contextmanager
def cancelling(task_id: str) -> Iterator[None]:
    """Hold `task_id` as being cancelled for the duration of the block, so the failure the cancel causes is
    recorded silently (`cancel_requested`)."""
    _cancel_requested[task_id] += 1
    try:
        yield
    finally:
        _cancel_requested[task_id] -= 1
        if _cancel_requested[task_id] <= 0:
            del _cancel_requested[task_id]


def cancel_requested(task_id: str) -> bool:
    """Whether `cancel_running` is cancelling `task_id` now: its failure is the cancel's, not a fault."""
    return _cancel_requested[task_id] > 0


async def _application(db: AsyncSession, application_id: str) -> SessionApplication | None:
    return (
        await db.execute(select(SessionApplication).where(col(SessionApplication.id) == application_id))
    ).scalar_one_or_none()


async def delete_task_row(db: AsyncSession, hub: WSHub | None, task: TranscodeTask, media_root: Path) -> None:
    """Delete a task that is not running: remove the partial output it left under `media_root` (nothing
    owns `<output>.arm-inprogress` once the row is gone; a path another running task writes stays), release
    a GPU it holds (a QUEUED task claims one at spawn, before its transcoder's /claim, and the FK only nulls
    the claim), delete the row, announce `task.deleted` and settle the task's application
    (`settle_after_cancel`). A DONE task is not settled again once its
    completion settled the application: that outcome stands. One that completed while `cancel_running` was
    cancelling it left its application RUNNING (the aggregate skips it), so its delete settles.

    Joins the caller's transaction."""
    application = await _application(db, task.session_application_id)
    task_id, track_id, application_id = task.id, task.source_track_id, task.session_application_id
    was_done = task.status == TranscodeTaskStatus.DONE
    await remove_partial_outputs(db, media_root, [task])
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
    await db.flush()
    if not was_done or (application is not None and application.status == SessionApplicationStatus.RUNNING):
        await settle_after_cancel(db, hub, application_id)


async def settle_after_cancel(db: AsyncSession, hub: WSHub | None, application_id: str) -> None:
    """Settle an application one of whose tasks was just cancelled, instead of leaving it to the orphan sweep.

    A live task left settles it when it ends. Only terminal tasks left: the shared aggregate settles it. No
    task left: CANCELLED, not the sweep's FAILED. A terminal outcome is announced on `hub`. Joins the
    caller's transaction (flush first, so the delete is seen)."""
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
        logger.info("session_application cancelled: its last task was cancelled sap=%s", application_id)
    if hub is not None and event_type is not None:
        await emit_session_outcome(hub, db, application, event_type)


async def cancel_excluded_track_tasks(
    db: AsyncSession, hub: WSHub | None, track_id: str, media_root: Path
) -> list[str]:
    """Cancel the work of a track that was just disabled: delete its QUEUED and FAILED tasks (each delete
    removes the task's partial output under `media_root` and settles its application). Returns the ids of its IN_PROGRESS tasks, which the caller hands to the
    dispatcher's `cancel_running` once the change committed. DONE tasks stay. Joins the caller's
    transaction."""
    tasks = list(
        (await db.execute(select(TranscodeTask).where(col(TranscodeTask.source_track_id) == track_id))).scalars().all()
    )
    for task in tasks:
        if task.status in _DELETED_ON_EXCLUDE:
            await delete_task_row(db, hub, task, media_root)
    return [t.id for t in tasks if t.status == TranscodeTaskStatus.IN_PROGRESS]
