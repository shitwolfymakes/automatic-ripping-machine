"""Which id keys exist and what each id looks like come from the registered provider specs."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from arm_backend.external_http import ServicePolicy
from arm_backend.metadata.providers import registry
from arm_backend.metadata.providers.id_keys import IdsInvalid, checked_ids, id_keys, well_formed
from arm_backend.metadata.providers.registry import ProviderSpec

_MBID = "f5093c06-23e3-404f-aeaa-40f72885ee3a"


@pytest.fixture
def free_form() -> Iterator[None]:
    """A provider whose ids take any form."""
    registry.register(
        ProviderSpec(id="freeprov", label="Free", service="freeprov", http_policy=ServicePolicy(0.0), id_key="free")
    )
    yield
    registry.unregister("freeprov")


def test_the_keys_are_every_providers_own_and_stated_keys_and_the_shared_ones() -> None:
    assert id_keys() == {"imdb", "anidb", "tmdb", "tmdb_kind", "tvmaze", "tvdb", "musicbrainz_release"}


def test_a_registered_provider_adds_its_key(free_form: None) -> None:
    assert "free" in id_keys()
    assert checked_ids({"free": "Any Form/1"}) == {"free": "Any Form/1"}


def test_checked_ids_normalise_each_id_to_its_format() -> None:
    sent = {"imdb": " TT0071003 ", "tvdb": "77170 ", "musicbrainz_release": _MBID.upper(), "tmdb_kind": "tv"}
    assert checked_ids(sent) == {"imdb": "tt0071003", "tvdb": "77170", "musicbrainz_release": _MBID, "tmdb_kind": "tv"}


def test_a_clear_stays_a_clear() -> None:
    assert checked_ids({"tmdb": None, "imdb": "tt0071003"}) == {"tmdb": None, "imdb": "tt0071003"}


def test_checked_ids_name_every_unknown_key_and_malformed_id() -> None:
    with pytest.raises(IdsInvalid) as caught:
        checked_ids({"nope": "1", "tmdb": "abc", "tmdb_kind": "film", "anidb": "x", "imdb": "tt0071003"})
    problems = caught.value.problems
    assert set(problems) == {"nope", "tmdb", "tmdb_kind", "anidb"}
    assert problems["nope"] == "unknown id key"
    assert "a positive whole number" in problems["tmdb"]
    assert problems["tmdb_kind"] == "must be one of movie, tv"
    assert "nope: unknown id key" in str(caught.value)


def test_an_unknown_key_is_refused_even_as_a_clear() -> None:
    with pytest.raises(IdsInvalid):
        checked_ids({"nope": None})


def test_well_formed_leaves_out_unknown_keys_and_malformed_ids() -> None:
    ids, dropped = well_formed({"imdb": "legacy", "tmdb": "1726", "tmdb_kind": "movie", "nope": "1"})
    assert ids == {"tmdb": "1726", "tmdb_kind": "movie"}
    assert dropped == ["imdb", "nope"]
