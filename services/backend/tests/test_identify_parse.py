"""The single disc-text parser: markers, years, noise, region and truncation read anywhere in the text."""

from __future__ import annotations

import pytest

from arm_common.countries import REGION_ALIASES

from arm_backend.identify.facts.model import TextTokenKind, fold_text
from arm_backend.identify.facts.parse import (
    EDITION_WORDS,
    NOISE_WORDS,
    fold_tokens,
    parse_disc_text,
    region_suffix,
    title_head,
)

NOW = 2026


def label(text: str):
    return parse_disc_text(text, source="volume_label", now_year=NOW)


def iso(text: str):
    return parse_disc_text(text, source="iso_name", now_year=NOW)


def bd(text: str):
    return parse_disc_text(text, source="bd_title", now_year=NOW)


def test_kolchak_hifi_iso_name():
    d = iso("Kolchak - The Night Stalker (1974 - 1975) - Disc 1 of 4 - BD50 - Untouched.iso")
    assert d.title == "kolchak the night stalker"
    assert (d.disc, d.disc_total, d.season) == (1, 4, None)
    assert d.year_range == (1974, 1975)
    assert d.years == (1974, 1975)
    assert d.year_reliability == 0.9
    assert d.content_tokens == ("kolchak", "the", "night", "stalker")
    by_text = {t.text: t.cls for t in d.tokens}
    assert by_text["bd50"] is TextTokenKind.NOISE
    assert by_text["untouched"] is TextTokenKind.NOISE


def test_bare_year_range_without_parens():
    d = iso("Show 1974-1975 Disc 2")
    assert d.year_range == (1974, 1975)
    assert d.title == "show"
    assert d.disc == 2


def test_the_first_year_range_is_the_range():
    d = iso("Show (1974 - 1975) (1980 - 1982)")
    assert d.year_range == (1974, 1975)
    assert d.years == (1974, 1975, 1980, 1982)


@pytest.mark.parametrize("text", ["Show (1975 - 1974)", "Show (1800 - 1950)", "Show 1950 - 3000"])
def test_year_range_needs_two_plausible_years_in_order(text):
    assert iso(text).year_range is None


def test_marker_mid_label():
    d = label("FRIENDS_S1D2_WS")
    assert (d.title, d.season, d.disc) == ("friends", 1, 2)
    d = label("THE WIRE SEASON 2 DISC 3 BONUS")
    assert (d.title, d.season, d.disc) == ("the wire", 2, 3)
    d = label("SOME_S3_SHOW_NAME")
    assert (d.title, d.season) == ("some show name", 3)


@pytest.mark.parametrize(
    ("text", "disc"),
    [("SHOW_DISC_TWO", 2), ("SHOW_D4", 4), ("SHOW_DISC4", 4), ("Show - Disc Ten", 10)],
)
def test_disc_forms(text, disc):
    d = label(text)
    assert (d.title, d.disc) == ("show", disc)


def test_disc_total_never_below_disc():
    d = label("SHOW_DISC_3_OF_2")
    assert (d.disc, d.disc_total) == (3, None)


def test_first_marker_of_a_kind_wins_and_huge_numbers_are_ignored():
    d = label("SHOW_S1_S2_DISC_1234")
    assert d.season == 1
    assert d.disc is None
    assert "1234" in d.content_tokens


def test_year_in_title_kept():
    d = label("WONDER_WOMAN_1984")
    assert d.title == "wonder woman 1984"
    assert d.years == (1984,)
    assert d.year_reliability == 0.3


def test_lone_year_is_the_title_number_and_still_a_year():
    d = label("1917")
    assert d.title == "1917"
    assert [t.cls for t in d.tokens] == [TextTokenKind.NUMBER]
    assert (d.years, d.year_reliability) == ((1917,), 0.3)
    # With other title words, or a season marker, the year stays a year.
    assert [t.cls for t in label("WONDER_WOMAN_1984").tokens][-1] is TextTokenKind.YEAR
    doctor = label("DOCTOR_WHO_2005_S1_D1")
    assert (doctor.title, doctor.years) == ("doctor who 2005", (2005,))
    assert next(t for t in doctor.tokens if t.text == "2005").cls is TextTokenKind.YEAR
    assert next(t for t in label("1917_DISC_1").tokens if t.text == "1917").cls is TextTokenKind.NUMBER


