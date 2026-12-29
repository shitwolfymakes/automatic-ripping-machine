from __future__ import annotations

import pytest
from arm_common.schemas.job_metadata import IdentityFacts

from arm_backend.identify.profiles import PROFILES, IdentifyProfileId
from arm_backend.identify.work.features import (
    FEATURES,
    kind_fit,
    provider_agreement,
    runtime_factor,
    runtime_fit,
    set_fit,
    title_fit,
    year_fit,
)
from arm_backend.identify.work.score import score
from tests._identify_work import cand, disc, text

# --- title_fit --------------------------------------------------------------------------------------------------


def fit(label: str, candidate, source="volume_label") -> float:
    return title_fit(disc(text(label, source)), candidate).value


def test_prefix_label_full_coverage():
    found = title_fit(disc(text("KOLCHAK")), cand("Kolchak: The Night Stalker", kind="tv"))
    assert found.value >= 0.75
    assert found.name == "title_fit"
    assert "main title" in found.note


@pytest.mark.parametrize(
    ("label", "title", "low", "high"),
    [
        ("KOLCHAK", "Kolchak: The Night Stalker", 0.775, 0.775),
        ("ALIEN", "Alien: Covenant", 0.85, 0.85),
        ("ALIEN", "Alien - Covenant", 0.85, 0.85),
        ("ALIEN", "Alien Nation", 0.75, 0.75),
        ("ROCKY", "Rocky Horror Picture Show", 0.0, 0.65),
        ("UP", "Up in the Air", 0.0, 0.7),
        ("ALIEN", "Alien", 1.0, 1.0),
    ],
)
def test_prefix_credit_needs_a_subtitle(label, title, low, high):
    assert low - 1e-9 <= fit(label, cand(title)) <= high + 1e-9


def test_stopword_only_title_matches_itself():
    assert fit("THE", cand("The")) == 1.0
    assert fit("THE", cand("The Office")) == 0.0


def test_exact_title_is_full_fit():
    assert fit("THE_MATRIX", cand("The Matrix")) == 1.0


def test_leading_stopword_ignored():
    assert fit("OFFICE", cand("The Office")) == 1.0


def test_region_matches_aka_or_country():
    us = cand("The Office", kind="tv", titles=("The Office (US)",))
    us_by_country = cand("The Office", kind="tv", origin_countries=("US",))
    uk = cand("The Office", kind="tv", origin_countries=("GB",))
    assert fit("THE_OFFICE_US", us) >= 0.9
    assert fit("THE_OFFICE_US", us_by_country) >= 0.9
    assert fit("THE_OFFICE_US", uk) == pytest.approx(0.75)
    assert "region" in title_fit(disc(text("THE_OFFICE_US")), uk).note


@pytest.mark.parametrize(
    ("label", "match", "other"),
    [
        ("THE_OFFICE_US", "US", "GB"),
        ("THE_OFFICE_UK", "GB", "US"),
        ("THE_OFFICE_CA", "CA", "US"),
        ("THE_OFFICE_AUS", "AU", "GB"),
    ],
)
def test_region_alias_matches_country_and_title_region(label, match, other):
    matching = cand("The Office", kind="tv", origin_countries=(match,))
    conflicting = cand("The Office", kind="tv", origin_countries=(other,))
    assert fit(label, matching) >= 0.9
    assert fit(label, conflicting) == pytest.approx(0.75)


def test_region_alias_in_candidate_title():
    assert fit("THE_OFFICE_UK", cand("The Office", kind="tv", titles=("The Office (UK)",))) >= 0.9


def test_region_never_required():
    no_region = cand("The Office", kind="tv")
    assert fit("THE_OFFICE_US", no_region) == 1.0
    assert fit("THE_OFFICE", cand("The Office", kind="tv", origin_countries=("GB",))) == 1.0


def test_number_title_exact_only():
    assert fit("24", cand("24", kind="tv")) == 1.0
    assert fit("24", cand("24 Hours in A&E", kind="tv")) <= 0.3
    assert "number title differs" in title_fit(disc(text("24")), cand("24 Hours in A&E", kind="tv")).note


