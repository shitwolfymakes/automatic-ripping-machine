"""Blu-ray title classifier: decoys, duplicates, variants, editions."""

import json
import random
from pathlib import Path

import pytest

from arm_common import TitleClass
from arm_common.disc_titles import m2ts_clip_number
from arm_common.schemas import ScanTitle
from arm_common.title_classes import (
    ALTERNATE_CLASSES,
    FILLER_MAX_SECONDS,
    KEPT_CLASSES,
    MAIN_FEATURE_MIN_SECONDS,
    NOT_CONTENT_CLASSES,
    TitleVerdict,
    _best_base,
    _extra_clip_seconds,
    _playlist_covers_raw,
    classify_titles,
    pick_representative,
    promote,
)

FIXTURE = Path(__file__).parent / "fixtures" / "scan_titles" / "bd_decoy_playlists.json"
AVATAR = Path(__file__).parent / "fixtures" / "scan_titles" / "bd_avatar_ce_disc1.json"
FEATURE = 2 * 3600
HOUR_41 = 6072


def title(index, seconds, clips=None, source=None, playlist_name=None):
    return ScanTitle(
        index=index,
        duration_seconds=seconds,
        source_file=source if source is not None else f"{index:05d}.mpls",
        segment_count=len(clips) if clips else None,
        segment_map=clips,
        playlist_name=playlist_name,
    )


def classes(verdicts):
    return {i: (v.title_class, v.of_index) for i, v in verdicts.items()}


def decoy_titles():
    return [ScanTitle.model_validate(row) for row in json.loads(FIXTURE.read_text())]


def assert_decoy_outcome(verdicts):
    assert len(verdicts) == 309
    kept = {i for i, v in verdicts.items() if v.title_class in KEPT_CLASSES}
    assert kept == {0, 1, 3, 4, 5, 6, 7, 8, 9, 10}
    assert {verdicts[i].title_class for i in kept} == {TitleClass.PRIMARY}
    assert verdicts[2] == TitleVerdict(2, TitleClass.VARIANT, 0)
    others = [v for i, v in verdicts.items() if i not in kept and i != 2]
    assert len(others) == 298
    assert {(v.title_class, v.of_index) for v in others} == {(TitleClass.DECOY, 0)}
    unticked = [v for v in verdicts.values() if v.title_class not in KEPT_CLASSES]
    assert len(unticked) == 299
    assert {v.of_index for v in unticked} == {0}


def test_decoy_fixture_outcome():
    assert_decoy_outcome(classify_titles(decoy_titles()))


def test_decoy_fixture_without_playlist_name_keeps_lowest_index():
    titles = decoy_titles()
    titles[0] = titles[0].model_copy(update={"playlist_name": None})
    assert_decoy_outcome(classify_titles(titles))


def test_decoy_fixture_preferred_breaks_the_tie_without_playlist_name():
    titles = decoy_titles()
    titles[0] = titles[0].model_copy(update={"playlist_name": None})
    verdicts = classify_titles(titles, preferred=frozenset({11}))
    assert verdicts[11].title_class is TitleClass.PRIMARY
    assert verdicts[0] == TitleVerdict(0, TitleClass.DECOY, 11)
    assert verdicts[2] == TitleVerdict(2, TitleClass.VARIANT, 11)


def test_decoy_fixture_is_deterministic_under_shuffle():
    titles = decoy_titles()
    expected = classify_titles(titles)
    random.Random(7).shuffle(titles)
    assert classify_titles(titles) == expected


def test_empty_scan():
    assert classify_titles([]) == {}


def test_titles_without_segment_map_are_all_primary():
    titles = [title(0, FEATURE), title(1, FEATURE), title(2, 600, source="1")]
    verdicts = classify_titles(titles)
    assert {v.title_class for v in verdicts.values()} == {TitleClass.PRIMARY}
    assert {v.of_index for v in verdicts.values()} == {None}


def test_exact_duplicates_keep_the_lowest_index():
    titles = [title(5, FEATURE, [1, 2, 3]), title(2, FEATURE, [1, 2, 3])]
    verdicts = classify_titles(titles)
    assert classes(verdicts) == {
        2: (TitleClass.PRIMARY, None),
        5: (TitleClass.DUPLICATE, 2),
    }


# Last Crusade shape: a playlist, a longer one, the raw stream of the first.


def last_crusade(playlist_clips, raw_clips):
    return [
        title(0, 7611, playlist_clips, "00801.mpls"),
        title(1, 7980, [900, 901], "00802.mpls"),
        title(2, 7611, raw_clips, "00294.m2ts"),
        title(3, 7560, [902, 903], "00803.mpls"),
    ]


