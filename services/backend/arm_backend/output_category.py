"""The category a track's output belongs to: the film, an episode, or one kind of extra.

Computed on demand from the track and the job's media type, never stored. The naming code picks a template by
it; the API shows it on every track row.
"""

from __future__ import annotations

from arm_common.enums import MediaType, TitleClass, TrackRole
from arm_common.models import Track
from arm_common.title_classes import MAIN_FEATURE_MIN_SECONDS

# The classes of a title that is another version of the film: its own cut, a shorter or longer one, an angle,
# a 3D view. Such a title is the feature however short it is.
_VERSION_CLASSES = frozenset(
    {TitleClass.EDITION, TitleClass.VARIANT, TitleClass.SUBSET, TitleClass.ANGLE, TitleClass.VIEW}
)


def output_category(track: Track, media_type: MediaType | None) -> TrackRole:
    """The effective category of `track` on a job of `media_type`; first rule that applies wins.

    1. The track's role, as identification settles it (operator over the disc map over the other placements).
    2. TV, no role: an episode.
    3. Otherwise (a film or an unknown type), no role: a title shorter than `MAIN_FEATURE_MIN_SECONDS` is a
       generic extra, unless it is a version of the film (see `_VERSION_CLASSES`); anything else, or a title of
       unknown length, is the main feature.
    """
    if track.role is not None:
        return track.role
    if media_type is MediaType.TV:
        return TrackRole.EPISODE
    seconds = track.duration_seconds or track.expected_duration_seconds
    if seconds and seconds < MAIN_FEATURE_MIN_SECONDS and track.title_class not in _VERSION_CLASSES:
        return TrackRole.EXTRA
    return TrackRole.MAIN
