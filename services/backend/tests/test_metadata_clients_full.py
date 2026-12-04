"""Branch coverage for the metadata clients + base helpers.

Complements test_metadata_clients.py (happy paths) with every error path:
timeouts, transport errors, 5xx/non-200, misses, missing-title, year-parse
edges, the ArmServer (1337server) client, the MusicBrainz rate limiter,
and extract_poster_url's provider precedence.
"""

from __future__ import annotations

import httpx
import pytest
import respx
from arm_backend.external_http import LookupError, LookupMiss, LookupTimeout
from arm_backend.metadata import musicbrainz as mb_mod
from arm_backend.metadata.arm_server import ArmServerClient
from arm_backend.metadata.base import MetadataResult
from arm_backend.metadata.musicbrainz import MusicBrainzClient
from arm_backend.metadata.omdb import OMDBClient
from arm_backend.metadata.poster import extract_poster_url
from arm_backend.metadata.tmdb import TMDBClient
from tests._services import svc


@pytest.fixture
async def http_client():  # type: ignore[no-untyped-def]
    async with httpx.AsyncClient(timeout=5.0) as client:
        yield client


# --- extract_poster_url ------------------------------------------------------


def test_poster_tmdb_path() -> None:
    r = MetadataResult(title="T", year=1, kind="movie", payload={"poster_path": "/p.jpg"})
    assert extract_poster_url(r) == "https://image.tmdb.org/t/p/w500/p.jpg"


def test_poster_omdb_full_url() -> None:
    r = MetadataResult(title="T", year=1, kind="movie", payload={"Poster": "http://x/y.jpg"})
    assert extract_poster_url(r) == "http://x/y.jpg"


def test_poster_omdb_na_rejected() -> None:
    r = MetadataResult(title="T", year=1, kind="movie", payload={"Poster": "N/A"})
    assert extract_poster_url(r) is None


def test_poster_musicbrainz_release_only() -> None:
    # No release-group → per-release front-250, no fallback param. Uses the
    # per-release URL shape (distinct covers across pressings).
    r = MetadataResult(title="T", year=1, kind="music", payload={"id": "rel-1"})
    assert extract_poster_url(r) == "https://coverartarchive.org/release/rel-1/front-250"


def test_poster_musicbrainz_release_with_group_fallback() -> None:
    # Per-release primary cover + the album's release-group id carried as
    # fallback_group, so the image proxy can fall back to the group cover when
    # the specific release has no art (the canonical Picard behavior).
    r = MetadataResult(
        title="T",
        year=1,
        kind="music",
        payload={"id": "rel-1", "release-group": {"id": "grp-1"}},
    )
    assert extract_poster_url(r) == "https://coverartarchive.org/release/rel-1/front-250?fallback_group=grp-1"


def test_poster_musicbrainz_group_without_id_no_fallback() -> None:
    # release-group dict missing its id → release-only URL, no dangling param.
    r = MetadataResult(
        title="T",
        year=1,
        kind="music",
        payload={"id": "rel-1", "release-group": {"title": "Album"}},
    )
    assert extract_poster_url(r) == "https://coverartarchive.org/release/rel-1/front-250"


def test_poster_music_without_id_none() -> None:
    r = MetadataResult(title="T", year=1, kind="music", payload={})
    assert extract_poster_url(r) is None


def test_poster_none_when_nothing_applies() -> None:
    r = MetadataResult(title="T", year=1, kind="movie", payload={})
    assert extract_poster_url(r) is None


# --- OMDB --------------------------------------------------------------------


@respx.mock
async def test_omdb_timeout(http_client) -> None:  # type: ignore[no-untyped-def]
    respx.get("https://www.omdbapi.com/").mock(side_effect=httpx.TimeoutException("t"))
    with pytest.raises(LookupTimeout):
        await OMDBClient("k", svc("omdb", http_client)).lookup_by_title("x")


