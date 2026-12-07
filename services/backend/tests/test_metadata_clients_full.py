"""Branch coverage for the metadata clients + base helpers.

Complements test_metadata_clients.py (happy paths) with every error path:
timeouts, transport errors, 5xx/non-200, misses, missing-title, year-parse
edges, the ArmServer (1337server) client, the MusicBrainz rate limiter,
and extract_poster_url's provider precedence.
"""

from __future__ import annotations

from arm_common import ExternalService

import httpx
import pytest
import respx
from arm_backend.external_http import (
    MAX_SENDS,
    SERVICE_POLICIES,
    ExternalHttp,
    LookupError,
    LookupMiss,
    LookupTimeout,
    call_deadline,
)
from arm_backend.metadata import musicbrainz as mb_mod
from arm_backend.metadata.arm_server import ArmServerClient
from arm_backend.metadata.base import LookupNoMatch, MetadataResult, MusicRelease
from arm_backend.metadata.musicbrainz import MusicBrainzClient
from arm_backend.metadata.omdb import OMDBClient
from arm_backend.metadata.poster import extract_poster_url
from arm_backend.metadata.tmdb import TMDBClient
from arm_common.schemas import ExternalIds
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
        await MusicBrainzClient("ua/1.0", svc("musicbrainz", http_client)).lookup_disc_id("d1")


@respx.mock
async def test_mb_transport_error(http_client) -> None:  # type: ignore[no-untyped-def]
    respx.get("https://musicbrainz.org/ws/2/discid/d1").mock(side_effect=httpx.ConnectError("x"))
    with pytest.raises(LookupError, match="transport error"):
        await MusicBrainzClient("ua/1.0", svc("musicbrainz", http_client)).lookup_disc_id("d1")


@respx.mock
async def test_mb_404_5xx_other(http_client) -> None:  # type: ignore[no-untyped-def]
    c = MusicBrainzClient("ua/1.0", svc("musicbrainz", http_client))
    respx.get("https://musicbrainz.org/ws/2/discid/d1").mock(return_value=httpx.Response(404))
    with pytest.raises(LookupError, match="not found"):
        await c.lookup_disc_id("d1")
    respx.get("https://musicbrainz.org/ws/2/discid/d1").mock(return_value=httpx.Response(502))
    with pytest.raises(LookupError, match="status=502"):
        await c.lookup_disc_id("d1")
    respx.get("https://musicbrainz.org/ws/2/discid/d1").mock(return_value=httpx.Response(418))
    with pytest.raises(LookupError, match="status=418"):
        await c.lookup_disc_id("d1")


@respx.mock
async def test_mb_no_releases_and_missing_title(http_client) -> None:  # type: ignore[no-untyped-def]
    c = MusicBrainzClient("ua/1.0", svc("musicbrainz", http_client))
    respx.get("https://musicbrainz.org/ws/2/discid/d1").mock(return_value=httpx.Response(200, json={"releases": []}))
    with pytest.raises(LookupError, match="no releases"):
        await c.lookup_disc_id("d1")
    respx.get("https://musicbrainz.org/ws/2/discid/d1").mock(
        return_value=httpx.Response(200, json={"releases": [{"date": "1999"}]})
    )
    with pytest.raises(LookupError, match="missing title"):
        await c.lookup_disc_id("d1")


_MB_DISC = "https://musicbrainz.org/ws/2/discid/d1"
_MB_TOC = "https://musicbrainz.org/ws/2/discid/-"
_MB_ALBUM = {"releases": [{"title": "Album", "date": "2001"}]}


class _Clock:
    """A fake clock whose sleeps advance it, so waits are measured, not slept."""

    def __init__(self) -> None:
        self.t = 1000.0
        self.slept: list[float] = []

    def now(self) -> float:
        return self.t

    async def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.t += seconds


def _mb_service(http_client, clock: _Clock) -> ExternalHttp:  # type: ignore[no-untyped-def]
    """The real MusicBrainz policy (1 req/s spacing) on the fake clock."""
    return ExternalHttp(
        http_client,
        ExternalService.MUSICBRAINZ,
        SERVICE_POLICIES[ExternalService.MUSICBRAINZ],
        clock=clock.now,
        sleep=clock.sleep,
        rand=lambda: 0.5,
    )


