"""The shared country table: alpha-2 / alpha-3 codes and the region words of disc labels."""

from __future__ import annotations

import pytest

from arm_common.countries import _ALPHA2_TO_ALPHA3, REGION_ALIASES, region_alias, to_alpha2


def test_table_is_the_full_iso_list():
    assert len(_ALPHA2_TO_ALPHA3) == 249
    assert len(set(_ALPHA2_TO_ALPHA3.values())) == 249


@pytest.mark.parametrize(("alpha2", "alpha3"), sorted(_ALPHA2_TO_ALPHA3.items()))
def test_every_country_resolves_from_either_code(alpha2, alpha3):
    assert to_alpha2(alpha3) == alpha2
    assert to_alpha2(alpha3.lower()) == alpha2
    assert to_alpha2(alpha2) == alpha2
    assert to_alpha2(f" {alpha2.lower()} ") == alpha2


@pytest.mark.parametrize("code", ["", "zz", "zzz", "usaa", "U", "5"])
def test_unknown_code_is_none(code):
    assert to_alpha2(code) is None


@pytest.mark.parametrize(("token", "alpha2"), sorted(REGION_ALIASES.items()))
def test_alias_resolves_to_alpha2(token, alpha2):
    assert region_alias(token) == alpha2
    assert region_alias(token.upper()) == alpha2
    assert alpha2 in _ALPHA2_TO_ALPHA3


def test_alias_examples():
    assert [region_alias(t) for t in ("uk", "USA", "gb", "aus", "ger", "nz")] == ["GB", "US", "GB", "AU", "DE", "NZ"]
    assert region_alias("office") is None