@respx.mock
async def test_omdb_transport_error(http_client) -> None:  # type: ignore[no-untyped-def]
    respx.get("https://www.omdbapi.com/").mock(side_effect=httpx.ConnectError("boom"))
    with pytest.raises(LookupError):
        await OMDBClient("k", svc("omdb", http_client)).lookup_by_title("x")


@respx.mock
async def test_omdb_auth_failed(http_client) -> None:  # type: ignore[no-untyped-def]
    respx.get("https://www.omdbapi.com/").mock(return_value=httpx.Response(401))
    with pytest.raises(LookupError, match="auth failed"):
        await OMDBClient("k", svc("omdb", http_client)).lookup_by_title("x")


@respx.mock
async def test_omdb_5xx_and_other(http_client) -> None:  # type: ignore[no-untyped-def]
    respx.get("https://www.omdbapi.com/").mock(return_value=httpx.Response(503))
    with pytest.raises(LookupError, match="omdb status=503"):
        await OMDBClient("k", svc("omdb", http_client)).lookup_by_title("x")
    respx.get("https://www.omdbapi.com/").mock(return_value=httpx.Response(404))
    with pytest.raises(LookupMiss, match="omdb not found"):
        await OMDBClient("k", svc("omdb", http_client)).lookup_by_title("x")


@respx.mock
async def test_omdb_missing_title(http_client) -> None:  # type: ignore[no-untyped-def]
    respx.get("https://www.omdbapi.com/").mock(
        return_value=httpx.Response(200, json={"Response": "True", "Year": "2010"})
    )
    with pytest.raises(LookupError, match="missing title"):
        await OMDBClient("k", svc("omdb", http_client)).lookup_by_title("x")


@respx.mock
async def test_omdb_hit_with_unparseable_year(http_client) -> None:  # type: ignore[no-untyped-def]
    respx.get("https://www.omdbapi.com/").mock(
        return_value=httpx.Response(200, json={"Response": "True", "Title": "Movie", "Year": "n/a"})
    )
    result = await OMDBClient("k", svc("omdb", http_client)).lookup_by_title("Movie")
    assert result.title == "Movie"
    assert result.year is None


# --- TMDB --------------------------------------------------------------------


@respx.mock
async def test_tmdb_timeout(http_client) -> None:  # type: ignore[no-untyped-def]
    respx.get("https://api.themoviedb.org/3/search/movie").mock(side_effect=httpx.TimeoutException("t"))
    with pytest.raises(LookupTimeout):
        await TMDBClient("k", svc("tmdb", http_client)).search_movie("x")


@respx.mock
async def test_tmdb_transport_error(http_client) -> None:  # type: ignore[no-untyped-def]
    respx.get("https://api.themoviedb.org/3/search/movie").mock(side_effect=httpx.ConnectError("boom"))
    with pytest.raises(LookupError, match="transport error"):
        await TMDBClient("k", svc("tmdb", http_client)).search_movie("x")


@respx.mock
async def test_tmdb_5xx_and_other(http_client) -> None:  # type: ignore[no-untyped-def]
    respx.get("https://api.themoviedb.org/3/search/movie").mock(return_value=httpx.Response(500))
    with pytest.raises(LookupError, match="tmdb status=500"):
        await TMDBClient("k", svc("tmdb", http_client)).search_movie("x")
    respx.get("https://api.themoviedb.org/3/search/movie").mock(return_value=httpx.Response(403))
    with pytest.raises(LookupError, match="tmdb auth failed"):
        await TMDBClient("k", svc("tmdb", http_client)).search_movie("x")


@respx.mock
async def test_tmdb_tv_hit(http_client) -> None:  # type: ignore[no-untyped-def]
    respx.get("https://api.themoviedb.org/3/search/tv").mock(
        return_value=httpx.Response(200, json={"results": [{"name": "The Wire", "first_air_date": "2002-06-02"}]})
    )
    result = await TMDBClient("k", svc("tmdb", http_client)).search_tv("the wire")
    assert result.title == "The Wire"
    assert result.year == 2002
    assert result.kind == "tv"