@respx.mock
async def test_musicbrainz_respects_one_request_per_second(http_client) -> None:  # type: ignore[no-untyped-def]
    """Two back-to-back calls: the second send waits out the 1 s spacing."""
    sent_at: list[float] = []
    clock = _Clock()

    def _answer(request: httpx.Request) -> httpx.Response:
        sent_at.append(clock.now())
        return httpx.Response(200, json=_MB_ALBUM)

    respx.get(_MB_DISC).mock(side_effect=_answer)
    c = MusicBrainzClient("ua/1.0", _mb_service(http_client, clock))
    await c.lookup_disc_id("d1")
    await c.lookup_disc_id("d1")
    assert sent_at[1] - sent_at[0] >= 1.0


@respx.mock
async def test_disc_id_404_then_toc_fallback_shares_one_deadline(http_client) -> None:  # type: ignore[no-untyped-def]
    """The disc-id 404 and the TOC retries (503 x2, then 200) draw on one
    8 s deadline: the retry pauses and the spacing all fit inside it."""
    clock = _Clock()
    respx.get(_MB_DISC).mock(return_value=httpx.Response(404))
    toc_route = respx.get(_MB_TOC).mock(
        side_effect=[httpx.Response(503), httpx.Response(503), httpx.Response(200, json=_MB_ALBUM)]
    )
    started = clock.now()
    with call_deadline(8, clock.now):
        hit = await MusicBrainzClient("ua/1.0", _mb_service(http_client, clock)).lookup_disc_id("d1", "1 2 150 200")
    assert hit.title == "Album"
    assert toc_route.call_count == 3
    assert clock.now() - started <= 8


@respx.mock
async def test_disc_not_found_message_kept(http_client) -> None:  # type: ignore[no-untyped-def]
    """A handler LookupMiss on /discid reads as the disc-not-found miss the
    TOC fallback keys on, with the 404 status carried."""
    respx.get(_MB_DISC).mock(return_value=httpx.Response(404))
    with pytest.raises(LookupMiss) as exc:
        await MusicBrainzClient("ua/1.0", svc("musicbrainz", http_client)).lookup_disc_id("d1")
    assert str(exc.value) == "musicbrainz disc_id not found"
    assert exc.value.status == 404


@respx.mock
async def test_toc_not_found_message_kept(http_client) -> None:  # type: ignore[no-untyped-def]
    respx.get(_MB_DISC).mock(return_value=httpx.Response(404))
    respx.get(_MB_TOC).mock(return_value=httpx.Response(404))
    with pytest.raises(LookupNoMatch) as exc:
        await MusicBrainzClient("ua/1.0", svc("musicbrainz", http_client)).lookup_disc_id("d1", "1 2 150 200")
    assert str(exc.value) == "no release fits the track layout"
    assert exc.value.status == 404


@respx.mock
async def test_search_releases_404_keeps_the_handler_miss(http_client) -> None:  # type: ignore[no-untyped-def]
    respx.get("https://musicbrainz.org/ws/2/release").mock(return_value=httpx.Response(404))
    with pytest.raises(LookupMiss, match="musicbrainz not found"):
        await MusicBrainzClient("ua/1.0", svc("musicbrainz", http_client)).search_releases("q")


@respx.mock
async def test_mb_sends_its_user_agent_and_accept(http_client) -> None:  # type: ignore[no-untyped-def]
    route = respx.get(_MB_DISC).mock(return_value=httpx.Response(200, json=_MB_ALBUM))
    await MusicBrainzClient("ua/1.0", svc("musicbrainz", http_client)).lookup_disc_id("d1")
    headers = route.calls.last.request.headers
    assert headers["User-Agent"] == "ua/1.0"
    assert headers["Accept"] == "application/json"


# --- MusicBrainz retries (the shared handler's, reusing the cases that apply) ---


@pytest.mark.parametrize("status", [502, 503])
@respx.mock
async def test_mb_retries_a_busy_or_bad_gateway_answer(http_client, status: int) -> None:  # type: ignore[no-untyped-def]
    route = respx.get(_MB_DISC).mock(side_effect=[httpx.Response(status), httpx.Response(200, json=_MB_ALBUM)])
    hit = await MusicBrainzClient("ua/1.0", svc("musicbrainz", http_client)).lookup_disc_id("d1")
    assert hit.title == "Album"
    assert route.call_count == 2