@pytest.mark.parametrize("playlist_clips", [[294], [293, 294]])
@pytest.mark.parametrize("raw_clips", [[294], None])
def test_raw_stream_duplicate(playlist_clips, raw_clips):
    verdicts = classify_titles(last_crusade(playlist_clips, raw_clips))
    assert classes(verdicts) == {
        0: (TitleClass.PRIMARY, None),
        1: (TitleClass.PRIMARY, None),
        2: (TitleClass.DUPLICATE, 0),
        3: (TitleClass.PRIMARY, None),
    }


def test_raw_stream_with_longer_playlist_within_window():
    verdicts = classify_titles([title(0, 7611 + 60, [293, 294], "00801.mpls"), title(1, 7611, None, "00294.m2ts")])
    assert verdicts[1] == TitleVerdict(1, TitleClass.DUPLICATE, 0)


def test_raw_stream_not_covered_stays_primary():
    cases = {
        "playlist too long": [title(0, 7611 + 181, [294]), title(1, 7611, None, "00294.m2ts")],
        "playlist shorter": [title(0, 7610, [294]), title(1, 7611, None, "00294.m2ts")],
        "clip not in playlist": [title(0, 7611, [295]), title(1, 7611, None, "00294.m2ts")],
        "no playlist": [title(0, 7611, None, "00294.m2ts"), title(1, 9, [1], "00295.m2ts")],
    }
    for name, titles in cases.items():
        assert classes(classify_titles(titles))[1][0] is TitleClass.PRIMARY, name


def test_raw_stream_picks_the_named_playlist():
    titles = [
        title(0, 7611, [294], "00801.mpls"),
        title(1, 7611, [294, 295], "00802.mpls", playlist_name="FPL_MainFeature"),
        title(2, 7611, None, "00294.m2ts"),
    ]
    verdicts = classify_titles(titles)
    assert verdicts[2] == TitleVerdict(2, TitleClass.DUPLICATE, 1)


def test_raw_stream_ignores_titles_already_duplicates():
    # t0 and t1 are equal; the raw stream points at the survivor only.
    titles = [
        title(0, 7611, [293, 294], "00801.mpls"),
        title(1, 7611, [293, 294], "00802.mpls"),
        title(2, 7611, None, "00294.m2ts"),
    ]
    verdicts = classify_titles(titles)
    assert verdicts[1] == TitleVerdict(1, TitleClass.DUPLICATE, 0)
    assert verdicts[2] == TitleVerdict(2, TitleClass.DUPLICATE, 0)


def test_copies_of_a_raw_stream_follow_it_to_the_playlist_that_covers_it():
    # Step 1 keeps the raw stream (TheDiscDB's main movie) over its twin playlist;
    # step 2 then makes the stream a copy of the longer playlist, and the twin
    # must point at that kept title too, not at the stream.
    titles = [
        title(0, 7611, [294], "00801.mpls"),
        title(1, 7611, [294], "00294.m2ts"),
        title(2, 7611, [293, 294], "00802.mpls"),
    ]
    verdicts = classify_titles(titles, preferred=frozenset({1}))
    assert verdicts[0] == TitleVerdict(0, TitleClass.DUPLICATE, 2)
    assert verdicts[1] == TitleVerdict(1, TitleClass.DUPLICATE, 2)
    assert verdicts[2] == TitleVerdict(2, TitleClass.PRIMARY, None)


def test_raw_stream_already_a_duplicate_is_left_alone():
    # The raw stream is a duplicate of the playlist with its runtime (step 1);
    # step 2 does not move it to the longer playlist that also covers it.
    titles = [
        title(0, 7711, [294], "00802.mpls"),
        title(1, 7611, [294], "00801.mpls"),
        title(2, 7611, [294], "00294.m2ts"),
    ]
    verdicts = classify_titles(titles)
    assert verdicts[2] == TitleVerdict(2, TitleClass.DUPLICATE, 1)
    assert verdicts[0] == TitleVerdict(0, TitleClass.PRIMARY, None)


def test_same_clips_with_different_runtimes_are_distinct_titles():
    # Episodes stored in one stream: the play-all and the three episodes list
    # the same clip, so only their runtimes tell them apart.
    titles = [title(0, 88 * 60, [1]), title(1, 22 * 60, [1]), title(2, 22 * 60 + 1, [1]), title(3, 22 * 60 + 100, [1])]
    verdicts = classify_titles(titles)
    assert classes(verdicts) == {
        0: (TitleClass.PRIMARY, None),
        1: (TitleClass.PRIMARY, None),
        2: (TitleClass.DUPLICATE, 1),
        3: (TitleClass.PRIMARY, None),
    }


