"""TheDiscDB snapshot entries as identification reads them: the lookup by fingerprint, and the release's IMDb id,
kind, title and year."""

from __future__ import annotations

from typing import Any

from arm_backend.metadata.providers.thediscdb.lookup import (
    external_imdb_id,
    int_or_none,
    release_identity,
    release_kind,
    snapshot_lookup,
)
from arm_backend.metadata.providers.thediscdb.snapshot import DiscMapMatch
from tests._strategy_fakes import video_disc


def _release_match(**overrides: Any) -> DiscMapMatch:
    base: dict[str, Any] = dict(
        kind="movie", title_slug="round-midnight-1986", release_slug="r", disc={}, metadata={}, release={}
    )
    base.update(overrides)
    return DiscMapMatch(**base)


def test_external_imdb_id_returns_id() -> None:
    match = _release_match(metadata={"ExternalIds": {"Imdb": "tt0090557", "Tmdb": "14670"}})
    assert external_imdb_id(match) == "tt0090557"


def test_external_imdb_id_malformed_or_missing_returns_none() -> None:
    # ExternalIds as a non-dict (malformed third-party JSON) must not raise.
    assert external_imdb_id(_release_match(metadata={"ExternalIds": "garbage"})) is None
    assert external_imdb_id(_release_match(metadata={"ExternalIds": {"Imdb": ""}})) is None


def test_int_or_none_reads_snapshot_numbers() -> None:
    assert int_or_none("3") == 3
    assert int_or_none(4) == 4
    assert int_or_none("") is None
    assert int_or_none(None) is None
    assert int_or_none("x") is None
    assert int_or_none([1]) is None


def test_release_kind_maps_thediscdb_directories() -> None:
    assert release_kind(_release_match(kind="movies")) == "movie"
    assert release_kind(_release_match(kind="movie")) == "movie"
    assert release_kind(_release_match(kind="series")) == "tv"
    assert release_kind(_release_match(kind="tv")) == "tv"


def test_release_identity_prefers_metadata_then_slug() -> None:
    assert release_identity(_release_match(metadata={"Title": "Round Midnight", "Year": 1986})) == (
        "Round Midnight",
        1986,
    )
    assert release_identity(_release_match(metadata={"Title": "Round Midnight", "Year": "1986"})) == (
        "Round Midnight",
        1986,
    )
    assert release_identity(_release_match(metadata={}, title_slug="round-midnight-1986")) == ("Round Midnight", 1986)
    # A later number is part of the title, bounded as a release year is.
    assert release_identity(_release_match(metadata={}, title_slug="blade-runner-2049"))[1] is None
    assert release_identity(_release_match(metadata={}, title_slug="lost")) == ("Lost", None)
    assert release_identity(_release_match(metadata={}, title_slug="")) == (None, None)


def test_release_identity_keeps_a_title_that_ends_in_a_year() -> None:
    """The slug's trailing number is a year suffix, not the tail of the title -- unless it is. This names the
    completed folder, so "Blade Runner 2049" must not become "Blade Runner"."""
    assert release_identity(_release_match(metadata={}, title_slug="blade-runner-2049")) == ("Blade Runner 2049", None)
    # TheDiscDB's own Year settles the ambiguous ones either way.
    assert release_identity(_release_match(metadata={"Year": 2017}, title_slug="blade-runner-2049")) == (
        "Blade Runner 2049",
        2017,
    )
    assert release_identity(_release_match(metadata={"Year": 2017}, title_slug="blade-runner-2049-2017")) == (
        "Blade Runner 2049",
        2017,
    )
    assert release_identity(_release_match(metadata={"Year": 1975}, title_slug="death-race-2000")) == (
        "Death Race 2000",
        1975,
    )
    # A year-only title keeps its suffix read as the year, the one reading the slug alone supports.
    assert release_identity(_release_match(metadata={}, title_slug="1917-2019")) == ("1917", 2019)


def test_snapshot_lookup_reads_the_snapshot_at_the_configured_path(monkeypatch: Any, tmp_path: Any) -> None:
    monkeypatch.setenv("ARM_THEDISCDB_PATH", str(tmp_path))
    assert snapshot_lookup(video_disc(thediscdb="ABC")) is None  # no index built
    assert snapshot_lookup(video_disc()) is None  # no fingerprint
