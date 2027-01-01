"""Why a kept Blu-ray title won its group, derived from the rows, the scan's clip sets and the job's claims."""

from arm_backend.identify.resolve.precedence import MANUAL
from arm_backend.job_views import DecoyPicks, decoy_groups, kept_reason, kept_reasons
from arm_backend.title_map_service import decoy_picks
from arm_common import DiscType, Track, TrackKind
from arm_common.enums import KeptBy, TitleClass
from arm_common.schemas import ScanResult, ScanTitle
from arm_common.title_classes import classify_titles
from tests.bd_structure_scans import OTHER_ANGLE, PICK, br3d_structure_scan

_FILM = (frozenset({1, 2, 3}), False)


def _picks(rows: list[Track]) -> DecoyPicks:
    """Every row plays the film's clips in 2D: each decoy is one of the title it points at."""
    return {row.source_ref: _FILM for row in rows}


def _t(
    index: int,
    cls: TitleClass,
    of: str | None = None,
    *,
    playlist: str | None = None,
    provenance: dict[str, str] | None = None,
) -> Track:
    return Track(
        id=f"trk_{index:026d}",
        job_id="job_00000000000000000000000001",
        kind=TrackKind.VIDEO_TITLE,
        index=index,
        source_ref=f"t{index}",
        title_class=cls,
        title_class_ref=of,
        playlist_name=playlist,
        identity_provenance=provenance,
    )


def _group(*, playlist: str | None = None, provenance: dict[str, str] | None = None) -> list[Track]:
    return [
        _t(1, TitleClass.PRIMARY, playlist=playlist, provenance=provenance),
        _t(2, TitleClass.DECOY, "t1"),
        _t(3, TitleClass.DUPLICATE, "t1"),
    ]


def test_kept_reason_first_listed() -> None:
    rows = _group()
    assert kept_reason(rows[0], decoy_groups(rows, _picks(rows)), frozenset()) == KeptBy.FIRST_LISTED


def test_kept_reason_playlist_name() -> None:
    rows = _group(playlist="00800.mpls")
    assert kept_reason(rows[0], decoy_groups(rows, _picks(rows)), frozenset({"t2"})) == KeptBy.PLAYLIST_NAME


def test_kept_reason_thediscdb() -> None:
    rows = _group()
    assert kept_reason(rows[0], decoy_groups(rows, _picks(rows)), frozenset({"t1"})) == KeptBy.THEDISCDB


def test_every_member_named_and_one_preferred_is_thediscdb() -> None:
    rows = _group(playlist="00800.mpls")
    rows[1].playlist_name = "00801.mpls"
    rows[2].playlist_name = "00802.mpls"
    assert kept_reason(rows[0], decoy_groups(rows, _picks(rows)), frozenset({"t1"})) == KeptBy.THEDISCDB


def test_every_member_named_and_none_preferred_is_first_listed() -> None:
    rows = _group(playlist="00800.mpls")
    rows[1].playlist_name = "00801.mpls"
    rows[2].playlist_name = "00802.mpls"
    assert kept_reason(rows[0], decoy_groups(rows, _picks(rows)), frozenset()) == KeptBy.FIRST_LISTED


def test_kept_reason_operator() -> None:
    rows = _group(playlist="00800.mpls", provenance={"title_class": MANUAL})
    assert kept_reason(rows[0], decoy_groups(rows, _picks(rows)), frozenset({"t1"})) == KeptBy.OPERATOR


def test_lone_kept_title_has_no_reason() -> None:
    rows = [_t(1, TitleClass.PRIMARY)]
    assert kept_reason(rows[0], decoy_groups(rows, _picks(rows)), frozenset()) is None


def test_discarded_row_has_no_reason() -> None:
    rows = _group()
    assert kept_reason(rows[1], decoy_groups(rows, _picks(rows)), frozenset()) is None


def test_kept_reasons_keyed_by_track_id() -> None:
    rows = _group()
    assert kept_reasons(rows, _picks(rows), frozenset()) == {rows[0].id: KeptBy.FIRST_LISTED}


def test_kept_title_with_only_a_variant_has_no_reason() -> None:
    rows = [_t(1, TitleClass.PRIMARY), _t(2, TitleClass.VARIANT, "t1")]
    assert kept_reason(rows[0], decoy_groups(rows, _picks(rows)), frozenset()) is None


def test_kept_title_with_only_alternates_has_no_reason() -> None:
    rows = [
        _t(1, TitleClass.PRIMARY),
        _t(2, TitleClass.ANGLE, "t1"),
        _t(3, TitleClass.SUBSET, "t1"),
        _t(4, TitleClass.VIEW, "t1"),
    ]
    assert kept_reasons(rows, _picks(rows), frozenset()) == {}


def test_extra_with_a_copy_and_a_repeat_has_no_reason() -> None:
    rows = [_t(1, TitleClass.PRIMARY), _t(2, TitleClass.DUPLICATE, "t1"), _t(3, TitleClass.REPEAT, "t1")]
    assert kept_reason(rows[0], decoy_groups(rows, _picks(rows)), frozenset()) is None


def test_group_is_the_kept_title_and_its_decoys() -> None:
    rows = [_t(1, TitleClass.PRIMARY), _t(2, TitleClass.DECOY, "t1")]
    assert kept_reason(rows[0], decoy_groups(rows, _picks(rows)), frozenset()) == KeptBy.FIRST_LISTED