@respx.mock
async def test_mb_retries_a_dropped_connection(http_client) -> None:  # type: ignore[no-untyped-def]
    route = respx.get(_MB_DISC).mock(side_effect=[httpx.ConnectError("reset"), httpx.Response(200, json=_MB_ALBUM)])
    hit = await MusicBrainzClient("ua/1.0", svc("musicbrainz", http_client)).lookup_disc_id("d1")
    assert hit.title == "Album"
    assert route.call_count == 2


@respx.mock
async def test_mb_gives_up_on_a_busy_server_after_the_last_retry(http_client) -> None:  # type: ignore[no-untyped-def]
    route = respx.get(_MB_DISC).mock(return_value=httpx.Response(503))
    with pytest.raises(LookupError, match="status=503"):
        await MusicBrainzClient("ua/1.0", svc("musicbrainz", http_client)).lookup_disc_id("d1")
    assert route.call_count == MAX_SENDS


@respx.mock
async def test_mb_does_not_retry_a_timeout(http_client) -> None:  # type: ignore[no-untyped-def]
    route = respx.get(_MB_DISC).mock(side_effect=httpx.ReadTimeout("slow"))
    with pytest.raises(LookupTimeout):
        await MusicBrainzClient("ua/1.0", svc("musicbrainz", http_client)).lookup_disc_id("d1")
    assert route.call_count == 1


@pytest.mark.parametrize("status", [400, 418])
@respx.mock
async def test_mb_does_not_retry_other_statuses(http_client, status: int) -> None:  # type: ignore[no-untyped-def]
    route = respx.get(_MB_DISC).mock(return_value=httpx.Response(status))
    with pytest.raises(LookupError):
        await MusicBrainzClient("ua/1.0", svc("musicbrainz", http_client)).lookup_disc_id("d1")
    assert route.call_count == 1


@respx.mock
async def test_mb_retry_waits_for_a_longer_retry_after(http_client) -> None:  # type: ignore[no-untyped-def]
    clock = _Clock()
    respx.get(_MB_DISC).mock(
        side_effect=[httpx.Response(503, headers={"Retry-After": "3"}), httpx.Response(200, json=_MB_ALBUM)]
    )
    await MusicBrainzClient("ua/1.0", _mb_service(http_client, clock)).lookup_disc_id("d1")
    assert max(clock.slept) >= 3.0


# --- ArmServer (1337server) --------------------------------------------------

_ARM = "https://1337server.pythonanywhere.com/api/v1/"


@respx.mock
async def test_arm_server_timeout(http_client) -> None:  # type: ignore[no-untyped-def]
    respx.get(_ARM).mock(side_effect=httpx.TimeoutException("t"))
    with pytest.raises(LookupTimeout):
        await ArmServerClient(svc("arm_server", http_client)).lookup_by_crc64("c1")


@respx.mock
async def test_arm_server_transport_error(http_client) -> None:  # type: ignore[no-untyped-def]
    respx.get(_ARM).mock(side_effect=httpx.ConnectError("x"))
    with pytest.raises(LookupError, match="transport error"):
        await ArmServerClient(svc("arm_server", http_client)).lookup_by_crc64("c1")


@respx.mock
async def test_arm_server_5xx_and_other(http_client) -> None:  # type: ignore[no-untyped-def]
    respx.get(_ARM).mock(return_value=httpx.Response(500))
    with pytest.raises(LookupError, match="status=500"):
        await ArmServerClient(svc("arm_server", http_client)).lookup_by_crc64("c1")
    respx.get(_ARM).mock(return_value=httpx.Response(404))
    with pytest.raises(LookupMiss, match="arm_server not found"):
        await ArmServerClient(svc("arm_server", http_client)).lookup_by_crc64("c1")


@respx.mock
async def test_arm_server_miss(http_client) -> None:  # type: ignore[no-untyped-def]
    respx.get(_ARM).mock(return_value=httpx.Response(200, json={"success": False, "error": "no match"}))
    with pytest.raises(LookupError, match="no match"):
        await ArmServerClient(svc("arm_server", http_client)).lookup_by_crc64("c1")


@respx.mock
async def test_arm_server_results_not_dict(http_client) -> None:  # type: ignore[no-untyped-def]
    respx.get(_ARM).mock(return_value=httpx.Response(200, json={"success": True, "results": []}))
    with pytest.raises(LookupError, match="missing results.0"):
        await ArmServerClient(svc("arm_server", http_client)).lookup_by_crc64("c1")


