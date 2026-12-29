"""Runs one makemkvcon invocation.

Spawn it, stream its output, wait with a timeout or a stop signal, and map the exit to an error.
"""

import asyncio
import contextlib
import enum
import logging
import time
from collections.abc import Mapping
from typing import Any

from arm_ripper.rip.makemkv_settle import (
    COMPLETION_GRACE_SECONDS,
    SETTLE_POLL_SECONDS,
    TERMINATE_WAIT_SECONDS,
    RunWatch,
    run_is_settled,
)
from arm_ripper.rip.makemkv_stream import ParserState, RipCallbacks, stream_output
from arm_ripper.rip.subprocess_cleanup import kill_if_running

logger = logging.getLogger("arm_ripper.rip.makemkv")

RIP_TIMEOUT_SECONDS = 6 * 60 * 60  # 6 hours: worst-case BD
# After a normal exit every output line is already buffered; the streamer only
# has to finish them, callbacks (backend calls) included. A callback stuck
# retrying against a dead backend is cut off after this so the rip still ends.
DRAIN_TIMEOUT_SECONDS = 30.0
# The error a rip reports when its caller set `stop` (the drive dropped off the
# bus mid-rip, arm_ripper.job_controller): makemkvcon was killed, not failed.
STOPPED_ERROR = "makemkvcon stopped: the drive disconnected"

_NO_CALLBACKS = RipCallbacks()
# The longest error text a run reports: a disc with read errors sends one
# MSG:2003 per bad sector, and the first few name the cause.
MAX_ERROR_CHARS = 600


def compose_error(prefix: str, diagnostics: list[str]) -> str:
    """Stitch the diagnostic MakeMKV messages onto the failure summary so
    the dispatcher can surface the actual cause (e.g. "Failed to open disc",
    "Failed to save title 2 to file ...") instead of just the generic
    exit-code wrapper. Each message appears once, in first-seen order, and
    the result is cut to MAX_ERROR_CHARS."""
    if not diagnostics:
        return prefix
    error = f"{prefix}: {'; '.join(dict.fromkeys(diagnostics))}"
    if len(error) > MAX_ERROR_CHARS:
        return error[: MAX_ERROR_CHARS - 3] + "..."
    return error


class _Ending(enum.Enum):
    """How the wait for a makemkvcon run ended."""

    EXITED = "exited"
    STOPPED = "stopped"
    SETTLED = "settled"


async def _wait_until_settled(proc: asyncio.subprocess.Process, state: ParserState, watch: RunWatch) -> None:
    """Return once the run has said it is complete, its output has been quiet for the grace period and its files are
    provably closed. A run that reports a failed title never settles, even when the report comes after the save
    reached 100 %: it is left to exit."""
    await state.completed.wait()
    while True:
        if state.copy_complete is not None and state.copy_complete.failed:
            await asyncio.Event().wait()
        saved = state.copy_complete.saved if state.copy_complete is not None else None
        assert state.last_line_at is not None  # `completed` is only set by a line
        quiet_for = state.clock() - state.last_line_at
        if quiet_for < COMPLETION_GRACE_SECONDS:
            await asyncio.sleep(COMPLETION_GRACE_SECONDS - quiet_for)
        elif await run_is_settled(watch, proc.pid, saved):
            return
        else:
            await asyncio.sleep(SETTLE_POLL_SECONDS)


async def _wait_for_exit(
    proc: asyncio.subprocess.Process,
    stop: asyncio.Event | None,
    settled: asyncio.Future[None] | None = None,
) -> _Ending:
    """Wait for makemkvcon to exit, for `stop` to be set, or for `settled` to finish; says which came first.

    An exit wins over `stop`, and `stop` over `settled`, when more than one is already true. A `settled` that raised
    is no settle: it is logged and the wait goes on for the exit or `stop`.
    Raises asyncio.TimeoutError when none happens within RIP_TIMEOUT_SECONDS.
    """
    waits: dict[asyncio.Future[Any], _Ending] = {asyncio.ensure_future(proc.wait()): _Ending.EXITED}
    if stop is not None:
        waits[asyncio.ensure_future(stop.wait())] = _Ending.STOPPED
    if settled is not None:
        waits[settled] = _Ending.SETTLED
    loop = asyncio.get_running_loop()
    deadline = loop.time() + RIP_TIMEOUT_SECONDS
    pending = set(waits)
    try:
        while True:
            done, pending = await asyncio.wait(
                pending, timeout=max(0.0, deadline - loop.time()), return_when=asyncio.FIRST_COMPLETED
            )
            if settled not in done or settled.exception() is None:
                break
            logger.warning(
                "checking whether makemkvcon finished failed; waiting for it to exit", exc_info=settled.exception()
            )
            done.discard(settled)
            if done:
                break
    finally:
        for task in waits:
            task.cancel()
    if not done:
        raise asyncio.TimeoutError
    endings = {waits[task] for task in done}
    return next(e for e in (_Ending.EXITED, _Ending.STOPPED, _Ending.SETTLED) if e in endings)


async def _terminate(proc: asyncio.subprocess.Process) -> None:
    """SIGTERM makemkvcon and give it TERMINATE_WAIT_SECONDS to go; the caller's cleanup sends SIGKILL to a run that
    stays."""
    if proc.returncode is not None:
        return
    with contextlib.suppress(ProcessLookupError):
        proc.terminate()
    with contextlib.suppress(asyncio.TimeoutError):
        await asyncio.wait_for(proc.wait(), timeout=TERMINATE_WAIT_SECONDS)


def _offset(at: float | None, start: float) -> str:
    return "n/a" if at is None else f"{at - start:+.1f}s"


