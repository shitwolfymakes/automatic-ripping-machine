"""`output_category`: the role wins; with none, a film's short title is an extra and anything else the feature,
the longest title of a disc with nothing feature length included, and a copy or version is what its kept title is.
A plain `TrackView` carries no category."""

from __future__ import annotations

import pytest

from arm_backend.output_category import DiscTitles, disc_titles, output_category
from arm_backend.track_selection import select_tracks_for_review
from arm_common import DiscType, MediaType, OutputMode, RipPreset, Track, TrackKind, TrackSelection
from arm_common.enums import TitleClass, TrackRole, TrackStatus
from arm_common.schemas import ScanResult, ScanTitle, TrackView
from arm_common.title_classes import MAIN_FEATURE_MIN_SECONDS

_SHORT = MAIN_FEATURE_MIN_SECONDS - 1


def _track(
    role: TrackRole | None = None,
    seconds: int | None = None,
    cls: TitleClass | None = None,
    expected: int | None = None,
    kind: TrackKind = TrackKind.VIDEO_TITLE,
    ref: str = "0",
    of: str | None = None,
) -> Track:
    return Track(
        id="trk",
        job_id="job",
        kind=kind,
        index=0,
        source_ref=ref,
        role=role,
        duration_seconds=seconds,
        expected_duration_seconds=expected,
        title_class=cls,
        title_class_ref=of,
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
    assert output_category(track, MediaType.MOVIE, disc=DiscTitles(longest, {})) is expected


def test_the_longest_title_of_a_disc_is_its_longest_known_video_title() -> None:
    tracks = [
        _track(None, 1200),
        _track(None, None, expected=2400),
        _track(None, None),
        _track(None, 9000, kind=TrackKind.AUDIO_TRACK),
    ]
    assert disc_titles(tracks).longest_seconds == 2400
    assert disc_titles([_track(None, None)]).longest_seconds is None
    assert disc_titles([]).longest_seconds is None


@pytest.mark.parametrize(
    "cls",
    [
        TitleClass.DUPLICATE,
        TitleClass.DECOY,
        TitleClass.VARIANT,
        TitleClass.ANGLE,
        TitleClass.SUBSET,
        TitleClass.VIEW,
        TitleClass.LOOP,
        TitleClass.REPEAT,
    ],
)
def test_the_longest_title_of_a_disc_is_one_the_picker_chooses_from(cls: TitleClass) -> None:
    """A copy, a version or a loop that outruns the film is not what the main-feature picker measures against."""
    film = _track(None, 2400, TitleClass.PRIMARY, ref="0")
    longer = _track(None, 2410, cls, ref="1", of="0")
    disc = disc_titles([film, longer, _track(None, 1200, TitleClass.EDITION, ref="2"), _track(None, 600, ref="3")])
    assert disc.longest_seconds == 2400
    assert output_category(film, MediaType.MOVIE, disc=disc) is TrackRole.MAIN


def test_a_disc_holds_its_video_titles_by_ref() -> None:
    film = _track(None, 7200, ref="0")
    song = _track(None, 200, kind=TrackKind.AUDIO_TRACK, ref="1")
    assert disc_titles([film, song]).by_ref == {"0": film}


@pytest.mark.parametrize(
    "cls",
    [
        TitleClass.DUPLICATE,
        TitleClass.DECOY,
        TitleClass.VARIANT,
        TitleClass.ANGLE,
        TitleClass.SUBSET,
        TitleClass.VIEW,
    ],
)
@pytest.mark.parametrize(
    ("kept", "expected"),
    [
        # The film: feature length, or the longest title of a disc with nothing that long.
        (_track(None, 7200, TitleClass.PRIMARY, ref="0"), TrackRole.MAIN),
        (_track(None, 2400, TitleClass.PRIMARY, ref="0"), TrackRole.MAIN),
        # A short extra with no role, and one TheDiscDB named.
        (_track(None, 300, TitleClass.PRIMARY, ref="0"), TrackRole.EXTRA),
        (_track(TrackRole.FEATURETTE, 300, TitleClass.PRIMARY, ref="0"), TrackRole.FEATURETTE),
    ],
)
def test_a_copy_or_version_is_what_its_kept_title_is(kept: Track, expected: TrackRole, cls: TitleClass) -> None:
    other = _track(None, 2400 if kept.duration_seconds == 300 else 300, TitleClass.PRIMARY, ref="9")
    copy = _track(None, (kept.duration_seconds or 0) + 10, cls, ref="1", of="0")
    disc = disc_titles([kept, other, copy])
    assert output_category(copy, MediaType.MOVIE, disc=disc) is expected


def test_a_copy_with_a_role_of_its_own_keeps_it() -> None:
    film = _track(None, 7200, TitleClass.PRIMARY, ref="0")
    copy = _track(TrackRole.TRAILER, 7200, TitleClass.DUPLICATE, ref="1", of="0")
    assert output_category(copy, MediaType.MOVIE, disc=disc_titles([film, copy])) is TrackRole.TRAILER


@pytest.mark.parametrize(
    ("track", "expected"),
    [
        # An alternate is a version of the film; a copy goes by its length.
        (_track(None, 300, TitleClass.VARIANT, ref="1", of="gone"), TrackRole.MAIN),
        (_track(None, 300, TitleClass.VARIANT, ref="1"), TrackRole.MAIN),
        (_track(None, 300, TitleClass.DUPLICATE, ref="1", of="gone"), TrackRole.EXTRA),
        # A loop or a repeat is no version of the title it points at.
        (_track(None, 300, TitleClass.REPEAT, ref="1", of="0"), TrackRole.EXTRA),
    ],
)
def test_a_title_whose_kept_title_is_not_on_the_disc_goes_by_its_own_class(track: Track, expected: TrackRole) -> None:
    disc = disc_titles([_track(None, 7200, TitleClass.PRIMARY, ref="0"), track])
    assert output_category(track, MediaType.MOVIE, disc=disc) is expected


_MAIN_FEATURE = RipPreset(
    id="r",
    name="t",
    media_type=MediaType.MOVIE,
    is_builtin=False,
    track_selection=TrackSelection.MAIN_FEATURE,
    output_mode=OutputMode.TRACKS,
)


def _title(index: int, seconds: int, clips: list[int]) -> ScanTitle:
    return ScanTitle(
        index=index,
        duration_seconds=seconds,
        chapter_count=10,
        source_file=f"{index:05d}.mpls",
        segment_count=len(clips),
        segment_map=clips,
    )


@pytest.mark.parametrize(
    "other",
    [
        _title(1, 2410, [1, 2, 3]),
        _title(1, 2401, [1, 2]),
        _title(1, 2600, [9] * 20),
        _title(1, 3600, [9] * 30),
    ],
    ids=["variant", "duplicate", "loop", "feature-length loop"],
)
def test_the_title_the_picker_ticks_on_a_disc_with_no_feature_length_film_is_the_film(other: ScanTitle) -> None:
    scan = ScanResult(disc_type=DiscType.BLURAY, titles=[_title(0, 2400, [1, 2]), other])
    rows = select_tracks_for_review("job", scan, _MAIN_FEATURE)
    assert not rows[0].excluded
    assert output_category(rows[0], MediaType.MOVIE, disc=disc_titles(rows)) is TrackRole.MAIN


def test_a_variant_of_a_featurette_is_no_film() -> None:
    scan = ScanResult(
        disc_type=DiscType.BLURAY, titles=[_title(0, 7200, [1, 2]), _title(1, 300, [7]), _title(2, 310, [7, 8])]
    )
    rows = select_tracks_for_review("job", scan, _MAIN_FEATURE)
    assert (rows[2].title_class, rows[2].title_class_ref) == (TitleClass.VARIANT, rows[1].source_ref)
    disc = disc_titles(rows)
    assert [output_category(t, MediaType.MOVIE, disc=disc) for t in rows] == [
        TrackRole.MAIN,
        TrackRole.EXTRA,
        TrackRole.EXTRA,
    ]


def test_a_plain_track_view_has_no_category() -> None:
    """Only the job detail view sets it; the list views and the ripper's views leave it None."""
    track = _track(TrackRole.MAIN, 7200)
    track.status = TrackStatus.DONE
    track.attempts = 0
    assert TrackView.model_validate(track).category is None
