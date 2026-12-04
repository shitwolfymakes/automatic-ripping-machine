"""Parent side of the disk-usage helper: one long-lived statvfs process.

statvfs() blocks indefinitely on an NFS mount in kernel D-state, so it runs in
a separate process that a hung call cannot take down with the backend. The
process is started once and reused: spawning a child per probe is not safe
here, because a spawn waits for the child's exec to close every inherited
file, and closing an NFS file with dirty pages flushes them first (a minute
or more while a staging copy is writing).

The helper times each statvfs itself and replies with a timeout error when
one hangs, so it is never killed for a hung mount: killing it would mean
spawning a replacement, most likely while the mount is busy with the very
writes that make a spawn stall. Only a helper that exits, sends garbage or
misses the reply deadline (a safety net at twice the probe timeout) is
dropped, and ensure_running() starts its replacement at the next refresh
cycle. Every method blocks, so callers on the event loop run them in an
executor.
"""

from __future__ import annotations

import contextlib
import json
import os
import select
import subprocess
import sys
import threading
import time
from typing import IO, Any

from arm_backend.statvfs_helper import TIMEOUT_REPLY

HELPER_ARGV = [sys.executable, "-m", "arm_backend.statvfs_helper"]
# The reply deadline is this many probe timeouts: the helper answers within
# one, so missing it means the helper itself is wedged.
REPLY_DEADLINE_FACTOR = 2


class StatvfsHelper:
    """Runs the statvfs helper process and asks it for the usage of a path."""

    def __init__(self, timeout: float, argv: list[str] | None = None) -> None:
        self._timeout = timeout
        self._argv = argv or [*HELPER_ARGV, str(timeout)]
        self._proc: subprocess.Popen[bytes] | None = None
        self._killed: list[subprocess.Popen[bytes]] = []
        self._lock = threading.Lock()
        self._stopped = False

    def start(self) -> None:
        """Start the helper process unless it is already running."""
        with self._lock:
            self._stopped = False
            self._running()

    def stop(self) -> None:
        """Kill the helper; queries return None until the next start().

        Never waits behind a hung query: the query's read ends at EOF once the
        process dies, or at its reply deadline if the process is stuck in
        D-state and cannot die yet, and the query then releases the helper's
        pipes itself.
        """
        self._stopped = True
        proc = self._proc
        if proc is not None:
            proc.kill()
        if self._lock.acquire(blocking=False):
            try:
                self._discard()
            finally:
                self._lock.release()

    def ensure_running(self) -> None:
        """Start a replacement for a helper that was dropped or exited, unless stopped."""
        with self._lock:
            if not self._stopped:
                self._running()
            # stop() may have run during the spawn without taking the lock, so
            # check again and drop whatever helper is left.
            if self._stopped:
                self._discard()

    def query(self, path: str) -> dict[str, float] | None:
        """Return the usage of *path*, or None if the helper cannot stat it or is stopped.

        Raises TimeoutError when the statvfs hangs (the helper is kept) or the
        helper misses the reply deadline, and ConnectionError when the helper
        is not running, has exited or sent a malformed reply. In the last two
        cases and on a missed deadline the helper is dropped; it is never
        restarted here, only by ensure_running() or start().
        """
        with self._lock:
            self._reap()
            if self._stopped:
                return None
            if self._proc is None:
                raise ConnectionError("statvfs helper is not running; the next refresh cycle restarts it")
            try:
                reply = self._ask(self._proc, path)
            except OSError:  # TimeoutError (wedged helper), ConnectionError
                self._discard()
                raise
        return _usage(path, reply)

    def _running(self) -> subprocess.Popen[bytes]:
        if self._proc is None or self._proc.poll() is not None:
            # A spawn waits for the child's exec, which can take a minute during
            # an NFS write. Popen's os.posix_spawn path holds the GIL for that
            # wait, freezing the event loop although this runs in an executor;
            # start_new_session makes Popen take the fork_exec path instead,
            # which releases the GIL while it waits.
            self._proc = subprocess.Popen(
                self._argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, start_new_session=True
            )
        return self._proc

    def _ask(self, proc: subprocess.Popen[bytes], path: str) -> dict[str, Any]:
        requests, replies = _pipes(proc)
        requests.write(json.dumps(path).encode() + b"\n")
        requests.flush()
        line = _read_line(replies.fileno(), self._timeout * REPLY_DEADLINE_FACTOR)
        try:
            reply = json.loads(line)
        except ValueError as exc:
            raise ConnectionError(f"statvfs helper sent a malformed reply: {line!r}") from exc
        if not isinstance(reply, dict):
            raise ConnectionError(f"statvfs helper sent a malformed reply: {line!r}")
        return reply

    def _discard(self) -> None:
        """Kill the helper and close the pipes to it; the caller holds the lock."""
        proc, self._proc = self._proc, None
        if proc is None:
            return
        proc.kill()
        # Close our pipe ends without waiting: a helper stuck in D-state dies
        # only once its statvfs returns, so _reap() collects it later.
        self._killed.append(proc)
        for pipe in _pipes(proc):
            with contextlib.suppress(OSError):
                pipe.close()

    def _reap(self) -> None:
        """Collect the exit status of killed helpers that have died; the caller holds the lock."""
        self._killed = [proc for proc in self._killed if proc.poll() is None]


def _usage(path: str, reply: dict[str, Any]) -> dict[str, float] | None:
    """Return the usage in a helper reply, None for an error, or raise for a timeout."""
    if reply == TIMEOUT_REPLY:
        raise TimeoutError(f"statvfs of {path} did not return in time")
    return None if "error" in reply else reply


def _pipes(proc: subprocess.Popen[bytes]) -> tuple[IO[bytes], IO[bytes]]:
    """Return the helper's (stdin, stdout) pipes."""
    assert proc.stdin is not None and proc.stdout is not None  # started with both piped
    return proc.stdin, proc.stdout


def _read_line(fd: int, timeout: float) -> bytes:
    """Read one newline-terminated line from *fd* within *timeout* seconds.

    Reads the raw fd so poll() sees every byte the helper has written; poll()
    takes any fd number, where select() is limited to fds below 1024.
    """
    poller = select.poll()
    poller.register(fd, select.POLLIN)
    deadline = time.monotonic() + timeout
    line = b""
    while not line.endswith(b"\n"):
        remaining = deadline - time.monotonic()
        if remaining <= 0 or not poller.poll(remaining * 1000):
            raise TimeoutError(f"statvfs helper gave no reply within {timeout}s")
        chunk = os.read(fd, 4096)
        if not chunk:
            raise ConnectionError("statvfs helper exited")
        line += chunk
    return line
