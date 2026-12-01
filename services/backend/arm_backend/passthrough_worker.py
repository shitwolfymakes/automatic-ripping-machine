"""Runs passthrough moves in the background, one at a time.

A passthrough task is a file move that can take minutes (a multi-GB copy to a
NAS). The dispatcher hands each one to this worker and carries on, so a long
move never holds up an encode spawn.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import TYPE_CHECKING

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlmodel import col, select

from arm_backend import passthrough_executor
from arm_backend.config import Settings
from arm_backend.tracked_tasks import TrackedTasks
from arm_common import TranscodeTask

if TYPE_CHECKING:
    from arm_backend.ws.hub import WSHub

logger = logging.getLogger("arm_backend.passthrough_worker")


class PassthroughWorker:
    def __init__(
        self,
        db_factory: async_sessionmaker[AsyncSession],
        hub: WSHub,
        settings: Settings,
        *,
        on_move_done: Callable[[], None],
    ) -> None:
        self._db_factory = db_factory
        self._hub = hub
        self._settings = settings
        self._tasks = TrackedTasks()
        self._in_flight: set[str] = set()
        # Called each time a move ends, so the dispatcher can hand over the
        # next queued one at once instead of at its next tick.
        self._on_move_done = on_move_done

    def submit(self, task_id: str) -> bool:
        """Start moving `task_id` in the background. False when a move is
        already running (this task's own included); the task then stays
        queued for a later tick."""
        if len(self._tasks):
            return False
        self._in_flight.add(task_id)
        self._tasks.spawn(self._run(task_id), on_done=lambda _done: self._move_ended(task_id))
        return True

    def _move_ended(self, task_id: str) -> None:
        self._in_flight.discard(task_id)
        self._on_move_done()

    def in_flight(self) -> frozenset[str]:
        """The ids of the tasks submitted and not yet finished."""
        return frozenset(self._in_flight)

    async def stop(self) -> None:
        """Wait for the running move to finish: a copy runs in a thread, so
        cancelling the task would not stop it, and a move cut short would
        leave the task claimed until the stale-claim sweep requeues it."""
        await asyncio.gather(*self._tasks.pending(), return_exceptions=True)

    async def _run(self, task_id: str) -> None:
        # The move keeps a session of its own, apart from the dispatcher's
        # tick: a raise from the move must never roll back the tick's
        # other work (a spawned container's claim), and the tick's commits
        # must never end the move's transaction. `rollback` on the way out
        # clears a "pending rollback" state a failed flush leaves behind.
        # The log line uses `task_id`, never `task.id`: after a failed
        # flush every loaded object is unreadable until the rollback.
        async with self._db_factory() as db:
            try:
                task = (
                    await db.execute(select(TranscodeTask).where(col(TranscodeTask.id) == task_id))
                ).scalar_one_or_none()
                if task is not None:
                    await passthrough_executor.execute_passthrough_task(db, task, self._hub, self._settings)
            except Exception as exc:
                logger.exception("passthrough execution failed task_id=%s: %s", task_id, exc)
                await db.rollback()