@respx.mock
async def test_arm_server_missing_title(http_client) -> None:  # type: ignore[no-untyped-def]
    respx.get(_ARM).mock(return_value=httpx.Response(200, json={"success": True, "results": {"0": {"year": 2008}}}))
    with pytest.raises(LookupError, match="missing title"):
        await ArmServerClient(svc("arm_server", http_client)).lookup_by_crc64("c1")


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
    result = await ArmServerClient(svc("arm_server", http_client)).lookup_by_crc64("c1")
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
    result = await ArmServerClient(svc("arm_server", http_client)).lookup_by_crc64("c1")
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
    result = await ArmServerClient(svc("arm_server", http_client)).lookup_by_crc64("c1")
    assert result.year is None


@respx.mock
async def test_arm_server_strips_pipe_from_crc64(http_client) -> None:  # type: ignore[no-untyped-def]
    # pydvdid-m stringifies the CRC64 as "<high8>|<low8>"; 1337server is keyed
    # on the plain 16-hex form, so the pipe must be stripped before the query.
    route = respx.get(_ARM).mock(
        return_value=httpx.Response(200, json={"success": True, "results": {"0": {"title": "Sintel", "year": 2010}}})
    )
    await ArmServerClient(svc("arm_server", http_client)).lookup_by_crc64("79df7b12|8b27d001")
    sent = str(route.calls.last.request.url)
    assert "crc64=79df7b128b27d001" in sent
    assert "%7C" not in sent and "|" not in sent


# --- MusicBrainz search filters + candidate facets ---------------------------


@respx.mock
async def test_search_releases_builds_lucene_with_filters(http_client) -> None:  # type: ignore[no-untyped-def]
    # All filters present → each AND-clause appears in the Lucene query string.
    route = respx.get("https://musicbrainz.org/ws/2/release").mock(
        return_value=httpx.Response(200, json={"releases": []})
    )
    client = MusicBrainzClient("UA/1.0", svc("musicbrainz", http_client))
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
async def test_search_releases_sends_exact_lucene_query(http_client, filters, expected) -> None:  # type: ignore[no-untyped-def]
    route = respx.get("https://musicbrainz.org/ws/2/release").mock(
        return_value=httpx.Response(200, json={"releases": []})
    )
    await MusicBrainzClient("UA/1.0", svc("musicbrainz", http_client)).search_releases("q", **filters)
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
        payload={"id": "rel-1"},
        provider_ref="rel-1",
        release=MusicRelease(release_type="Album", format="CD", country="GB", status="Official", track_count=17),
    )
    c = _to_candidate(r)
    assert c.provider_id == "rel-1"
    assert c.release_type == "Album"
    assert c.format == "CD"
    assert c.country == "GB"
    assert c.status == "Official"
    assert c.track_count == 17


def test_candidate_release_fields_only_for_music() -> None:
    from arm_backend.routers.metadata import _to_candidate

    r = MetadataResult(
        title="K",
        year=1974,
        kind="tv",
        payload={
            "id": 1,
            "status": "Ended",
            "format": "CD",
            "country": "US",
            "track_count": 3,
            "release-group": {"primary-type": "Album"},
        },
        provider_ref="1",
    )
    c = _to_candidate(r)
    assert (c.status, c.format, c.country, c.release_type, c.track_count) == (None,) * 5
    assert c.provider_id == "1"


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
    assert (r.external_ids.imdb, r.external_ids.tvdb) == ("tt0071003", "77170")
    assert r.payload["number_of_episodes"] == 20
    assert r.payload["credits"]["cast"][0]["name"] == "Darren McGavin"
    # Raw means raw: the detail body stays as TMDb sent it.
    assert r.payload["external_ids"] == {"imdb_id": "tt0071003", "tvdb_id": 77170}
    assert "imdb_id" not in r.payload and "tvdb_id" not in r.payload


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
    assert r.external_ids.imdb is None and r.payload["overview"] == "Plot."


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
    assert (r.title, r.year, r.kind, r.external_ids.imdb, r.external_ids.tvdb) == ("K", 1974, "tv", "tt1", None)
    assert r.payload["external_ids"] == {"imdb_id": "tt1"}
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
    assert r.external_ids == ExternalIds(tmdb="8", tmdb_kind="movie")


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
        await MusicBrainzClient("arm-test/0.0 (test@example.com)", svc("musicbrainz", http_client)).lookup_disc_id(
            "abc123"
        )


