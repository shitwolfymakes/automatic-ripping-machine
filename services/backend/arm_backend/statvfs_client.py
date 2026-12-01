"""Parent side of the disk-usage helper: one long-lived statvfs process.

statvfs() blocks indefinitely on an NFS mount in kernel D-state, so it runs in
a separate process that a hung call cannot take down with the backend. The
process is started once and reused: spawning a child per probe is not safe
here, because a spawn waits for the child's exec to close every inherited
file, and closing an NFS file with dirty pages flushes them first (a minute
or more while a staging copy is writing).

A query that gets no reply within the timeout raises TimeoutError; the hung
helper is killed and a fresh one started, so later queries are not wedged
behind it. Every method blocks, so callers on the event loop run them in an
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
from typing import IO

HELPER_ARGV = [sys.executable, "-m", "arm_backend.statvfs_helper"]


class StatvfsHelper:
    """Runs the statvfs helper process and asks it for the usage of a path."""

    def __init__(self, timeout: float, argv: list[str] | None = None) -> None:
        self._timeout = timeout
        self._argv = argv or HELPER_ARGV
        self._proc: subprocess.Popen[bytes] | None = None
        self._lock = threading.Lock()
        self._stopped = False

    def start(self) -> None:
        """Start the helper process unless it is already running."""
        with self._lock:
            self._stopped = False
            self._running()

    def stop(self) -> None:
        """Kill the helper; queries return None until the next start().

        Never waits behind a hung query: killing the process ends that query's
        read with EOF, and the query then releases the helper's pipes itself.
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

    def query(self, path: str) -> dict[str, float] | None:
        """Return the usage of *path*, or None if the helper cannot stat it or is stopped.

        Raises TimeoutError when no reply arrives in time (the helper is then
        replaced) and ConnectionError when the helper has exited or sent a
        malformed reply (it is then restarted on the next query).
        """
        with self._lock:
            if self._stopped:
                return None
            proc = self._running()
            try:
                return self._ask(proc, path)
            except TimeoutError:
                self._discard()
                if not self._stopped:
                    self._running()
                raise
            except ConnectionError:
                self._discard()
                raise

    def _running(self) -> subprocess.Popen[bytes]:
        if self._proc is None or self._proc.poll() is not None:
            self._proc = subprocess.Popen(self._argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        return self._proc

    def _ask(self, proc: subprocess.Popen[bytes], path: str) -> dict[str, float] | None:
        requests, replies = _pipes(proc)
        requests.write(json.dumps(path).encode() + b"\n")
        requests.flush()
        line = _read_line(replies.fileno(), self._timeout)
        try:
            reply = json.loads(line)
        except ValueError as exc:
            raise ConnectionError(f"statvfs helper sent a malformed reply: {line!r}") from exc
        return None if "error" in reply else reply

    def _discard(self) -> None:
        """Kill the helper and close the pipes to it; the caller holds the lock."""
        proc, self._proc = self._proc, None
        if proc is None:
            return
        proc.kill()
        # Close our pipe ends without waiting: a helper stuck in D-state dies
        # only once its statvfs returns, and subprocess reaps it after that.
        for pipe in _pipes(proc):
            with contextlib.suppress(OSError):
                pipe.close()


def _pipes(proc: subprocess.Popen[bytes]) -> tuple[IO[bytes], IO[bytes]]:
    """Return the helper's (stdin, stdout) pipes."""
    assert proc.stdin is not None and proc.stdout is not None  # started with both piped
    return proc.stdin, proc.stdout


def _read_line(fd: int, timeout: float) -> bytes:
    """Read one newline-terminated line from *fd* within *timeout* seconds.

    Reads the raw fd so select() sees every byte the helper has written.
    """
    deadline = time.monotonic() + timeout
    line = b""
    while not line.endswith(b"\n"):
        remaining = deadline - time.monotonic()
        if remaining <= 0 or not select.select([fd], [], [], remaining)[0]:
            raise TimeoutError(f"statvfs helper gave no reply within {timeout}s")
        chunk = os.read(fd, 4096)
        if not chunk:
            raise ConnectionError("statvfs helper exited")
        line += chunk
    return line
