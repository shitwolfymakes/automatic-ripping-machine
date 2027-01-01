from __future__ import annotations

import pytest

from arm_backend.identify.work.model import SearchQuery
from arm_backend.identify.work.queries import build_queries
from tests._identify_work import disc, text


def _texts(queries: tuple[SearchQuery, ...]) -> list[str]:
    return [q.text for q in queries]


def test_first_segment_query_for_kolchak_iso() -> None:
    facts = disc(text("Kolchak_-_The_Night_Stalker.iso", "iso_name"))
    queries = build_queries(facts)
    assert queries == (
        SearchQuery("kolchak", "iso_name", "first_segment"),
        SearchQuery("kolchak the night stalker", "iso_name", "core"),
    )


def test_first_segment_is_skipped_when_it_is_the_whole_title() -> None:
    queries = build_queries(disc(text("BLADE_RUNNER")))
    assert queries == (SearchQuery("blade runner", "volume_label", "core"),)


def test_bdmt_cannot_starve_label() -> None:
    facts = disc(
        text("Kolchak - The Night Stalker 1974 US", "bd_title"),
        text("NIGHT_STALKER_D1", "volume_label"),
    )
    for per_source in (2, 4):
        queries = build_queries(facts, per_source=per_source)
        bd = [q for q in queries if q.source == "bd_title"]
        assert len(bd) == per_source
        assert [q.text for q in queries if q.source == "volume_label"] == ["night stalker"]


def test_bdmt_has_four_variants() -> None:
    facts = disc(text("Kolchak - The Night Stalker 1974 US", "bd_title"))
    assert [(q.variant, q.text) for q in build_queries(facts, per_source=4)] == [
        ("first_segment", "kolchak"),
        ("core", "kolchak the night stalker 1974 us"),
        ("core_no_year", "kolchak the night stalker us"),
        ("core_no_region", "kolchak the night stalker 1974"),
    ]


def test_queries_take_turns_across_texts() -> None:
    facts = disc(
        text("Alien - Covenant", "bd_title"),
        text("Alien_Covenant_2017.iso", "iso_name"),
        text("PROMETHEUS_2"),
    )
    assert [(q.source, q.text) for q in build_queries(facts)] == [
        ("bd_title", "alien"),
        ("iso_name", "alien covenant 2017"),
        ("volume_label", "prometheus 2"),
        ("bd_title", "alien covenant"),
    ]


@pytest.mark.parametrize("label", ["SEASON_1_DISC_2", "DVD_VIDEO", "BLURAY", "DISC_1", "THE"])
def test_no_query_from_markers(label: str) -> None:
    assert build_queries(disc(text(label))) == ()


def test_a_title_number_alone_is_a_query() -> None:
    assert _texts(build_queries(disc(text("1408")))) == ["1408"]


def test_a_year_that_is_the_whole_title_is_a_query() -> None:
    assert _texts(build_queries(disc(text("1917")))) == ["1917"]
    assert _texts(build_queries(disc(text("1917_DISC_1")))) == ["1917"]


def test_a_series_year_stays_in_the_core_and_drops_in_the_variant() -> None:
    queries = build_queries(disc(text("DOCTOR_WHO_2005_S1_D1")))
    assert [(q.variant, q.text) for q in queries] == [("core", "doctor who 2005"), ("core_no_year", "doctor who")]


def test_region_variant() -> None:
    queries = build_queries(disc(text("THE_OFFICE_US")))
    assert [(q.variant, q.text) for q in queries] == [("core", "the office us"), ("core_no_region", "the office")]


def test_trailing_year_variant() -> None:
    queries = build_queries(disc(text("WONDER_WOMAN_1984")))
    assert [(q.variant, q.text) for q in queries] == [("core", "wonder woman 1984"), ("core_no_year", "wonder woman")]


def test_queries_dedupe_on_folded_tokens_across_texts() -> None:
    facts = disc(text("Amélie", "bd_title"), text("AMELIE"))
    assert build_queries(facts) == (SearchQuery("amélie", "bd_title", "core"),)