def test_decoy_groups_split_by_runtime():
    titles = [title(0, 600, [1, 2, 3]), title(1, 600, [3, 2, 1]), title(2, 1200, [2, 1, 3])]
    verdicts = classify_titles(titles)
    assert classes(verdicts) == {
        0: (TitleClass.PRIMARY, None),
        1: (TitleClass.DECOY, 0),
        2: (TitleClass.PRIMARY, None),
    }


def test_decoy_demotion_repoints_the_copies_of_its_members():
    # The raw stream is a duplicate of t1 (step 2); t1 then turns out to be a
    # decoy of t0 (step 3), so the stream points at t0, the title that stays.
    titles = [
        title(0, 7611, [293, 294], "00801.mpls", playlist_name="FPL"),
        title(1, 7611, [294, 293], "00802.mpls"),
        title(2, 7611, None, "00294.m2ts"),
    ]
    verdicts = classify_titles(titles)
    assert verdicts[1] == TitleVerdict(1, TitleClass.DECOY, 0)
    assert verdicts[2] == TitleVerdict(2, TitleClass.DUPLICATE, 0)


def test_raw_stream_uses_clip_seconds_when_known():
    playlist = title(0, 9000, [293, 294], "00801.mpls")
    raw = title(1, 7611, None, "00294.m2ts")
    # Playlist is far longer than the window, but the clip is the raw's length.
    assert classify_titles([playlist, raw])[1].title_class is TitleClass.PRIMARY
    verdicts = classify_titles([playlist, raw], clip_seconds={294: 7610.0})
    assert verdicts[1] == TitleVerdict(1, TitleClass.DUPLICATE, 0)
    short = classify_titles([playlist, raw], clip_seconds={294: 7000.0})
    assert short[1].title_class is TitleClass.PRIMARY


def test_a_playlist_shorter_than_the_stream_does_not_cover_it():
    # The map holds the longest play of clip 294 on the disc (a playlist that
    # is not a title plays it whole); the recap that is a title plays 300 s.
    recap = title(0, 300, [294], "00010.mpls")
    raw = title(1, 7611, [294], "00294.m2ts")
    verdicts = classify_titles([recap, raw], clip_seconds={294: 7611.0})
    assert {i: v.title_class for i, v in verdicts.items()} == {0: TitleClass.PRIMARY, 1: TitleClass.PRIMARY}
    assert _playlist_covers_raw(title(0, 7609, [294], "00800.mpls"), raw, 294, {294: 7611.0})
    assert not _playlist_covers_raw(title(0, 7608, [294], "00800.mpls"), raw, 294, {294: 7611.0})


# Variants


@pytest.mark.parametrize("clip_seconds", [None, {9: 60.0}, {7: 1.0}])
def test_a_title_much_longer_than_its_base_is_kept_whatever_its_extra_clip(clip_seconds):
    base = title(0, 6000, [1, 2, 3])
    # 500 s longer with a 60 s extra clip: the cut plays more of a shared clip.
    cut = title(1, 6000 + 500, [1, 2, 3, 9])
    assert classify_titles([base, cut], clip_seconds=clip_seconds)[1].title_class in KEPT_CLASSES


def test_a_long_extra_clip_keeps_a_title_the_runtimes_call_a_variant():
    base = title(0, 6000, [1, 2, 3])
    disclaimer = title(1, 6000 + 60, [1, 2, 3, 9], playlist_name="Copy Disclaimer")
    variant = TitleVerdict(1, TitleClass.VARIANT, 0)
    assert classify_titles([base, disclaimer])[1] == variant
    assert classify_titles([base, disclaimer], clip_seconds={9: 180.0})[1] == variant
    # Unknown extra clip: the runtimes alone decide.
    assert classify_titles([base, disclaimer], clip_seconds={7: 1.0})[1] == variant
    # Another playlist plays clip 9 for longer than a short extra runs.
    assert classify_titles([base, disclaimer], clip_seconds={9: 181.0})[1].title_class in KEPT_CLASSES


def test_variant_limits():
    base = title(0, 6000, [1, 2, 3])
    cases = {
        "three extra clips": title(1, 6060, [1, 2, 3, 7, 8, 9]),
        "too much extra time": title(2, 6000 + 181, [1, 2, 3, 9]),
        "no extra time": title(3, 6000, [1, 2, 3, 9]),
        "not a superset": title(4, 6060, [1, 2, 9]),
        "same clip set": title(5, 6060, [3, 2, 1]),
    }
    for name, other in cases.items():
        verdicts = classify_titles([base, other])
        assert verdicts[other.index].title_class is not TitleClass.VARIANT, name