def test_number_title():
    assert label("24_SEASON_1_DISC_1").title == "24"
    d = label("1917")
    assert d.title == "1917"
    assert d.years == (1917,)


def test_region_suffix():
    d = label("THE_OFFICE_US_S2_D1")
    assert (d.title, d.region, d.season, d.disc) == ("the office", "us", 2, 1)
    assert label("SHOW_UK").region == "uk"


def test_region_word_after_function_word_is_title():
    d = label("THIS_IS_US_S1_D1")
    assert (d.title, d.region, d.season, d.disc) == ("this is us", None, 1, 1)
    assert label("ALL_OF_US").region is None
    assert label("THE_OFFICE_US").region == "us"
    assert "us" not in [t.text for t in label("THE_OFFICE_US").tokens]


def test_region_word_alone_is_the_title():
    d = label("US")
    assert (d.title, d.region) == ("us", None)
    assert label("PLANET_X").region is None


def test_doctor_who_2005():
    d = label("DOCTOR_WHO_2005_S1_D1")
    assert (d.title, d.years, d.season, d.disc) == ("doctor who 2005", (2005,), 1, 1)


@pytest.mark.parametrize(
    ("text", "season", "disc"),
    [("SEASON_1_DISC_2", 1, 2), ("DISC_1", None, 1), ("BLURAY", None, None), ("DVD_VIDEO", None, None)],
)
def test_marker_only_label(text, season, disc):
    d = label(text)
    assert d.content_tokens == ()
    assert d.title == ""
    assert d.first_segment_tokens == ()
    assert (d.season, d.disc) == (season, disc)


def test_marker_tokens_are_kept():
    d = label("SEASON_1_DISC_2")
    assert [(t.text, t.cls) for t in d.tokens] == [("season 1", TextTokenKind.MARKER), ("disc 2", TextTokenKind.MARKER)]


def test_unicode_titles():
    d = iso("Amélie (2001).iso")
    assert d.title == "amélie"
    assert d.folded_title == "amelie"
    assert d.content_tokens == ("amelie",)
    assert d.years == (2001,)
    d = label("千と千尋の神隠し")
    assert d.title == "千と千尋の神隠し"
    assert d.folded_title == d.title
    d = label("POKÉMON_THE_FIRST_MOVIE")
    assert d.title == "pokémon the first movie"
    assert d.content_tokens == ("pokemon", "the", "first", "movie")


def test_fold_text_leaves_kana_marks_alone():
    assert fold_text("ペ") == "ペ"
    assert fold_text("Crème Brûlée") == "Creme Brulee"


def test_truncated_label():
    assert label("A" * 32).truncated is True
    assert label("A" * 31).truncated is True
    assert label("A" * 30).truncated is False
    assert iso("A" * 40).truncated is False


def test_segments():
    d = bd("Kolchak - The Night Stalker - Disc 1")
    assert d.first_segment_tokens == ("kolchak",)
    assert d.segments == ("kolchak", "the night stalker", "")
    assert [t.segment for t in d.tokens if t.text == "stalker"] == [1]


@pytest.mark.parametrize("sep", [" - ", " : ", " – ", " — ", "|", ": "])
def test_separators(sep):
    d = bd(f"Alpha{sep}Beta")
    assert d.segments == ("alpha", "beta")


def test_roman_numerals_fold_only_in_matching_forms():
    d = label("ROCKY_II")
    assert (d.title, d.content_tokens, d.folded_title) == ("rocky ii", ("rocky", "2"), "rocky 2")
    assert label("V_FOR_VENDETTA").content_tokens == ("v", "for", "vendetta")
    assert label("STAR_TREK_IV").folded_title == "star trek 4"
    d = label("THE_X_FILES")
    assert (d.title, d.content_tokens) == ("the x files", ("the", "10", "files"))
    d = bd("American History X")
    assert (d.title, d.folded_title) == ("american history x", "american history 10")
    assert label("ROCKY_II").first_segment_tokens == ("rocky", "2")


