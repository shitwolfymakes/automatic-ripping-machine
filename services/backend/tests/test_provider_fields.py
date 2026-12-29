"""The provider-listing settings fields take their choices, labels and required keys from the provider registry."""

from __future__ import annotations

from arm_common.config_metadata import CONFIG_FIELD_META

from arm_backend.identify.settings import HINT_SOURCES
from arm_backend.provider_fields import config_field_meta, with_provider_choices


def test_the_registered_providers_fill_the_provider_fields() -> None:
    by_key = {m.key: m for m in config_field_meta()}
    eps = by_key["episode_sources"]
    assert eps.enum_values == ["thediscdb", "tmdb", "tvmaze", "tvdb"]
    assert eps.enum_labels == {"thediscdb": "TheDiscDB", "tmdb": "TMDb", "tvmaze": "TVmaze", "tvdb": "TVDB"}
    assert eps.enum_requires == {"tmdb": "provider_settings.tmdb.api_key", "tvdb": "provider_settings.tvdb.api_key"}
    movies = by_key["movie_sources"]
    assert movies.enum_values == ["tmdb", "omdb"]
    assert movies.enum_labels == {"tmdb": "TMDb", "omdb": "OMDb"}
    assert movies.enum_requires == {"tmdb": "provider_settings.tmdb.api_key", "omdb": "provider_settings.omdb.api_key"}
    music = by_key["music_sources"]
    assert (music.enum_values, music.enum_requires) == (["musicbrainz"], None)
    assert music.enum_labels == {"musicbrainz": "MusicBrainz"}
    assert by_key["search_provider_movie"].enum_values == ["tmdb", "omdb"]
    tv_sp = by_key["search_provider_tv"]
    assert tv_sp.enum_values == ["tmdb", "omdb", "tvmaze", "tvdb"]
    assert tv_sp.enum_labels == {"tmdb": "TMDb", "omdb": "OMDb", "tvmaze": "TVmaze", "tvdb": "TVDB"}
    assert tv_sp.enum_requires == {
        "tmdb": "provider_settings.tmdb.api_key",
        "omdb": "provider_settings.omdb.api_key",
        "tvdb": "provider_settings.tvdb.api_key",
    }
    assert (by_key["search_provider_music"].enum_values, by_key["search_provider_music"].enum_requires) == (
        ["musicbrainz"],
        None,
    )


def test_other_fields_are_unchanged() -> None:
    hints = next(m for m in CONFIG_FIELD_META if m.key == "disc_hint_sources")
    assert with_provider_choices(hints) is hints
    assert {m.key: m for m in config_field_meta()}["disc_hint_sources"].enum_values == list(HINT_SOURCES)
    assert [m.key for m in config_field_meta()] == [m.key for m in CONFIG_FIELD_META]