def test_variant_prefers_the_largest_clip_set_then_lowest_index():
    small = title(0, 5000, [1, 2])
    big = title(1, 5900, [1, 2, 3, 4])
    twin = title(2, 5900, [1, 2, 4, 3])  # decoy of big, never a base
    variant = title(3, 5960, [1, 2, 3, 4, 9])
    verdicts = classify_titles([small, big, twin, variant])
    assert verdicts[3] == TitleVerdict(3, TitleClass.VARIANT, 1)
    assert verdicts[2] == TitleVerdict(2, TitleClass.DECOY, 1)


def test_variant_ties_take_the_lowest_index():
    a = title(0, 5900, [1, 2, 3])
    b = title(1, 5900, [1, 2, 4])
    variant = title(2, 5960, [1, 2, 3, 4])
    assert classify_titles([a, b, variant])[2] == TitleVerdict(2, TitleClass.VARIANT, 0)


def test_variant_of_a_decoy_group_representative_repoints_its_decoys():
    base = title(0, 5000, [1, 2, 3])
    # Group of two: rep (index 1, named) is also a variant of base.
    rep = title(1, 5060, [1, 2, 3, 9], playlist_name="FPL_MainFeature")
    decoy = title(2, 5060, [9, 3, 2, 1])
    verdicts = classify_titles([base, rep, decoy])
    assert verdicts[1] == TitleVerdict(1, TitleClass.VARIANT, 0)
    assert verdicts[2] == TitleVerdict(2, TitleClass.DECOY, 0)


def test_variant_chain_is_measured_against_the_kept_base():
    outer = title(0, 5120, [1, 2, 3, 8, 9])
    middle = title(1, 5060, [1, 2, 3, 9])
    inner = title(2, 5000, [1, 2, 3])
    verdicts = classify_titles([outer, middle, inner])
    assert verdicts[0] == TitleVerdict(0, TitleClass.VARIANT, 2)
    assert verdicts[1] == TitleVerdict(1, TitleClass.VARIANT, 2)
    assert verdicts[2].title_class is TitleClass.PRIMARY


def shuffled_clips(clips, seed):
    shuffled = list(clips)
    random.Random(seed).shuffle(shuffled)
    return shuffled


def test_copy_of_a_title_later_made_a_decoy_points_at_the_kept_title():
    ordered = list(range(1, 21))
    shuffled = shuffled_clips(ordered, 11)
    verdicts = classify_titles([title(1, FEATURE, ordered), title(11, FEATURE, shuffled), title(72, FEATURE, shuffled)])
    assert verdicts[72] == TitleVerdict(72, TitleClass.DUPLICATE, 1)
    assert verdicts[11] == TitleVerdict(11, TitleClass.DECOY, 1)


def test_no_verdict_points_at_a_demoted_title():
    first = list(range(1, 21))
    second = list(range(21, 41))
    first_shuffled = shuffled_clips(first, 11)
    second_shuffled = shuffled_clips(second, 16)
    verdicts = classify_titles(
        [
            title(1, FEATURE, first),
            title(11, FEATURE, first_shuffled),
            title(16, HOUR_41, second_shuffled),
            title(72, FEATURE, first_shuffled),
            title(254, HOUR_41, second_shuffled),
            title(5, HOUR_41, second),
        ]
    )
    pointing = [v for v in verdicts.values() if v.of_index is not None]
    assert {v.index for v in pointing} >= {11, 16, 72, 254}
    for verdict in pointing:
        assert verdicts[verdict.of_index].title_class in KEPT_CLASSES


@pytest.mark.parametrize("indexes", [(0, 1, 2), (2, 1, 0)], ids=["shortest-first", "longest-first"])
def test_nested_cuts_are_variants_only_within_the_limits_whatever_their_numbering(indexes):
    # Each cut adds two clips and 170 s to the one before. The middle cut is a
    # variant of the shortest; the longest is 340 s and four clips past it, so
    # it is a cut of its own and not a variant reached through the middle one.
    shortest, middle, longest = indexes
    titles = [
        title(shortest, 7200, [1, 2, 3]),
        title(middle, 7370, [1, 2, 3, 4, 5]),
        title(longest, 7540, [1, 2, 3, 4, 5, 6, 7]),
    ]
    verdicts = classify_titles(titles)
    assert verdicts[middle] == TitleVerdict(middle, TitleClass.VARIANT, shortest)
    assert verdicts[shortest] == TitleVerdict(shortest, TitleClass.EDITION, None)
    assert verdicts[longest] == TitleVerdict(longest, TitleClass.EDITION, None)


