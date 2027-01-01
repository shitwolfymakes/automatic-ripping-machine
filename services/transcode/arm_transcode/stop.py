"""Stopping an encode on request: a WS `task.cancel`, or a heartbeat saying the claim is gone.

Each engine runs its encoder process under `run_until_stopped`, which ends
the process as soon as the stop event is set, between progress ticks too,
or when reading its output fails. The partial `*.arm-inprogress` output
stays where it is for the Backend's sweeper.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Coroutine
from typing import Any, TypeVar

logger = logging.getLogger("arm_transcode.stop")

# How long a stopped encoder gets to exit on SIGTERM before it is killed.
STOP_GRACE_SECONDS = 3.0

T = TypeVar("T")


class EncodeStopped(Exception):
    """The encode was stopped on request before it finished."""


class StopRequest:
    """Why the encode has to stop. `event` is what the engines watch."""

    def __init__(self) -> None:
        self.event = asyncio.Event()
        self.claim_lost = False

    def cancel(self) -> None:
        """A user asked for the task to stop."""
        self.event.set()

    def lose_claim(self) -> None:
        """The Backend has moved the task on; nothing about it may be reported."""
        self.claim_lost = True
        self.event.set()


async def stop_process(proc: asyncio.subprocess.Process) -> None:
    """End *proc*: SIGTERM, then SIGKILL after `STOP_GRACE_SECONDS`, and reap it either way."""
    if proc.returncode is not None:
        return
    with contextlib.suppress(ProcessLookupError):
        proc.terminate()
    try:
        await asyncio.wait_for(proc.wait(), timeout=STOP_GRACE_SECONDS)
    except TimeoutError:
        logger.warning("encoder ignored SIGTERM for %.0f s; killing it", STOP_GRACE_SECONDS)
        with contextlib.suppress(ProcessLookupError):
            proc.kill()
        await proc.wait()


async def wait_or_stopped(work: Coroutine[Any, Any, T], stop: asyncio.Event) -> T:
    """Await *work* and return its result, or raise `EncodeStopped` as soon as *stop* is set.

    *work* is cancelled when the stop wins; a tool it runs in a thread (`asyncio.to_thread`) is not
    ended by that and runs on to its own timeout, but nothing waits for it any more.
    """
    work_task = asyncio.ensure_future(work)
    stop_task = asyncio.ensure_future(stop.wait())
    try:
        await asyncio.wait({work_task, stop_task}, return_when=asyncio.FIRST_COMPLETED)
        if stop.is_set():
            raise EncodeStopped("encode stopped on request")
        return await work_task
    finally:
        for task in (work_task, stop_task):
            task.cancel()
        await asyncio.gather(work_task, stop_task, return_exceptions=True)


async def run_until_stopped(proc: asyncio.subprocess.Process, work: Coroutine[Any, Any, T], stop: asyncio.Event) -> T:
    """Run *work* (reading *proc*'s output until it exits) and return its result.

    Raises `EncodeStopped` once *stop* is set. Whatever ends the run early, a stop, an error out of
    *work* or the caller being cancelled, ends *proc* before it propagates.
    """
    try:
        return await wait_or_stopped(work, stop)
    except BaseException:
        await stop_process(proc)
        raise
