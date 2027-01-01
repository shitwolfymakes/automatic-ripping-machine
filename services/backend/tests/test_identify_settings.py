"""The operator's identification settings: stored values in their fixed or ranked order, defaults for a row with
none."""

import pytest
from arm_common import Config

from arm_backend.identify.settings import (
    HINT_SOURCES,
    episode_sources_setting,
    episode_tolerance,
    hint_sources_setting,
    movie_sources_setting,
    music_sources_setting,
    online_source_values,
    provider_choices,
    search_provider_setting,
    sources_setting,
    switch,
)
from arm_backend.metadata.providers.arm_server import arm_server_enabled

SWITCHES = (
    ("episode_auto_apply", True),
    ("movie_auto_apply", True),
    ("movie_auto_pick_best", False),
    ("tv_auto_apply", True),
    ("tv_auto_pick_best", False),
    ("music_auto_apply", True),
)


def _bare_config() -> Config:
    cfg = Config()
    cfg.episode_sources = None  # type: ignore[assignment]  # a legacy / partial row
    cfg.disc_hint_sources = None  # type: ignore[assignment]
    cfg.episode_match_tolerance_seconds = None  # type: ignore[assignment]
    cfg.provider_settings = None  # type: ignore[assignment]
    for name, _ in SWITCHES:
        setattr(cfg, name, None)
    return cfg


@pytest.mark.parametrize("cfg", [None, _bare_config()], ids=["no-row", "legacy-row"])
def test_readers_default_for_a_row_without_values(cfg: Config | None) -> None:
    assert episode_sources_setting(cfg) == ("thediscdb", "tmdb", "tvmaze", "tvdb")
    assert hint_sources_setting(cfg) == ("bd_title", "iso_name", "label")
    assert episode_tolerance(cfg) == 300
    assert movie_sources_setting(cfg) == ("tmdb", "omdb")
    assert music_sources_setting(cfg) == ("musicbrainz",)
    for name, default in SWITCHES:
        assert switch(cfg, name) is default, name
    assert arm_server_enabled(cfg) is True


def test_search_provider_defaults_per_media_type() -> None:
    assert search_provider_setting(None, "movie") == "tmdb"
    assert search_provider_setting(None, "tv") == "tmdb"
    assert search_provider_setting(None, "music") == "musicbrainz"
    assert search_provider_setting(None, "data") == ""
    assert search_provider_setting(Config(id=1, search_provider_tv="tvmaze"), "tv") == "tvmaze"


def test_ranked_lists_follow_operator_order_and_drop_unknown_values() -> None:
    cfg = Config(id=1, episode_sources=["tvdb", "bogus", "tmdb", "tvdb"], movie_sources=["omdb", "bogus", "omdb"])
    assert episode_sources_setting(cfg) == ("tvdb", "tmdb")
    assert movie_sources_setting(cfg) == ("omdb",)
    assert music_sources_setting(Config(id=1, music_sources=[])) == ()
    assert episode_sources_setting(Config(id=1, episode_sources=[])) == ()
    assert episode_sources_setting(Config(id=1, episode_sources=["tvdb", "thediscdb"])) == ("tvdb", "thediscdb")


def test_hint_order_is_fixed_whatever_the_stored_order() -> None:
    """The disc's own metadata beats its label: `disc_hint_sources` is a set; a saved order never reranks the
    hints."""
    assert hint_sources_setting(Config(disc_hint_sources=["label", "iso_name", "bd_title"])) == HINT_SOURCES
    assert hint_sources_setting(Config(disc_hint_sources=["label"])) == ("label",)
    assert hint_sources_setting(Config(disc_hint_sources=["bogus", "label", "label"])) == ("label",)
    assert hint_sources_setting(Config(disc_hint_sources=[])) == ()


def test_stored_values_win_over_defaults() -> None:
    cfg = Config(
        id=1,
        episode_match_tolerance_seconds=120,
        episode_auto_apply=False,
        tv_auto_apply=False,
        movie_auto_pick_best=True,
        provider_settings={"arm_server": {"enabled": False}},
    )
    assert episode_tolerance(cfg) == 120
    assert switch(cfg, "episode_auto_apply") is False
    assert switch(cfg, "tv_auto_apply") is False
    assert switch(cfg, "movie_auto_pick_best") is True
    assert arm_server_enabled(cfg) is False


def test_tv_auto_apply_reads_its_own_column() -> None:
    assert switch(Config(id=1, tv_auto_apply=False, episode_auto_apply=True), "tv_auto_apply") is False
    assert switch(Config(id=1, tv_auto_apply=True, episode_auto_apply=False), "tv_auto_apply") is True


def test_provider_choices_per_setting() -> None:
    assert provider_choices("episode_sources") == sources_setting(None, "episode_sources")
    assert provider_choices("movie_sources") == online_source_values("movie")
    assert provider_choices("search_provider_tv") == online_source_values("tv")
    assert provider_choices("disc_hint_sources") is None


def test_the_profile_switches_read_a_missing_value_as_its_default() -> None:
    """The profile accessors and the settings route share one reader: a row with no value is the default."""
    from arm_backend.identify.profiles import IdentifyProfileId, auto_apply, auto_pick, episode_auto_apply

    empty = Config(id=1, movie_auto_apply=None, movie_auto_pick_best=None, episode_auto_apply=None)
    assert auto_apply(empty, IdentifyProfileId.MOVIE) is switch(empty, "movie_auto_apply") is True
    assert auto_pick(empty, IdentifyProfileId.MOVIE) is switch(empty, "movie_auto_pick_best") is False
    assert episode_auto_apply(empty) is switch(empty, "episode_auto_apply") is True