@pytest.mark.parametrize(("body", "why"), _NOT_A_JSON_OBJECT)
@respx.mock
async def test_arm_server_body_that_is_not_a_json_object(http_client, body, why) -> None:  # type: ignore[no-untyped-def]
    respx.get(_ARM).mock(return_value=httpx.Response(200, **body))
    with pytest.raises(LookupError, match=f"arm_server returned a {why} response"):
        await ArmServerClient(svc("arm_server", http_client)).lookup_by_crc64("c1")


@pytest.mark.parametrize(("body", "why"), _NOT_A_JSON_OBJECT)
@respx.mock
async def test_tmdb_find_body_that_is_not_a_json_object(http_client, body, why) -> None:  # type: ignore[no-untyped-def]
    respx.get(f"{_TMDB}/find/tt0000001").mock(return_value=httpx.Response(200, **body))
    with pytest.raises(LookupError, match=f"tmdb returned a {why} response"):
        await TMDBClient("k", svc("tmdb", http_client)).find_by_imdb_id("tt0000001")


# --- typed external_ids on every producer --------------------------------


@respx.mock
async def test_tmdb_candidate_ids_after_detail_merge(http_client):
    """Review Focus 1: the ids are recomputed from the detail merge, not the search row."""
    respx.get(f"{_TMDB}/search/tv").mock(
        return_value=httpx.Response(200, json={"results": [{"id": 42, "name": "Show"}]})
    )
    respx.get(f"{_TMDB}/tv/42").mock(
        return_value=httpx.Response(200, json={"id": 42, "name": "Show", "external_ids": {"tvdb_id": 7}})
    )
    [r] = await TMDBClient("k", svc("tmdb", http_client)).search_tv_candidates("Show")
    assert r.external_ids == ExternalIds(tmdb="42", tvdb="7", imdb=None, tmdb_kind="tv")


@respx.mock
async def test_tmdb_explicit_imdb_none_changes_no_value(http_client):
    respx.get(f"{_TMDB}/search/tv").mock(
        return_value=httpx.Response(200, json={"results": [{"id": 42, "name": "Show"}]})
    )
    respx.get(f"{_TMDB}/tv/42").mock(
        return_value=httpx.Response(
            200, json={"id": 42, "name": "Show", "external_ids": {"imdb_id": None, "tvdb_id": 7}}
        )
    )
    [r] = await TMDBClient("k", svc("tmdb", http_client)).search_tv_candidates("Show")
    assert r.external_ids.imdb is None
    assert (r.external_ids.tmdb, r.external_ids.tvdb, r.external_ids.tmdb_kind) == ("42", "7", "tv")
    assert r.payload["name"] == "Show"


@respx.mock
async def test_tmdb_movie_hit_records_movie_kind_and_no_id_no_kind(http_client):
    respx.get(f"{_TMDB}/search/movie").mock(
        return_value=httpx.Response(200, json={"results": [{"id": 603, "title": "The Matrix"}]})
    )
    r = await TMDBClient("k", svc("tmdb", http_client)).search_movie("matrix")
    assert r.external_ids == ExternalIds(tmdb="603", tmdb_kind="movie")
    respx.get(f"{_TMDB}/search/movie").mock(return_value=httpx.Response(200, json={"results": [{"title": "No Id"}]}))
    r = await TMDBClient("k", svc("tmdb", http_client)).search_movie("no id")
    assert r.external_ids == ExternalIds()


@respx.mock
async def test_tmdb_detail_result_ids(http_client):
    respx.get(f"{_TMDB}/tv/5").mock(
        return_value=httpx.Response(200, json={"id": 5, "name": "K", "external_ids": {"imdb_id": "tt1", "tvdb_id": 9}})
    )
    r = await TMDBClient("k", svc("tmdb", http_client)).detail_result(5, "tv")
    assert r.external_ids == ExternalIds(tmdb="5", tmdb_kind="tv", imdb="tt1", tvdb="9")


@respx.mock
async def test_tmdb_find_keeps_the_looked_up_imdb_id(http_client):
    respx.get(f"{_TMDB}/find/tt1").mock(
        return_value=httpx.Response(200, json={"movie_results": [{"id": 1, "title": "M"}], "tv_results": []})
    )
    r = await TMDBClient("k", svc("tmdb", http_client)).find_by_imdb_id("tt1")
    assert r.external_ids.imdb == "tt1"
    assert r.external_ids == ExternalIds(tmdb="1", tmdb_kind="movie", imdb="tt1")


