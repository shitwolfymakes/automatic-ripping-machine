"""Windowed transfer rate and ETA, shared by the stager and the ripper's per-track progress."""

from __future__ import annotations

from collections import deque

# Speed and ETA are averaged over this span so a pause between ticks doesn't blank them.
RATE_WINDOW_SECONDS = 10.0


def transfer_rate(delta_bytes: int, delta_seconds: float) -> float:
    """Bytes per second over an interval; 0 for an empty interval."""
    return delta_bytes / delta_seconds if delta_seconds > 0 else 0.0


def eta_seconds(done: int, total: int, rate: float) -> int | None:
    """Seconds left at `rate`; None when nothing is moving."""
    return int((total - done) / rate) if rate > 0 else None


class RateWindow:
    """Bytes per second over the recent `RATE_WINDOW_SECONDS` of (time, bytes done) samples."""

    def __init__(self, now: float, done: int) -> None:
        self._samples: deque[tuple[float, int]] = deque([(now, done)])

    def add(self, now: float, done: int) -> float:
        self._samples.append((now, done))
        while self._samples[0][0] < now - RATE_WINDOW_SECONDS:
            self._samples.popleft()
        start_time, start_done = self._samples[0]
        return transfer_rate(done - start_done, now - start_time)
