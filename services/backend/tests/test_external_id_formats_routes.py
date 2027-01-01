"""Malformed external ids are a 422 naming the field, before any provider call."""
# ruff: noqa: F811

from __future__ import annotations

import httpx
import pytest
import respx
from fastapi.testclient import TestClient

from arm_common import JobStatus
from tests._fakes import FakeSession
from tests.test_jobs_router import _PlacementRecorder, _auth, _job, _make_app, _use_placement, signing_key  # noqa: F401
from tests.test_metadata_details_router import _client as _details_client
from tests.test_metadata_search_router import _auth as _md_auth
from tests.test_metadata_search_router import _make_app as _md_app
from tests.test_metadata_search_router import _seed

_MBID = "f5093c06-23e3-404f-aeaa-40f72885ee3a"


def _error(r: httpx.Response) -> tuple[list[object], str]:
    [err] = r.json()["detail"]
    return err["loc"], err["msg"]


# --- POST /api/jobs/{id}/resolve -------------------------------------------


def _resolve(signing_key: bytes, ids: dict[str, str | None]) -> tuple[httpx.Response, FakeSession]:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    job = _job(status=JobStatus.IDENTIFIED, meta={"identity": {"provider": "tmdb", "external_ids": {}}})
    db.rows["jobs"] = [job]
    _use_placement(app, _PlacementRecorder())
    with TestClient(app) as client:
        r = client.post(
            f"/api/jobs/{job.id}/resolve",
            json={"title": "Kolchak", "media_type": "tv", "external_ids": ids},
            headers=_auth(token),
        )
    return r, db


@pytest.mark.parametrize(
    ("field", "bad", "expected"),
    [
        ("imdb", "0071003", "'tt' followed by 7 or more digits"),
        ("imdb", "tt123", "'tt' followed by 7 or more digits"),
        ("imdb", "tt0071003/", "'tt' followed by 7 or more digits"),
        ("tmdb", "abc", "a positive whole number"),
        ("tmdb", "0", "a positive whole number"),
        ("tvdb", "-5", "a positive whole number"),
        ("tvmaze", "1/episodes", "a positive whole number"),
        ("anidb", "x1", "a positive whole number"),
        ("tmdb_kind", "film", "must be one of movie, tv"),
        ("nope", "1", "unknown id key"),
        ("musicbrainz_release", "mbid-1", "a MusicBrainz UUID"),
    ],
)
def test_resolve_rejects_a_malformed_id(signing_key: bytes, field: str, bad: str, expected: str) -> None:
    r, db = _resolve(signing_key, {field: bad})
    assert r.status_code == 422, r.text
    loc, msg = _error(r)
    assert loc == ["body", "external_ids", field]
    assert expected in msg
    # Only require_jwt's empty commit (it ends the user lookup's transaction); nothing written.
    assert db.committed == 1


