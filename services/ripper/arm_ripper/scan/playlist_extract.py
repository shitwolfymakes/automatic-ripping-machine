"""Extract BDMV/PLAYLIST/*.mpls from a disc or image with a killable 7-Zip subprocess.

The disc is only ever read by a child process owned by this coroutine. On
timeout, error or cancellation the child is killed and waited for, up to
REAP_TIMEOUT_SECONDS, before control returns, so makemkvcon normally starts
with nothing else reading the drive; a child wedged in drive I/O past that
bound is abandoned with an error log. The child runs as an asyncio subprocess;
the temp dir and the small playlist files are handled synchronously. Never
raises on a failed or missing read; the outcome is a short reason string.
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path

from arm_ripper.scan import udf_image

logger = logging.getLogger("arm_ripper.scan.playlist_extract")

REAP_TIMEOUT_SECONDS = 10.0

OK = "ok"
TIMEOUT = "timeout"
UNAVAILABLE = "no-7z"
FAILED = "spawn-failed"
READ_ERROR = "read-error"

# 7-Zip exits 0 when it is done and 1 when it finished with warnings; anything
# else (2 and up, or a signal) is a read it gave up on, with `dest` incomplete.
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


async def extract_mpls(source: str, dest: Path, timeout: float) -> str:
    """Extract the playlists of `source` into `dest`; one of OK, TIMEOUT, UNAVAILABLE, FAILED, READ_ERROR.

    OK means 7-Zip finished, so `dest` holds every playlist the source has: a
    disc with no BDMV extracts nothing and `dest` stays empty. READ_ERROR means
    it stopped on an error (a source it cannot open, a read error partway), so
    whatever is in `dest` is not the whole list.
    """
    exe = udf_image.executable()
    if exe is None:
        return UNAVAILABLE
    # -ssc- matches the pattern case-insensitively: a disc may store 00001.MPLS.
    args = ["x", f"-o{dest}", "-y", "-bd", "-ssc-", "--", source, "BDMV/PLAYLIST/*.mpls"]
    try:
        proc = await asyncio.create_subprocess_exec(
            exe,
            *args,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
    except OSError as e:
        logger.debug("7z spawn failed for %s: %s", source, e)
        return FAILED
    try:
        await asyncio.wait_for(proc.wait(), timeout)
    except asyncio.TimeoutError:
        return TIMEOUT
    finally:
        await _reap(proc)
    if proc.returncode not in _FINISHED_EXIT_CODES:
        logger.debug("7z exited %s reading %s", proc.returncode, source)
        return READ_ERROR
    return OK