def test_edition_words_trailing_only():
    d = bd("Blade Runner - Final Cut - Extended Edition")
    assert d.title == "blade runner"
    assert d.editions == ("final", "cut", "extended", "edition")
    d = bd("The Final Countdown")
    assert d.title == "the final countdown"
    assert d.editions == ()
    d = label("FINAL_DESTINATION")
    assert d.title == "final destination"
    assert d.editions == ()
    d = label("SPECIAL_EDITION")
    assert d.title == "special edition"
    d = label("HEAT_1995_REMASTERED")
    assert (d.title, d.editions) == ("heat 1995", ("remastered",))
    assert label("HEAT_1995_SE").editions == ("se",)


def test_edition_words_never_empty_the_title():
    d = label("THE_CUT")
    assert (d.title, d.editions) == ("the cut", ())
    d = bd("Blade Runner (1982) The Final Cut")
    assert (d.title, d.editions) == ("blade runner", ("final", "cut"))
    d = bd("Blade Runner The Final Cut")
    assert (d.title, d.editions) == ("blade runner", ("final", "cut"))
    d = bd("Blade Runner NTSC the")
    assert d.title == "blade runner the"


def test_directors_cut_apostrophe():
    d = bd("Movie - Director's Cut")
    assert d.title == "movie"
    assert d.editions == ("directors", "cut")


def test_bluray_branding_and_tm():
    d = bd("Blade Runner 2049 - 3D Blu-ray™")
    assert d.title == "blade runner 2049"
    assert d.years == ()
    d = label("MOVIE_BLU_RAY_TM")
    assert d.title == "movie"
    assert label("Movie™ Collection").title == "movie collection"


def test_ampersand_and_superscript():
    assert label("TOM_&_JERRY").title == "tom and jerry"
    assert label("ALIEN³").title == "alien 3"


def test_noise_words_anywhere():
    d = label("THE_MATRIX_NTSC_16X9_SKU1234_BD25")
    assert d.title == "the matrix"
    assert label("SKULL_ISLAND").title == "skull island"
    assert label("MOVIE_SKU").title == "movie"


@pytest.mark.parametrize(
    ("source", "text", "reliability"),
    [
        ("iso_name", "Movie (1999)", 0.9),
        ("bd_title", "Movie (1999)", 0.8),
        ("volume_label", "Movie (1999)", 0.3),
        ("iso_name", "Movie 1999", 0.5),
        ("bd_title", "Movie 1999", 0.3),
        ("volume_label", "MOVIE_1999", 0.3),
        ("iso_name", "Movie", 0.0),
    ],
)
def test_year_reliability(source, text, reliability):
    assert parse_disc_text(text, source=source, now_year=NOW).year_reliability == reliability


def test_bare_range_has_bare_reliability():
    assert iso("Show 1974-1975").year_reliability == 0.5
    assert bd("Show 1974-1975").year_reliability == 0.3
    assert iso("Show (1974-1975)").year_reliability == 0.9
    assert iso("Show 1974-1975").years == (1974, 1975)


def test_fold_tokens_matches_disc_content_tokens():
    for title in ("Amélie", "Le Fabuleux Destin d'Amélie Poulain", "Rocky II", "千と千尋の神隠し", "Blade Runner 2049"):
        assert fold_tokens(title) == label(title.replace(" ", "_")).content_tokens
    assert fold_tokens("The Office (US)") == ("the", "office")
    assert fold_tokens("Wonder Woman 1984 (2020)") == ("wonder", "woman", "1984")
    assert fold_tokens("Alien 3 - Disc 2 BD50") == ("alien", "3")


def test_strongest_year_wins_reliability():
    d = iso("Movie 1999 (2001)")
    assert d.years == (2001, 1999)
    assert d.year_reliability == 0.9


