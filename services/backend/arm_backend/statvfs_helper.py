"""Child side of the disk-usage helper: answers statvfs requests over stdio.

Run as ``python -m arm_backend.statvfs_helper``. Each stdin line is a
JSON-encoded path; each reply is one stdout line of JSON, either the usage
``{"total", "used", "free", "percent"}`` or ``{"error": "..."}``. The process
exits when stdin closes. ``arm_backend.statvfs_client`` runs and talks to it.
"""

from __future__ import annotations

import json
import os
import sys
from typing import TextIO


def probe(path: str) -> dict[str, float]:
    """Return the usage of the filesystem holding *path*."""
    s = os.statvfs(path)
    total = s.f_frsize * s.f_blocks
    free = s.f_frsize * s.f_bavail
    used = total - (s.f_frsize * s.f_bfree)
    pct = round(used / total * 100, 1) if total else 0.0
    return {"total": total, "free": free, "used": used, "percent": pct}


def answer(line: str) -> dict[str, object]:
    """Reply to one request line: the probe of its path, or the error."""
    try:
        path = json.loads(line)
        if not isinstance(path, str):
            raise TypeError(f"path must be a string, got {type(path).__name__}")
        return dict(probe(path))
    except (OSError, ValueError, TypeError) as exc:
        return {"error": str(exc)}


def serve(requests: TextIO, replies: TextIO) -> None:
    """Answer each request line with one flushed reply line until *requests* ends."""
    for line in requests:
        replies.write(json.dumps(answer(line)) + "\n")
        replies.flush()


if __name__ == "__main__":
    serve(sys.stdin, sys.stdout)
