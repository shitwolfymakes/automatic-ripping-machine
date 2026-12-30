"""`output_category`: the role wins; with none, a film's short title is an extra and anything else the feature,
the longest title of a disc with nothing feature length included. A plain `TrackView` carries no category."""

from __future__ import annotations

import pytest

from arm_backend.output_category import longest_title_seconds, output_category
from arm_common import MediaType, Track, TrackKind
from arm_common.enums import TitleClass, TrackRole, TrackStatus
from arm_common.schemas import TrackView
from arm_common.title_classes import MAIN_FEATURE_MIN_SECONDS

_SHORT = MAIN_FEATURE_MIN_SECONDS - 1


def _track(
    role: TrackRole | None = None,
    seconds: int | None = None,
    cls: TitleClass | None = None,
    expected: int | None = None,
    kind: TrackKind = TrackKind.VIDEO_TITLE,
) -> Track:
    return Track(
        id="trk",
        job_id="job",
        kind=kind,
        index=0,
        source_ref="0",
        role=role,
        duration_seconds=seconds,
        expected_duration_seconds=expected,
        title_class=cls,
    )


@pytest.mark.parametrize(
    ("track", "media_type", "expected"),
    [
        (_track(TrackRole.TRAILER, 7200), MediaType.MOVIE, TrackRole.TRAILER),
        (_track(TrackRole.MAIN, 60), MediaType.MOVIE, TrackRole.MAIN),
        (_track(TrackRole.FEATURETTE, 60), MediaType.TV, TrackRole.FEATURETTE),
        (_track(TrackRole.EPISODE, 60), MediaType.MOVIE, TrackRole.EPISODE),
        (_track(None, _SHORT), MediaType.MOVIE, TrackRole.EXTRA),
        (_track(None, MAIN_FEATURE_MIN_SECONDS), MediaType.MOVIE, TrackRole.MAIN),
        (_track(None, 7200), MediaType.MOVIE, TrackRole.MAIN),
        (_track(None, None, expected=_SHORT), MediaType.MOVIE, TrackRole.EXTRA),
        (_track(None, None), MediaType.MOVIE, TrackRole.MAIN),
        (_track(None, None), None, TrackRole.MAIN),
        (_track(None, _SHORT, TitleClass.PRIMARY), MediaType.MOVIE, TrackRole.EXTRA),
        (_track(None, _SHORT, TitleClass.DECOY), MediaType.MOVIE, TrackRole.EXTRA),
        (_track(None, _SHORT, TitleClass.EDITION), MediaType.MOVIE, TrackRole.MAIN),
        (_track(None, _SHORT, TitleClass.SUBSET), MediaType.MOVIE, TrackRole.MAIN),
        (_track(None, _SHORT, TitleClass.VARIANT), MediaType.MOVIE, TrackRole.MAIN),
        (_track(None, _SHORT, TitleClass.ANGLE), MediaType.MOVIE, TrackRole.MAIN),
        (_track(None, _SHORT, TitleClass.VIEW), MediaType.MOVIE, TrackRole.MAIN),
        (_track(None, _SHORT), MediaType.TV, TrackRole.EPISODE),
        (_track(None, None), MediaType.TV, TrackRole.EPISODE),
    ],
)
def test_output_category_precedence(track: Track, media_type: MediaType | None, expected: TrackRole) -> None:
    assert output_category(track, media_type) is expected


@pytest.mark.parametrize(
    ("track", "longest", "expected"),
    [
        # Nothing on the disc is feature length: the longest title is the feature the picker selects.
        (_track(None, _SHORT), _SHORT, TrackRole.MAIN),
        (_track(None, _SHORT - 1), _SHORT, TrackRole.EXTRA),
        # A feature-length title exists: a short one is an extra.
        (_track(None, _SHORT), MAIN_FEATURE_MIN_SECONDS, TrackRole.EXTRA),
        (_track(None, _SHORT), 7200, TrackRole.EXTRA),
        # Nothing known about the disc: as before.
        (_track(None, _SHORT), None, TrackRole.EXTRA),
        # A version is the feature whatever the disc's longest.
        (_track(None, _SHORT - 1, TitleClass.ANGLE), _SHORT, TrackRole.MAIN),
    ],
)
def test_a_short_title_is_the_feature_when_nothing_on_the_disc_is_feature_length(
    track: Track, longest: int | None, expected: TrackRole
) -> None:
    assert output_category(track, MediaType.MOVIE, longest_seconds=longest) is expected


def test_longest_title_seconds_is_the_longest_known_video_title() -> None:
    tracks = [
        _track(None, 1200),
        _track(None, None, expected=2400),
        _track(None, None),
        _track(None, 9000, kind=TrackKind.AUDIO_TRACK),
    ]
    assert longest_title_seconds(tracks) == 2400
    assert longest_title_seconds([_track(None, None)]) is None
    assert longest_title_seconds([]) is None


def test_a_plain_track_view_has_no_category() -> None:
    """Only the job detail view sets it; the list views and the ripper's views leave it None."""
    track = _track(TrackRole.MAIN, 7200)
    track.status = TrackStatus.DONE
    track.attempts = 0
    assert TrackView.model_validate(track).category is None
