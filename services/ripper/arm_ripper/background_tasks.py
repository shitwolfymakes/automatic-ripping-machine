"""Fire-and-forget task helper shared by the job controller, the drive poller and the MakeMKV prep."""

import asyncio
import functools
import logging
from collections.abc import Coroutine
from typing import Any

logger = logging.getLogger("arm_ripper.background_tasks")


def spawn_tracked(coro: Coroutine[Any, Any, None], tasks: set[asyncio.Task[None]], *, what: str | None = None) -> None:
    """Run `coro` as a fire-and-forget task, held in `tasks` until it finishes so it is not garbage-collected
    mid-run. Nobody awaits it, so a failure is logged here, under `what` (the coroutine's name by default)."""
    task = asyncio.create_task(coro)
    tasks.add(task)
    task.add_done_callback(tasks.discard)
    task.add_done_callback(functools.partial(_log_failure, what or coro.__qualname__))


def _log_failure(what: str, task: asyncio.Task[None]) -> None:
    if task.cancelled() or task.exception() is None:
        return
    logger.error("%s failed", what, exc_info=task.exception())
