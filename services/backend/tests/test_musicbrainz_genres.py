"""MusicBrainz genres: which a release carries, how lookups fetch them, and where identify stores them."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import datetime, timezone
from typing import Any

import httpx
import pytest
import respx

from arm_backend.metadata.base import MetadataResult
from arm_backend.metadata.identity_payload import metadata_with_identity
from arm_backend.metadata.musicbrainz import MusicBrainzClient, release_genres


def _genre(name: Any, count: Any = None) -> dict[str, Any]:
    entry: dict[str, Any] = {"name": name, "id": f"g-{name}"}
    if count is not None:
        entry["count"] = count
    return entry


# --- release_genres ---


def test_release_and_release_group_votes_add_up_most_votes_first() -> None:
    release = {
        "genres": [_genre("art rock", 2), _genre("electronic", 1)],
        "release-group": {"genres": [_genre("alternative rock", 4), _genre("art rock", 3), _genre("electronic", 1)]},
    }
    # art rock 5, alternative rock 4, electronic 2.
    assert release_genres(release) == ["Art Rock", "Alternative Rock", "Electronic"]


def test_ties_go_alphabetically() -> None:
    release = {"genres": [_genre("pop", 1), _genre("jazz", 1), _genre("rock", 2)]}
    assert release_genres(release) == ["Rock", "Jazz", "Pop"]


def test_at_most_five_genres() -> None:
    release = {"genres": [_genre(f"genre {i}", 10 - i) for i in range(8)]}
    assert release_genres(release) == ["Genre 0", "Genre 1", "Genre 2", "Genre 3", "Genre 4"]


def test_a_genre_without_a_count_is_one_vote() -> None:
    release = {"genres": [_genre("ambient"), _genre("idm", 2)], "release-group": {"genres": [_genre("ambient")]}}
    assert release_genres(release) == ["Ambient", "Idm"]


def test_a_genre_with_no_votes_left_is_dropped() -> None:
    release = {"genres": [_genre("noise", 0), _genre("drone", -1), _genre("rock", 1)]}
    assert release_genres(release) == ["Rock"]


def test_a_boolean_count_is_not_a_vote_count() -> None:
    # True is an int to Python; it counts as a missing count (one vote), not as 1 by accident.
    release = {"genres": [_genre("folk", True), _genre("pop", 3)]}
    assert release_genres(release) == ["Pop", "Folk"]


@pytest.mark.parametrize(
    ("name", "written"),
    [
        ("hip hop", "Hip Hop"),
        ("r&b", "R&B"),
        ("drum and bass", "Drum And Bass"),
        ("rock 'n' roll", "Rock 'n' Roll"),
        ("lo-fi", "Lo-Fi"),
        ("80s pop", "80s Pop"),
        ("EDM", "EDM"),
        ("  synth-pop ", "Synth-Pop"),
    ],
)
def test_each_word_starts_with_a_capital(name: str, written: str) -> None:
    assert release_genres({"genres": [_genre(name, 1)]}) == [written]


@pytest.mark.parametrize(
    "release",
    [
        {},
        {"genres": None, "release-group": None},
        {"genres": "rock", "release-group": "rg"},
        {"genres": ["rock", None, 3], "release-group": {"genres": {"name": "rock"}}},
        {"genres": [_genre(None, 3), _genre("", 3), _genre("   ", 3), _genre(7, 3)]},
    ],
)
def test_odd_shapes_carry_no_genres(release: dict[str, Any]) -> None:
    assert release_genres(release) == []


# --- the lookups ask for genres and project them ---


@pytest.fixture
async def http_client() -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient(timeout=5.0) as client:
        yield client


_RELEASE = {
    "id": "rel-1",
    "title": "OK Computer",
    "date": "1997-05-21",
    "artist-credit": [{"name": "Radiohead"}],
    "genres": [_genre("art rock", 1)],
    "release-group": {"id": "rg-1", "genres": [_genre("alternative rock", 9), _genre("art rock", 5)]},
    "media": [{"position": 1, "discs": [{"id": "disc-1"}], "tracks": [{"position": "1", "title": "Airbag"}]}],
}


@respx.mock
async def test_disc_lookup_fetches_and_projects_the_genres(http_client: httpx.AsyncClient) -> None:
    route = respx.get("https://musicbrainz.org/ws/2/discid/disc-1").mock(
        return_value=httpx.Response(200, json={"releases": [_RELEASE]})
    )
    result = await MusicBrainzClient("arm/test", http_client).lookup_disc_id("disc-1")

    assert route.calls.last.request.url.params["inc"] == "artists+recordings+release-groups+genres"
    assert result.payload["genre_names"] == ["Alternative Rock", "Art Rock"]
    # The raw vote lists stay as MusicBrainz sent them.
    assert result.payload["genres"] == _RELEASE["genres"]


@respx.mock
async def test_release_detail_fetches_and_projects_the_genres(http_client: httpx.AsyncClient) -> None:
    route = respx.get("https://musicbrainz.org/ws/2/release/rel-1").mock(
        return_value=httpx.Response(200, json=_RELEASE)
    )
    result = await MusicBrainzClient("arm/test", http_client).get_release("rel-1")

    assert route.calls.last.request.url.params["inc"] == "artists+recordings+labels+release-groups+genres"
    assert result.payload["genre_names"] == ["Alternative Rock", "Art Rock"]


# --- identify stores them in the music section ---


def _music_hit(payload: dict[str, Any]) -> MetadataResult:
    return MetadataResult(title="OK Computer", year=1997, kind="music", payload=payload, provider="musicbrainz")


def test_identify_stores_the_genres_in_the_music_section() -> None:
    hit = _music_hit({"id": "rel-1", "artist": "Radiohead", "album": "OK Computer", "genre_names": ["Art Rock"]})
    md = metadata_with_identity({}, hit, identified_at=datetime.now(timezone.utc))
    assert md["music"]["genres"] == ["Art Rock"]


def test_a_hit_without_genres_stores_none() -> None:
    md = metadata_with_identity({}, _music_hit({"id": "rel-1"}), identified_at=datetime.now(timezone.utc))
    assert md["music"]["genres"] == []
