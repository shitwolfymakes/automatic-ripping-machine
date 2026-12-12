"""map_titles: structure titles <-> MakeMKV title numbers on the two reference discs."""

from __future__ import annotations

from arm_common.schemas import ScanTitle
from arm_common.title_map import TitleMap, map_titles


def _t(index: int, source: str, seconds: int, angle: int | None = None) -> ScanTitle:
    return ScanTitle(index=index, duration_seconds=seconds, source_file=source, angle=angle)


def test_3d_disc_maps_each_playlist_and_angle() -> None:
    ours = [
        _t(0, "00102.mpls", 287),
        _t(1, "00334.mpls", 9808, 1),
        _t(2, "00334.mpls", 9808, 2),
        _t(3, "00342.mpls", 9699),
    ]
    makemkv = [
        _t(0, "00102.mpls", 287),
        _t(1, "00334.mpls", 9807, 1),
        _t(2, "00334.mpls", 9807, 2),
        _t(3, "00342.mpls", 9698),
    ]
    assert map_titles(ours, makemkv, {}) == TitleMap(
        numbers={"00102.mpls": 0, "00334.mpls:1": 1, "00334.mpls:2": 2, "00342.mpls": 3},
        makemkv_only=[],
        unexposed=[],
    )


def test_uhd_raw_stream_titles_are_makemkv_only() -> None:
    ours = [_t(0, "00801.mpls", 7611), _t(1, "01167.mpls", 133)]
    makemkv = [
        _t(0, "00801.mpls", 7611),
        _t(1, "01167.mpls", 133),
        _t(2, "00294.m2ts", 7611),
        _t(3, "00580.m2ts", 126),
    ]
    result = map_titles(ours, makemkv, {})
    assert result.numbers == {"00801.mpls": 0, "01167.mpls": 1}
    assert result.makemkv_only == [2, 3]
    assert result.unexposed == []


def test_makemkv_title_without_an_angle_maps_to_angle_1() -> None:
    ours = [_t(0, "00334.mpls", 600, 1), _t(1, "00334.mpls", 600, 2)]
    makemkv = [_t(5, "00334.mpls", 600), _t(6, "00334.mpls", 600, 2)]
    assert map_titles(ours, makemkv, {}).numbers == {"00334.mpls:1": 5, "00334.mpls:2": 6}


def test_single_angle_ref_matches_a_makemkv_title_that_reports_angle_1() -> None:
    assert map_titles([_t(0, "00001.mpls", 600)], [_t(4, "00001.mpls", 600, 1)], {}).numbers == {"00001.mpls": 4}


def test_ref_makemkv_does_not_expose_is_reported() -> None:
    ours = [_t(0, "00001.mpls", 600), _t(1, "00002.mpls", 700)]
    result = map_titles(ours, [_t(0, "00001.mpls", 600)], {})
    assert result.numbers == {"00001.mpls": 0}
    assert result.unexposed == ["00002.mpls"]
    assert result.makemkv_only == []


def test_duration_disagreement_beyond_two_seconds_does_not_map() -> None:
    ours = [_t(0, "00001.mpls", 600)]
    result = map_titles(ours, [_t(3, "00001.mpls", 603)], {})
    assert result.numbers == {}
    assert result.makemkv_only == [3]
    assert result.unexposed == ["00001.mpls"]


def test_duration_within_two_seconds_maps() -> None:
    assert map_titles([_t(0, "00001.mpls", 600)], [_t(3, "00001.mpls", 602)], {}).numbers == {"00001.mpls": 3}


def test_source_name_case_is_ignored() -> None:
    assert map_titles([_t(0, "00001.mpls", 600)], [_t(2, "00001.MPLS", 600)], {}).numbers == {"00001.mpls": 2}


def test_makemkv_title_without_a_source_is_makemkv_only() -> None:
    result = map_titles([_t(0, "00001.mpls", 600)], [ScanTitle(index=7, duration_seconds=600)], {})
    assert result.makemkv_only == [7]
    assert result.unexposed == ["00001.mpls"]


def test_our_title_without_a_source_is_ignored() -> None:
    assert map_titles([ScanTitle(index=0, duration_seconds=600)], [], {}) == TitleMap({}, [], [])