def test_aka_unicode():
    amelie = cand("Le Fabuleux Destin d'Amélie Poulain", titles=("Amélie",))
    assert fit("Amelie", amelie, source="bd_title") >= 0.9


def test_original_title_listed_first_is_a_candidate_title():
    assert fit("SEN_TO_CHIHIRO", cand("Spirited Away", titles=("Sen to Chihiro",))) == 1.0


def test_non_latin_title_does_not_raise():
    assert fit("千と千尋の神隠し", cand("千と千尋の神隠し"), source="bd_title") == 1.0
    assert fit("POKEMON", cand("Pokémon")) == 1.0


def test_overlap_when_not_a_prefix():
    # Disc words in another order: full disc coverage, candidate covered too.
    assert fit("STALKER_NIGHT", cand("Night Stalker")) == 1.0
    # Half the disc words found: squared coverage.
    assert fit("NIGHT_GALLERY", cand("Night Stalker")) == pytest.approx(0.25 * (1 + 0.5) / 2)


def test_no_shared_word_is_zero():
    assert fit("ALIEN", cand("Predator")) == 0.0


def test_disc_text_without_title_words_is_zero():
    found = title_fit(disc(text("DVD_VIDEO")), cand("Video"))
    assert found.value == 0.0


def test_no_disc_text_is_zero():
    found = title_fit(disc(), cand("Alien"))
    assert found.value == 0.0
    assert found.note == "no disc title"


def test_candidate_title_of_noise_only_is_zero():
    assert fit("ALIEN", cand("Blu-ray")) == 0.0


def test_truncated_label_last_word_prefix_matches():
    label = "KOLCHAK_THE_NIGHT_STALKER_COLLE"
    assert len(label) >= 31
    assert fit(label, cand("Kolchak: The Night Stalker Collection")) == 1.0
    # Out of order, the truncated last word still counts by prefix.
    assert fit(label, cand("Collection Night Stalker Kolchak")) == 1.0


def test_short_truncated_word_does_not_prefix_match():
    label = "THE_LONG_AND_WINDING_ROAD_IN_COL"
    assert fit(label, cand("The Long and Winding Road in Colour")) < 1.0


def test_untruncated_word_does_not_prefix_match():
    assert fit("NIGHT_STALK", cand("Night Stalker")) < 1.0


def test_bare_disc_year_is_optional():
    assert fit("ALIEN_1979", cand("Alien")) == 1.0


def test_numbers_differ():
    assert fit("BLADE_RUNNER_2049", cand("Blade Runner 2099")) == pytest.approx((2 / 3) ** 2 * (1 + 2 / 3) / 2 * 0.3)


def test_numbers_partial():
    assert fit("ROCKY_2_3", cand("Rocky 2")) == pytest.approx((2 / 3) ** 2 * 1.0 * 0.6)


def test_disc_number_missing_from_candidate():
    assert fit("BLADE_RUNNER_2049", cand("Blade Runner")) == pytest.approx((2 / 3) ** 2 * 1.0 * 0.6)


def test_candidate_sequel_number():
    # A plain prefix of the sequel's title, and the sequel number costs.
    assert fit("ROCKY", cand("Rocky II")) == pytest.approx((1 + 1 / 2) / 2 * 0.7)


def test_best_over_every_text_and_title():
    facts = disc(text("DISC_1"), text("Alien (1979)", "iso_name"))
    assert title_fit(facts, cand("Predator", titles=("Alien",))).value == 1.0


# --- year_fit ---------------------------------------------------------------------------------------------------


def test_year_exact_and_apart():
    facts = disc(text("Alien (1979)", "iso_name"))
    assert year_fit(facts, cand("Alien", year=1979)).value == pytest.approx(0.9)
    assert year_fit(facts, cand("Alien", year=1980)).value == pytest.approx(0.45)
    assert year_fit(facts, cand("Alien", year=1981)).value == 0.0
    assert year_fit(facts, cand("Alien", year=1990)).value == pytest.approx(-0.9)


