"""GET /api/metadata/search, /lookup, /music/search."""

from __future__ import annotations

import inspect
import secrets
import unittest.mock as mock


import httpx
import pytest
import respx
from fastapi import FastAPI
from fastapi.testclient import TestClient

from arm_backend.db import get_session
from arm_backend.external_http import build_service_http
from arm_backend.jwt_utils import issue_access_token
from arm_backend.metadata import musicbrainz as mb_mod
from arm_backend.metadata import omdb as omdb_mod
from arm_backend.external_http import LookupError as MetaLookupError
from arm_backend.metadata.base import MetadataResult
from arm_backend.routers import metadata as metadata_router
from arm_common import Config, ExternalService, User
from arm_common.schemas import MusicMeta, MusicTrackMeta
from arm_common.models.user import GUEST_ROLE

from tests._fakes import FakeSession
from tests._services import make_dispatcher, online_sources


@pytest.fixture
def signing_key() -> bytes:
    return secrets.token_bytes(32)


def _seed(db: FakeSession, **keys: str | None) -> None:
    db.rows["users"] = [User(id="usr_admin", username="admin", password_hash="x", password_must_change=False)]
    db.rows["config"] = [Config(id=1, musicbrainz_user_agent="arm/test", **keys)]


def _make_app(signing_key: bytes, db: FakeSession) -> tuple[FastAPI, str]:
    app = FastAPI()
    app.state.signing_key = signing_key
    app.state.http = httpx.AsyncClient(timeout=5.0)
    # The routes read the registry off the dispatcher, so one wiring line
    # serves both and they cannot disagree about order or enablement.
    app.state.external_http = build_service_http(app.state.http)
    app.state.dispatcher = make_dispatcher(app.state.http, services=app.state.external_http)
    app.include_router(metadata_router.router)

    async def _override() -> FakeSession:
        return db

    app.dependency_overrides[get_session] = _override
    token, _ = issue_access_token("usr_admin", "admin", signing_key)
    return app, token


