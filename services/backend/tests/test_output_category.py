"""`output_category`: the role wins; with none, a film's short title is an extra and anything else the feature."""

from __future__ import annotations

import pytest

from arm_backend.output_category import output_category
from arm_common import MediaType, Track, TrackKind
from arm_common.enums import TitleClass, TrackRole
from arm_common.title_classes import MAIN_FEATURE_MIN_SECONDS

_SHORT = MAIN_FEATURE_MIN_SECONDS - 1


def _track(
    role: TrackRole | None = None,
    seconds: int | None = None,
    cls: TitleClass | None = None,
    expected: int | None = None,
) -> Track:
    return Track(
        id="trk",
        job_id="job",
        kind=TrackKind.VIDEO_TITLE,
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