@respx.mock
async def test_tmdb_tv_missing_title(http_client) -> None:  # type: ignore[no-untyped-def]
    respx.get("https://api.themoviedb.org/3/search/tv").mock(
        return_value=httpx.Response(200, json={"results": [{"first_air_date": "2002"}]})
    )
    with pytest.raises(LookupError, match="missing title"):
        await TMDBClient("k", svc("tmdb", http_client)).search_tv("x")


@respx.mock
async def test_tmdb_movie_original_title_fallback(http_client) -> None:  # type: ignore[no-untyped-def]
    respx.get("https://api.themoviedb.org/3/search/movie").mock(
        return_value=httpx.Response(200, json={"results": [{"original_title": "Originale", "release_date": "bad"}]})
    )
    result = await TMDBClient("k", svc("tmdb", http_client)).search_movie("x")
    assert result.title == "Originale"
    assert result.year is None


# --- MusicBrainz -------------------------------------------------------------


@respx.mock
async def test_mb_timeout(http_client) -> None:  # type: ignore[no-untyped-def]
    respx.get("https://musicbrainz.org/ws/2/discid/d1").mock(side_effect=httpx.TimeoutException("t"))
    with pytest.raises(LookupTimeout):
        await MusicBrainzClient("ua/1.0", http_client).lookup_disc_id("d1")


@respx.mock
async def test_mb_transport_error(http_client) -> None:  # type: ignore[no-untyped-def]
    respx.get("https://musicbrainz.org/ws/2/discid/d1").mock(side_effect=httpx.ConnectError("x"))
    with pytest.raises(LookupError, match="transport error"):
        await MusicBrainzClient("ua/1.0", http_client).lookup_disc_id("d1")


@respx.mock
async def test_mb_404_5xx_other(http_client) -> None:  # type: ignore[no-untyped-def]
    c = MusicBrainzClient("ua/1.0", http_client)
    respx.get("https://musicbrainz.org/ws/2/discid/d1").mock(return_value=httpx.Response(404))
    with pytest.raises(LookupError, match="not found"):
        await c.lookup_disc_id("d1")
    respx.get("https://musicbrainz.org/ws/2/discid/d1").mock(return_value=httpx.Response(502))
    with pytest.raises(LookupError, match="5xx"):
        await c.lookup_disc_id("d1")
    respx.get("https://musicbrainz.org/ws/2/discid/d1").mock(return_value=httpx.Response(418))
    with pytest.raises(LookupError, match="status=418"):
        await c.lookup_disc_id("d1")


@respx.mock
async def test_mb_no_releases_and_missing_title(http_client) -> None:  # type: ignore[no-untyped-def]
    c = MusicBrainzClient("ua/1.0", http_client)
    respx.get("https://musicbrainz.org/ws/2/discid/d1").mock(return_value=httpx.Response(200, json={"releases": []}))
    with pytest.raises(LookupError, match="no releases"):
        await c.lookup_disc_id("d1")
    respx.get("https://musicbrainz.org/ws/2/discid/d1").mock(
        return_value=httpx.Response(200, json={"releases": [{"date": "1999"}]})
    )
    with pytest.raises(LookupError, match="missing title"):
        await c.lookup_disc_id("d1")


@respx.mock
async def test_mb_rate_limit_sleeps(http_client, monkeypatch: pytest.MonkeyPatch) -> None:  # type: ignore[no-untyped-def]
    """Two back-to-back calls within the min interval exercise both the
    sleep and the no-sleep branch of _rate_limit."""
    monkeypatch.setattr(mb_mod, "_MIN_INTERVAL_SECONDS", 0.02)
    monkeypatch.setattr(mb_mod, "_last_call_at", 0.0)
    respx.get("https://musicbrainz.org/ws/2/discid/d1").mock(
        return_value=httpx.Response(200, json={"releases": [{"title": "Album", "date": "2001-05-01"}]})
    )
    c = MusicBrainzClient("ua/1.0", http_client)
    first = await c.lookup_disc_id("d1")
    second = await c.lookup_disc_id("d1")
    assert first.title == second.title == "Album"
    assert first.year == 2001