# Editions


def test_two_editions():
    theatrical = title(0, 2 * 3600, list(range(1, 21)))
    extended = title(1, 2 * 3600 + 17 * 60, list(range(1, 21)) + [31, 32, 33, 34])
    verdicts = classify_titles([theatrical, extended])
    assert classes(verdicts) == {
        0: (TitleClass.EDITION, None),
        1: (TitleClass.EDITION, None),
    }


def test_editions_keep_their_decoys_out():
    theatrical = title(0, 2 * 3600, list(range(1, 21)))
    extended = title(1, 2 * 3600 + 17 * 60, list(range(1, 21)) + [31, 32, 33, 34])
    decoy = title(2, 2 * 3600, list(range(20, 0, -1)))
    verdicts = classify_titles([theatrical, extended, decoy])
    assert verdicts[2] == TitleVerdict(2, TitleClass.DECOY, 0)
    assert verdicts[0].title_class is TitleClass.EDITION
    assert verdicts[1].title_class is TitleClass.EDITION


def test_three_d_pair_within_three_minutes_stays_primary():
    left = title(0, FEATURE, list(range(1, 21)))
    right = title(1, FEATURE + 120, list(range(1, 15)) + [31, 32, 33, 34, 35, 36])
    verdicts = classify_titles([left, right])
    assert {v.title_class for v in verdicts.values()} == {TitleClass.PRIMARY}


def test_low_overlap_pair_stays_primary():
    one = title(0, FEATURE, list(range(1, 21)))
    two = title(1, FEATURE + 1200, list(range(15, 35)))
    verdicts = classify_titles([one, two])
    assert {v.title_class for v in verdicts.values()} == {TitleClass.PRIMARY}


def test_short_pair_is_not_feature_length():
    shorts = [title(0, 600, [1, 2, 3, 4]), title(1, 1500, [1, 2, 3, 5])]
    verdicts = classify_titles(shorts)
    assert {v.title_class for v in verdicts.values()} == {TitleClass.PRIMARY}


def test_feature_floor_is_a_share_of_the_longest_kept_title():
    # 50 min and 4 h overlap, but 50 min is under 60 % of 4 h.
    pair = [title(0, 3000, [1, 2, 3, 4]), title(1, 4 * 3600, [1, 2, 3, 4, 5, 6, 7, 8])]
    assert {v.title_class for v in classify_titles(pair).values()} == {TitleClass.PRIMARY}


def test_unstructured_features_never_pair_as_editions():
    # An unstructured feature-length title never joins an edition pair.
    verdicts = classify_titles([title(0, FEATURE), title(1, FEATURE + 1200)])
    assert {v.title_class for v in verdicts.values()} == {TitleClass.PRIMARY}


# Helpers


def test_pick_representative_rules():
    plain = title(3, 10, [1, 2])
    lower = title(1, 10, [2, 1])
    named = title(2, 10, [1, 3], playlist_name="FPL")
    other_named = title(4, 10, [3, 1], playlist_name="X")
    assert pick_representative([plain, lower], frozenset()) is lower
    # A playlist before a raw stream, whatever the index.
    raw = title(0, 10, [1], "00001.m2ts")
    assert pick_representative([raw, plain], frozenset()) is plain
    assert pick_representative([plain, named], frozenset({3})) is named
    assert pick_representative([plain, lower], frozenset({3})) is plain
    # Two names, no preference: lowest index.
    assert pick_representative([other_named, named], frozenset()) is named
    # Two names narrowed by preference.
    assert pick_representative([other_named, named], frozenset({4})) is other_named


def test_m2ts_clip_number():
    assert m2ts_clip_number("00294.m2ts") == 294
    assert m2ts_clip_number("00294.M2TS") == 294
    assert m2ts_clip_number("00294.mpls") is None
    assert m2ts_clip_number("title.m2ts") is None
    assert m2ts_clip_number("5") is None
    assert m2ts_clip_number(None) is None


def test_playlist_covers_raw_requires_an_mpls_source():
    raw = title(1, 100, None, "00294.m2ts")
    assert not _playlist_covers_raw(title(0, 100, [294], "00294.m2ts"), raw, 294, None)
    no_source = title(0, 100, [294]).model_copy(update={"source_file": None})
    assert not _playlist_covers_raw(no_source, raw, 294, None)
    assert _playlist_covers_raw(title(0, 100, [294], "00001.MPLS"), raw, 294, None)


