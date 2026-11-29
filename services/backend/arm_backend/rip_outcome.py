"""A rip's outcome counted over the tracks it is for: every track the selection did not exclude."""

from collections.abc import Sequence

from arm_common import Track, TrackStatus


def kept_tracks(tracks: Sequence[Track]) -> list[Track]:
    """The tracks the rip is for: every track the selection did not exclude."""
    return [t for t in tracks if not t.excluded]


def rip_outcome_counts(tracks: Sequence[Track]) -> tuple[int, int, int]:
    """Done, failed and total among the kept tracks: an excluded title is ripped
    and kept on disk, but it neither makes the rip partial nor counts toward it.
    A title cancelled mid-rip is excluded too, so it is neither a rip nor a failure."""
    kept = kept_tracks(tracks)
    done = sum(1 for t in kept if t.status == TrackStatus.DONE)
    failed = sum(1 for t in kept if t.status == TrackStatus.FAILED)
    return done, failed, len(kept)


def every_title_cancelled(tracks: Sequence[Track]) -> bool:
    """Whether the operator cancelled every title the rip was for (D95): a cancelled title leaves the kept tracks,
    so none is left and at least one was cancelled."""
    return not kept_tracks(tracks) and any(t.status == TrackStatus.CANCELLED for t in tracks)