# --- ArmServer (1337server) --------------------------------------------------

_ARM = "https://1337server.pythonanywhere.com/api/v1/"


@respx.mock
async def test_arm_server_timeout(http_client) -> None:  # type: ignore[no-untyped-def]
    respx.get(_ARM).mock(side_effect=httpx.TimeoutException("t"))
    with pytest.raises(LookupTimeout):
        await ArmServerClient(http_client).lookup_by_crc64("c1")


@respx.mock
async def test_arm_server_transport_error(http_client) -> None:  # type: ignore[no-untyped-def]
    respx.get(_ARM).mock(side_effect=httpx.ConnectError("x"))
    with pytest.raises(LookupError, match="transport error"):
        await ArmServerClient(http_client).lookup_by_crc64("c1")


@respx.mock
async def test_arm_server_5xx_and_other(http_client) -> None:  # type: ignore[no-untyped-def]
    respx.get(_ARM).mock(return_value=httpx.Response(500))
    with pytest.raises(LookupError, match="5xx"):
        await ArmServerClient(http_client).lookup_by_crc64("c1")
    respx.get(_ARM).mock(return_value=httpx.Response(404))
    with pytest.raises(LookupError, match="status=404"):
        await ArmServerClient(http_client).lookup_by_crc64("c1")


@respx.mock
async def test_arm_server_miss(http_client) -> None:  # type: ignore[no-untyped-def]
    respx.get(_ARM).mock(return_value=httpx.Response(200, json={"success": False, "error": "no match"}))
    with pytest.raises(LookupError, match="no match"):
        await ArmServerClient(http_client).lookup_by_crc64("c1")


@respx.mock
async def test_arm_server_results_not_dict(http_client) -> None:  # type: ignore[no-untyped-def]
    respx.get(_ARM).mock(return_value=httpx.Response(200, json={"success": True, "results": []}))
    with pytest.raises(LookupError, match="missing results.0"):
        await ArmServerClient(http_client).lookup_by_crc64("c1")


@respx.mock
async def test_arm_server_missing_title(http_client) -> None:  # type: ignore[no-untyped-def]
    respx.get(_ARM).mock(return_value=httpx.Response(200, json={"success": True, "results": {"0": {"year": 2008}}}))
    with pytest.raises(LookupError, match="missing title"):
        await ArmServerClient(http_client).lookup_by_crc64("c1")


@respx.mock
async def test_arm_server_hit_movie_int_year_and_poster(http_client) -> None:  # type: ignore[no-untyped-def]
    respx.get(_ARM).mock(
        return_value=httpx.Response(
            200,
            json={
                "success": True,
                "results": {"0": {"title": "Iron Man", "year": 2008, "poster_img": "http://img/x.jpg"}},
            },
        )
    )
    result = await ArmServerClient(http_client).lookup_by_crc64("c1")
    assert result.title == "Iron Man"
    assert result.year == 2008
    assert result.kind == "movie"
    assert result.payload["Poster"] == "http://img/x.jpg"


@respx.mock
async def test_arm_server_hit_tv_string_year(http_client) -> None:  # type: ignore[no-untyped-def]
    respx.get(_ARM).mock(
        return_value=httpx.Response(
            200,
            json={
                "success": True,
                "results": {"0": {"title": "The Wire", "year": "2002-06", "video_type": "TV"}},
            },
        )
    )
    result = await ArmServerClient(http_client).lookup_by_crc64("c1")
    assert result.kind == "tv"
    assert result.year == 2002
    assert "Poster" not in result.payload


@respx.mock
async def test_arm_server_hit_unparseable_year(http_client) -> None:  # type: ignore[no-untyped-def]
    respx.get(_ARM).mock(
        return_value=httpx.Response(
            200, json={"success": True, "results": {"0": {"title": "Mystery", "year": "unknown"}}}
        )
    )
    result = await ArmServerClient(http_client).lookup_by_crc64("c1")
    assert result.year is None