def test_extra_clip_seconds_and_best_base_without_candidates():
    base = title(0, 100, [1])
    cand = title(1, 130, [1, 2, 3])
    assert _extra_clip_seconds(base, cand, None) is None
    assert _extra_clip_seconds(base, cand, {2: 12.5}) is None
    assert _extra_clip_seconds(base, cand, {1: 90.0, 2: 12.5, 3: 4.0}) == 16.5
    assert _best_base(cand, [], None) is None


def test_main_feature_threshold_is_forty_five_minutes():
    assert MAIN_FEATURE_MIN_SECONDS == 45 * 60


def test_one_clip_repeated_is_a_loop():
    verdicts = classify_titles([title(0, 3600, [7] + [8] * 500)])
    assert verdicts[0] == TitleVerdict(0, TitleClass.LOOP, None)


def test_a_film_that_plays_each_clip_once_is_not_a_loop():
    verdicts = classify_titles([title(1, FEATURE, list(range(1, 21)))])
    assert verdicts[1].title_class is TitleClass.PRIMARY


def test_a_clip_played_twice_is_not_a_loop():
    verdicts = classify_titles([title(1, 300, [8, 7, 8])])
    assert verdicts[1].title_class is TitleClass.PRIMARY


def test_a_feature_replaying_a_short_logo_clip_is_not_a_loop_when_the_clip_timings_are_known():
    feature = title(1, 6000, [7, 7, 7, 8])
    assert classify_titles([feature])[1].title_class is TitleClass.LOOP
    verdicts = classify_titles([feature], clip_seconds={7: 10.0, 8: 5970.0})
    assert verdicts[1].title_class is TitleClass.PRIMARY


def test_a_loop_of_short_timed_clips_is_a_loop():
    verdicts = classify_titles([title(0, 35, [7, 8, 8, 8])], clip_seconds={7: 5.0, 8: 10.0})
    assert verdicts[0] == TitleVerdict(0, TitleClass.LOOP, None)


def test_a_loop_is_no_kept_title_for_the_other_steps():
    loop = title(0, 3600, [7, 8, 8, 8])
    other = title(1, 3600, [7, 8, 8, 8], source="00001.mpls")
    verdicts = classify_titles([loop, other])
    assert {v.title_class for v in verdicts.values()} == {TitleClass.LOOP}


def test_unlisted_clip_inside_a_kept_title_is_a_repeat():
    titles = [title(132, FEATURE, [40, 41, 42, 43, 44]), title(222, 1200, [43])]
    verdicts = classify_titles(titles, unlisted={222})
    assert verdicts[222] == TitleVerdict(222, TitleClass.REPEAT, 132)
    assert verdicts[132].title_class is TitleClass.PRIMARY


def test_a_listed_clip_inside_a_kept_title_stays_kept():
    titles = [title(132, FEATURE, [40, 41, 42, 43, 44]), title(222, 1200, [43])]
    assert classify_titles(titles)[222].title_class is TitleClass.PRIMARY


def test_a_repeat_points_at_the_kept_title_with_most_clips():
    titles = [
        title(5, FEATURE, [40, 41, 42, 43, 44]),
        title(3, FEATURE + 900, [43, 50, 51, 52, 53, 54, 55]),
        title(9, 1200, [43]),
    ]
    verdicts = classify_titles(titles, unlisted={9})
    assert verdicts[9] == TitleVerdict(9, TitleClass.REPEAT, 3)


def test_an_unlisted_title_a_listed_title_points_at_stays_kept():
    # The film is not listed; its decoy is, and a listed longer cut plays all the film's clips. Demoting the
    # film would leave the listed decoy pointing at a repeat.
    film, decoy = title(1, FEATURE, [1, 2, 3, 4]), title(2, FEATURE, [4, 3, 2, 1])
    longer = title(9, FEATURE + 1000, [1, 2, 3, 4, 5, 6, 7, 8, 9])
    verdicts = classify_titles([film, decoy, longer], unlisted={1})
    assert verdicts[1].title_class in KEPT_CLASSES
    assert verdicts[2] == TitleVerdict(2, TitleClass.DECOY, 1)


def test_what_pointed_at_a_repeat_stays_with_it():
    # Neither the film nor its decoy is listed: the film is a repeat of the longer cut and its decoy stays its decoy.
    film, decoy = title(1, FEATURE, [1, 2, 3, 4]), title(2, FEATURE, [4, 3, 2, 1])
    longer = title(9, FEATURE + 1000, [1, 2, 3, 4, 5, 6, 7, 8, 9])
    verdicts = classify_titles([film, decoy, longer], unlisted={1, 2})
    assert verdicts[1] == TitleVerdict(1, TitleClass.REPEAT, 9)
    assert verdicts[2] == TitleVerdict(2, TitleClass.DECOY, 1)


