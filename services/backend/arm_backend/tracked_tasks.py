"""A set of background asyncio tasks a runner owns.

Each task leaves the set when it ends, however it ends, and `cancel_all`
stops whatever is still running, so a runner holds no task past its
shutdown.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Coroutine
from typing import Any


class TrackedTasks:
    def __init__(self) -> None:
        self._tasks: set[asyncio.Task[None]] = set()

    def __len__(self) -> int:
        return len(self._tasks)

    def pending(self) -> list[asyncio.Task[None]]:
        return list(self._tasks)

    def spawn(
        self,
        coro: Coroutine[Any, Any, None],
        *,
        on_done: Callable[[asyncio.Task[None]], None] | None = None,
    ) -> asyncio.Task[None]:
        """Run `coro` in the background. The task leaves the set when it ends,
        then `on_done(task)` runs. A done-callback rather than a `finally` in
        the coroutine: a task cancelled before its first step never enters
        the coroutine at all."""
        task = asyncio.create_task(coro)
        self._tasks.add(task)

        def _finished(done: asyncio.Task[None]) -> None:
            self._tasks.discard(done)
            if on_done is not None:
                on_done(done)

        task.add_done_callback(_finished)
        return task

    async def cancel_all(self, grace_s: float | None = None) -> None:
        """Cancel every live task and wait for them, at most `grace_s` seconds
        (None waits for as long as they take), so each can clean up."""
        # Only the *live* tasks are awaited: as of 3.14, handing `gather()` an
        # already-done task can resolve its future eagerly, ahead of that
        # task's own done-callback (the one that updates `_tasks`) getting its
        # turn on the ready queue. A task that is done but has not yet left
        # the set is skipped here; an empty wait just returns.
        live = [task for task in self._tasks if not task.done()]
        for task in live:
            task.cancel()
        if live:
            await asyncio.wait(live, timeout=grace_s)