@respx.mock
async def test_arm_server_strips_pipe_from_crc64(http_client) -> None:  # type: ignore[no-untyped-def]
    # pydvdid-m stringifies the CRC64 as "<high8>|<low8>"; 1337server is keyed
    # on the plain 16-hex form, so the pipe must be stripped before the query.
    route = respx.get(_ARM).mock(
        return_value=httpx.Response(200, json={"success": True, "results": {"0": {"title": "Sintel", "year": 2010}}})
    )
    await ArmServerClient(http_client).lookup_by_crc64("79df7b12|8b27d001")
    sent = str(route.calls.last.request.url)
    assert "crc64=79df7b128b27d001" in sent
    assert "%7C" not in sent and "|" not in sent


# --- MusicBrainz search filters + candidate facets ---------------------------


@respx.mock
async def test_search_releases_builds_lucene_with_filters(  # type: ignore[no-untyped-def]
    http_client, monkeypatch: pytest.MonkeyPatch
) -> None:
    # All filters present → each AND-clause appears in the Lucene query string.
    monkeypatch.setattr(mb_mod, "_MIN_INTERVAL_SECONDS", 0)
    route = respx.get("https://musicbrainz.org/ws/2/release").mock(
        return_value=httpx.Response(200, json={"releases": []})
    )
    client = MusicBrainzClient("UA/1.0", http_client)
    await client.search_releases(
        "greatest hits",
        artist="Metronomy",
        release_type="album",
        format="CD",
        country="GB",
        status="official",
    )
    q = dict(route.calls.last.request.url.params)["query"]
    assert 'artist:"Metronomy"' in q
    assert "primarytype:album" in q
    assert 'format:"CD"' in q
    assert "country:GB" in q
    assert "status:official" in q


_LUCENE_CASES = [
    ({}, "q"),
    (
        {
            "artist": "Metronomy",
            "track_count": 12,
            "release_type": "album",
            "format": "CD",
            "country": "GB",
            "status": "official",
        },
        'q AND artist:"Metronomy" AND tracks:12 AND primarytype:album AND format:"CD"'
        " AND country:GB AND status:official",
    ),
    ({"track_count": 0}, "q AND tracks:0"),
    ({"artist": ""}, "q"),
    ({"artist": 'AC\\DC "Live"'}, 'q AND artist:"AC\\\\DC \\"Live\\""'),
]


@pytest.mark.parametrize(("filters", "expected"), _LUCENE_CASES)
@respx.mock
async def test_search_releases_sends_exact_lucene_query(  # type: ignore[no-untyped-def]
    http_client, monkeypatch: pytest.MonkeyPatch, filters, expected
) -> None:
    monkeypatch.setattr(mb_mod, "_MIN_INTERVAL_SECONDS", 0)
    route = respx.get("https://musicbrainz.org/ws/2/release").mock(
        return_value=httpx.Response(200, json={"releases": []})
    )
    await MusicBrainzClient("UA/1.0", http_client).search_releases("q", **filters)
    assert dict(route.calls.last.request.url.params)["query"] == expected


@pytest.mark.parametrize(("filters", "expected"), _LUCENE_CASES)
def test_lucene_query_builds_exact_string(filters, expected) -> None:  # type: ignore[no-untyped-def]
    assert mb_mod._lucene_query("q", filters) == expected


def test_to_candidate_populates_music_facets() -> None:
    from arm_backend.routers.metadata import _to_candidate

    r = MetadataResult(
        title="Greatest Hits",
        year=2025,
        kind="music",
        payload={
            "id": "rel-1",
            "release-group": {"id": "grp-1", "primary-type": "Album"},
            "format": "CD",
            "country": "GB",
            "status": "Official",
            "track-count": 17,
        },
    )
    c = _to_candidate(r)
    assert c.release_type == "Album"
    assert c.format == "CD"
    assert c.country == "GB"
    assert c.status == "Official"
    assert c.track_count == 17


# --- TMDb detail call in search ---------------------------------------------

_TMDB = "https://api.themoviedb.org/3"