def test_an_unlisted_title_with_clips_of_its_own_stays_kept():
    titles = [title(1, FEATURE, [1, 2, 3]), title(2, 1200, [3, 9])]
    assert classify_titles(titles, unlisted={2})[2].title_class is TitleClass.PRIMARY


def test_listed_episode_inside_a_play_all_stays_kept():
    titles = [
        title(0, 4500, [1, 2, 3]),
        title(1, 1500, [1]),
        title(2, 1500, [2]),
        title(3, 1500, [3]),
    ]
    verdicts = classify_titles(titles, unlisted=frozenset())
    assert [verdicts[i].title_class for i in (1, 2, 3)] == [TitleClass.PRIMARY] * 3


def test_unlisted_title_with_a_filler_clip_is_a_repeat():
    titles = [title(1, FEATURE, [1, 2, 3]), title(5, 616, [1, 2, 56])]
    verdicts = classify_titles(titles, unlisted={5}, clip_seconds={1: 600, 2: 13, 3: 6587, 56: 1.0})
    assert verdicts[5] == TitleVerdict(5, TitleClass.REPEAT, 1)


@pytest.mark.parametrize(
    ("seconds", "expected"),
    [(FILLER_MAX_SECONDS - 0.1, TitleClass.REPEAT), (FILLER_MAX_SECONDS, TitleClass.PRIMARY)],
)
def test_a_filler_clip_is_shorter_than_ten_seconds(seconds, expected):
    assert FILLER_MAX_SECONDS == 10
    titles = [title(1, FEATURE, [1, 2, 3]), title(5, 616, [1, 2, 56])]
    verdicts = classify_titles(titles, unlisted={5}, clip_seconds={1: 600, 2: 13, 3: 6587, 56: seconds})
    assert verdicts[5].title_class is expected


def test_unlisted_title_with_a_clip_of_real_length_of_its_own_stays_kept():
    titles = [title(1, FEATURE, [1, 2, 3]), title(5, 640, [1, 2, 60])]
    verdicts = classify_titles(titles, unlisted={5}, clip_seconds={1: 600, 2: 13, 3: 6587, 60: 25.0})
    assert verdicts[5].title_class is TitleClass.PRIMARY


def test_a_clip_of_unknown_length_is_not_filler():
    titles = [title(1, FEATURE, [1, 2, 3]), title(5, 616, [1, 2, 56])]
    verdicts = classify_titles(titles, unlisted={5}, clip_seconds={1: 600, 2: 13, 3: 6587})
    assert verdicts[5].title_class is TitleClass.PRIMARY


def test_an_unlisted_title_of_filler_alone_is_no_repeat():
    titles = [title(1, FEATURE, [1, 2, 3]), title(5, 4, [56])]
    verdicts = classify_titles(titles, unlisted={5}, clip_seconds={1: 600, 2: 13, 3: 6587, 56: 1.0})
    assert verdicts[5].title_class is not TitleClass.REPEAT


def test_an_unlisted_title_two_cuts_cover_between_them_is_a_repeat():
    titles = [title(1, FEATURE, [1, 2, 3]), title(2, FEATURE + 300, [1, 4, 3]), title(5, 900, [2, 4, 56])]
    verdicts = classify_titles(titles, unlisted={5}, clip_seconds={2: 400, 4: 450, 56: 1.0})
    assert verdicts[5].title_class is TitleClass.REPEAT


def test_an_unlisted_title_a_listed_title_is_a_version_of_is_no_repeat():
    # MakeMKV lists V (B plus a 60 s clip) and skips B; B's clips are all in the film, but V is B's variant.
    titles = [title(1, FEATURE, [1, 2, 3]), title(4, 900, [1, 2]), title(5, 960, [1, 2, 9])]
    verdicts = classify_titles(titles, unlisted={4}, clip_seconds={1: 400, 2: 500, 3: 6300, 9: 60})
    assert verdicts[5] == TitleVerdict(5, TitleClass.VARIANT, 4)
    assert verdicts[4].title_class is TitleClass.PRIMARY


def test_an_unlisted_title_with_unlisted_copies_is_still_a_repeat():
    titles = [title(1, FEATURE, [1, 2, 3]), title(4, 616, [1, 2, 56]), title(6, 616, [1, 2, 56])]
    verdicts = classify_titles(titles, unlisted={4, 6}, clip_seconds={1: 600, 2: 13, 3: 6587, 56: 1.0})
    assert verdicts[4] == TitleVerdict(4, TitleClass.REPEAT, 1)
    assert verdicts[6] == TitleVerdict(6, TitleClass.DUPLICATE, 4)