def test_duplicate_years_listed_once():
    d = iso("Movie (1999) [(1999)] 1999")
    assert d.years == (1999,)


def test_year_outside_plausible_range():
    d = iso("Blade Runner 2049 (2049)")
    assert d.years == ()
    assert "2049" in d.content_tokens
    assert label("MOVIE_1899").years == ()
    assert label(f"MOVIE_{NOW + 1}").years == (NOW + 1,)
    assert label(f"MOVIE_{NOW + 2}").years == ()


def test_iso_name_brackets_and_suffix():
    d = iso("Blade_Runner_2049_(2017)_[3D].iso")
    assert d.title == "blade runner 2049"
    assert d.years == (2017,)
    d = iso("Movie [Remux (2010)] [x].ISO")
    assert (d.title, d.years) == ("movie", (2010,))


def test_other_parentheses_become_segments():
    d = bd("Movie (Special) [Alt]")
    assert d.segments == ("movie", "special", "alt")


def test_dots_and_underscores_separate_words():
    assert iso("Mr.Robot.S02.D1.iso").title == "mr robot"


def test_empty_text():
    d = label("")
    assert (d.title, d.tokens, d.segments, d.years, d.year_reliability) == ("", (), (), (), 0.0)


def test_noise_and_edition_word_tables():
    assert {"untouched", "remux", "bd25", "bd50", "bd66", "uhd", "ntsc", "pal", "ws", "fs", "16x9"} <= NOISE_WORDS
    assert {"extended", "theatrical", "unrated"} <= EDITION_WORDS


# Real disc texts with the title each must parse to.
DISC_TEXT_TITLES = [
    ("1917", "volume_label", "1917"),
    ("Blade Runner 2049 - 3D Blu-ray™", "bd_title", "blade runner 2049"),
    ("Blade_Runner_2049_(2017)_[3D].iso", "iso_name", "blade runner 2049"),
    ("Kolchak The Night Stalker - Disc 1 of 4.iso", "iso_name", "kolchak the night stalker"),
    ("KOLCHAK_THE_NIGHT_STALKER_DISC_1", "volume_label", "kolchak the night stalker"),
    ("Indiana Jones and the Last Crusade", "bd_title", "indiana jones and the last crusade"),
    ("INDIANA_JONES_LAST_CRUSADE", "volume_label", "indiana jones last crusade"),
    ("THE_MATRIX_NTSC", "volume_label", "the matrix"),
    ("TOTAL_RECALL", "volume_label", "total recall"),
    ("Wonder Woman 1984", "bd_title", "wonder woman 1984"),
    ("WONDER_WOMAN_1984", "volume_label", "wonder woman 1984"),
]


@pytest.mark.parametrize(("text", "source", "expected"), DISC_TEXT_TITLES)
def test_real_disc_text_titles(text, source, expected):
    assert parse_disc_text(text, source=source, now_year=NOW).title == expected


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("The Office (US)", "us"),
        ("Gavin & Stacey (UK)", "uk"),
        ("Kath & Kim AU", "au"),
        ("The Office US (2005)", "us"),
        ("This Is Us", None),
        ("Us", None),
        ("The Office", None),
        ("", None),
    ],
)
def test_region_suffix_of_candidate_title(title, expected):
    assert region_suffix(title) == expected


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("Alien: Covenant", ("alien",)),
        ("Kolchak: The Night Stalker", ("kolchak",)),
        ("Alien - Covenant", ("alien",)),
        ("Star Wars: Episode IV - A New Hope", ("star", "wars")),
        ("Alien Nation", ("alien", "nation")),
        ("Amélie", ("amelie",)),
        ("", ()),
    ],
)
def test_title_head(title, expected):
    assert title_head(title) == expected


@pytest.mark.parametrize("alias", sorted(REGION_ALIASES))
def test_every_region_alias_is_a_region_suffix(alias):
    d = label(f"THE_OFFICE_{alias.upper()}_S2_D1")
    assert (d.title, d.region) == ("the office", alias)
