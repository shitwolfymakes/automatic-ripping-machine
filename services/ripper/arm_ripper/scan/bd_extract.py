"""Extract BDMV structure files from a disc or image with killable 7-Zip subprocesses.

One extraction pulls the files matching the given patterns (PLAYLIST/*.mpls,
CLIPINF/*.clpi) into a directory; one metadata listing gives the STREAM file sizes.

Each disc read is a child process owned by this coroutine. On timeout, error
or cancellation the child is killed and waited for, up to REAP_TIMEOUT_SECONDS,
before control returns, so makemkvcon normally starts with nothing else reading
the drive; a child wedged in drive I/O past that bound is abandoned with an
error log. The children run as asyncio subprocesses. Never raises on a failed
or missing read; the outcome is a short reason string.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Coroutine, Sequence
from pathlib import Path
from typing import Any, TypeVar

from arm_ripper.scan import udf_image

logger = logging.getLogger("arm_ripper.scan.bd_extract")

REAP_TIMEOUT_SECONDS = 10.0

T = TypeVar("T")

OK = "ok"
TIMEOUT = "timeout"
UNAVAILABLE = "no-7z"
FAILED = "spawn-failed"
READ_ERROR = "read-error"

# 7-Zip exits 0 when it is done and 1 when it finished with warnings; anything
# else (2 and up, or a signal) is a read it gave up on, with its output incomplete.
_FINISHED_EXIT_CODES = (0, 1)


async def _reap(proc: asyncio.subprocess.Process) -> None:
    """Kill `proc` if it is still running and wait for it to exit (bounded: a drive in an I/O wedge can pin it)."""
    if proc.returncode is not None:
        return
    proc.kill()
    try:
        await asyncio.wait_for(asyncio.shield(proc.wait()), REAP_TIMEOUT_SECONDS)
    except asyncio.TimeoutError:
        logger.error("7z (pid %s) did not exit within %.0fs of SIGKILL", proc.pid, REAP_TIMEOUT_SECONDS)


async def _spawn(args: list[str], source: str, stdout: int) -> asyncio.subprocess.Process | str:
    """Start 7-Zip on `source` with `args`; the process, or the outcome (UNAVAILABLE, FAILED) when it could not start."""
    exe = udf_image.executable()
    if exe is None:
        return UNAVAILABLE
    try:
        return await asyncio.create_subprocess_exec(
            exe, *args, stdin=asyncio.subprocess.DEVNULL, stdout=stdout, stderr=asyncio.subprocess.DEVNULL
        )
    except OSError as e:
        logger.debug("7z spawn failed for %s: %s", source, e)
        return FAILED


async def _finish(
    proc: asyncio.subprocess.Process, result: Coroutine[Any, Any, T], timeout: float
) -> tuple[str, T | None]:
    """Await `result` (the child's exit, or its output) within `timeout`; the child is killed and reaped on timeout,
    error or cancellation. A child that stopped on an error is READ_ERROR with no result: what it wrote or printed
    before it stopped is not the whole answer."""
    try:
        value = await asyncio.wait_for(result, timeout)
    except asyncio.TimeoutError:
        return TIMEOUT, None
    finally:
        await _reap(proc)
    if proc.returncode not in _FINISHED_EXIT_CODES:
        logger.debug("7z (pid %s) exited %s", proc.pid, proc.returncode)
        return READ_ERROR, None
    return OK, value


async def extract_files(source: str, dest: Path, timeout: float, patterns: Sequence[str]) -> str:
    """Extract the files of `source` matching `patterns` into `dest`; one of OK, TIMEOUT, UNAVAILABLE, FAILED,
    READ_ERROR.

    OK means 7-Zip finished, so `dest` holds every matching file the source
    has: a disc with no BDMV extracts nothing and `dest` stays empty.
    READ_ERROR means it stopped on an error (a source it cannot open, a read
    error partway), so whatever is in `dest` is not the whole set.
    """
    # -ssc- matches the patterns case-insensitively: a disc may store 00001.MPLS.
    args = ["x", f"-o{dest}", "-y", "-bd", "-ssc-", "--", source, *patterns]
    proc = await _spawn(args, source, asyncio.subprocess.DEVNULL)
    if isinstance(proc, str):
        return proc
    outcome, _ = await _finish(proc, proc.wait(), timeout)
    return outcome


async def list_file_sizes(source: str, timeout: float, pattern: str) -> tuple[dict[str, int], str]:
    """({lower-cased file name: size} of the files matching `pattern`, outcome); sizes only, nothing is read."""
    proc = await _spawn(["l", "-slt", "-ba", "-ssc-", "--", source, pattern], source, asyncio.subprocess.PIPE)
    if isinstance(proc, str):
        return {}, proc
    outcome, streams = await _finish(proc, proc.communicate(), timeout)
    out = streams[0] if streams is not None else b""
    records = udf_image.parse_listing(out.decode("utf-8", "replace")) if outcome == OK else []
    return {path.rsplit("/", 1)[-1].lower(): size for path, size in records}, outcome