def test_resolve_refuses_a_match_from_no_title_provider(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    job = _job(status=JobStatus.IDENTIFIED, meta={"identity": {"provider": "tmdb", "external_ids": {}}})
    db.rows["jobs"] = [job]
    with TestClient(app) as client:
        for provider in ("nope", "musicbrainz", "thediscdb"):
            r = client.post(
                f"/api/jobs/{job.id}/resolve",
                json={"title": "Kolchak", "match": {"provider": provider}},
                headers=_auth(token),
            )
            assert r.status_code == 422, r.text
            loc, msg = _error(r)
            assert loc == ["body", "match", "provider"]
            assert f"no title provider {provider}" in msg


def test_resolve_names_every_bad_id(signing_key: bytes) -> None:
    r, _ = _resolve(signing_key, {"tmdb": "abc", "imdb": "tt0071003", "nope": None})
    assert r.status_code == 422, r.text
    assert sorted(tuple(e["loc"]) for e in r.json()["detail"]) == [
        ("body", "external_ids", "nope"),
        ("body", "external_ids", "tmdb"),
    ]


def test_resolve_normalises_valid_ids(signing_key: bytes) -> None:
    r, _ = _resolve(
        signing_key,
        {"imdb": " TT0071003 ", "tvdb": "77170 ", "tmdb": None, "musicbrainz_release": _MBID.upper()},
    )
    assert r.status_code == 200, r.text
    ids = r.json()["job"]["metadata_json"]["identity"]["external_ids"]
    assert ids["imdb"] == "tt0071003" and ids["tvdb"] == "77170" and "tmdb" not in ids
    assert ids["musicbrainz_release"] == _MBID


# --- PATCH /api/jobs/{id} track imdb_id --------------------------------------


def test_track_edit_rejects_a_malformed_imdb_id(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    job = _job()
    db.rows["jobs"] = [job]
    with TestClient(app) as client:
        r = client.patch(
            f"/api/jobs/{job.id}",
            json={"tracks": [{"track_id": "trk_1", "imdb_id": "nm0000123"}]},
            headers=_auth(token),
        )
    assert r.status_code == 422, r.text
    loc, msg = _error(r)
    assert loc == ["body", "tracks", 0, "imdb_id"]
    assert "'tt' followed by 7 or more digits" in msg


# --- GET /api/metadata/lookup ------------------------------------------------


@respx.mock
def test_lookup_rejects_a_malformed_imdb_id_without_calling_omdb(signing_key: bytes) -> None:
    route = respx.get("https://www.omdbapi.com/").mock(return_value=httpx.Response(200, json={"Response": "True"}))
    db = FakeSession()
    _seed(db, search_provider_movie="omdb", provider_settings={"omdb": {"api_key": "k"}})
    app, token = _md_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get("/api/metadata/lookup", params={"imdb_id": "matrix"}, headers=_md_auth(token))
    assert r.status_code == 422, r.text
    loc, msg = _error(r)
    assert loc == ["query", "imdb_id"]
    assert "'tt' followed by 7 or more digits" in msg
    assert route.call_count == 0


@respx.mock
def test_lookup_normalises_the_imdb_id_it_sends(signing_key: bytes) -> None:
    route = respx.get("https://www.omdbapi.com/").mock(
        return_value=httpx.Response(200, json={"Response": "True", "Title": "The Matrix", "Year": "1999"})
    )
    db = FakeSession()
    _seed(db, search_provider_movie="omdb", provider_settings={"omdb": {"api_key": "k"}})
    app, token = _md_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get("/api/metadata/lookup", params={"imdb_id": " TT0133093 "}, headers=_md_auth(token))
    assert r.status_code == 200, r.text
    assert route.calls.last.request.url.params["i"] == "tt0133093"


# --- GET /api/metadata/music/{release_id} ------------------------------------


@respx.mock
def test_music_release_rejects_a_malformed_mbid_without_calling_musicbrainz(signing_key: bytes) -> None:
    route = respx.get(url__startswith="https://musicbrainz.org/").mock(return_value=httpx.Response(200, json={}))
    db = FakeSession()
    _seed(db)
    app, token = _md_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get("/api/metadata/music/not-a-uuid", headers=_md_auth(token))
    assert r.status_code == 422, r.text
    loc, msg = _error(r)
    assert loc == ["path", "release_id"]
    assert "a MusicBrainz UUID" in msg
    assert route.call_count == 0


# --- GET /api/metadata/details -----------------------------------------------


@respx.mock
@pytest.mark.parametrize(
    ("provider", "type_", "bad", "expected"),
    [
        ("tmdb", "movie", "tt0133093", "a positive whole number"),
        ("tvmaze", "tv", "007", "a positive whole number"),
        ("tvdb", "tv", "series-81189", "a positive whole number"),
        ("omdb", "movie", "603", "'tt' followed by 7 or more digits"),
    ],
)
def test_details_rejects_an_id_in_the_wrong_format_for_its_provider(
    provider: str, type_: str, bad: str, expected: str
) -> None:
    route = respx.route().mock(return_value=httpx.Response(200, json={}))
    client, auth, _ = _details_client(
        provider_settings={"tmdb": {"api_key": "k"}, "omdb": {"api_key": "k"}, "tvdb": {"api_key": "k"}}
    )
    with client:
        r = client.get("/api/metadata/details", params={"provider": provider, "type": type_, "id": bad}, headers=auth)
    assert r.status_code == 422, r.text
    detail = r.json()["detail"]
    assert detail.startswith(f"id: {provider} id must be {expected}")
    assert route.call_count == 0