def test_a_named_copy_does_not_take_the_playlist_name_reason() -> None:
    rows = _group(playlist="00800.mpls")
    rows[2].playlist_name = "00802.mpls"
    assert kept_reason(rows[0], decoy_groups(rows, _picks(rows)), frozenset()) == KeptBy.PLAYLIST_NAME


def test_a_decoy_that_followed_the_2d_twin_to_the_3d_film_gives_the_film_no_reason() -> None:
    rows = [_t(1, TitleClass.VIEW, "t2"), _t(2, TitleClass.PRIMARY), _t(3, TitleClass.DECOY, "t2")]
    picks = {"t1": _FILM, "t2": (_FILM[0], True), "t3": _FILM}
    assert kept_reasons(rows, picks, frozenset()) == {}


def test_a_decoy_that_followed_the_shorter_cut_to_the_longer_one_gives_it_no_reason() -> None:
    rows = [_t(1, TitleClass.SUBSET, "t3"), _t(2, TitleClass.DECOY, "t3"), _t(3, TitleClass.PRIMARY)]
    picks = {"t1": _FILM, "t2": _FILM, "t3": (frozenset({1, 2, 3, 4}), False)}
    assert kept_reasons(rows, picks, frozenset()) == {}


def test_the_group_leaves_out_a_decoy_that_followed_a_demoted_title() -> None:
    rows = [_t(1, TitleClass.PRIMARY), _t(2, TitleClass.DECOY, "t1"), _t(3, TitleClass.DECOY, "t1")]
    picks = {"t1": _FILM, "t2": _FILM, "t3": (frozenset({1, 2}), False)}
    assert decoy_groups(rows, picks) == {"t1": [rows[1]]}
    assert kept_reasons(rows, picks, frozenset()) == {rows[0].id: KeptBy.FIRST_LISTED}


def test_no_reason_without_the_scan_that_says_which_clips_a_title_plays() -> None:
    assert kept_reasons(_group(), {}, frozenset()) == {}


def test_a_decoy_pointing_at_a_title_the_scan_does_not_hold_is_in_no_group() -> None:
    rows = [_t(1, TitleClass.PRIMARY), _t(2, TitleClass.DECOY, "t1")]
    assert decoy_groups(rows, {"t2": _FILM}) == {}


def test_decoy_picks_keys_a_structure_scan_by_title_ref() -> None:
    picks = decoy_picks(br3d_structure_scan())
    assert picks[PICK] == (frozenset({364, 368}), True)
    assert picks[OTHER_ANGLE] == (frozenset({366, 368}), True)


def _classified(titles: list[ScanTitle], *, prefer_3d: bool | None = None) -> tuple[list[Track], DecoyPicks]:
    """The rows the classifier's verdicts give a MakeMKV scan of `titles`, and the scan's picks."""
    verdicts = classify_titles(titles, prefer_stereo_3d=prefer_3d)
    rows = [
        Track(
            id=f"trk_{t.index}",
            job_id="job_00000000000000000000000001",
            kind=TrackKind.VIDEO_TITLE,
            index=t.index,
            source_ref=str(t.index),
            title_class=verdicts[t.index].title_class,
            title_class_ref=None if verdicts[t.index].of_index is None else str(verdicts[t.index].of_index),
        )
        for t in titles
    ]
    return rows, decoy_picks(ScanResult(disc_type=DiscType.BLURAY, titles=titles))


def _title(
    index: int, clips: list[int], *, seconds: int = 7200, stereo_3d: bool = False, chapters: int = 20
) -> ScanTitle:
    return ScanTitle(
        index=index,
        duration_seconds=seconds,
        size_bytes=1,
        segment_map=clips,
        source_file=f"{index:05}.mpls",
        chapter_count=chapters,
        stereo_3d=stereo_3d,
    )


def test_the_classifier_s_own_pick_over_a_decoy_is_first_listed() -> None:
    rows, picks = _classified([_title(1, [1, 2, 3]), _title(2, [2, 1, 3])])
    assert kept_reasons(rows, picks, frozenset()) == {"trk_1": KeptBy.FIRST_LISTED}


def test_the_3d_film_a_session_keeps_has_no_reason_from_its_2d_twin_s_decoy() -> None:
    titles = [_title(1, [1, 2, 3]), _title(2, [1, 2, 3], stereo_3d=True), _title(3, [2, 1, 3])]
    rows, picks = _classified(titles, prefer_3d=True)
    assert [r.title_class for r in rows] == [TitleClass.VIEW, TitleClass.PRIMARY, TitleClass.DECOY]
    assert kept_reasons(rows, picks, frozenset()) == {}


def test_the_longer_cut_kept_has_no_reason_from_the_shorter_cut_s_decoy() -> None:
    titles = [
        _title(1, [1, 2, 3], chapters=1),
        _title(2, [2, 1, 3], chapters=1),
        _title(3, [1, 2, 3, 4], seconds=7230),
    ]
    rows, picks = _classified(titles)
    assert [r.title_class for r in rows] == [TitleClass.SUBSET, TitleClass.DECOY, TitleClass.PRIMARY]
    assert kept_reasons(rows, picks, frozenset()) == {}