def test_a_listed_scene_with_a_filler_clip_stays_kept():
    titles = [title(1, FEATURE, [1, 2, 3]), title(5, 616, [1, 2, 56])]
    verdicts = classify_titles(titles, clip_seconds={1: 600, 2: 13, 3: 6587, 56: 1.0})
    assert verdicts[5].title_class is TitleClass.PRIMARY


def test_avatar_disc1_film_scenes_are_repeats():
    disc = json.loads(AVATAR.read_text())
    titles = [
        title(t["index"], t["duration_seconds"], t["segment_map"], source=t["source_file"]) for t in disc["titles"]
    ]
    clip_seconds = {int(clip): seconds for clip, seconds in disc["clip_seconds"].items()}
    verdicts = classify_titles(titles, unlisted=set(disc["scenes"]), clip_seconds=clip_seconds)
    assert {i: verdicts[i].title_class for i in disc["scenes"]} == dict.fromkeys(disc["scenes"], TitleClass.REPEAT)
    assert {verdicts[i].of_index for i in disc["scenes"]} <= set(disc["cuts"])
    assert {verdicts[i].title_class for i in disc["cuts"]} == {TitleClass.EDITION}


def test_not_content_classes_are_neither_kept_nor_alternates():
    assert NOT_CONTENT_CLASSES == {TitleClass.LOOP, TitleClass.REPEAT}
    assert not NOT_CONTENT_CLASSES & (KEPT_CLASSES | ALTERNATE_CLASSES)


def test_a_film_reusing_a_spacer_clip_is_not_a_loop():
    clips = [c for n in range(1, 21) for c in (n, 99)]
    verdicts = classify_titles([title(1, FEATURE, clips)])
    assert verdicts[1].title_class is TitleClass.PRIMARY


def test_a_play_all_reusing_an_opening_clip_is_not_a_loop():
    verdicts = classify_titles([title(1, 4500, [9, 1, 9, 2, 9, 3])])
    assert verdicts[1].title_class is not TitleClass.LOOP


_JOHN_WICK = {
    "00006.mpls": (TitleClass.PRIMARY, None),
    "00014.mpls": (TitleClass.DECOY, "00006.mpls"),
    "00456.mpls": (TitleClass.VARIANT, "00006.mpls"),
    "00276.mpls": (TitleClass.DUPLICATE, "00006.mpls"),
    "00812.mpls": (TitleClass.DUPLICATE, "00006.mpls"),
    "00900.mpls": (TitleClass.LOOP, None),
    "00901.mpls": (TitleClass.REPEAT, "00102.mpls"),
    "00902.mpls": (TitleClass.REPEAT, "00006.mpls"),
}


def test_promote_swaps_keeper_and_repoints():
    after = promote(_JOHN_WICK, "00014.mpls")
    assert after["00014.mpls"] == (TitleClass.PRIMARY, None)
    assert after["00006.mpls"] == (TitleClass.DECOY, "00014.mpls")
    assert after["00456.mpls"] == (TitleClass.VARIANT, "00014.mpls")
    assert after["00276.mpls"] == (TitleClass.DUPLICATE, "00014.mpls")
    assert after["00812.mpls"] == (TitleClass.DUPLICATE, "00014.mpls")
    assert after["00900.mpls"] == _JOHN_WICK["00900.mpls"]
    assert after["00901.mpls"] == _JOHN_WICK["00901.mpls"]
    assert after["00902.mpls"] == (TitleClass.REPEAT, "00014.mpls")  # a repeat of the old keeper follows it
    assert _JOHN_WICK["00014.mpls"] == (TitleClass.DECOY, "00006.mpls")


def test_promote_works_on_the_classifiers_indexes_too():
    by_index = {0: (TitleClass.PRIMARY, None), 1: (TitleClass.DECOY, 0), 2: (TitleClass.DUPLICATE, 0)}
    assert promote(by_index, 1) == {
        0: (TitleClass.DECOY, 1),
        1: (TitleClass.PRIMARY, None),
        2: (TitleClass.DUPLICATE, 1),
    }


def test_promote_leaves_a_kept_title_alone():
    assert promote(_JOHN_WICK, "00006.mpls") == _JOHN_WICK


def test_promote_ignores_an_unclassified_ref():
    assert promote(_JOHN_WICK, "00999.mpls") == _JOHN_WICK
