from __future__ import annotations

from dataclasses import replace

import pytest
from arm_common.enums import DiscType

from arm_backend.identify.profiles import EPISODE_HOLDS, PROFILES, IdentifyProfileId, candidate_profiles
from arm_backend.identify.work.features import FEATURES
from arm_backend.identify.work.score import check_profile_weights
from tests._identify_work import disc


def test_every_weight_has_feature():
    for profile in PROFILES.values():
        assert set(profile.weights) <= set(FEATURES)
    check_profile_weights(PROFILES.values())


def test_weight_without_feature_is_a_startup_error():
    tv = PROFILES[IdentifyProfileId.TV]
    broken = type(tv)(tv.id, tv.strategies, tv.placements, {**tv.weights, "mystery_fit": 1.0}, tv.thresholds)
    with pytest.raises(ValueError, match="mystery_fit"):
        check_profile_weights([broken])


def test_movie_and_tv_tables():
    movie, tv = PROFILES[IdentifyProfileId.MOVIE], PROFILES[IdentifyProfileId.TV]
    assert movie.strategies == tv.strategies == ("thediscdb", "fingerprint", "weighted_search")
    assert tv.placements == ("disc_map", "episode_runtime")
    assert movie.placements == ("disc_map", "feature_classes")
    assert dict(movie.weights) == {
        "title_fit": 45,
        "year_fit": 15,
        "runtime_fit": 20,
        "kind_fit": 10,
        "provider_agreement": 10,
    }
    assert dict(tv.weights) == {**movie.weights, "set_fit": 5}
    assert tv.thresholds == replace(movie.thresholds, accept=58)
    t = movie.thresholds
    assert (t.accept, t.margin, t.floor, t.title_min) == (65, 10, 40, 0.7)
    assert (t.shortlist_window, t.shortlist_max, t.auto_pick_margin, t.override_margin) == (25, 5, 10, 1.3)


def test_episode_hold_table():
    h = EPISODE_HOLDS
    assert (h.min_coverage, h.min_mean_confidence, h.near_tie_cost_ratio) == (0.5, 0.4, 0.1)
    assert (h.thin_win_ratio, h.thin_win_min_s, h.nominal_slot_s, h.coverage_stop) == (0.1, 30, 300, 0.8)


def test_music_tables():
    music = PROFILES[IdentifyProfileId.MUSIC]
    assert music.strategies == ("music_disc_id", "music_track_layout")
    assert music.placements == ("track_listing",)


@pytest.mark.parametrize(
    ("p_tv", "expected"),
    [
        (0.9, (IdentifyProfileId.TV,)),
        (0.75, (IdentifyProfileId.TV,)),
        (0.1, (IdentifyProfileId.MOVIE,)),
        (0.25, (IdentifyProfileId.MOVIE,)),
        (0.5, (IdentifyProfileId.TV, IdentifyProfileId.MOVIE)),
        (0.6, (IdentifyProfileId.TV, IdentifyProfileId.MOVIE)),
        (0.4, (IdentifyProfileId.MOVIE, IdentifyProfileId.TV)),
    ],
)
def test_candidate_profiles_bands(p_tv, expected):
    assert candidate_profiles(disc(p_tv=p_tv)) == expected
    assert candidate_profiles(disc(p_tv=p_tv, disc_type=DiscType.BLURAY)) == expected


def test_cd_is_music():
    assert candidate_profiles(disc(disc_type=DiscType.CD, p_tv=0.9)) == (IdentifyProfileId.MUSIC,)


@pytest.mark.parametrize("disc_type", [DiscType.DATA, DiscType.UNKNOWN])
def test_data_disc_has_none(disc_type):
    assert candidate_profiles(disc(disc_type=disc_type)) == ()
