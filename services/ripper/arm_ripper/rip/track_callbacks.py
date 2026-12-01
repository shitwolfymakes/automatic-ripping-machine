"""The callbacks a rip reports each track's lifecycle through, the byte-level detail a progress report can carry, and
the adapter that turns a byte count into a track's progress."""

import time
from collections.abc import Awaitable, Callable, Collection, Sequence
from typing import NotRequired, Protocol, TypedDict

from arm_common.schemas import TrackView
from arm_common.transfer_rate import RateWindow, eta_seconds

from arm_ripper.rip.result import RipResult

OnTrackStart = Callable[[TrackView], Awaitable[None]]
OnTrackDone = Callable[[TrackView, RipResult], Awaitable[None]]


class TransferStats(TypedDict):
    """Byte-level detail for a copy whose size is known (the full-disc dump)."""

    bytes_done: int
    bytes_total: int | None
    rate_bps: float | None
    # "verifying" while the ripped files are hashed after makemkvcon exits.
    phase: NotRequired[str]


class TrackTransfer(TypedDict):
    """The active track's own figures, reported next to the disc-wide fraction. The byte, rate and ETA keys are left
    out when the track's size is not known in advance."""

    track_fraction: float
    track_bytes_done: NotRequired[int]
    track_bytes_total: NotRequired[int]
    track_rate_bps: NotRequired[float]
    track_eta_seconds: NotRequired[int | None]


class OnTrackProgress(Protocol):
    def __call__(
        self,
        track: TrackView,
        fraction: float,
        stats: TransferStats | None = None,
        track_transfer: TrackTransfer | None = None,
        /,
    ) -> Awaitable[None]: ...


class TrackTransferMeter:
    """Turns the active track's fraction into its `TrackTransfer`, with the speed and ETA of a window that starts over
    whenever a different track becomes active or its byte count goes backwards, so no speed carries from one track to
    the next and a rate is never negative."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._track_id: str | None = None
        self._window: RateWindow | None = None
        self._last_done = 0

    def measure(self, track_id: str, fraction: float, bytes_total: int | None) -> TrackTransfer:
        """The figures for `track_id` at `fraction` of `bytes_total` (None or 0 when the size is unknown)."""
        if track_id != self._track_id:
            self._track_id = track_id
            self._window = None
            self._last_done = 0
        if not bytes_total:
            return {"track_fraction": fraction}
        done = min(round(fraction * bytes_total), bytes_total)
        now = self._clock()
        if done < self._last_done:
            self._window = None
        self._last_done = done
        if self._window is None:
            self._window = RateWindow(now, done)
            rate = 0.0
        else:
            rate = self._window.add(now, done)
        return {
            "track_fraction": fraction,
            "track_bytes_done": done,
            "track_bytes_total": bytes_total,
            "track_rate_bps": rate,
            "track_eta_seconds": eta_seconds(done, bytes_total, rate),
        }


def active_index(keys: Sequence[int], finished: Collection[int]) -> int:
    """The key of the track a whole-disc rip is on: the first of `keys`, in rip order, not in `finished`, or the last
    once all are. `keys` must not be empty."""
    return next((key for key in keys if key not in finished), keys[-1])


# (bytes copied so far, total bytes or None when the size is not known in advance)
OnByteProgress = Callable[[int, int | None], Awaitable[None]]


def track_byte_progress(
    current_track: Callable[[], TrackView], on_track_progress: OnTrackProgress | None
) -> OnByteProgress:
    """An OnByteProgress that reports each byte count as the progress of the track `current_track()` names at that
    moment, with the average rate since this call.

    The fraction is the share of the total copied, or 0 when the total is unknown. Does nothing without a listener.
    """
    started = time.monotonic()

    async def report(done: int, total: int | None) -> None:
        if on_track_progress is None:
            return
        elapsed = time.monotonic() - started
        stats: TransferStats = {
            "bytes_done": done,
            "bytes_total": total,
            "rate_bps": done / elapsed if elapsed > 0 else None,
        }
        await on_track_progress(current_track(), min(done / total, 1.0) if total else 0.0, stats)

    return report