def test_a_second_makemkv_title_for_the_same_ref_is_makemkv_only() -> None:
    result = map_titles([_t(0, "00001.mpls", 600)], [_t(1, "00001.mpls", 600), _t(2, "00001.mpls", 600)], {})
    assert result.numbers == {"00001.mpls": 1}
    assert result.makemkv_only == [2]


def _clip_title(index: int, source: str, seconds: int, clips: list[int] | None, angle: int | None = None) -> ScanTitle:
    return ScanTitle(
        index=index,
        duration_seconds=seconds,
        source_file=source,
        angle=angle,
        segment_count=len(clips or []),
        segment_map=clips,
    )


def test_a_single_clip_playlist_pairs_with_makemkvs_raw_stream_title_for_its_clip() -> None:
    """Friendship (2024): MakeMKV lists the 144 s trailer playlist 00058.mpls as its one clip, 00006.m2ts."""
    ours = [_clip_title(0, "00002.mpls", 6036, [1, 2, 3]), _clip_title(1, "00058.mpls", 144, [6])]
    makemkv = [_clip_title(0, "00002.mpls", 6036, [1, 2, 3]), _clip_title(1, "00006.m2ts", 143, [6])]
    assert map_titles(ours, makemkv, {}) == TitleMap(
        numbers={"00002.mpls": 0, "00058.mpls": 1}, makemkv_only=[], unexposed=[]
    )


def test_the_clip_pairing_ignores_the_case_of_the_source() -> None:
    ours = [_clip_title(0, "00058.mpls", 144, [6])]
    makemkv = [_clip_title(0, "00006.M2TS", 144, [6])]
    assert map_titles(ours, makemkv, {}).numbers == {"00058.mpls": 0}


def test_the_clip_pairing_needs_a_duration_within_tolerance() -> None:
    ours = [_clip_title(0, "00058.mpls", 144, [6])]
    makemkv = [_clip_title(0, "00006.m2ts", 147, [6])]
    result = map_titles(ours, makemkv, {})
    assert result.numbers == {}
    assert result.makemkv_only == [0]
    assert result.unexposed == ["00058.mpls"]


def test_a_multi_clip_playlist_with_unknown_clip_lengths_is_not_paired_with_a_raw_stream() -> None:
    ours = [_clip_title(0, "00058.mpls", 144, [6, 7])]
    makemkv = [_clip_title(0, "00006.m2ts", 144, [6])]
    result = map_titles(ours, makemkv, {})
    assert result.numbers == {}
    assert result.makemkv_only == [0]
    assert result.unexposed == ["00058.mpls"]


def test_the_clip_pairing_needs_the_same_clip_and_angle() -> None:
    ours = [_clip_title(0, "00058.mpls", 144, [6])]
    assert map_titles(ours, [_clip_title(0, "00007.m2ts", 144, [7])], {}).unexposed == ["00058.mpls"]
    assert map_titles(ours, [_clip_title(0, "00006.m2ts", 144, [6], angle=2)], {}).unexposed == ["00058.mpls"]


def test_an_exact_match_wins_over_the_clip_pairing_and_each_makemkv_title_is_used_once() -> None:
    ours = [_clip_title(0, "00058.mpls", 144, [6]), _clip_title(1, "00059.mpls", 144, [6])]
    makemkv = [_clip_title(0, "00006.m2ts", 144, [6]), _clip_title(1, "00058.mpls", 144, [6])]
    result = map_titles(ours, makemkv, {})
    assert result.numbers == {"00058.mpls": 1, "00059.mpls": 0}
    assert result.makemkv_only == []
    assert result.unexposed == []


def test_two_playlists_of_one_clip_share_a_single_raw_stream_title() -> None:
    ours = [_clip_title(0, "00058.mpls", 144, [6]), _clip_title(1, "00059.mpls", 144, [6])]
    makemkv = [_clip_title(0, "00006.m2ts", 144, [6])]
    result = map_titles(ours, makemkv, {})
    assert result.numbers == {"00058.mpls": 0}
    assert result.unexposed == ["00059.mpls"]