def _log_run_end(
    state: ParserState,
    watch: RunWatch | None,
    start: float,
    wall_start: float,
    ended_at: float,
    ended_on_completion: bool,
) -> None:
    """One INFO line per run: when MakeMKV said it was complete, when its output last changed and when the run ended,
    all from the run's start. It is logged with the toggle on or off, so a run answers whether its tail is silent."""
    last_write = None
    if watch is not None:
        with contextlib.suppress(OSError):
            last_write = max((p.stat().st_mtime for p in watch.outputs()), default=None)
    logger.info(
        "makemkvcon run end: policy=%s ended_on_completion=%s completion_msg_at=%s save_full_at=%s "
        "last_stdout_at=%s last_file_write_at=%s ended_at=%s",
        "on" if watch is not None and watch.end_on_completion else "off",
        ended_on_completion,
        _offset(state.copy_complete_at, start),
        _offset(state.save_full_at, start),
        _offset(state.last_line_at, start),
        "n/a" if last_write is None else f"{last_write - wall_start:+.1f}s",
        _offset(ended_at, start),
    )


async def _exit_error(proc: asyncio.subprocess.Process, state: ParserState, *, ended_early: bool = False) -> str | None:
    """The error text for a makemkvcon run that wasn't stopped: the expired-binary refusal, or the end of stderr on a
    non-zero exit; None for a clean exit, and for a run we ended ourselves once it was complete, whose signal exit is no
    failure unless the run also reported a failed title.
    """
    if state.binary_expired:
        return compose_error(
            "makemkvcon refused: binary is past its hard-coded expiry "
            "(MSG:5021). MakeMKV beta binaries carry a 60-day kill-switch; "
            "rebuild the ripper image after upstream ships a fresher tarball. "
            "See docs/user/MakeMKV-Ripper.md § Failure modes.",
            state.diagnostics,
        )
    reported_failure = state.copy_complete is not None and state.copy_complete.failed > 0
    if proc.returncode != 0 and (reported_failure or not ended_early):
        stderr = b""
        if proc.stderr is not None:
            stderr = await proc.stderr.read()
        msg = stderr.decode(errors="replace").strip()[-400:] or f"exit={proc.returncode}"
        return compose_error(f"makemkvcon failed: {msg}", state.diagnostics)
    return None


async def run_makemkvcon(
    cmd: list[str],
    state: ParserState,
    *,
    callbacks: RipCallbacks = _NO_CALLBACKS,
    eligible_source_indexes: list[int] | None = None,
    first_output_number: int = 0,
    gate_disc_progress: bool = True,
    stop: asyncio.Event | None = None,
    watch: RunWatch | None = None,
    env: Mapping[str, str] | None = None,
) -> str | None:
    """Run one makemkvcon invocation to completion, streaming its robot output
    into `state`. Returns None on a clean exit, else the error text: not on
    PATH, timed out, the expired-binary kill switch, a non-zero exit, or
    STOPPED_ERROR once `stop` is set (the process is killed at once rather
    than left to fail every remaining title against a dead device node).

    `watch` names the output the run should leave. When it allows ending on completion, a run that has said it is
    complete (MSG:5036/5037, or the save reaching 100 %), whose output is quiet and whose files are provably closed, is
    ended without waiting for it to exit, and that is no failure. Logs one INFO line about when the run completed.
    Cancel-safe: a cancelled caller kills the subprocess before unwinding.

    `first_output_number` is the `_tNN` number MakeMKV gives the first eligible title's file (see `stream_output`).
    `env` is the run's environment (None: this process's)."""
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
        )
    except FileNotFoundError as e:
        return f"makemkvcon not on PATH: {e}"
    start, wall_start = state.clock(), time.time()

    streamer = asyncio.create_task(
        stream_output(
            proc,
            state,
            callbacks,
            eligible_source_indexes=eligible_source_indexes,
            first_output_number=first_output_number,
            gate_disc_progress=gate_disc_progress,
        )
    )
    settled = None
    if watch is not None and watch.end_on_completion:
        settled = asyncio.ensure_future(_wait_until_settled(proc, state, watch))
    try:
        ending = await _wait_for_exit(proc, stop, settled)
        if ending is _Ending.SETTLED:
            await _terminate(proc)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        await _cancel(streamer)
        return compose_error(f"makemkvcon timed out after {RIP_TIMEOUT_SECONDS}s", state.diagnostics)
    except BaseException:
        # The caller was cancelled: kill and unwind, nothing left to report.
        await kill_if_running(proc)
        streamer.cancel()
        raise

    # A stopped run, or a settled one that outlived its SIGTERM, is killed here; an exited one is left alone.
    await kill_if_running(proc)
    if ending is _Ending.STOPPED:
        await _cancel(streamer)
        _log_run_end(state, watch, start, wall_start, state.clock(), False)
        return STOPPED_ERROR

    # A normal (or settled) exit: let the streamer finish every buffered line, and any callback it is in the middle
    # of, before callers read `state`. Cancelling it here cut off a callback and lost the lines after it: the last
    # progress, the move to the next title, MakeMKV's own reason for a failure.
    try:
        await asyncio.wait_for(streamer, timeout=DRAIN_TIMEOUT_SECONDS)
    except asyncio.TimeoutError:
        logger.warning(
            "still processing makemkvcon output %gs after it exited; the remaining lines are dropped",
            DRAIN_TIMEOUT_SECONDS,
        )

    ended_early = ending is _Ending.SETTLED
    _log_run_end(state, watch, start, wall_start, state.clock(), ended_early)
    return await _exit_error(proc, state, ended_early=ended_early)


async def _cancel(task: asyncio.Task[None]) -> None:
    """Cancel `task` and wait for it to unwind."""
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task
