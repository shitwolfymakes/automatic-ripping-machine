"""MusicBrainz genres: which a release and each recording carry, how lookups fetch them, and where identify
stores them."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import datetime, timezone
from typing import Any

import httpx
import pytest
import respx

from arm_backend.metadata.base import ProviderRecord, ProviderRef
from arm_backend.metadata.identity_payload import metadata_with_identity
from arm_backend.metadata.providers.musicbrainz.client import (
    MusicBrainzClient,
    album_genre_lists,
    release_genres,
    track_genres,
)
from arm_common.schemas import GenreVote, MusicMeta, MusicTrackMeta
from tests._services import svc
from arm_common.schemas.music_extension import MusicExtension


def _genre(name: Any, count: Any = None) -> dict[str, Any]:
    entry: dict[str, Any] = {"name": name, "id": f"g-{name}"}
    if count is not None:
        entry["count"] = count
    return entry


def _names(genres: list[GenreVote]) -> list[str]:
    return [g.name for g in genres]


def _dumped(genres: list[GenreVote]) -> list[dict[str, Any]]:
    return [g.model_dump() for g in genres]


# --- release_genres ---


def test_release_and_release_group_votes_add_up_most_votes_first() -> None:
    release = {
        "genres": [_genre("art rock", 2), _genre("electronic", 1)],
        "release-group": {"genres": [_genre("alternative rock", 4), _genre("art rock", 3), _genre("electronic", 1)]},
    }
    # art rock 5, alternative rock 4, electronic 2.
    assert _names(release_genres(release)) == ["Art Rock", "Alternative Rock", "Electronic"]


def test_each_genre_carries_its_summed_votes() -> None:
    release = {
        "genres": [_genre("art rock", 2), _genre("electronic")],
        "release-group": {"genres": [_genre("art rock", 3)]},
    }
    assert release_genres(release) == [GenreVote(name="Art Rock", votes=5), GenreVote(name="Electronic", votes=1)]


def test_ties_go_alphabetically() -> None:
    release = {"genres": [_genre("pop", 1), _genre("jazz", 1), _genre("rock", 2)]}
    assert _names(release_genres(release)) == ["Rock", "Jazz", "Pop"]


def test_every_genre_is_kept_for_the_session_to_limit() -> None:
    release = {"genres": [_genre(f"genre {i}", 20 - i) for i in range(12)]}
    assert _names(release_genres(release)) == [f"Genre {i}" for i in range(12)]


def test_a_genre_without_a_count_is_one_vote() -> None:
    release = {"genres": [_genre("ambient"), _genre("idm", 2)], "release-group": {"genres": [_genre("ambient")]}}
    assert _names(release_genres(release)) == ["Ambient", "Idm"]


def test_a_genre_with_no_votes_left_is_dropped() -> None:
    release = {"genres": [_genre("noise", 0), _genre("drone", -1), _genre("rock", 1)]}
    assert _names(release_genres(release)) == ["Rock"]


def test_a_boolean_count_is_not_a_vote_count() -> None:
    # True is an int to Python; it counts as a missing count (one vote), not as 1 by accident.
    release = {"genres": [_genre("folk", True), _genre("pop", 3)]}
    assert _names(release_genres(release)) == ["Pop", "Folk"]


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
    assert _names(release_genres({"genres": [_genre(name, 1)]})) == [written]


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
    assert _names(release_genres(release)) == []


# --- track_genres: the recording's votes and the album's, counted together ---


def test_a_track_counts_its_recording_votes_with_the_album_votes() -> None:
    # Picard's count: release group 9 + release 1 alternative rock, 5 + 1 art rock, 2 electronic.
    release = {
        "genres": [_genre("alternative rock", 1)],
        "release-group": {"genres": [_genre("alternative rock", 9), _genre("art rock", 5)]},
    }
    track = {"title": "Airbag", "recording": {"genres": [_genre("art rock", 1), _genre("electronic", 2)]}}
    assert _names(track_genres(track, album_genre_lists(release))) == ["Alternative Rock", "Art Rock", "Electronic"]


def test_a_recording_vote_can_outrank_an_album_genre() -> None:
    release = {"release-group": {"genres": [_genre("rock", 3), _genre("pop", 2)]}}
    # pop 2 + 2 overtakes rock 3; ballad, voted on this recording only, does too.
    track = {"recording": {"genres": [_genre("ballad", 5), _genre("pop", 2)]}}
    assert _names(track_genres(track, album_genre_lists(release))) == ["Ballad", "Pop", "Rock"]


def test_a_track_without_an_album_has_its_recording_genres() -> None:
    track = {"recording": {"genres": [_genre("art rock", 1), _genre("alternative rock", 3)]}}
    assert _names(track_genres(track, ())) == ["Alternative Rock", "Art Rock"]


@pytest.mark.parametrize(
    "track",
    [{}, {"recording": None}, {"recording": "rec"}, {"recording": {}}, {"recording": {"genres": []}}],
)
def test_a_track_without_recording_genres_has_the_album_genres(track: dict[str, Any]) -> None:
    release = {"genres": [_genre("dub", 1)]}
    assert _names(track_genres(track, album_genre_lists(release))) == ["Dub"]
    assert _names(track_genres(track, ())) == []


def test_album_genre_lists_reads_the_release_and_its_group() -> None:
    release = {"genres": ["a"], "release-group": {"genres": ["b"]}}
    assert album_genre_lists(release) == (["a"], ["b"])
    assert album_genre_lists({"release-group": "rg"}) == (None, None)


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
    "media": [
        {
            "position": 1,
            "discs": [{"id": "disc-1"}],
            "tracks": [
                {"position": "1", "title": "Airbag", "recording": {"genres": [_genre("electronic", 2)]}},
                {"position": "2", "title": "Paranoid Android", "recording": {"genres": []}},
            ],
        }
    ],
}


# The album's votes: release group 9 alternative rock, 5 + 1 art rock.
_ALBUM_VOTES = [{"name": "Alternative Rock", "votes": 9}, {"name": "Art Rock", "votes": 6}]


@respx.mock
async def test_disc_lookup_fetches_and_projects_the_genres(http_client: httpx.AsyncClient) -> None:
    route = respx.get("https://musicbrainz.org/ws/2/discid/disc-1").mock(
        return_value=httpx.Response(200, json={"releases": [_RELEASE]})
    )
    result = await MusicBrainzClient("arm/test", svc("musicbrainz", http_client)).lookup_disc_id("disc-1")

    assert route.calls.last.request.url.params["inc"] == "artists+recordings+release-groups+genres"
    assert result.extension.music is not None
    assert _dumped(result.extension.music.genres) == _ALBUM_VOTES
    # Each track counts its recording's votes with the album's.
    assert [_dumped(t.genres) for t in result.extension.music.tracks] == [
        [*_ALBUM_VOTES, {"name": "Electronic", "votes": 2}],
        _ALBUM_VOTES,
    ]
    # The raw vote lists stay as MusicBrainz sent them.
    assert result.ref.raw["genres"] == _RELEASE["genres"]


@respx.mock
async def test_release_detail_fetches_and_projects_the_genres(http_client: httpx.AsyncClient) -> None:
    route = respx.get("https://musicbrainz.org/ws/2/release/rel-1").mock(
        return_value=httpx.Response(200, json=_RELEASE)
    )
    result = await MusicBrainzClient("arm/test", svc("musicbrainz", http_client)).get_release("rel-1")

    assert route.calls.last.request.url.params["inc"] == "artists+recordings+labels+release-groups+genres"
    assert result.extension.music is not None
    assert _dumped(result.extension.music.genres) == _ALBUM_VOTES
    assert [_dumped(t.genres) for t in result.extension.music.tracks] == [
        [*_ALBUM_VOTES, {"name": "Electronic", "votes": 2}],
        _ALBUM_VOTES,
    ]


# --- identify stores them in the music section ---


def _music_hit(music: MusicMeta) -> ProviderRecord:
    return ProviderRecord(
        title="OK Computer",
        year=1997,
        kind="music",
        ref=ProviderRef(raw={"id": "rel-1"}, provider="musicbrainz"),
        extension=MusicExtension(kind="music", music=music),
    )


def test_identify_stores_the_genres_in_the_music_section() -> None:
    hit = _music_hit(MusicMeta(artist="Radiohead", album="OK Computer", genres=[GenreVote(name="Art Rock", votes=6)]))
    md = metadata_with_identity({}, hit, identified_at=datetime.now(timezone.utc))
    assert md["music"]["genres"] == [{"name": "Art Rock", "votes": 6}]


def test_a_hit_without_genres_stores_none() -> None:
    md = metadata_with_identity({}, _music_hit(MusicMeta()), identified_at=datetime.now(timezone.utc))
    assert md["music"]["genres"] == []


def test_identify_stores_each_track_genres() -> None:
    tracks = [
        MusicTrackMeta(title="Airbag", genres=[GenreVote(name="Electronic", votes=2)]),
        MusicTrackMeta(title="Paranoid Android"),
    ]
    md = metadata_with_identity({}, _music_hit(MusicMeta(tracks=tracks)), identified_at=datetime.now(timezone.utc))
    assert [t["genres"] for t in md["music"]["tracks"]] == [[{"name": "Electronic", "votes": 2}], []]