def test_a_copy_suffixed_title_that_left_out_filler_clips_maps_to_its_playlist() -> None:
    """Kolchak BD disc 1: MakeMKV lists 00004.mpls as `00004.mpls(1)`, clip 4 only, without the 11 s and 1 s clips."""
    ours = [_clip_title(0, "00004.mpls", 3091, [10, 4, 0])]
    makemkv = [_clip_title(4, "00004.mpls(1)", 3078, [4])]
    seconds = {10: 11.011, 4: 3078.58, 0: 1.001}
    assert map_titles(ours, makemkv, seconds) == TitleMap(numbers={"00004.mpls": 4}, makemkv_only=[], unexposed=[])


def test_a_title_that_left_out_a_clip_as_long_as_a_title_does_not_map() -> None:
    ours = [_clip_title(0, "00009.mpls", 6200, [8, 9])]
    makemkv = [_clip_title(0, "00009.mpls", 3093, [9])]
    assert map_titles(ours, makemkv, {8: 3071.0, 9: 3093.5}).unexposed == ["00009.mpls"]


def test_kept_clips_need_known_lengths_and_clips_the_playlist_plays() -> None:
    ours = [_clip_title(0, "00004.mpls", 3091, [10, 4, 0])]
    assert map_titles(ours, [_clip_title(0, "00004.mpls", 3078, [4])], {4: 3078.58}).numbers == {}
    assert map_titles(ours, [_clip_title(0, "00004.mpls", 3078, [5])], {10: 11.0, 4: 3078.0, 0: 1.0}).numbers == {}
    assert map_titles(ours, [_clip_title(0, "00004.mpls", 3078, None)], {10: 11.0, 4: 3078.0, 0: 1.0}).numbers == {}


def test_a_multi_clip_playlist_pairs_with_the_raw_stream_of_its_main_clip() -> None:
    """Kolchak BD disc 1: the 00008.mpls extra (clip 14, then a 1 s clip) is listed as `00014.m2ts`."""
    ours = [_clip_title(0, "00008.mpls", 544, [14, 0])]
    makemkv = [_clip_title(5, "00014.m2ts", 542, [14])]
    result = map_titles(ours, makemkv, {14: 542.75, 0: 1.001})
    assert result == TitleMap(numbers={"00008.mpls": 5}, makemkv_only=[], unexposed=[])


def test_a_raw_stream_of_a_clip_that_is_not_the_main_one_is_not_paired() -> None:
    ours = [_clip_title(0, "00008.mpls", 544, [14, 0])]
    result = map_titles(ours, [_clip_title(0, "00000.m2ts", 1, [0])], {14: 542.75, 0: 1.001})
    assert result.numbers == {}
    assert result.makemkv_only == [0]


def test_a_looped_clip_is_its_playlists_main_clip() -> None:
    ours = [_clip_title(0, "00003.mpls", 544, [3] * 11)]
    assert map_titles(ours, [_clip_title(2, "00003.m2ts", 544, [3])], {}).numbers == {"00003.mpls": 2}


def test_the_plain_title_wins_over_a_copy_listed_before_it() -> None:
    ours = [_clip_title(0, "00004.mpls", 3091, [10, 4, 0])]
    makemkv = [_clip_title(0, "00004.mpls(1)", 3078, [4]), _clip_title(1, "00004.mpls", 3091, [10, 4, 0])]
    seconds = {10: 11.0, 4: 3078.6, 0: 1.0}
    assert map_titles(ours, makemkv, seconds) == TitleMap(numbers={"00004.mpls": 1}, makemkv_only=[0], unexposed=[])


def test_a_raw_stream_goes_to_its_single_clip_playlist_before_one_that_drops_a_clip() -> None:
    ours = [_clip_title(0, "00010.mpls", 2700, [5, 6]), _clip_title(1, "00011.mpls", 2600, [5])]
    result = map_titles(ours, [_clip_title(0, "00005.m2ts", 2600, [5])], {5: 2600.0, 6: 100.0})
    assert result == TitleMap(numbers={"00011.mpls": 0}, makemkv_only=[], unexposed=["00010.mpls"])


def test_a_copy_suffixed_raw_stream_still_pairs() -> None:
    ours = [_clip_title(0, "00008.mpls", 544, [14, 0])]
    result = map_titles(ours, [_clip_title(3, "00014.m2ts(1)", 542, [14])], {14: 542.75, 0: 1.0})
    assert result.numbers == {"00008.mpls": 3}