@respx.mock
async def test_tmdb_search_candidates_fetch_detail_with_latest_season_credits(http_client):
    """A row shows two names, so search skips the all-seasons credits."""
    respx.get(f"{_TMDB}/search/tv").mock(
        return_value=httpx.Response(
            200, json={"results": [{"id": 5084, "name": "Kolchak", "first_air_date": "1974-09-13"}]}
        )
    )
    detail = respx.get(f"{_TMDB}/tv/5084").mock(
        return_value=httpx.Response(
            200,
            json={
                "id": 5084,
                "name": "Kolchak",
                "number_of_episodes": 20,
                "external_ids": {"imdb_id": "tt0071003", "tvdb_id": 77170},
                "credits": {"cast": [{"name": "Darren McGavin", "order": 0}]},
            },
        )
    )
    external = respx.get(f"{_TMDB}/tv/5084/external_ids")
    [r] = await TMDBClient("k", svc("tmdb", http_client)).search_tv_candidates("kolchak")
    assert detail.calls.last.request.url.params["append_to_response"] == "external_ids,credits"
    assert not external.called
    assert r.payload["imdb_id"] == "tt0071003" and r.payload["tvdb_id"] == "77170"
    assert r.payload["number_of_episodes"] == 20
    assert r.payload["credits"]["cast"][0]["name"] == "Darren McGavin"
    assert "external_ids" not in r.payload


@respx.mock
async def test_tmdb_movie_search_asks_for_credits(http_client):
    respx.get(f"{_TMDB}/search/movie").mock(
        return_value=httpx.Response(
            200, json={"results": [{"id": 603, "title": "The Matrix", "release_date": "1999-03-31"}]}
        )
    )
    detail = respx.get(f"{_TMDB}/movie/603").mock(return_value=httpx.Response(200, json={"id": 603}))
    await TMDBClient("k", svc("tmdb", http_client)).search_movie_candidates("matrix")
    assert detail.calls.last.request.url.params["append_to_response"] == "external_ids,credits"


@respx.mock
async def test_tmdb_search_keeps_a_candidate_whose_detail_fails(http_client):
    respx.get(f"{_TMDB}/search/tv").mock(
        return_value=httpx.Response(200, json={"results": [{"id": 1, "name": "A", "overview": "Plot."}]})
    )
    respx.get(f"{_TMDB}/tv/1").mock(return_value=httpx.Response(500))
    [r] = await TMDBClient("k", svc("tmdb", http_client)).search_tv_candidates("a")
    assert r.payload["imdb_id"] is None and r.payload["overview"] == "Plot."


@respx.mock
async def test_tmdb_detail_result_raises_on_miss_and_maps_ids(http_client):
    respx.get(f"{_TMDB}/tv/404").mock(return_value=httpx.Response(404))
    with pytest.raises(LookupError):
        await TMDBClient("k", svc("tmdb", http_client)).detail_result(404, "tv")
    respx.get(f"{_TMDB}/tv/5").mock(
        return_value=httpx.Response(
            200,
            json={"id": 5, "name": "K", "first_air_date": "1974-01-01", "external_ids": {"imdb_id": "tt1"}},
        )
    )
    r = await TMDBClient("k", svc("tmdb", http_client)).detail_result(5, "tv")
    assert (r.title, r.year, r.kind, r.payload["imdb_id"], r.payload["tvdb_id"]) == ("K", 1974, "tv", "tt1", None)
    assert "external_ids" not in r.payload
    assert respx.calls.last.request.url.params["append_to_response"] == "external_ids,aggregate_credits"