def test_year_range_tv_never_negative():
    facts = disc(text("Kolchak (1974-1975)", "iso_name"))
    assert year_fit(facts, cand("Kolchak", kind="tv", year=2005)).value == 0.0
    assert year_fit(facts, cand("Kolchak", kind="movie", year=2005)).value < 0


def test_year_sources_that_agree_combine():
    facts = disc(text("Alien (1979)", "bd_title"), text("Alien (1979)", "iso_name"))
    assert year_fit(facts, cand("Alien", year=1979)).value == pytest.approx(1 - 0.2 * 0.1)


def test_bare_year_in_candidate_title_is_consumed():
    facts = disc(text("CLASS_OF_1984"))
    assert year_fit(facts, cand("Class of 1984", year=1982)).value == 0.0


def test_tv_start_year_named_on_the_disc_is_trusted():
    facts = disc(text("DOCTOR_WHO_2005_S1_D1"))
    assert year_fit(facts, cand("Doctor Who", kind="tv", year=2005)).value == pytest.approx(0.8)
    assert year_fit(facts, cand("Doctor Who", kind="tv", year=2023)).value == 0.0
    # A movie keeps the label's own reliability, and a stronger year is not lowered.
    assert year_fit(facts, cand("Doctor Who", kind="movie", year=2005)).value == pytest.approx(0.3)
    iso_facts = disc(text("Doctor Who (2005)", "iso_name"))
    assert year_fit(iso_facts, cand("Doctor Who", kind="tv", year=2005)).value == pytest.approx(0.9)


def test_lone_year_title_is_not_its_own_year_evidence():
    facts = disc(text("1917"))
    assert title_fit(facts, cand("1917", year=2019)).value == 1.0
    assert year_fit(facts, cand("1917", year=2019)).value == 0.0


def test_year_unknown_is_zero():
    assert year_fit(disc(text("Alien (1979)", "iso_name")), cand("Alien")).value == 0.0
    assert year_fit(disc(text("ALIEN")), cand("Alien", year=1979)).value == 0.0


# --- runtime_fit ------------------------------------------------------------------------------------------------


def test_runtime_feature_match_by_structure():
    facts = disc(feature_seconds=(117 * 60,), structured=True)
    assert runtime_fit(facts, cand("Alien", runtimes=(117.0,))).value == 1.0


def test_runtime_feature_unstructured_reliability():
    facts = disc(feature_seconds=(117 * 60,))
    assert runtime_fit(facts, cand("Alien", runtimes=(117.0,))).value == pytest.approx(0.7)


def test_runtime_best_over_candidate_runtimes():
    facts = disc(feature_seconds=(117 * 60,), structured=True)
    assert runtime_fit(facts, cand("Alien", runtimes=(60.0, 116.0))).value == 1.0


def test_runtime_far_and_edition_cap():
    far = disc(feature_seconds=(60 * 60,), structured=True)
    found = runtime_fit(far, cand("Alien", runtimes=(117.0,)))
    assert found.value == -1.0
    assert "runtime far" in found.note
    capped = disc(text("ALIEN_DIRECTORS_CUT"), feature_seconds=(60 * 60,), structured=True)
    found = runtime_fit(capped, cand("Alien", runtimes=(117.0,)))
    assert found.value == -0.5
    assert "edition tolerance" in found.note


def test_runtime_unknown_is_zero():
    assert runtime_fit(disc(feature_seconds=(7000,)), cand("Alien")).value == 0.0
    assert runtime_fit(disc(), cand("Alien", runtimes=(117.0,))).value == 0.0


def test_runtime_fit_episode_slot():
    facts = disc(episodic=True, episode_seconds=22 * 60)
    assert runtime_fit(facts, cand("Show", kind="tv", runtimes=(30.0,))).value == 0.5
    assert runtime_fit(facts, cand("Show", kind="tv", runtimes=(60.0,))).value == 0.0
    assert runtime_fit(facts, cand("Show", kind="tv", runtimes=(0.0, 30.0))).value == 0.5


