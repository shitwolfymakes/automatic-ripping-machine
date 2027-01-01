"""The category a track's output belongs to: the film, an episode, or one kind of extra.

Computed on demand from the track and the job's media type, never stored. The naming code picks a template by
it; the job page shows it on each titled track row.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from arm_common.enums import MediaType, TitleClass, TrackKind, TrackRole
from arm_common.models import Track
from arm_common.title_classes import ALTERNATE_CLASSES, KEPT_CLASSES, MAIN_FEATURE_MIN_SECONDS

# The classes of a title that is a copy or another version of a kept title (the same clips again, a cut with a
# short clip more or less, an angle, a 3D view): its output is what the kept title's is.
_SAME_TITLE_CLASSES = ALTERNATE_CLASSES | {TitleClass.DUPLICATE, TitleClass.DECOY}
# The classes of a title that is a version of the film however short it is: its own cut (an edition), or an
# alternate whose kept title is not among the titles at hand.
_VERSION_CLASSES = ALTERNATE_CLASSES | {TitleClass.EDITION}


@dataclass(frozen=True)
class DiscTitles:
    """What a title's category takes from the other titles of its disc (`disc_titles`)."""

    # The length of the longest title the main-feature picker chooses from; None when none has a known length.
    longest_seconds: int | None
    # Each video title by its `source_ref`, which is what a copy's or version's `title_class_ref` names.
    by_ref: Mapping[str, Track]


def disc_titles(tracks: Iterable[Track]) -> DiscTitles:
    """The disc `tracks` make up, for `output_category`. The longest title is taken over the ones the main-feature
    picker chooses from: a kept title, or one the classifier never saw. A copy, a version or a menu loop that runs
    longer than the film does not make the film an extra."""
    titles = [t for t in tracks if t.kind == TrackKind.VIDEO_TITLE]
    lengths = [s for t in titles if (t.title_class is None or t.title_class in KEPT_CLASSES) and (s := _seconds(t))]
    return DiscTitles(longest_seconds=max(lengths, default=None), by_ref={t.source_ref: t for t in titles})


def output_category(track: Track, media_type: MediaType | None, *, disc: DiscTitles | None = None) -> TrackRole:
    """The effective category of `track` on a job of `media_type`; first rule that applies wins.

    1. The track's role, as identification settles it (operator over the disc map over the other placements).
    2. TV, no role: an episode.
    3. A copy or another version of a kept title of `disc`: what that title is by rules 1 and 4, so a variant of
       a featurette is a featurette and a variant of the film is the film.
    4. Otherwise (a film or an unknown type), no role: a title shorter than `MAIN_FEATURE_MIN_SECONDS` is a
       generic extra, unless it is a version of the film (see `_VERSION_CLASSES`) or it is the longest title of a
       disc on which none is that long (the title the main-feature picker selects); anything else, or a title of
       unknown length, is the main feature.
    """
    if track.role is not None:
        return track.role
    if media_type is MediaType.TV:
        return TrackRole.EPISODE
    title = _kept_title(track, disc) or track
    if title.role is not None:
        return title.role
    return TrackRole.MAIN if _is_feature(title, disc) else TrackRole.EXTRA


def _seconds(track: Track) -> int | None:
    return track.duration_seconds or track.expected_duration_seconds


def _kept_title(track: Track, disc: DiscTitles | None) -> Track | None:
    """The kept title `track` is a copy or another version of; None when it is neither, or the title is not on
    `disc`."""
    if disc is None or track.title_class not in _SAME_TITLE_CLASSES or track.title_class_ref is None:
        return None
    return disc.by_ref.get(track.title_class_ref)


def _is_feature(title: Track, disc: DiscTitles | None) -> bool:
    """Whether a title with no role is the film: feature length or of unknown length, a version of the film
    (`_VERSION_CLASSES`), or the longest title of a disc on which nothing is feature length."""
    seconds = _seconds(title)
    if not seconds or seconds >= MAIN_FEATURE_MIN_SECONDS or title.title_class in _VERSION_CLASSES:
        return True
    return disc is not None and seconds == disc.longest_seconds
