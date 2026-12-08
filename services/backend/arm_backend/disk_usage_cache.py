"""Cached disk usage, refreshed through the long-lived statvfs helper process.

statvfs() blocks indefinitely on NFS mounts in kernel D-state. Refreshes ask
the helper process (arm_backend.statvfs_client), which gives up on a statvfs
after SUBPROCESS_TIMEOUT; the path then keeps its last reading. A helper that
dies is restarted at the start of the next refresh cycle. The endpoint reads
only the cache and never calls statvfs() directly.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable

from arm_backend.statvfs_client import StatvfsHelper

log = logging.getLogger("arm_backend")

# path -> {"total","used","free","percent","dev","ts"}
_cache: dict[str, dict[str, float]] = {}
_cache_lock = threading.Lock()

SUBPROCESS_TIMEOUT = 5  # seconds the helper waits for a statvfs before replying with a timeout
REFRESH_INTERVAL = 30  # seconds between background refreshes

_helper = StatvfsHelper(timeout=SUBPROCESS_TIMEOUT)


def start_helper() -> None:
    """Start the statvfs helper process. Blocks for the spawn; run it off the event loop."""
    _spawn_logged(_helper.start)


def ensure_helper() -> None:
    """Restart the statvfs helper if it died. Blocks for the spawn; run it off the event loop."""
    _spawn_logged(_helper.ensure_running)


def _spawn_logged(spawn: Callable[[], None]) -> None:
    """Run *spawn*; a failed spawn is logged, and the next refresh cycle tries again."""
    try:
        spawn()
    except OSError as exc:
        log.warning("could not start the statvfs helper (retrying next refresh cycle): %s", exc)


def stop_helper() -> None:
    """Stop the statvfs helper process."""
    _helper.stop()


def refresh_path(path: str) -> None:
    """Probe *path* through the helper and update the cache. Never raises.

    On a timeout or a dead helper the path keeps its last reading, whose
    ``ts`` shows how old it is.
    """
    try:
        data = _helper.query(path)
    except OSError as exc:  # TimeoutError, ConnectionError
        log.warning("disk usage probe failed for %s: %s", path, exc)
        return
    if data is None:
        return
    data["ts"] = time.time()
    with _cache_lock:
        _cache[path] = data


def get_disk_usage(path: str) -> dict[str, float] | None:
    """Return cached disk usage for *path*, or None on a cache miss.

    Never blocks on NFS — reads only the in-process cache and returns
    immediately. The DiskRefresher background task is the sole writer;
    callers must not assume a value is available before the first refresh
    cycle completes.
    """
    with _cache_lock:
        entry = _cache.get(path)
    if entry and "total" in entry:
        return {k: entry[k] for k in ("total", "used", "free", "percent", "dev")}
    return None


def get_device(path: str) -> int | None:
    """Return the cached st_dev of *path*, or None on a cache miss.

    Reads only the in-process cache, like `get_disk_usage`, so it never touches the mount.
    """
    with _cache_lock:
        entry = _cache.get(path)
    if entry and "dev" in entry:
        return int(entry["dev"])
    return None