def test_tmdb_with_imdb_id_keeps_an_imdb_id_the_record_has():
    parsed = TMDBClient._parse_one({"id": 1, "title": "M", "external_ids": {"imdb_id": "tt9"}}, "movie")
    assert parsed is not None
    assert TMDBClient._with_imdb_id(parsed, "tt1").external_ids.imdb == "tt9"


@respx.mock
async def test_arm_server_ids(http_client) -> None:
    respx.get(_ARM).mock(
        return_value=httpx.Response(
            200, json={"success": True, "results": {"0": {"title": "Iron Man", "year": 2008, "imdb_id": "tt1"}}}
        )
    )
    r = await ArmServerClient(svc("arm_server", http_client)).lookup_by_crc64("c1")
    assert r.external_ids == ExternalIds(imdb="tt1")


_MBID = "11111111-2222-3333-4444-555555555555"


@respx.mock
async def test_musicbrainz_ids(http_client) -> None:
    client = MusicBrainzClient("UA/1.0", svc("musicbrainz", http_client))
    respx.get("https://musicbrainz.org/ws/2/discid/abc").mock(
        return_value=httpx.Response(200, json={"releases": [{"id": _MBID, "title": "Album"}]})
    )
    assert (await client.lookup_disc_id("abc")).external_ids == ExternalIds(musicbrainz_release=_MBID)
    respx.get(f"https://musicbrainz.org/ws/2/release/{_MBID}").mock(
        return_value=httpx.Response(200, json={"id": _MBID, "title": "Album"})
    )
    assert (await client.get_release(_MBID)).external_ids == ExternalIds(musicbrainz_release=_MBID)
    respx.get("https://musicbrainz.org/ws/2/release").mock(
        return_value=httpx.Response(200, json={"releases": [{"id": _MBID, "title": "Album"}]})
    )
    [r] = await client.search_releases("album")
    assert r.external_ids == ExternalIds(musicbrainz_release=_MBID)


@respx.mock
async def test_tmdb_provider_ref_after_detail_merge(http_client):
    respx.get(f"{_TMDB}/search/tv").mock(
        return_value=httpx.Response(200, json={"results": [{"id": 5084, "name": "K"}]})
    )
    respx.get(f"{_TMDB}/tv/5084").mock(
        return_value=httpx.Response(200, json={"id": 6000, "name": "K", "external_ids": {"imdb_id": "tt7"}})
    )
    [r] = await TMDBClient("k", svc("tmdb", http_client)).search_tv_candidates("k")
    assert (r.provider_ref, r.external_ids.tmdb, r.provider_id) == ("6000", "6000", "tt7")


@respx.mock
async def test_tmdb_provider_id_is_imdb_first_after_detail_merge(http_client):
    respx.get(f"{_TMDB}/search/tv").mock(
        return_value=httpx.Response(200, json={"results": [{"id": 1, "name": "A"}, {"id": 42, "name": "B"}]})
    )
    respx.get(f"{_TMDB}/tv/1").mock(
        return_value=httpx.Response(200, json={"id": 1, "external_ids": {"imdb_id": "tt1"}})
    )
    respx.get(f"{_TMDB}/tv/42").mock(
        return_value=httpx.Response(200, json={"id": 42, "external_ids": {"imdb_id": None}})
    )
    with_imdb, without_imdb = await TMDBClient("k", svc("tmdb", http_client)).search_tv_candidates("x")
    assert with_imdb.provider_id == "tt1" and without_imdb.provider_id == "42"


@respx.mock
async def test_arm_server_and_omdb_provider_ref(http_client) -> None:  # type: ignore[no-untyped-def]
    respx.get(_ARM).mock(
        return_value=httpx.Response(
            200, json={"success": True, "results": {"0": {"title": "Iron Man", "year": 2008, "id": 77}}}
        )
    )
    arm = await ArmServerClient(svc("arm_server", http_client)).lookup_by_crc64("c1")
    assert arm.provider_ref == "77" and arm.provider_id == "77"
    respx.get("https://www.omdbapi.com/").mock(
        return_value=httpx.Response(
            200, json={"Response": "True", "Search": [{"Title": "T", "Year": "1999", "imdbID": "tt5"}]}
        )
    )
    [hit] = await OMDBClient("k", svc("omdb", http_client)).search_candidates("T")
    assert hit.provider_ref == "tt5" and hit.provider_id == "tt5"
