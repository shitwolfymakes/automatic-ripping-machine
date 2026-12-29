"""GET /api/metadata/details."""

from __future__ import annotations

import os
import secrets

os.environ.setdefault("DATABASE_URL", "postgresql://x:x@localhost/x")
os.environ.setdefault("ARM_SERVICE_TOKEN", "tok-service")

import httpx  # noqa: E402
import pytest  # noqa: E402
import respx  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from arm_backend.db import get_session  # noqa: E402
from arm_backend.jwt_utils import issue_access_token  # noqa: E402
from arm_backend.metadata.base import ProviderRecord, ProviderRef  # noqa: E402
from arm_backend.metadata.providers.musicbrainz.client import _music_release  # noqa: E402
from arm_backend.routers import metadata as metadata_router  # noqa: E402
from arm_common import Config, User  # noqa: E402
from arm_common.models.user import GUEST_ROLE  # noqa: E402
from tests._services import online_sources
from tests._fakes import FakeSession  # noqa: E402
from arm_common.schemas.music_extension import MusicExtension, MusicRelease  # noqa: E402

_TVMAZE_SHOW = {
    "id": 1,
    "name": "Kolchak: The Night Stalker",
    "premiered": "1974-09-13",
    "ended": "1975-03-28",
    "summary": "<p>A reporter.</p>",
    "rating": {"average": 8},
    "externals": {"imdb": "tt0071003", "thetvdb": 77170},
    "image": {"medium": "https://static.tvmaze.com/a.jpg"},
    "_embedded": {"cast": [{"person": {"name": "Darren McGavin"}}], "episodes": [{"id": 1}, {"id": 2}]},
}


@pytest.fixture(autouse=True)
def _fresh_cache():
    metadata_router._details_cache.clear()
    yield
    metadata_router._details_cache.clear()


def _client(**keys: str | None) -> tuple[TestClient, dict[str, str], FastAPI]:
    db = FakeSession()
    db.rows["users"] = [
        User(id="usr_admin", username="admin", password_hash="x", password_must_change=False),
        # No Authorization header falls back to the guest account; disabled, it 401s.
        User(
            id="usr_guest",
            username="guest",
            password_hash="x",
            password_must_change=False,
            role=GUEST_ROLE,
            disabled=True,
        ),
    ]
    db.rows["config"] = [Config(id=1, **keys)]
    key = secrets.token_bytes(32)
    app = FastAPI()
    app.state.signing_key = key
    app.state.http = httpx.AsyncClient(timeout=5.0)
    app.state.online_sources = online_sources(app.state.http)
    app.include_router(metadata_router.router)

    async def _override() -> FakeSession:
        return db

    app.dependency_overrides[get_session] = _override
    token, _ = issue_access_token("usr_admin", "admin", key)
    return TestClient(app), {"Authorization": f"Bearer {token}"}, app


@respx.mock
def test_tvmaze_details_return_full_facts() -> None:
    respx.get("https://api.tvmaze.com/shows/1").mock(return_value=httpx.Response(200, json=_TVMAZE_SHOW))
    client, auth, _ = _client()
    with client:
        r = client.get("/api/metadata/details", params={"provider": "tvmaze", "type": "tv", "id": "1"}, headers=auth)
    assert r.status_code == 200, r.text
    [cand] = r.json()["candidates"]
    assert cand["provider"] == "tvmaze"
    assert cand["external_ids"]["tvmaze"] == "1" and cand["external_ids"]["imdb"] == "tt0071003"
    facts = cand["extension"]["facts"]
    assert facts["cast"] == ["Darren McGavin"] and facts["episode_count"] == 2
    assert cand["overview"] == "A reporter." and facts["overview"] is None