def test_runtime_movie_on_episodic_disc_is_zero():
    facts = disc(episodic=True, episode_seconds=22 * 60, feature_seconds=(117 * 60,), structured=True)
    found = runtime_fit(facts, cand("Alien", runtimes=(117.0,)))
    assert (found.value, found.note) == (0.0, "episodic disc")


def test_runtime_tv_without_episodes_is_zero():
    facts = disc(feature_seconds=(7000,))
    assert runtime_fit(facts, cand("Show", kind="tv", runtimes=(30.0,))).value == 0.0


@pytest.mark.parametrize(
    ("disc_minutes", "candidate", "capped", "expected"),
    [
        ((100.0,), 0.0, False, (0.0, False)),
        ((), 100.0, False, (0.0, False)),
        ((103.0,), 100.0, False, (1.0, False)),
        ((106.5,), 100.0, False, (0.5, False)),
        ((117.5,), 100.0, False, (-0.25, False)),
        ((130.0,), 100.0, False, (-1.0, False)),
        ((130.0,), 100.0, True, (-0.5, True)),
    ],
)
def test_runtime_factor(disc_minutes, candidate, capped, expected):
    value, cap_used = runtime_factor(disc_minutes, candidate, capped=capped)
    assert value == pytest.approx(expected[0])
    assert cap_used is expected[1]


# --- kind, agreement, set ---------------------------------------------------------------------------------------


def test_kind_fit_from_p_tv():
    tv_disc = disc(p_tv=0.9)
    assert kind_fit(tv_disc, cand("Show", kind="tv")).value == pytest.approx(0.8)
    assert kind_fit(tv_disc, cand("Film", kind="movie")).value == pytest.approx(-0.8)
    assert kind_fit(disc(p_tv=0.1), cand("Film", kind="movie")).value == pytest.approx(0.8)
    assert kind_fit(tv_disc, cand("Album", kind="music")).value == 0.0


def test_provider_agreement_steps():
    assert provider_agreement(disc(), cand("A", providers=("tmdb",))).value == 0.0
    assert provider_agreement(disc(), cand("A", providers=("tmdb", "tvdb"))).value == 0.6
    assert provider_agreement(disc(), cand("A", providers=("tmdb", "tvdb", "tvmaze"))).value == 1.0
    assert provider_agreement(disc(), cand("A", providers=("tmdb", "tmdb"))).value == 0.0


def test_set_fit_unknown_without_season_counts():
    # Providers report no per-season episode count yet, so the set fit stays unknown.
    show = cand("Show", kind="tv", facts=IdentityFacts(episode_count=3))
    found = set_fit(disc(text("SHOW_DISC_4_OF_6")), show)
    assert found.value == 0.0
    assert found.note == "season episode count unknown"


def test_feature_registry_names():
    assert set(FEATURES) == {"title_fit", "year_fit", "runtime_fit", "kind_fit", "provider_agreement", "set_fit"}
    assert all(FEATURES[name](disc(), cand("A")).name == name for name in FEATURES)


# --- score ------------------------------------------------------------------------------------------------------


def test_score_sums_weighted_raw_features():
    facts = disc(text("Alien (1979)", "iso_name"), p_tv=0.1, feature_seconds=(117 * 60,), structured=True)
    alien = cand("Alien", year=1979, runtimes=(117.0,), providers=("tmdb", "tvdb"))
    scored = score(facts, alien, PROFILES[IdentifyProfileId.MOVIE])
    values = {f.name: f.value for f in scored.features}
    assert values == pytest.approx(
        {"title_fit": 1.0, "year_fit": 0.9, "runtime_fit": 1.0, "kind_fit": 0.8, "provider_agreement": 0.6}
    )
    assert scored.score == pytest.approx(45 + 15 * 0.9 + 20 + 10 * 0.8 + 10 * 0.6)
    assert scored.candidate is alien


def test_tv_score_includes_set_fit():
    scored = score(disc(text("SHOW")), cand("Show", kind="tv"), PROFILES[IdentifyProfileId.TV])
    assert [f.name for f in scored.features][-1] == "set_fit"
