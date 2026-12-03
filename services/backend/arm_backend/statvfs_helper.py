"""Child side of the disk-usage helper: answers statvfs requests over stdio.

Run as ``python -m arm_backend.statvfs_helper <timeout>``. Each stdin line is
a JSON-encoded path; each reply is one stdout line of JSON, either the usage
``{"total", "used", "free", "percent", "dev"}`` or ``{"error": "..."}``. A statvfs
that takes longer than *timeout* seconds gets ``{"error": "timeout"}``, so the
helper always answers in time and is never killed for a hung NFS mount. The
process exits when stdin closes. ``arm_backend.statvfs_client`` runs and talks
to it.
"""

from __future__ import annotations

import json
import os
import sys
import threading
from typing import TextIO

TIMEOUT_REPLY: dict[str, object] = {"error": "timeout"}


def probe(path: str) -> dict[str, float]:
    """Return the usage of the filesystem holding *path*.

    The percent is df's Use%: ``used / (used + free)``. ARM runs unprivileged,
    so the blocks reserved for root are neither free nor counted as usable,
    and a disk with nothing left for ARM reads 100 %. ``dev`` is the path's
    ``st_dev``, so roots on the same filesystem can be shown as one.
    """
    s = os.statvfs(path)
    dev = os.stat(path).st_dev
    total = s.f_frsize * s.f_blocks
    free = s.f_frsize * s.f_bavail
    used = total - (s.f_frsize * s.f_bfree)
    usable = used + free
    pct = round(used / usable * 100, 1) if usable else 0.0
    return {"total": total, "free": free, "used": used, "percent": pct, "dev": dev}


def _probe_into(path: str, result: dict[str, dict[str, object]]) -> None:
    """Store the probe of *path*, or its error, in ``result["reply"]``."""
    try:
        result["reply"] = dict(probe(path))
    except (OSError, ValueError) as exc:  # ValueError: a path with a NUL byte
        result["reply"] = {"error": str(exc)}


class Prober:
    """Probes paths in daemon threads and stops waiting for one after *timeout* seconds.

    A probe that times out keeps its thread until statvfs returns; until then a
    new request for that path times out at once, so a hung mount holds at most
    one thread.
    """

    def __init__(self, timeout: float) -> None:
        self.timeout = timeout
        self._stuck: dict[str, threading.Thread] = {}

    def usage(self, path: str) -> dict[str, object]:
        """Return the usage of *path*, its error, or the timeout reply."""
        stuck = self._stuck.pop(path, None)
        if stuck is not None and stuck.is_alive():
            self._stuck[path] = stuck
            return dict(TIMEOUT_REPLY)
        result: dict[str, dict[str, object]] = {}
        thread = threading.Thread(target=_probe_into, args=(path, result), name=f"statvfs {path}", daemon=True)
        thread.start()
        thread.join(self.timeout)
        if thread.is_alive():
            self._stuck[path] = thread
            return dict(TIMEOUT_REPLY)
        return result["reply"]


def answer(line: str, prober: Prober) -> dict[str, object]:
    """Reply to one request line: the usage of its path, or the error."""
    try:
        path = json.loads(line)
    except ValueError as exc:
        return {"error": str(exc)}
    if not isinstance(path, str):
        return {"error": f"path must be a string, got {type(path).__name__}"}
    return prober.usage(path)


def serve(requests: TextIO, replies: TextIO, prober: Prober) -> None:
    """Answer each request line with one flushed reply line until *requests* ends."""
    for line in requests:
        replies.write(json.dumps(answer(line, prober)) + "\n")
        replies.flush()


if __name__ == "__main__":
    serve(sys.stdin, sys.stdout, Prober(timeout=float(sys.argv[1])))