def _auth(t: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {t}"}


@respx.mock
def test_search_tmdb_returns_candidates(signing_key: bytes) -> None:
    respx.get("https://api.themoviedb.org/3/search/movie").mock(
        return_value=httpx.Response(
            200,
            json={
                "results": [
                    {"title": "The Matrix", "release_date": "1999-03-31", "id": 603, "poster_path": "/a.jpg"},
                ]
            },
        )
    )
    db = FakeSession()
    _seed(db, tmdb_api_key="k")
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get("/api/metadata/search", params={"title": "matrix", "type": "movie"}, headers=_auth(token))
    assert r.status_code == 200, r.text
    cands = r.json()["candidates"]
    assert cands[0]["title"] == "The Matrix"
    assert cands[0]["poster_url"]


def test_search_no_key_returns_400(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db, tmdb_api_key=None)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get("/api/metadata/search", params={"title": "x", "type": "movie"}, headers=_auth(token))
    assert r.status_code == 400
    assert r.json()["detail"] == "no tmdb key configured"


def test_search_no_key_names_chosen_provider(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db, search_provider_movie="omdb", tmdb_api_key=None, omdb_api_key=None)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get("/api/metadata/search", params={"title": "x"}, headers=_auth(token))
    assert r.status_code == 400
    assert r.json()["detail"] == "no omdb key configured"


@respx.mock
def test_search_provider_error_returns_200_empty(signing_key: bytes) -> None:
    respx.get("https://api.themoviedb.org/3/search/movie").mock(side_effect=httpx.ConnectError("down"))
    db = FakeSession()
    _seed(db, tmdb_api_key="k")
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get("/api/metadata/search", params={"title": "x", "type": "movie"}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["candidates"] == []
    assert r.json()["detail"]


def test_search_unknown_type_returns_422(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db, tmdb_api_key="k")
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get("/api/metadata/search", params={"title": "x", "type": "bogus"}, headers=_auth(token))
    assert r.status_code == 422


@respx.mock
def test_lookup_by_imdb_id(signing_key: bytes) -> None:
    respx.get("https://www.omdbapi.com/").mock(
        return_value=httpx.Response(200, json={"Response": "True", "Title": "The Matrix", "Year": "1999"})
    )
    db = FakeSession()
    _seed(db, search_provider_movie="omdb", omdb_api_key="k")
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get("/api/metadata/lookup", params={"imdb_id": "tt0133093"}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["candidates"][0]["title"] == "The Matrix"


def test_lookup_neither_param_returns_422(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db, omdb_api_key="k")
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get("/api/metadata/lookup", headers=_auth(token))
    assert r.status_code == 422


def test_lookup_both_params_returns_422(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db, omdb_api_key="k")
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get("/api/metadata/lookup", params={"imdb_id": "tt0133093", "crc64": "abc"}, headers=_auth(token))
    assert r.status_code == 422


@respx.mock
def test_music_search(signing_key: bytes) -> None:
    respx.get("https://musicbrainz.org/ws/2/release").mock(
        return_value=httpx.Response(
            200,
            json={
                "releases": [
                    {"title": "Wish You Were Here", "date": "1975-09-12", "id": "mb-2"},
                ]
            },
        )
    )
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get("/api/metadata/music/search", params={"query": "wish you were here"}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["candidates"][0]["title"] == "Wish You Were Here"


def test_search_unauthenticated_401(signing_key: bytes) -> None:
    """No Authorization header falls back to the guest account; with guest
    access disabled (the seeded default), the request still 401s before the
    route body (and its outbound metadata-provider call) ever runs."""
    db = FakeSession()
    _seed(db, tmdb_api_key="k")
    db.rows["users"].append(
        User(
            id="usr_guest",
            username="guest",
            password_hash="x",
            password_must_change=False,
            role=GUEST_ROLE,
            disabled=True,
        )
    )
    app, _ = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get("/api/metadata/search", params={"title": "x", "type": "movie"})
    assert r.status_code == 401
    assert r.json()["detail"] == "authentication required"


# ---------------------------------------------------------------------------
# Coverage gap-fillers: crc64 lookup, omdb-provider search, no-omdb-key 400,
# music provider error, search tv path
# ---------------------------------------------------------------------------


@respx.mock
def test_lookup_by_crc64(signing_key: bytes) -> None:
    """ArmServerClient.lookup_by_crc64 path."""
    respx.get("https://1337server.pythonanywhere.com/api/v1/").mock(
        return_value=httpx.Response(
            200,
            json={
                "success": True,
                "results": {"0": {"title": "Frozen", "year": 2013, "video_type": "movie"}},
            },
        )
    )
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get("/api/metadata/lookup", params={"crc64": "deadbeef12345678"}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["candidates"][0]["title"] == "Frozen"


@respx.mock
def test_search_tv_with_tvdb_provider(signing_key: bytes) -> None:
    respx.post("https://api4.thetvdb.com/v4/login").mock(
        return_value=httpx.Response(200, json={"data": {"token": "t"}})
    )
    respx.get("https://api4.thetvdb.com/v4/search").mock(
        return_value=httpx.Response(200, json={"data": [{"tvdb_id": "73739", "name": "Lost", "year": "2004"}]})
    )
    db = FakeSession()
    _seed(db, tvdb_api_key="k")
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get(
            "/api/metadata/search",
            params={"title": "lost", "type": "tv", "provider": "tvdb"},
            headers=_auth(token),
        )
    assert r.status_code == 200, r.text
    cand = r.json()["candidates"][0]
    assert cand["title"] == "Lost" and cand["external_ids"]["tvdb"] == "73739"


@respx.mock
def test_search_omdb_provider_returns_candidates(signing_key: bytes) -> None:
    """provider=omdb path in search_metadata."""
    respx.get("https://www.omdbapi.com/").mock(
        return_value=httpx.Response(
            200,
            json={
                "Response": "True",
                "Search": [{"Title": "Blade Runner", "Year": "1982", "imdbID": "tt0083658", "Type": "movie"}],
            },
        )
    )
    db = FakeSession()
    _seed(db, omdb_api_key="k")
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get(
            "/api/metadata/search",
            params={"title": "blade runner", "type": "movie", "provider": "omdb"},
            headers=_auth(token),
        )
    assert r.status_code == 200, r.text
    assert r.json()["candidates"][0]["title"] == "Blade Runner"


def test_lookup_imdb_no_omdb_key_returns_400(signing_key: bytes) -> None:
    """imdb_id path with no key for any listed source → 400 naming the
    provider the operator chose (omdb)."""
    db = FakeSession()
    _seed(db, search_provider_movie="omdb", omdb_api_key=None)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get("/api/metadata/lookup", params={"imdb_id": "tt0133093"}, headers=_auth(token))
    assert r.status_code == 400
    assert r.json()["detail"] == "no omdb key configured"


@respx.mock
def test_music_search_provider_error_returns_200_empty(signing_key: bytes) -> None:
    """MusicBrainz transport error → 200 + empty candidates + detail."""
    respx.get("https://musicbrainz.org/ws/2/release").mock(side_effect=httpx.ConnectError("down"))
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get("/api/metadata/music/search", params={"query": "something"}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["candidates"] == []
    assert r.json()["detail"]


@respx.mock
def test_search_tmdb_tv_candidates(signing_key: bytes) -> None:
    """type=tv hits search_tv_candidates."""
    respx.get("https://api.themoviedb.org/3/search/tv").mock(
        return_value=httpx.Response(
            200,
            json={
                "results": [
                    {"name": "Breaking Bad", "first_air_date": "2008-01-20", "id": 1396},
                ]
            },
        )
    )
    db = FakeSession()
    _seed(db, tmdb_api_key="k")
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get("/api/metadata/search", params={"title": "breaking bad", "type": "tv"}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["candidates"][0]["title"] == "Breaking Bad"


@respx.mock
def test_tv_search_falls_back_when_the_tv_provider_has_no_adapter(signing_key: bytes) -> None:
    """A row may hold an id the registry does not know (a downgrade, a hand edit); the box falls back to the first usable ranked source."""
    tmdb_route = respx.get("https://api.themoviedb.org/3/search/tv").mock(
        return_value=httpx.Response(
            200, json={"results": [{"name": "Lost", "first_air_date": "2004-09-22", "id": 4607}]}
        )
    )
    db = FakeSession()
    _seed(db, tmdb_api_key="k", search_provider_tv="bogus")
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get("/api/metadata/search", params={"title": "lost", "type": "tv"}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["candidates"][0]["title"] == "Lost"
    assert tmdb_route.called


def test_search_config_not_initialised_returns_400(signing_key: bytes) -> None:
    """No Config row → search_metadata raises 400."""
    db = FakeSession()
    db.rows["users"] = [User(id="usr_admin", username="admin", password_hash="x", password_must_change=False)]
    # no config row
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get("/api/metadata/search", params={"title": "x", "type": "movie"}, headers=_auth(token))
    assert r.status_code == 400
    assert "config" in r.json()["detail"].lower()


def test_lookup_config_not_initialised_returns_400(signing_key: bytes) -> None:
    """No Config row → lookup_metadata raises 400."""
    db = FakeSession()
    db.rows["users"] = [User(id="usr_admin", username="admin", password_hash="x", password_must_change=False)]
    # no config row
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get("/api/metadata/lookup", params={"imdb_id": "tt0133093"}, headers=_auth(token))
    assert r.status_code == 400
    assert "config" in r.json()["detail"].lower()


def test_music_search_lookup_error_returns_200_empty(signing_key: bytes) -> None:
    """MetaLookupError in search_music → 200 + empty + detail."""
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with mock.patch.object(mb_mod.MusicBrainzClient, "search_releases", side_effect=MetaLookupError("mb down")):
        with TestClient(app) as c:
            r = c.get("/api/metadata/music/search", params={"query": "x"}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["candidates"] == []
    assert "mb down" in r.json()["detail"]


def test_lookup_lookup_error_returns_200_empty(signing_key: bytes) -> None:
    """MetaLookupError in lookup_metadata → 200 + empty + detail."""
    db = FakeSession()
    _seed(db, search_provider_movie="omdb", omdb_api_key="k")
    app, token = _make_app(signing_key, db)
    with mock.patch.object(omdb_mod.OMDBClient, "lookup_by_imdb_id", side_effect=MetaLookupError("omdb miss")):
        with TestClient(app) as c:
            r = c.get("/api/metadata/lookup", params={"imdb_id": "tt0133093"}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["candidates"] == []
    assert "omdb miss" in r.json()["detail"]


# ---------------------------------------------------------------------------
# GET /api/metadata/music/{release_id} — release detail by MBID
# ---------------------------------------------------------------------------


@respx.mock
def test_music_release_detail_ok(signing_key: bytes) -> None:
    respx.get("https://musicbrainz.org/ws/2/release/f5093c06-23e3-404f-aeaa-40f72885ee3a").mock(
        return_value=httpx.Response(
            200,
            json={
                "id": "f5093c06-23e3-404f-aeaa-40f72885ee3a",
                "title": "The Dark Side of the Moon",
                "date": "1973-03-01",
                "artist-credit": [{"name": "Pink Floyd"}],
                "media": [
                    {
                        "tracks": [
                            {
                                "position": "1",
                                "title": "Speak to Me",
                                "recording": {"genres": [{"name": "psychedelic rock", "count": 2}]},
                            }
                        ]
                    }
                ],
                "release-group": {"genres": [{"name": "progressive rock", "count": 7}]},
            },
        )
    )
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get("/api/metadata/music/f5093c06-23e3-404f-aeaa-40f72885ee3a", headers=_auth(token))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["release_id"] == "f5093c06-23e3-404f-aeaa-40f72885ee3a"
    assert body["title"] == "The Dark Side of the Moon"
    assert body["year"] == 1973
    assert body["artist"] == "Pink Floyd"
    # The detail view must carry the track listing get_release fetched.
    assert len(body["tracks"]) > 0
    assert body["tracks"][0]["title"] == "Speak to Me"
    assert body["tracks"][0]["position"] == 1
    # Applying the release from the detail view stores these for the genre tag.
    assert body["genres"] == [{"name": "Progressive Rock", "votes": 7}]
    # The track counts its recording's votes with the album's.
    assert body["tracks"][0]["genres"] == [
        {"name": "Progressive Rock", "votes": 7},
        {"name": "Psychedelic Rock", "votes": 2},
    ]


# ---------------------------------------------------------------------------
# imdb-id round-trip: TMDb search enrichment + provider-driven lookup
# ---------------------------------------------------------------------------


@respx.mock
def test_search_tmdb_candidates_carry_imdb_id(signing_key: bytes) -> None:
    """TMDb search candidates are enriched with their imdb_id (via external_ids),
    and _to_candidate prefers it: provider_id is the imdb id, not the tmdb id."""
    respx.get("https://api.themoviedb.org/3/search/movie").mock(
        return_value=httpx.Response(
            200,
            json={"results": [{"id": 1726, "title": "Iron Man", "release_date": "2008-04-30"}]},
        )
    )
    respx.get("https://api.themoviedb.org/3/movie/1726").mock(
        return_value=httpx.Response(200, json={"id": 1726, "external_ids": {"imdb_id": "tt0371746"}})
    )
    db = FakeSession()
    _seed(db, search_provider_movie="tmdb", tmdb_api_key="k")
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get("/api/metadata/search", params={"title": "iron man", "type": "movie"}, headers=_auth(token))
    assert r.status_code == 200, r.text
    cands = r.json()["candidates"]
    assert cands[0]["title"] == "Iron Man"
    assert cands[0]["provider_id"] == "tt0371746"


@respx.mock
def test_search_tmdb_enrichment_failure_is_tolerated(signing_key: bytes) -> None:
    """One candidate's external_ids fetch failing (500) must not fail the whole
    search (200). The failed candidate is NOT enriched with an imdb id — its
    imdb_id stays None, so _to_candidate falls back to the bare tmdb id; the
    other candidate keeps its enriched imdb id."""
    respx.get("https://api.themoviedb.org/3/search/movie").mock(
        return_value=httpx.Response(
            200,
            json={
                "results": [
                    {"id": 1726, "title": "Iron Man", "release_date": "2008-04-30"},
                    {"id": 1727, "title": "Iron Man 2", "release_date": "2010-04-28"},
                ]
            },
        )
    )
    respx.get("https://api.themoviedb.org/3/movie/1726").mock(
        return_value=httpx.Response(200, json={"id": 1726, "external_ids": {"imdb_id": "tt0371746"}})
    )
    respx.get("https://api.themoviedb.org/3/movie/1727").mock(return_value=httpx.Response(500))
    db = FakeSession()
    _seed(db, search_provider_movie="tmdb", tmdb_api_key="k")
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get("/api/metadata/search", params={"title": "iron man", "type": "movie"}, headers=_auth(token))
    assert r.status_code == 200, r.text
    cands = r.json()["candidates"]
    assert cands[0]["provider_id"] == "tt0371746"
    # Enrichment failed for 1727 → no imdb id; _to_candidate falls back to the
    # tmdb id, and critically it is NOT the failed-but-tolerated imdb value.
    assert cands[1]["provider_id"] == "1727"


@respx.mock
def test_lookup_uses_tmdb_find_when_provider_tmdb(signing_key: bytes) -> None:
    """search_provider_movie=tmdb → /lookup?imdb_id resolves via TMDb /find."""
    respx.get("https://api.themoviedb.org/3/find/tt0371746").mock(
        return_value=httpx.Response(
            200,
            json={"movie_results": [{"id": 1726, "title": "Iron Man", "release_date": "2008-04-30"}]},
        )
    )
    db = FakeSession()
    _seed(db, search_provider_movie="tmdb", tmdb_api_key="k")
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get("/api/metadata/lookup", params={"imdb_id": "tt0371746"}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["candidates"][0]["title"] == "Iron Man"


@respx.mock
def test_lookup_uses_omdb_when_tmdb_unkeyed(signing_key: bytes) -> None:
    """No TMDb key, OMDb keyed → /lookup?imdb_id resolves via OMDb i= (walk)."""
    respx.get("https://www.omdbapi.com/").mock(
        return_value=httpx.Response(
            200,
            json={
                "Response": "True",
                "Title": "Iron Man",
                "Year": "2008",
                "Type": "movie",
                "imdbID": "tt0371746",
            },
        )
    )
    db = FakeSession()
    _seed(db, search_provider_movie="omdb", omdb_api_key="k")
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get("/api/metadata/lookup", params={"imdb_id": "tt0371746"}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["candidates"][0]["title"] == "Iron Man"


def test_music_release_route_uses_shared_handler(signing_key: bytes) -> None:
    """The release route reads the app's shared MusicBrainz handler, with ARM's
    User-Agent on the request, not a client of its own."""
    seen: list[tuple[str, dict[str, str]]] = []

    class _Handler:
        name = ExternalService.MUSICBRAINZ

        async def get_json(self, url: str, *, params=None, headers=None, **_: object) -> dict:  # type: ignore[no-untyped-def]
            seen.append((url, dict(headers or {})))
            return {
                "id": "c0ffee00-0b1c-4c2a-9a63-2d8e1f0c7b11",
                "title": "Album",
                "date": "2001",
                "artist-credit": [],
                "media": [],
            }

    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    app.state.external_http[ExternalService.MUSICBRAINZ] = _Handler()
    with TestClient(app) as c:
        r = c.get("/api/metadata/music/c0ffee00-0b1c-4c2a-9a63-2d8e1f0c7b11", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert seen[0][0].endswith("/release/c0ffee00-0b1c-4c2a-9a63-2d8e1f0c7b11")
    assert seen[0][1]["User-Agent"] == metadata_router.MUSICBRAINZ_USER_AGENT


@respx.mock
def test_music_release_detail_404(signing_key: bytes) -> None:
    """Unknown MBID → upstream 404 → 404."""
    respx.get("https://musicbrainz.org/ws/2/release/00000000-0000-4000-8000-000000000000").mock(
        return_value=httpx.Response(404)
    )
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get("/api/metadata/music/00000000-0000-4000-8000-000000000000", headers=_auth(token))
    assert r.status_code == 404, r.text


@respx.mock
def test_music_release_detail_unavailable_502(signing_key: bytes) -> None:
    """Transport failure (collapsed into LookupError by _get) → 502, not 404."""
    respx.get("https://musicbrainz.org/ws/2/release/f5093c06-23e3-404f-aeaa-40f72885ee3a").mock(
        side_effect=httpx.ConnectError("boom")
    )
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get("/api/metadata/music/f5093c06-23e3-404f-aeaa-40f72885ee3a", headers=_auth(token))
    assert r.status_code == 502, r.text


@respx.mock
def test_music_search_threads_artist_and_track_count(signing_key: bytes) -> None:
    route = respx.get("https://musicbrainz.org/ws/2/release").mock(
        return_value=httpx.Response(200, json={"releases": []})
    )
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get(
            "/api/metadata/music/search",
            params={"query": "abbey road", "artist": "the beatles", "track_count": 17},
            headers=_auth(token),
        )
    assert r.status_code == 200, r.text
    sent = route.calls.last.request.url.params["query"]
    assert "abbey road" in sent
    assert 'artist:"the beatles"' in sent
    assert "tracks:17" in sent


@respx.mock
def test_music_detail_maps_enriched_fields(signing_key: bytes) -> None:
    respx.get("https://musicbrainz.org/ws/2/release/a3c2c9a0-9b8d-4a7e-8b0e-1f2d3c4b5a69").mock(
        return_value=httpx.Response(
            200,
            json={
                "id": "a3c2c9a0-9b8d-4a7e-8b0e-1f2d3c4b5a69",
                "title": "Abbey Road",
                "date": "1969-09-26",
                "artist-credit": [{"name": "The Beatles"}],
                "country": "GB",
                "barcode": "0094638246619",
                "status": "Official",
                "label-info": [{"catalog-number": "PCS 7088"}],
                "media": [{"format": "CD", "tracks": [{"position": "1", "title": "Come Together", "length": 259000}]}],
            },
        )
    )
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get("/api/metadata/music/a3c2c9a0-9b8d-4a7e-8b0e-1f2d3c4b5a69", headers=_auth(token))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["country"] == "GB"
    assert body["barcode"] == "0094638246619"
    assert body["status"] == "Official"
    assert body["catalog_number"] == "PCS 7088"
    assert body["format"] == "CD"
    assert body["disc_count"] == 1
    assert body["track_count"] == 1
    assert body["tracks"][0]["length_ms"] == 259000
    assert body["tracks"][0]["disc_number"] == 1


def _present(ids: dict[str, str | None]) -> dict[str, str]:
    return {k: v for k, v in ids.items() if v is not None}


@respx.mock
def test_tv_search_candidates_carry_all_ids(signing_key: bytes) -> None:
    respx.get("https://api.themoviedb.org/3/search/tv").mock(
        return_value=httpx.Response(
            200,
            json={"results": [{"id": 5084, "name": "Kolchak: The Night Stalker", "first_air_date": "1974-09-13"}]},
        )
    )
    respx.get("https://api.themoviedb.org/3/tv/5084").mock(
        return_value=httpx.Response(200, json={"id": 5084, "external_ids": {"imdb_id": "tt0071003", "tvdb_id": 77170}})
    )
    db = FakeSession()
    _seed(db, tmdb_api_key="k")
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get("/api/metadata/search", params={"title": "kolchak", "type": "tv"}, headers=_auth(token))
    assert r.status_code == 200, r.text
    [cand] = r.json()["candidates"]
    assert _present(cand["external_ids"]) == {
        "tmdb": "5084",
        "imdb": "tt0071003",
        "tvdb": "77170",
        "tmdb_kind": "tv",
    }


@respx.mock
def test_omdb_candidates_carry_imdb_without_tmdb_kind(signing_key: bytes) -> None:
    respx.get("https://www.omdbapi.com/").mock(
        return_value=httpx.Response(
            200,
            json={
                "Response": "True",
                "Search": [{"Title": "Blade Runner", "Year": "1982", "imdbID": "tt0083658", "Type": "movie"}],
            },
        )
    )
    db = FakeSession()
    _seed(db, omdb_api_key="k")
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get(
            "/api/metadata/search",
            params={"title": "blade runner", "type": "movie", "provider": "omdb"},
            headers=_auth(token),
        )
    assert r.status_code == 200, r.text
    [cand] = r.json()["candidates"]
    assert _present(cand["external_ids"]) == {"imdb": "tt0083658"}


def test_search_provider_literal_matches_registry() -> None:
    """One spelling of the movie/TV source ids: the OpenAPI enum
    and the registry cannot drift apart."""
    from typing import get_args

    from arm_backend.metadata.source_selection import known_source_ids

    reg = online_sources(httpx.AsyncClient())
    assert set(get_args(metadata_router.SearchProvider)) == set(known_source_ids("movie", reg)) | set(
        known_source_ids("tv", reg)
    )


def test_key_check_map_matches_registry_requires_key() -> None:
    """The key-check route's name -> Config attribute map (routers/config.py
    `_KEY_ATTR`) must agree with each keyed source's `requires_key`, so the
    Keys tab checks the same key the source reads."""
    from arm_backend.routers.config import _KEY_ATTR

    reg = online_sources(httpx.AsyncClient())
    for sid, source in reg.items():
        if source.requires_key is not None:
            assert _KEY_ATTR[sid] == source.requires_key, sid


@respx.mock
def test_search_provider_omdb_without_key_makes_no_call(signing_key: bytes) -> None:
    omdb_route = respx.get("https://www.omdbapi.com/").mock(return_value=httpx.Response(200, json={}))
    db = FakeSession()
    _seed(db, tmdb_api_key="k", omdb_api_key=None)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get("/api/metadata/search", params={"title": "x", "provider": "omdb"}, headers=_auth(token))
    assert r.status_code == 400 and r.json()["detail"] == "no omdb key configured"
    assert not omdb_route.called


@respx.mock
def test_search_default_provider_is_first_configured_source(signing_key: bytes) -> None:
    """No `provider` param and no TMDb key: the first usable listed source (OMDb) answers."""
    respx.get("https://www.omdbapi.com/").mock(
        return_value=httpx.Response(
            200,
            json={
                "Response": "True",
                "Search": [{"Title": "Heat", "Year": "1995", "imdbID": "tt0113277", "Type": "movie"}],
            },
        )
    )
    db = FakeSession()
    _seed(db, tmdb_api_key=None, omdb_api_key="k", search_provider_movie="tmdb")
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get("/api/metadata/search", params={"title": "heat"}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["candidates"][0]["title"] == "Heat"


@respx.mock
def test_lookup_imdb_walks_to_omdb_when_tmdb_unkeyed(signing_key: bytes) -> None:
    """/lookup?imdb_id tries the listed sources in order; with no TMDb key,
    OMDb `i=` answers (today's search_provider_movie=omdb behaviour, now by walk)."""
    respx.get("https://www.omdbapi.com/").mock(
        return_value=httpx.Response(
            200, json={"Response": "True", "Title": "Heat", "Year": "1995", "Type": "movie", "imdbID": "tt0113277"}
        )
    )
    db = FakeSession()
    _seed(db, tmdb_api_key=None, omdb_api_key="k", search_provider_movie="omdb")
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get("/api/metadata/lookup", params={"imdb_id": "tt0113277"}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["candidates"][0]["title"] == "Heat"


@respx.mock
def test_search_default_provider_honours_search_provider_movie(signing_key: bytes) -> None:
    respx.get("https://www.omdbapi.com/").mock(
        return_value=httpx.Response(
            200,
            json={
                "Response": "True",
                "Search": [{"Title": "Heat", "Year": "1995", "imdbID": "tt0113277", "Type": "movie"}],
            },
        )
    )
    tmdb_route = respx.get("https://api.themoviedb.org/3/search/movie").mock(return_value=httpx.Response(200, json={}))
    db = FakeSession()
    _seed(db, tmdb_api_key="k", omdb_api_key="k", search_provider_movie="omdb")
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get("/api/metadata/search", params={"title": "heat"}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["candidates"][0]["title"] == "Heat"
    assert not tmdb_route.called


@respx.mock
def test_lookup_prefers_search_provider_movie_when_both_keyed(signing_key: bytes) -> None:
    respx.get("https://www.omdbapi.com/").mock(
        return_value=httpx.Response(
            200, json={"Response": "True", "Title": "Heat", "Year": "1995", "Type": "movie", "imdbID": "tt0113277"}
        )
    )
    tmdb_route = respx.get(url__startswith="https://api.themoviedb.org/3/find/").mock(
        return_value=httpx.Response(200, json={})
    )
    db = FakeSession()
    _seed(db, tmdb_api_key="k", omdb_api_key="k", search_provider_movie="omdb")
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get("/api/metadata/lookup", params={"imdb_id": "tt0113277"}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["candidates"][0]["title"] == "Heat"
    assert not tmdb_route.called


@respx.mock
def test_search_tv_with_tvmaze_provider(signing_key: bytes) -> None:
    route = respx.get("https://api.tvmaze.com/search/shows").mock(
        return_value=httpx.Response(
            200,
            json=[
                {
                    "score": 1,
                    "show": {
                        "id": 4607,
                        "name": "Lost",
                        "premiered": "2004-09-22",
                        "externals": {"imdb": "tt0411008", "thetvdb": 73739},
                        "image": {"medium": "https://static.tvmaze.com/l.jpg"},
                    },
                }
            ],
        )
    )
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get(
            "/api/metadata/search",
            params={"title": "lost", "type": "tv", "provider": "tvmaze"},
            headers=_auth(token),
        )
    assert r.status_code == 200, r.text
    cand = r.json()["candidates"][0]
    assert cand["title"] == "Lost" and cand["poster_url"] == "https://static.tvmaze.com/l.jpg"
    assert cand["external_ids"]["tvmaze"] == "4607" and cand["external_ids"]["imdb"] == "tt0411008"
    assert route.called


def test_search_rejects_a_provider_that_does_not_serve_the_type(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get(
            "/api/metadata/search",
            params={"title": "x", "type": "movie", "provider": "tvmaze"},
            headers=_auth(token),
        )
    assert r.status_code == 400 and r.json()["detail"] == "tvmaze does not search movie"


@respx.mock
def test_search_default_tv_provider_tvmaze_without_tmdb_key(signing_key: bytes) -> None:
    respx.get("https://api.tvmaze.com/search/shows").mock(
        return_value=httpx.Response(
            200, json=[{"score": 1, "show": {"id": 1, "name": "Lost", "externals": {}, "image": None}}]
        )
    )
    db = FakeSession()
    _seed(db, tmdb_api_key=None, search_provider_tv="tvmaze")
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get("/api/metadata/search", params={"title": "lost", "type": "tv"}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["candidates"][0]["title"] == "Lost"


@respx.mock
def test_lookup_imdb_falls_through_a_missing_source(signing_key: bytes) -> None:
    """Every client raises LookupError on a miss, so the ranked walk must
    catch PER SOURCE: TMDb's empty /find must not end the walk before OMDb,
    which has the title, is ever asked."""
    tmdb = respx.get("https://api.themoviedb.org/3/find/tt0113277").mock(
        return_value=httpx.Response(200, json={"movie_results": [], "tv_results": []})
    )
    omdb = respx.get("https://www.omdbapi.com/").mock(
        return_value=httpx.Response(
            200, json={"Response": "True", "Title": "Heat", "Year": "1995", "Type": "movie", "imdbID": "tt0113277"}
        )
    )
    db = FakeSession()
    _seed(db, tmdb_api_key="k", omdb_api_key="k", movie_sources=["tmdb", "omdb"])
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get("/api/metadata/lookup", params={"imdb_id": "tt0113277"}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert tmdb.called and omdb.called
    body = r.json()
    assert [c["title"] for c in body["candidates"]] == ["Heat"]
    assert body["candidates"][0]["provider_id"] == "tt0113277"


@respx.mock
def test_lookup_imdb_reports_the_last_failure_when_every_source_misses(signing_key: bytes) -> None:
    respx.get("https://api.themoviedb.org/3/find/tt0113277").mock(
        return_value=httpx.Response(200, json={"movie_results": [], "tv_results": []})
    )
    respx.get("https://www.omdbapi.com/").mock(
        return_value=httpx.Response(200, json={"Response": "False", "Error": "Incorrect IMDb ID."})
    )
    db = FakeSession()
    _seed(db, tmdb_api_key="k", omdb_api_key="k", movie_sources=["tmdb", "omdb"])
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get("/api/metadata/lookup", params={"imdb_id": "tt0113277"}, headers=_auth(token))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["candidates"] == []
    assert "omdb" in body["detail"]


@respx.mock
def test_music_search_works_with_the_ranked_list_cleared(signing_key: bytes) -> None:
    """Clearing `music_sources` stops the AUTOMATIC CD lookups; the job page's
    manual search box sends no provider override and must keep working."""
    respx.get("https://musicbrainz.org/ws/2/release").mock(
        return_value=httpx.Response(200, json={"releases": [{"id": "r1", "title": "Album"}]})
    )
    db = FakeSession()
    _seed(db, music_sources=[])
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get("/api/metadata/music/search", params={"query": "album"}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert [c["title"] for c in r.json()["candidates"]] == ["Album"]


@respx.mock
def test_music_search_needs_no_config_row(signing_key: bytes) -> None:
    """MusicBrainz is keyless, so a missing Config singleton must not 400 the
    search box (the crc64 lookup reads the row nullable for the same reason)."""
    respx.get("https://musicbrainz.org/ws/2/release").mock(
        return_value=httpx.Response(200, json={"releases": [{"id": "r1", "title": "Album"}]})
    )
    db = FakeSession()
    _seed(db)
    db.rows["config"] = []
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get("/api/metadata/music/search", params={"query": "album"}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert [c["title"] for c in r.json()["candidates"]] == ["Album"]


@respx.mock
def test_tv_search_uses_omdb_when_it_is_the_chosen_provider(signing_key: bytes) -> None:
    """The automatic TV order leaves OMDb off, but the job page's TV search
    select offers it, so choosing it must reach OMDb `type=series` rather than
    silently falling back to the ranked list's first entry."""
    omdb = respx.get("https://www.omdbapi.com/").mock(
        return_value=httpx.Response(
            200,
            json={
                "Response": "True",
                "Search": [{"Title": "Lost", "Year": "2004", "imdbID": "tt0411008", "Type": "series"}],
            },
        )
    )
    db = FakeSession()
    _seed(db, tmdb_api_key="k", omdb_api_key="k", search_provider_tv="omdb")
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get("/api/metadata/search", params={"title": "lost", "type": "tv"}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert omdb.called
    assert omdb.calls[0].request.url.params["type"] == "series"
    assert [c["title"] for c in r.json()["candidates"]] == ["Lost"]


@respx.mock
def test_search_candidates_carry_provider_and_facts(signing_key: bytes) -> None:
    respx.get("https://api.tvmaze.com/search/shows").mock(
        return_value=httpx.Response(
            200,
            json=[
                {
                    "show": {
                        "id": 1,
                        "name": "Kolchak",
                        "premiered": "1974-09-13",
                        "ended": "1975-03-28",
                        "rating": {"average": 8},
                        "genres": ["Horror"],
                    }
                }
            ],
        )
    )
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get(
            "/api/metadata/search",
            params={"title": "kolchak", "type": "tv", "provider": "tvmaze"},
            headers=_auth(token),
        )
    cand = r.json()["candidates"][0]
    assert cand["provider"] == "tvmaze"
    assert (
        cand["facts"]["end_year"] == 1975 and cand["facts"]["rating"] == 8.0 and cand["facts"]["genres"] == ["Horror"]
    )


def _search(signing_key: bytes, params: dict[str, object]) -> httpx.Response:
    db = FakeSession()
    _seed(db, omdb_api_key="k", tmdb_api_key="k", tvdb_api_key="k")
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        return c.get("/api/metadata/search", params=params, headers=_auth(token))


@respx.mock
def test_search_keeps_provider_order(signing_key: bytes) -> None:
    respx.get("https://api.tvmaze.com/search/shows").mock(
        return_value=httpx.Response(
            200,
            json=[
                {"show": {"id": 1, "name": "B", "premiered": "2005-01-01"}},
                {"show": {"id": 2, "name": "A", "premiered": "1974-01-01"}},
            ],
        )
    )
    r = _search(signing_key, {"title": "x", "type": "tv", "provider": "tvmaze"})
    assert [c["title"] for c in r.json()["candidates"]] == ["B", "A"]


@respx.mock
def test_search_tvmaze_has_one_page_only(signing_key: bytes) -> None:
    shows = [{"show": {"id": i, "name": f"S{i}"}} for i in range(12)]
    route = respx.get("https://api.tvmaze.com/search/shows").mock(return_value=httpx.Response(200, json=shows))
    first = _search(signing_key, {"title": "s", "type": "tv", "provider": "tvmaze"}).json()
    assert first["has_more"] is False and len(first["candidates"]) == 10
    later = _search(signing_key, {"title": "s", "type": "tv", "provider": "tvmaze", "page": 2}).json()
    assert later == {"candidates": [], "detail": None, "has_more": False}
    assert route.call_count == 1


@respx.mock
def test_search_omdb_forwards_page_and_reports_has_more(signing_key: bytes) -> None:
    items = [{"Title": f"M{i}", "Year": "2000", "imdbID": f"tt{i}", "Type": "movie"} for i in range(10)]
    route = respx.get("https://www.omdbapi.com/").mock(
        return_value=httpx.Response(200, json={"Response": "True", "Search": items})
    )
    body = _search(signing_key, {"title": "m", "type": "movie", "provider": "omdb", "page": 2}).json()
    assert route.calls.last.request.url.params["page"] == "2"
    assert body["has_more"] is True and len(body["candidates"]) == 10


@respx.mock
def test_search_omdb_short_page_has_no_more(signing_key: bytes) -> None:
    route = respx.get("https://www.omdbapi.com/").mock(
        return_value=httpx.Response(
            200, json={"Response": "True", "Search": [{"Title": "M", "Year": "2000", "imdbID": "tt1"}]}
        )
    )
    assert _search(signing_key, {"title": "m", "type": "movie", "provider": "omdb"}).json()["has_more"] is False
    assert route.calls.last.request.url.params["page"] == "1"


@respx.mock
def test_search_omdb_past_the_last_page_is_empty_without_more(signing_key: bytes) -> None:
    respx.get("https://www.omdbapi.com/").mock(
        return_value=httpx.Response(200, json={"Response": "False", "Error": "Movie not found!"})
    )
    body = _search(signing_key, {"title": "m", "type": "movie", "provider": "omdb", "page": 9}).json()
    assert body["candidates"] == [] and body["has_more"] is False


@respx.mock
@pytest.mark.parametrize("kind", ["movie", "tv"])
def test_search_tmdb_forwards_page_with_a_full_page_limit(signing_key: bytes, kind: str) -> None:
    date = "release_date" if kind == "movie" else "first_air_date"
    name = "title" if kind == "movie" else "name"
    results = [{"id": i, name: f"T{i}", date: "2001-01-01"} for i in range(20)]
    route = respx.get(f"https://api.themoviedb.org/3/search/{kind}").mock(
        return_value=httpx.Response(200, json={"results": results, "total_pages": 5})
    )
    respx.get(url__regex=rf"https://api\.themoviedb\.org/3/{kind}/\d+.*").mock(
        return_value=httpx.Response(200, json={})
    )
    body = _search(signing_key, {"title": "t", "type": kind, "provider": "tmdb", "page": 3}).json()
    assert route.calls.last.request.url.params["page"] == "3"
    assert body["has_more"] is True
    assert [c["title"] for c in body["candidates"]] == [f"T{i}" for i in range(20)]


@respx.mock
def test_search_tvdb_forwards_page_as_an_offset(signing_key: bytes) -> None:
    respx.post("https://api4.thetvdb.com/v4/login").mock(
        return_value=httpx.Response(200, json={"data": {"token": "t"}})
    )
    data = [{"tvdb_id": str(i), "name": f"S{i}", "year": "2004"} for i in range(10)]
    route = respx.get("https://api4.thetvdb.com/v4/search").mock(return_value=httpx.Response(200, json={"data": data}))
    body = _search(signing_key, {"title": "s", "type": "tv", "provider": "tvdb", "page": 3}).json()
    assert route.calls.last.request.url.params["offset"] == "20"
    assert body["has_more"] is True
    _search(signing_key, {"title": "s", "type": "tv", "provider": "tvdb"})
    assert "offset" not in route.calls.last.request.url.params


@pytest.mark.parametrize("page", [0, 51])
def test_search_page_must_be_positive_and_bounded(signing_key: bytes, page: int) -> None:
    assert _search(signing_key, {"title": "x", "provider": "tvmaze", "type": "tv", "page": page}).status_code == 422


def test_search_takes_no_year(signing_key: bytes) -> None:
    assert "year" not in inspect.signature(metadata_router.search_metadata).parameters


@respx.mock
def test_music_search_forwards_page_as_an_offset_and_reports_has_more(signing_key: bytes) -> None:
    releases = [{"id": f"r{i}", "title": f"Album {i}", "date": "1999"} for i in range(10)]
    route = respx.get("https://musicbrainz.org/ws/2/release").mock(
        return_value=httpx.Response(200, json={"releases": releases})
    )
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        body = c.get("/api/metadata/music/search", params={"query": "album", "page": 3}, headers=_auth(token)).json()
        first = c.get("/api/metadata/music/search", params={"query": "album"}, headers=_auth(token)).json()
    assert route.calls[0].request.url.params["offset"] == "20"
    assert route.calls[1].request.url.params["offset"] == "0"
    assert body["has_more"] is True and first["has_more"] is True


class _NoCapabilitySource:
    """A configured source that offers none of the search capabilities."""

    requires_key = None

    def __init__(self, sid: str, media_types: frozenset[str]) -> None:
        self.id = sid
        self.media_types = media_types

    def configured(self, cfg: Config | None) -> str | None:
        return None


@pytest.mark.parametrize(
    ("movie_sources", "named"),
    [(["omdb", "tmdb"], "omdb"), ([], "tmdb")],
)
def test_search_no_key_with_unknown_chosen_provider_names_first_listed(
    signing_key: bytes, movie_sources: list[str], named: str
) -> None:
    """A chosen provider the registry does not know cannot be named; the error
    names the first ranked source, else tmdb when the list is empty."""
    db = FakeSession()
    _seed(db, search_provider_movie="bogus", tmdb_api_key=None, omdb_api_key=None)
    db.rows["config"][0].movie_sources = movie_sources
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get("/api/metadata/search", params={"title": "x", "type": "movie"}, headers=_auth(token))
    assert r.status_code == 400
    assert r.json()["detail"] == f"no {named} key configured"


def test_search_provider_without_candidate_search_returns_400(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    app.state.dispatcher = make_dispatcher(
        app.state.http,
        services=app.state.external_http,
        sources={"tmdb": _NoCapabilitySource("tmdb", frozenset({"movie", "tv"}))},
    )
    with TestClient(app) as c:
        r = c.get(
            "/api/metadata/search", params={"title": "x", "type": "movie", "provider": "tmdb"}, headers=_auth(token)
        )
    assert r.status_code == 400
    assert r.json()["detail"] == "tmdb cannot search titles"


@pytest.mark.parametrize("registered", [True, False], ids=["no-release-search", "no-music-source"])
def test_music_search_without_a_release_search_returns_400(signing_key: bytes, registered: bool) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    sources = {"musicbrainz": _NoCapabilitySource("musicbrainz", frozenset({"music"}))} if registered else {}
    app.state.dispatcher = make_dispatcher(app.state.http, services=app.state.external_http, sources=sources)
    with TestClient(app) as c:
        r = c.get("/api/metadata/music/search", params={"query": "x"}, headers=_auth(token))
    assert r.status_code == 400
    assert r.json()["detail"] == "no music source configured"


def test_lookup_source_answering_nothing_reports_no_match(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db, search_provider_movie="omdb", omdb_api_key="k")
    app, token = _make_app(signing_key, db)
    with mock.patch.object(omdb_mod.OMDBClient, "lookup_by_imdb_id", return_value=None):
        with TestClient(app) as c:
            r = c.get("/api/metadata/lookup", params={"imdb_id": "tt0133093"}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["candidates"] == []
    assert r.json()["detail"] == "no match"


@respx.mock
def test_music_release_detail_carries_typed_release_fields(signing_key: bytes) -> None:
    respx.get("https://musicbrainz.org/ws/2/release/9a1e6c3d-2b4f-4e8a-9c7d-5f0b1a2c3d49").mock(
        return_value=httpx.Response(
            200,
            json={
                "id": "9a1e6c3d-2b4f-4e8a-9c7d-5f0b1a2c3d49",
                "title": "Abbey Road",
                "country": "GB",
                "status": "Official",
                "barcode": "0094638246619",
                "label-info": [{"catalog-number": "PCS 7088"}],
                "media": [
                    {"format": "CD", "tracks": [{"position": "1", "title": "A"}]},
                    {"format": "CD", "tracks": [{"position": "1", "title": "B"}]},
                ],
            },
        )
    )
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        body = c.get("/api/metadata/music/9a1e6c3d-2b4f-4e8a-9c7d-5f0b1a2c3d49", headers=_auth(token)).json()
    assert (body["catalog_number"], body["barcode"], body["country"]) == ("PCS 7088", "0094638246619", "GB")
    assert (body["format"], body["status"], body["disc_count"], body["track_count"]) == ("CD", "Official", 2, 2)


def test_music_release_detail_reads_artist_and_tracks_from_the_typed_music(signing_key: bytes, monkeypatch) -> None:
    music = MusicMeta(
        artist="Pink Floyd", tracks=[MusicTrackMeta(title="Speak to Me", position=1, length_ms=90000, disc_number=1)]
    )
    result = MetadataResult(title="Album", year=1973, kind="music", raw={"artist": "RAW"}, music=music)

    class _Client:
        def __init__(self, *_: object) -> None: ...

        async def get_release(self, release_id: str) -> MetadataResult:
            return result

    monkeypatch.setattr(metadata_router, "MusicBrainzClient", _Client)
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get("/api/metadata/music/1b2c3d4e-5f60-4a7b-8c9d-0e1f2a3b4c51", headers=_auth(token))
    body = r.json()
    assert body["artist"] == "Pink Floyd"
    assert body["tracks"] == [
        {"position": 1, "title": "Speak to Me", "length_ms": 90000, "disc_number": 1, "genres": []}
    ]


def test_music_release_detail_without_a_music_section_has_no_artist_or_tracks(signing_key: bytes, monkeypatch) -> None:
    class _Client:
        def __init__(self, *_: object) -> None: ...

        async def get_release(self, release_id: str) -> MetadataResult:
            return MetadataResult(title="Album", year=None, kind="music")

    monkeypatch.setattr(metadata_router, "MusicBrainzClient", _Client)
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        body = c.get("/api/metadata/music/1b2c3d4e-5f60-4a7b-8c9d-0e1f2a3b4c51", headers=_auth(token)).json()
    assert body["artist"] is None and body["tracks"] == []
