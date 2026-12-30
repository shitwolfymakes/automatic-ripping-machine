"""The category a track's output belongs to: the film, an episode, or one kind of extra.

Computed on demand from the track and the job's media type, never stored. The naming code picks a template by
it; the job page shows it on each titled track row.
"""

from __future__ import annotations

from collections.abc import Iterable

from arm_common.enums import MediaType, TitleClass, TrackKind, TrackRole
from arm_common.models import Track
from arm_common.title_classes import ALTERNATE_CLASSES, MAIN_FEATURE_MIN_SECONDS

# The classes of a title that is another version of the film: its own cut (an edition), or an alternate of one (a
# shorter or longer cut, an angle, a 3D view). Such a title is the feature however short it is.
_VERSION_CLASSES = ALTERNATE_CLASSES | {TitleClass.EDITION}


def output_category(track: Track, media_type: MediaType | None, *, longest_seconds: int | None = None) -> TrackRole:
    """The effective category of `track` on a job of `media_type`; first rule that applies wins.

    1. The track's role, as identification settles it (operator over the disc map over the other placements).
    2. TV, no role: an episode.
    3. Otherwise (a film or an unknown type), no role: a title shorter than `MAIN_FEATURE_MIN_SECONDS` is a
       generic extra, unless it is a version of the film (see `_VERSION_CLASSES`) or it is the longest title of a
       disc on which none is that long (`longest_seconds`, from `longest_title_seconds`: the title the main-feature
       picker selects); anything else, or a title of unknown length, is the main feature.
    """
    if track.role is not None:
        return track.role
    if media_type is MediaType.TV:
        return TrackRole.EPISODE
    seconds = _seconds(track)
    if seconds and seconds < MAIN_FEATURE_MIN_SECONDS and not _feature_anyway(track, seconds, longest_seconds):
        return TrackRole.EXTRA
    return TrackRole.MAIN


def longest_title_seconds(tracks: Iterable[Track]) -> int | None:
    """The length of the longest video title among `tracks`; None when none has a known length."""
    lengths = [seconds for t in tracks if t.kind == TrackKind.VIDEO_TITLE and (seconds := _seconds(t))]
    return max(lengths) if lengths else None


def _seconds(track: Track) -> int | None:
    return track.duration_seconds or track.expected_duration_seconds


def _feature_anyway(track: Track, seconds: int, longest_seconds: int | None) -> bool:
    """Whether a short title is the feature all the same: a version of the film, or the longest title of a disc on
    which nothing is feature length, which is what the main-feature picker selects."""
    if track.title_class in _VERSION_CLASSES:
        return True
    return longest_seconds is not None and longest_seconds < MAIN_FEATURE_MIN_SECONDS and seconds == longest_seconds