@respx.mock
def test_details_route_returns_the_client_facts_for_every_facts_provider() -> None:
    """The candidate's facts are the client's own, byte for byte what the UI posts back."""
    respx.get("https://api.themoviedb.org/3/tv/5").mock(
        return_value=httpx.Response(
            200,
            json={
                "id": 5,
                "name": "Kolchak",
                "overview": "A reporter.",
                "genres": [{"name": "Mystery"}],
                "aggregate_credits": {"cast": [{"name": "A", "order": 0}, {"name": "B", "order": 1}]},
            },
        )
    )
    respx.get("https://www.omdbapi.com/").mock(
        return_value=httpx.Response(
            200,
            json={"Response": "True", "Title": "T", "Year": "1974-1975", "Plot": "P.", "Genre": "Drama, Horror"},
        )
    )
    respx.post("https://api4.thetvdb.com/v4/login").mock(
        return_value=httpx.Response(200, json={"status": "success", "data": {"token": "t"}})
    )
    respx.get("https://api4.thetvdb.com/v4/series/9/extended").mock(
        return_value=httpx.Response(
            200,
            json={
                "data": {
                    "id": 9,
                    "name": "S",
                    "genres": [{"name": "Horror"}],
                    "characters": [{"personName": "A", "peopleType": "Actor", "sort": 0}],
                }
            },
        )
    )
    respx.get("https://api.tvmaze.com/shows/1").mock(return_value=httpx.Response(200, json=_TVMAZE_SHOW))
    client, auth, _ = _client(
        provider_settings={"tmdb": {"api_key": "k"}, "omdb": {"api_key": "k"}, "tvdb": {"api_key": "k"}}
    )
    expected = {
        ("tmdb", "5"): ("A reporter.", {"genres": ["Mystery"], "cast": ["A", "B"]}),
        ("omdb", "tt0071003"): ("P.", {"end_year": 1975, "genres": ["Drama", "Horror"]}),
        ("tvdb", "9"): (None, {"genres": ["Horror"], "cast": ["A"]}),
        ("tvmaze", "1"): ("A reporter.", {"end_year": 1975, "rating": 8.0, "episode_count": 2}),
    }
    with client:
        for (provider, ident), (overview, want) in expected.items():
            params = {"provider": provider, "type": "tv", "id": ident}
            r = client.get("/api/metadata/details", params=params, headers=auth)
            assert r.status_code == 200, provider
            [cand] = r.json()["candidates"]
            facts = cand["extension"]["facts"]
            assert {k: facts[k] for k in want} == want and cand["overview"] == overview, provider


@respx.mock
def test_details_are_cached_per_provider_type_and_id() -> None:
    route = respx.get("https://api.tvmaze.com/shows/1").mock(return_value=httpx.Response(200, json=_TVMAZE_SHOW))
    client, auth, _ = _client()
    params = {"provider": "tvmaze", "type": "tv", "id": "1"}
    with client:
        client.get("/api/metadata/details", params=params, headers=auth)
        r = client.get("/api/metadata/details", params=params, headers=auth)
    assert r.json()["candidates"][0]["title"] == "Kolchak: The Night Stalker"
    assert route.call_count == 1


@respx.mock
def test_details_errors_are_reported_and_not_cached() -> None:
    route = respx.get("https://api.tvmaze.com/shows/1").mock(
        side_effect=[httpx.Response(400), httpx.Response(200, json=_TVMAZE_SHOW)]
    )
    client, auth, _ = _client()
    params = {"provider": "tvmaze", "type": "tv", "id": "1"}
    with client:
        first = client.get("/api/metadata/details", params=params, headers=auth).json()
        second = client.get("/api/metadata/details", params=params, headers=auth).json()
    assert first["candidates"] == [] and "tvmaze" in first["detail"]
    assert len(second["candidates"]) == 1
    assert route.call_count == 2


def test_details_missing_key_is_a_200_with_a_message() -> None:
    client, auth, _ = _client()
    with client:
        r = client.get("/api/metadata/details", params={"provider": "tvdb", "type": "tv", "id": "9"}, headers=auth)
    assert r.status_code == 200
    assert r.json() == {"candidates": [], "detail": "no tvdb key configured", "has_more": False}


@respx.mock
def test_details_transport_error_is_reported() -> None:
    respx.get("https://api.tvmaze.com/shows/1").mock(side_effect=httpx.ConnectError("boom"))
    client, auth, _ = _client()
    with client:
        r = client.get("/api/metadata/details", params={"provider": "tvmaze", "type": "tv", "id": "1"}, headers=auth)
    assert r.json()["candidates"] == [] and r.json()["detail"]


