"""Hint claims read from the disc's texts."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from arm_common.enums import DiscType
from arm_common.schemas import BdDiscMeta, ScanResult

from arm_backend.identify.facts.hints import hint_claims
from arm_backend.identify.facts.read import read_disc_facts

NOW = datetime(2026, 12, 10, tzinfo=UTC)
ALL_TEXTS = frozenset({"bd_title", "iso_name", "volume_label"})


def claims(scan: ScanResult, *, source_name=None):
    facts = read_disc_facts(scan, source_name=source_name, enabled_texts=ALL_TEXTS, now=NOW)
    return hint_claims(facts)


def scan(**kw) -> ScanResult:
    return ScanResult(disc_type=DiscType.DVD, titles=[], **kw)


def test_kolchak_iso_hint_disc_1_of_4():
    result = claims(scan(), source_name="Kolchak The Night Stalker - Disc 1 of 4")
    claim = result["hint:iso_name"]
    assert claim.job.title == "Kolchak The Night Stalker"
    assert (claim.job.disc_number, claim.job.disc_total) == (1, 4)
    assert claim.run_at == NOW and claim.status == "ok"
    assert claim.inputs == {"text": "Kolchak The Night Stalker - Disc 1 of 4"}


def test_label_hint_marker_mid_label():
    claim = claims(scan(volume_label="SHOW_NAME_S2_DISC_3_HD"))["hint:volume_label"]
    assert claim.job.title == "Show Name"
    assert (claim.job.season, claim.job.disc_number) == (2, 3)
    assert claim.job.year is None


def test_bdmt_set_number_wins():
    s = scan(bd_meta=BdDiscMeta(name="Show - Disc 1", set_number=3, num_sets=5))
    s.disc_type = DiscType.BLURAY
    claim = claims(s)["hint:bd_title"]
    assert (claim.job.disc_number, claim.job.disc_total) == (3, 5)


def test_bdmt_total_falls_back_to_text():
    s = scan(bd_meta=BdDiscMeta(name="Show - Disc 1 of 4", set_number=2))
    claim = claims(s)["hint:bd_title"]
    assert (claim.job.disc_number, claim.job.disc_total) == (2, 4)


def test_marker_only_label_hint_has_no_title():
    claim = claims(scan(volume_label="SEASON_1_DISC_2"))["hint:volume_label"]
    assert claim.job.title is None
    assert (claim.job.season, claim.job.disc_number) == (1, 2)


def test_text_without_title_or_markers_has_no_entry():
    assert claims(scan(volume_label="DVD_VIDEO")) == {}


def test_paren_year_from_iso_name_and_bare_year_ignored():
    assert claims(scan(), source_name="Alien (1979) [BluRay]")["hint:iso_name"].job.year == 1979
    assert claims(scan(volume_label="ALIEN_1979"))["hint:volume_label"].job.year is None


def test_year_range_gives_start_year():
    assert claims(scan(), source_name="Some Show (2005-2008)")["hint:iso_name"].job.year == 2005


def test_a_bdmt_name_keeps_its_own_casing():
    s = scan(bd_meta=BdDiscMeta(name="The Lord of the Rings: The Two Towers - Disc 2"))
    s = s.model_copy(update={"disc_type": DiscType.BLURAY})
    assert claims(s)["hint:bd_title"].job.title == "The Lord of the Rings The Two Towers"


def test_an_all_caps_label_is_title_cased_with_small_words_lower():
    claim = claims(scan(volume_label="RETURN_OF_THE_KING_DISC_1"))["hint:volume_label"]
    assert claim.job.title == "Return of the King"


@pytest.mark.parametrize("disc_type", [DiscType.CD, DiscType.DATA])
def test_a_cd_or_data_disc_is_named_by_its_label_without_markers(disc_type):
    s = ScanResult(disc_type=disc_type, titles=[], volume_label="GREATEST_HITS_DISC_2")
    claim = claims(s)["hint:volume_label"]
    assert claim.job.model_dump(exclude_none=True) == {"title": "Greatest Hits"}


def test_a_cd_label_of_markers_only_makes_no_claim():
    assert claims(ScanResult(disc_type=DiscType.CD, titles=[], volume_label="DISC_2")) == {}