@respx.mock
async def test_tmdb_fetch_detail_error_branches(http_client):
    route = respx.get(f"{_TMDB}/movie/9")
    cases = [
        (httpx.ReadTimeout("slow"), LookupTimeout, "tmdb timeout"),
        (httpx.ConnectError("down"), LookupError, "tmdb transport error: ConnectError"),
        (httpx.Response(500), LookupError, "tmdb status=500"),
        (httpx.Response(404), LookupMiss, "tmdb not found"),
        (httpx.Response(200, content=b"not json"), LookupError, "tmdb returned a non-JSON response"),
        (httpx.Response(200, json=[1]), LookupError, "tmdb returned a non-object JSON response"),
    ]
    for outcome, exc_type, message in cases:
        # A fresh handler per case: the failures must not trip its backoff.
        c = TMDBClient("k", svc("tmdb", http_client))
        route.mock(side_effect=outcome) if isinstance(outcome, Exception) else route.mock(return_value=outcome)
        with pytest.raises(exc_type, match=message):
            await c.fetch_detail(9, "movie")


@respx.mock
async def test_tmdb_detail_result_missing_title_raises(http_client):
    respx.get(f"{_TMDB}/movie/7").mock(return_value=httpx.Response(200, json={"id": 7}))
    with pytest.raises(LookupError, match="missing title"):
        await TMDBClient("k", svc("tmdb", http_client)).detail_result(7, "movie")


@respx.mock
async def test_tmdb_detail_result_tolerates_non_dict_external_ids(http_client):
    respx.get(f"{_TMDB}/movie/8").mock(
        return_value=httpx.Response(200, json={"id": 8, "title": "T", "external_ids": None})
    )
    r = await TMDBClient("k", svc("tmdb", http_client)).detail_result(8, "movie")
    assert r.payload["imdb_id"] is None


# --- a 200 whose body is not a JSON object ---------------------------------------
# A proxy error page or captive portal answers 200 with HTML; a broken mirror
# can answer with a bare JSON list. Either must surface as the module
# LookupError (one provider's miss), never a ValueError/AttributeError that
# escapes the dispatcher and fails identify with a 500.

_NOT_A_JSON_OBJECT = [
    pytest.param({"text": "<html>Proxy error</html>"}, "non-JSON", id="html"),
    pytest.param({"json": ["not", "an", "object"]}, "non-object JSON", id="json-list"),
]


@pytest.mark.parametrize(("body", "why"), _NOT_A_JSON_OBJECT)
@respx.mock
async def test_omdb_body_that_is_not_a_json_object(http_client, body, why) -> None:  # type: ignore[no-untyped-def]
    respx.get("https://www.omdbapi.com/").mock(return_value=httpx.Response(200, **body))
    with pytest.raises(LookupError, match=f"omdb returned a {why} response"):
        await OMDBClient("k", svc("omdb", http_client)).lookup_by_title("x")


@pytest.mark.parametrize(("body", "why"), _NOT_A_JSON_OBJECT)
@respx.mock
async def test_musicbrainz_body_that_is_not_a_json_object(http_client, body, why) -> None:  # type: ignore[no-untyped-def]
    respx.get("https://musicbrainz.org/ws/2/discid/abc123").mock(return_value=httpx.Response(200, **body))
    with pytest.raises(LookupError, match=f"musicbrainz returned a {why} response"):
        await MusicBrainzClient("arm-test/0.0 (test@example.com)", http_client).lookup_disc_id("abc123")


@pytest.mark.parametrize(("body", "why"), _NOT_A_JSON_OBJECT)
@respx.mock
async def test_arm_server_body_that_is_not_a_json_object(http_client, body, why) -> None:  # type: ignore[no-untyped-def]
    respx.get(_ARM).mock(return_value=httpx.Response(200, **body))
    with pytest.raises(LookupError, match=f"arm_server returned a {why} response"):
        await ArmServerClient(http_client).lookup_by_crc64("c1")


@pytest.mark.parametrize(("body", "why"), _NOT_A_JSON_OBJECT)
@respx.mock
async def test_tmdb_find_body_that_is_not_a_json_object(http_client, body, why) -> None:  # type: ignore[no-untyped-def]
    respx.get(f"{_TMDB}/find/tt0000001").mock(return_value=httpx.Response(200, **body))
    with pytest.raises(LookupError, match=f"tmdb returned a {why} response"):
        await TMDBClient("k", svc("tmdb", http_client)).find_by_imdb_id("tt0000001")