def test_details_bad_params() -> None:
    client, auth, _ = _client(provider_settings={"tmdb": {"api_key": "k"}})
    with client:
        assert (
            client.get(
                "/api/metadata/details", params={"provider": "imdb", "type": "tv", "id": "1"}, headers=auth
            ).status_code
            == 422
        )
        assert (
            client.get(
                "/api/metadata/details", params={"provider": "tvmaze", "type": "movie", "id": "1"}, headers=auth
            ).status_code
            == 400
        )
        assert (
            client.get("/api/metadata/details", params={"provider": "tmdb", "type": "tv"}, headers=auth).status_code
            == 422
        )


@pytest.mark.parametrize("bad", ["1/episodes", "", "a b", "x" * 33])
def test_details_rejects_malformed_id(bad: str) -> None:
    client, auth, _ = _client()
    with client:
        r = client.get("/api/metadata/details", params={"provider": "tvmaze", "type": "tv", "id": bad}, headers=auth)
    assert r.status_code == 422


def test_details_source_without_details_capability_is_400() -> None:
    class _NoDetails:
        id = "tvmaze"
        media_types = frozenset({"tv"})
        requires_key = None

        def configured(self, cfg: Config) -> None:
            return None

    client, auth, app = _client()
    app.state.online_sources = {"tvmaze": _NoDetails()}
    with client:
        r = client.get("/api/metadata/details", params={"provider": "tvmaze", "type": "tv", "id": "1"}, headers=auth)
    assert r.status_code == 400


def test_details_requires_auth() -> None:
    client, _, _ = _client()
    with client:
        assert (
            client.get("/api/metadata/details", params={"provider": "tvmaze", "type": "tv", "id": "1"}).status_code
            == 401
        )


@respx.mock
def test_tvdb_details_candidate_with_object_status_is_200() -> None:
    respx.post("https://api4.thetvdb.com/v4/login").mock(
        return_value=httpx.Response(200, json={"data": {"token": "t"}})
    )
    respx.get("https://api4.thetvdb.com/v4/series/9/extended").mock(
        return_value=httpx.Response(
            200,
            json={"data": {"id": 9, "name": "Show", "year": "2001", "status": {"id": 1, "name": "Ended"}}},
        )
    )
    client, auth, _ = _client(provider_settings={"tvdb": {"api_key": "k"}})
    with client:
        r = client.get("/api/metadata/details", params={"provider": "tvdb", "type": "tv", "id": "9"}, headers=auth)
    assert r.status_code == 200, r.text
    [cand] = r.json()["candidates"]
    assert cand["provider_id"] == "9"
    assert cand["extension"]["kind"] == "video" and cand["extension"]["facts"]["end_year"] is None


def test_to_candidate_video_has_no_extension() -> None:
    result = ProviderRecord(
        title="Heat",
        year=1995,
        kind="movie",
        ref=ProviderRef(
            raw={"id": 949, "status": "Released", "format": "x", "country": "US", "track_count": 3}, provider="tmdb"
        ),
    )
    cand = metadata_router._to_candidate(result)
    assert cand.extension is None


def test_to_candidate_music_keeps_release_fields() -> None:
    result = ProviderRecord(
        title="Wish You Were Here",
        year=1975,
        kind="music",
        ref=ProviderRef(provider="musicbrainz"),
        extension=MusicExtension(
            kind="music",
            release=MusicRelease(release_type="Album", format="CD", country="GB", status="Official", track_count=5),
        ),
    )
    cand = metadata_router._to_candidate(result)
    assert cand.extension is not None and cand.extension.model_dump() == {
        "kind": "music",
        "release": {
            "release_type": "Album",
            "format": "CD",
            "country": "GB",
            "status": "Official",
            "track_count": 5,
            "disc_count": None,
            "catalog_number": None,
            "barcode": None,
        },
    }


def test_to_candidate_music_without_release_group_or_count() -> None:
    release = _music_release(
        {"id": "mb-3", "release-group": "junk"}, track_count="5", disc_count=None, catalog_number=None
    )
    result = ProviderRecord(title="X", year=None, kind="music", extension=MusicExtension(kind="music", release=release))
    cand = metadata_router._to_candidate(result)
    assert cand.extension is not None
    assert cand.extension.release.release_type is None and cand.extension.release.track_count is None
