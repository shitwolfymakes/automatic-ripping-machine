import logging

import httpx
import pytest
import respx
from arm_backend.external_http import LookupError, LookupMiss, LookupTimeout
from arm_backend.metadata.base import ProviderRef, video_extension
from arm_common.schemas.music_extension import MusicRelease
from arm_backend.metadata.providers.musicbrainz.client import MusicBrainzClient
from arm_backend.metadata.providers.omdb.client import OmdbClient
from arm_backend.metadata.providers.tmdb.client import TmdbClient
from arm_common.schemas import MusicMeta, MusicTrackMeta, ReportTocCandidate
from tests._services import svc


@pytest.fixture
async def http_client():
    async with httpx.AsyncClient(timeout=5.0) as client:
        yield client


@respx.mock
async def test_tmdb_auth_failed(http_client):
    respx.get("https://api.themoviedb.org/3/search/movie").mock(return_value=httpx.Response(401))
    client = TmdbClient("k", svc("tmdb", http_client))
    with pytest.raises(LookupError):
        await client.search_movie_candidates("x")


@respx.mock
async def test_musicbrainz_hit(http_client):
    respx.get("https://musicbrainz.org/ws/2/discid/abc123").mock(
        return_value=httpx.Response(
            200,
            json={
                "releases": [{"title": "Album Name", "date": "2005-04-12"}],
            },
        )
    )
    client = MusicBrainzClient("arm-test/0.0 (test@example.com)", svc("musicbrainz", http_client))
    result = await client.lookup_disc_id("abc123")
    assert result.title == "Album Name"
    assert result.year == 2005
    assert result.kind == "music"

    request = respx.calls.last.request
    assert request.headers["User-Agent"].startswith("arm-test/")


async def test_musicbrainz_requires_user_agent(http_client):
    with pytest.raises(ValueError):
        MusicBrainzClient("", svc("musicbrainz", http_client))


@respx.mock
async def test_musicbrainz_extracts_artist_album_tracks(http_client):
    """Full happy path: parser populates the top-level keys that the music
    path template reads — artist, album, tracks[].title — directly into the
    payload that becomes job.metadata_json."""
    respx.get("https://musicbrainz.org/ws/2/discid/abc123").mock(
        return_value=httpx.Response(
            200,
            json={
                "releases": [
                    {
                        "id": "rel-uuid-1",
                        "title": "Dark Side of the Moon",
                        "date": "1973-03-01",
                        "artist-credit": [{"name": "Pink Floyd"}],
                        "media": [
                            {
                                "position": 1,
                                "format": "CD",
                                "discs": [{"id": "abc123"}],
                                "tracks": [
                                    {"position": "1", "title": "Speak to Me"},
                                    {"position": "2", "title": "Breathe"},
                                    {"position": "3", "title": "On the Run"},
                                ],
                            }
                        ],
                    }
                ],
            },
        )
    )
    client = MusicBrainzClient("arm-test/0.0 (test@example.com)", svc("musicbrainz", http_client))
    result = await client.lookup_disc_id("abc123")
    assert result.title == "Dark Side of the Moon"
    assert result.year == 1973
    # Top-level parsed fields — what _build_track_ctx reads.
    assert result.extension.music.artist == "Pink Floyd"
    assert result.extension.music.album == "Dark Side of the Moon"
    assert [t.model_dump() for t in result.extension.music.tracks] == [
        {"title": "Speak to Me", "position": 1, "length_ms": None, "disc_number": 1, "genres": []},
        {"title": "Breathe", "position": 2, "length_ms": None, "disc_number": 1, "genres": []},
        {"title": "On the Run", "position": 3, "length_ms": None, "disc_number": 1, "genres": []},
    ]
    # release["id"] stays in the raw payload (dict(top)); the cover art URL derives from it.
    assert result.ref.raw["id"] == "rel-uuid-1"
    assert result.poster_url == "https://coverartarchive.org/release/rel-uuid-1/front-250"


@respx.mock
async def test_musicbrainz_multi_disc_matches_by_disc_id(http_client):
    """A 2-CD release: media[0] is disc 1 (different disc_id), media[1]
    is disc 2 (our disc_id). The parser must pick media[1]'s tracks."""
    respx.get("https://musicbrainz.org/ws/2/discid/discB").mock(
        return_value=httpx.Response(
            200,
            json={
                "releases": [
                    {
                        "id": "rel-uuid",
                        "title": "Mellon Collie",
                        "date": "1995",
                        "artist-credit": [{"name": "Smashing Pumpkins"}],
                        "media": [
                            {
                                "position": 1,
                                "discs": [{"id": "discA"}],
                                "tracks": [
                                    {"position": "1", "title": "Dawn to Dusk Track 1"},
                                ],
                            },
                            {
                                "position": 2,
                                "discs": [{"id": "discB"}],
                                "tracks": [
                                    {"position": "1", "title": "Twilight to Starlight 1"},
                                    {"position": "2", "title": "Twilight to Starlight 2"},
                                ],
                            },
                        ],
                    }
                ],
            },
        )
    )
    client = MusicBrainzClient("arm-test/0.0 (test@example.com)", svc("musicbrainz", http_client))
    result = await client.lookup_disc_id("discB")
    assert [t.title for t in result.extension.music.tracks] == [
        "Twilight to Starlight 1",
        "Twilight to Starlight 2",
    ]
    # the matched medium's position IS the disc number — it must reach
    # `disc_number` so the {disc} naming token resolves at apply time
    assert result.extension.disc_number == 2


@respx.mock
async def test_musicbrainz_single_disc_release_no_discs_array(http_client):
    """Single-disc releases sometimes omit the `discs[]` array on the
    medium. Parser must fall back to media[0] without raising."""
    respx.get("https://musicbrainz.org/ws/2/discid/xyz").mock(
        return_value=httpx.Response(
            200,
            json={
                "releases": [
                    {
                        "id": "rel-uuid",
                        "title": "Self-Titled",
                        "date": "2020",
                        "artist-credit": [{"name": "The Band"}],
                        "media": [
                            {
                                "position": 1,
                                "tracks": [
                                    {"position": "1", "title": "Opener"},
                                ],
                            }
                        ],
                    }
                ],
            },
        )
    )
    client = MusicBrainzClient("arm-test/0.0 (test@example.com)", svc("musicbrainz", http_client))
    result = await client.lookup_disc_id("xyz")
    assert [t.model_dump() for t in result.extension.music.tracks] == [
        {"title": "Opener", "position": 1, "length_ms": None, "disc_number": 1, "genres": []}
    ]


@respx.mock
async def test_musicbrainz_multi_artist_credit_with_joinphrase(http_client):
    """A collaboration with `joinphrase` ('A & B' or 'A feat. B') is
    rendered by walking the artist-credit list and concatenating the
    name + joinphrase pairs."""
    respx.get("https://musicbrainz.org/ws/2/discid/q").mock(
        return_value=httpx.Response(
            200,
            json={
                "releases": [
                    {
                        "id": "r1",
                        "title": "Collab Album",
                        "date": "2018",
                        "artist-credit": [
                            {"name": "Daft Punk", "joinphrase": " & "},
                            {"name": "The Weeknd"},
                        ],
                        "media": [{"tracks": [{"position": "1", "title": "Starboy"}]}],
                    }
                ],
            },
        )
    )
    client = MusicBrainzClient("arm-test/0.0 (test@example.com)", svc("musicbrainz", http_client))
    result = await client.lookup_disc_id("q")
    assert result.extension.music.artist == "Daft Punk & The Weeknd"


@respx.mock
async def test_musicbrainz_skips_artist_credit_entries_without_name(http_client):
    """Defensive: a credit entry with a missing/non-string name is
    skipped rather than rendered as 'None' / empty in the joined string."""
    respx.get("https://musicbrainz.org/ws/2/discid/q").mock(
        return_value=httpx.Response(
            200,
            json={
                "releases": [
                    {
                        "id": "r1",
                        "title": "Album",
                        "date": "2010",
                        "artist-credit": [
                            {},  # no name at all
                            {"name": None},  # name is null
                            {"name": "Real Artist"},
                        ],
                        "media": [{"tracks": [{"position": "1", "title": "T"}]}],
                    }
                ],
            },
        )
    )
    client = MusicBrainzClient("arm-test/0.0 (test@example.com)", svc("musicbrainz", http_client))
    result = await client.lookup_disc_id("q")
    assert result.extension.music.artist == "Real Artist"


@respx.mock
async def test_musicbrainz_no_media_yields_empty_tracks(http_client):
    """Edge: release has no `media[]` (degenerate response). Tracks list
    is empty, no exception. Identify still produces a usable result."""
    respx.get("https://musicbrainz.org/ws/2/discid/q").mock(
        return_value=httpx.Response(
            200,
            json={
                "releases": [
                    {
                        "id": "r1",
                        "title": "Album",
                        "date": "2010",
                        "artist-credit": [{"name": "A"}],
                    }
                ],
            },
        )
    )
    client = MusicBrainzClient("arm-test/0.0 (test@example.com)", svc("musicbrainz", http_client))
    result = await client.lookup_disc_id("q")
    assert [t.model_dump() for t in result.extension.music.tracks] == []


@respx.mock
async def test_musicbrainz_tracks_drop_entries_without_title(http_client):
    """Defensive: a track entry with a non-string `title` (or None) is
    skipped rather than crashing the parser. A non-integer string position
    falls through with no `position` key (kept off the dict entirely)."""
    respx.get("https://musicbrainz.org/ws/2/discid/q").mock(
        return_value=httpx.Response(
            200,
            json={
                "releases": [
                    {
                        "id": "r1",
                        "title": "Album",
                        "date": "2010",
                        "artist-credit": [{"name": "A"}],
                        "media": [
                            {
                                "tracks": [
                                    {"position": "1", "title": "Good Track"},
                                    {"position": "2", "title": None},
                                    {"position": "?", "title": "Mystery Position"},
                                    {"position": 4, "title": "Int Position"},
                                ]
                            }
                        ],
                    }
                ],
            },
        )
    )
    client = MusicBrainzClient("arm-test/0.0 (test@example.com)", svc("musicbrainz", http_client))
    result = await client.lookup_disc_id("q")
    assert [t.model_dump() for t in result.extension.music.tracks] == [
        {"title": "Good Track", "position": 1, "length_ms": None, "disc_number": 1, "genres": []},
        {"title": "Mystery Position", "position": None, "length_ms": None, "disc_number": 1, "genres": []},
        {"title": "Int Position", "position": 4, "length_ms": None, "disc_number": 1, "genres": []},
    ]


@respx.mock
async def test_omdb_search_candidates(http_client):
    respx.get("https://www.omdbapi.com/").mock(
        return_value=httpx.Response(
            200,
            json={
                "Response": "True",
                "Search": [
                    {"Title": "The Matrix", "Year": "1999", "imdbID": "tt0133093", "Poster": "http://x/p.jpg"},
                    {"Title": "The Matrix Reloaded", "Year": "2003", "imdbID": "tt0234215", "Poster": "N/A"},
                ],
            },
        )
    )
    client = OmdbClient("k", svc("omdb", http_client))
    results = await client.search_candidates("matrix", kind="movie")
    assert [r.title for r in results] == ["The Matrix", "The Matrix Reloaded"]
    assert results[0].year == 1999
    assert results[0].ref.raw["imdbID"] == "tt0133093"
    # search uses the OMDB `s=` param (not `t=`); guard against a future typo.
    assert "s=matrix" in str(respx.calls.last.request.url)


@respx.mock
async def test_omdb_search_no_results_returns_empty(http_client):
    respx.get("https://www.omdbapi.com/").mock(
        return_value=httpx.Response(200, json={"Response": "False", "Error": "Movie not found!"})
    )
    client = OmdbClient("k", svc("omdb", http_client))
    results = await client.search_candidates("zzzznope", kind="movie")
    assert results == []


@respx.mock
async def test_omdb_search_auth_failure_raises(http_client):
    respx.get("https://www.omdbapi.com/").mock(return_value=httpx.Response(401))
    client = OmdbClient("bad", svc("omdb", http_client))
    with pytest.raises(LookupError):
        await client.search_candidates("matrix", kind="movie")


@respx.mock
async def test_omdb_lookup_by_imdb_id(http_client):
    respx.get("https://www.omdbapi.com/").mock(
        return_value=httpx.Response(
            200,
            json={
                "Response": "True",
                "Title": "The Matrix",
                "Year": "1999",
                "imdbID": "tt0133093",
            },
        )
    )
    client = OmdbClient("k", svc("omdb", http_client))
    result = await client.lookup_by_imdb_id("tt0133093")
    assert result.title == "The Matrix"
    assert result.year == 1999
    # lookup uses the OMDB `i=` param; guard against a future typo.
    assert "i=tt0133093" in str(respx.calls.last.request.url)


# ---------------------------------------------------------------------------
# Coverage gap tests — OMDb error branches
# ---------------------------------------------------------------------------


@respx.mock
async def test_omdb_search_candidates_timeout_raises(http_client):

    def _raise_timeout(request):
        raise httpx.TimeoutException("timed out", request=request)

    respx.get("https://www.omdbapi.com/").mock(side_effect=_raise_timeout)
    client = OmdbClient("k", svc("omdb", http_client))
    with pytest.raises(LookupTimeout):
        await client.search_candidates("x")


@respx.mock
async def test_omdb_search_candidates_transport_error_raises(http_client):

    def _raise_transport(request):
        raise httpx.ConnectError("conn refused", request=request)

    respx.get("https://www.omdbapi.com/").mock(side_effect=_raise_transport)
    client = OmdbClient("k", svc("omdb", http_client))
    with pytest.raises(LookupError):
        await client.search_candidates("x")


@respx.mock
async def test_omdb_search_candidates_401_raises(http_client):

    respx.get("https://www.omdbapi.com/").mock(return_value=httpx.Response(401))
    client = OmdbClient("k", svc("omdb", http_client))
    with pytest.raises(LookupError, match="omdb auth failed"):
        await client.search_candidates("x")


@respx.mock
async def test_omdb_search_candidates_5xx_raises(http_client):

    respx.get("https://www.omdbapi.com/").mock(return_value=httpx.Response(503))
    client = OmdbClient("k", svc("omdb", http_client))
    with pytest.raises(LookupError, match="omdb status=503"):
        await client.search_candidates("x")


@respx.mock
async def test_omdb_search_candidates_non200_raises(http_client):

    respx.get("https://www.omdbapi.com/").mock(return_value=httpx.Response(404))
    client = OmdbClient("k", svc("omdb", http_client))
    with pytest.raises(LookupError, match="omdb not found"):
        await client.search_candidates("x")


# ---------------------------------------------------------------------------
# Coverage gap tests — search_candidates error branches
# ---------------------------------------------------------------------------

# Note: the shared transport/status branches (timeout, transport error, 401,
# 5xx, non-200) live in OmdbClient._get_json and are covered once by the
# search_candidates_*_raises tests above. search_candidates / lookup_by_imdb_id
# only need their own BEHAVIOR tests (empty-vs-raise, skip, kind inference).


@respx.mock
async def test_omdb_search_candidates_skips_items_without_title(http_client):
    """Items in Search[] that have no Title are silently skipped."""

    respx.get("https://www.omdbapi.com/").mock(
        return_value=httpx.Response(
            200,
            json={
                "Response": "True",
                "Search": [
                    {"Title": "", "Year": "2000", "imdbID": "tt0000001"},
                    {"Year": "2001", "imdbID": "tt0000002"},  # missing Title key
                    {"Title": "Real Movie", "Year": "2002", "imdbID": "tt0000003"},
                ],
            },
        )
    )
    client = OmdbClient("k", svc("omdb", http_client))
    results = await client.search_candidates("real", kind="movie")
    assert len(results) == 1
    assert results[0].title == "Real Movie"


@respx.mock
async def test_omdb_lookup_by_imdb_id_miss_raises(http_client):

    respx.get("https://www.omdbapi.com/").mock(
        return_value=httpx.Response(200, json={"Response": "False", "Error": "Incorrect IMDb ID."})
    )
    client = OmdbClient("k", svc("omdb", http_client))
    with pytest.raises(LookupError, match="omdb miss"):
        await client.lookup_by_imdb_id("tt9999999")


@respx.mock
async def test_omdb_lookup_by_imdb_id_missing_title_raises(http_client):

    respx.get("https://www.omdbapi.com/").mock(
        return_value=httpx.Response(200, json={"Response": "True", "Title": "", "Year": "2000"})
    )
    client = OmdbClient("k", svc("omdb", http_client))
    with pytest.raises(LookupError, match="missing title"):
        await client.lookup_by_imdb_id("tt0133093")


@respx.mock
async def test_omdb_lookup_by_imdb_id_tv_series_kind(http_client):
    """When OMDB returns Type=series, kind is set to 'tv'."""

    respx.get("https://www.omdbapi.com/").mock(
        return_value=httpx.Response(
            200,
            json={
                "Response": "True",
                "Title": "Breaking Bad",
                "Year": "2008",
                "Type": "series",
            },
        )
    )
    client = OmdbClient("k", svc("omdb", http_client))
    result = await client.lookup_by_imdb_id("tt0903747")
    assert result.kind == "tv"


# ---------------------------------------------------------------------------
# TMDB multi-result candidate search
# ---------------------------------------------------------------------------


@respx.mock
async def test_tmdb_search_movie_candidates(http_client):
    respx.get("https://api.themoviedb.org/3/search/movie").mock(
        return_value=httpx.Response(
            200,
            json={
                "results": [
                    {"title": "The Matrix", "release_date": "1999-03-31", "id": 603, "poster_path": "/a.jpg"},
                    {"title": "The Matrix Reloaded", "release_date": "2003-05-15", "id": 604, "poster_path": "/b.jpg"},
                ]
            },
        )
    )
    client = TmdbClient("k", svc("tmdb", http_client))
    results = await client.search_movie_candidates("matrix")
    assert [r.title for r in results] == ["The Matrix", "The Matrix Reloaded"]
    assert results[0].year == 1999
    assert results[0].ref.raw["poster_path"] == "/a.jpg"


@respx.mock
async def test_tmdb_search_tv_candidates(http_client):
    respx.get("https://api.themoviedb.org/3/search/tv").mock(
        return_value=httpx.Response(
            200,
            json={
                "results": [
                    {"name": "Battlestar Galactica", "first_air_date": "2004-10-18", "id": 1972},
                ]
            },
        )
    )
    client = TmdbClient("k", svc("tmdb", http_client))
    results = await client.search_tv_candidates("galactica")
    assert results[0].title == "Battlestar Galactica"
    assert results[0].year == 2004
    assert results[0].kind == "tv"


@respx.mock
async def test_tmdb_search_empty_results(http_client):
    respx.get("https://api.themoviedb.org/3/search/movie").mock(return_value=httpx.Response(200, json={"results": []}))
    client = TmdbClient("k", svc("tmdb", http_client))
    assert await client.search_movie_candidates("zzz") == []


@respx.mock
async def test_tmdb_search_auth_failure_raises(http_client):
    respx.get("https://api.themoviedb.org/3/search/movie").mock(return_value=httpx.Response(401))
    client = TmdbClient("bad", svc("tmdb", http_client))
    with pytest.raises(LookupError):
        await client.search_movie_candidates("matrix")


@respx.mock
async def test_tmdb_search_candidates_skips_items_without_title(http_client):
    """Items with no usable title are silently skipped; tv path + original_name fallback exercised."""
    respx.get("https://api.themoviedb.org/3/search/tv").mock(
        return_value=httpx.Response(
            200,
            json={
                "results": [
                    {"name": "", "first_air_date": "2000-01-01", "id": 1},  # empty name — skip
                    {"first_air_date": "2001-01-01", "id": 2},  # missing name key — skip
                    {
                        "original_name": "Fallback Show",
                        "first_air_date": "2002-06-01",
                        "id": 3,
                    },  # original_name fallback
                ]
            },
        )
    )
    client = TmdbClient("k", svc("tmdb", http_client))
    results = await client.search_tv_candidates("x")
    assert len(results) == 1
    assert results[0].title == "Fallback Show"
    assert results[0].year == 2002


@respx.mock
async def test_tmdb_search_non_json_body_raises(http_client):
    # A 200 with a non-JSON body on the search path must raise the module
    # LookupError (caught by the /search router → degraded-200), not an uncaught
    # ValueError → 500.
    respx.get("https://api.themoviedb.org/3/search/movie").mock(
        return_value=httpx.Response(200, text="<html>not json</html>")
    )
    client = TmdbClient("k", svc("tmdb", http_client))
    with pytest.raises(LookupError, match="non-JSON"):
        await client.search_movie_candidates("x")


@respx.mock
async def test_tmdb_search_non_object_json_body_raises(http_client):
    """A 200 whose JSON body is not an object is a failed search (LookupError, which the /search router turns
    into a degraded-200), not an empty result list."""
    respx.get("https://api.themoviedb.org/3/search/movie").mock(return_value=httpx.Response(200, json=[1]))
    client = TmdbClient("k", svc("tmdb", http_client))
    with pytest.raises(LookupError, match="tmdb returned a non-object JSON response"):
        await client.search_movie_candidates("x")


@respx.mock
async def test_tmdb_search_candidate_without_id_skips_enrichment(http_client):
    """A search result lacking an `id` can't be enriched; it must still be
    returned (with no imdb id), not raise KeyError past the gather guard.
    The candidate that HAS an id is enriched normally."""
    respx.get("https://api.themoviedb.org/3/search/movie").mock(
        return_value=httpx.Response(
            200,
            json={
                "results": [
                    {"title": "No Id Movie", "release_date": "1999-01-01"},  # no id — skip enrichment
                    {"title": "Has Id Movie", "release_date": "2000-01-01", "id": 42},
                ]
            },
        )
    )
    respx.get("https://api.themoviedb.org/3/movie/42").mock(
        return_value=httpx.Response(200, json={"id": 42, "external_ids": {"imdb_id": "tt0000042"}})
    )
    client = TmdbClient("k", svc("tmdb", http_client))
    results = await client.search_movie_candidates("x")
    assert [r.title for r in results] == ["No Id Movie", "Has Id Movie"]
    assert results[0].ids.get("imdb") is None  # skipped, degraded to None
    assert results[1].ids.get("imdb") == "tt0000042"  # enriched


@respx.mock
async def test_tmdb_get_results_5xx_raises(http_client):
    # Covers the shared _get_results 5xx branch (used by both search paths).
    respx.get("https://api.themoviedb.org/3/search/movie").mock(return_value=httpx.Response(503))
    client = TmdbClient("k", svc("tmdb", http_client))
    with pytest.raises(LookupError, match="tmdb status=503"):
        await client.search_movie_candidates("x")


@respx.mock
async def test_tmdb_get_results_timeout_raises(http_client):

    def _raise_timeout(request):
        raise httpx.TimeoutException("timed out", request=request)

    respx.get("https://api.themoviedb.org/3/search/movie").mock(side_effect=_raise_timeout)
    client = TmdbClient("k", svc("tmdb", http_client))
    with pytest.raises(LookupTimeout):
        await client.search_movie_candidates("x")


@respx.mock
async def test_tmdb_get_results_transport_error_raises(http_client):
    # Covers the shared _get_results HTTPError (non-timeout transport) branch.
    def _raise_transport(request):
        raise httpx.ConnectError("conn refused", request=request)

    respx.get("https://api.themoviedb.org/3/search/movie").mock(side_effect=_raise_transport)
    client = TmdbClient("k", svc("tmdb", http_client))
    with pytest.raises(LookupError, match="transport error"):
        await client.search_movie_candidates("x")


@respx.mock
async def test_tmdb_get_results_non200_raises(http_client):
    # Covers the shared _get_results non-200 (non-401, non-5xx) branch.
    respx.get("https://api.themoviedb.org/3/search/movie").mock(return_value=httpx.Response(404))
    client = TmdbClient("k", svc("tmdb", http_client))
    with pytest.raises(LookupError, match="tmdb not found"):
        await client.search_movie_candidates("x")


@respx.mock
async def test_tmdb_search_movie_candidates_with_year(http_client):
    # Covers the year-param branch in search_movie_candidates.
    respx.get("https://api.themoviedb.org/3/search/movie").mock(
        return_value=httpx.Response(200, json={"results": [{"title": "Dune", "release_date": "2021-09-15", "id": 1}]})
    )
    client = TmdbClient("k", svc("tmdb", http_client))
    results = await client.search_movie_candidates("dune", year=2021)
    assert results[0].title == "Dune"
    assert "year=2021" in str(respx.calls.last.request.url)


# ---------------------------------------------------------------------------
# MusicBrainz release search
# ---------------------------------------------------------------------------


@respx.mock
async def test_musicbrainz_search_releases(http_client):
    respx.get("https://musicbrainz.org/ws/2/release").mock(
        return_value=httpx.Response(
            200,
            json={
                "releases": [
                    {
                        "title": "The Dark Side of the Moon",
                        "date": "1973-03-01",
                        "id": "mb-1",
                        "artist-credit": [{"name": "Pink Floyd"}],
                    },
                ]
            },
        )
    )
    client = MusicBrainzClient("arm/test", svc("musicbrainz", http_client))
    results = await client.search_releases("dark side of the moon")
    assert results[0].title == "The Dark Side of the Moon"
    assert results[0].year == 1973
    assert results[0].kind == "music"
    assert results[0].extension.music.artist == "Pink Floyd"


@respx.mock
async def test_musicbrainz_search_empty(http_client):
    respx.get("https://musicbrainz.org/ws/2/release").mock(return_value=httpx.Response(200, json={"releases": []}))
    client = MusicBrainzClient("arm/test", svc("musicbrainz", http_client))
    assert await client.search_releases("zzz") == []


@respx.mock
async def test_musicbrainz_search_5xx_raises(http_client):
    respx.get("https://musicbrainz.org/ws/2/release").mock(return_value=httpx.Response(503))
    client = MusicBrainzClient("arm/test", svc("musicbrainz", http_client))
    with pytest.raises(LookupError, match="status=503"):
        await client.search_releases("x")


@respx.mock
async def test_musicbrainz_search_skips_releases_without_title(http_client):
    """Releases missing the title key are silently skipped."""
    respx.get("https://musicbrainz.org/ws/2/release").mock(
        return_value=httpx.Response(
            200,
            json={
                "releases": [
                    {"date": "2000-01-01", "id": "mb-no-title"},  # no title key
                    {"title": "", "date": "2001-01-01", "id": "mb-empty-title"},  # empty title
                    {"title": "Real Album", "date": "2002-06-15", "id": "mb-real"},
                ]
            },
        )
    )
    client = MusicBrainzClient("arm/test", svc("musicbrainz", http_client))
    results = await client.search_releases("real")
    assert len(results) == 1
    assert results[0].title == "Real Album"


@respx.mock
async def test_musicbrainz_search_timeout_raises(http_client):

    def _raise_timeout(request):
        raise httpx.TimeoutException("timed out", request=request)

    respx.get("https://musicbrainz.org/ws/2/release").mock(side_effect=_raise_timeout)
    client = MusicBrainzClient("arm/test", svc("musicbrainz", http_client))
    with pytest.raises(LookupTimeout):
        await client.search_releases("x")


@respx.mock
async def test_musicbrainz_transport_error_raises(http_client):
    # Covers the shared _get HTTPError branch (non-timeout transport failure).
    def _raise_transport(request):
        raise httpx.ConnectError("conn refused", request=request)

    respx.get("https://musicbrainz.org/ws/2/release").mock(side_effect=_raise_transport)
    client = MusicBrainzClient("arm/test", svc("musicbrainz", http_client))
    with pytest.raises(LookupError, match="transport error"):
        await client.search_releases("x")


@respx.mock
async def test_musicbrainz_get_non200_raises(http_client):
    # A non-retried status the handler reports as-is.
    respx.get("https://musicbrainz.org/ws/2/release").mock(return_value=httpx.Response(418))
    client = MusicBrainzClient("arm/test", svc("musicbrainz", http_client))
    with pytest.raises(LookupError, match="status=418"):
        await client.search_releases("x")


@respx.mock
async def test_musicbrainz_disc_id_404_not_found(http_client):
    # A 404 on a disc lookup is an expected miss, with a disc-specific message
    # (not the generic "status=404" that search would give).
    respx.get("https://musicbrainz.org/ws/2/discid/abc").mock(return_value=httpx.Response(404))
    client = MusicBrainzClient("arm/test", svc("musicbrainz", http_client))
    with pytest.raises(LookupError, match="disc_id not found"):
        await client.lookup_disc_id("abc")


@respx.mock
async def test_musicbrainz_disc_id_no_releases_raises(http_client):
    # Covers lookup_disc_id's "no releases" branch.
    respx.get("https://musicbrainz.org/ws/2/discid/abc").mock(return_value=httpx.Response(200, json={"releases": []}))
    client = MusicBrainzClient("arm/test", svc("musicbrainz", http_client))
    with pytest.raises(LookupError, match="no releases"):
        await client.lookup_disc_id("abc")


@respx.mock
async def test_musicbrainz_disc_id_top_release_missing_title_raises(http_client):
    # Covers lookup_disc_id's "top release missing title" branch.
    respx.get("https://musicbrainz.org/ws/2/discid/abc").mock(
        return_value=httpx.Response(200, json={"releases": [{"date": "1999"}]})
    )
    client = MusicBrainzClient("arm/test", svc("musicbrainz", http_client))
    with pytest.raises(LookupError, match="missing title"):
        await client.lookup_disc_id("abc")


# ---------------------------------------------------------------------------
# MusicBrainz release detail (by MBID)
# ---------------------------------------------------------------------------


@respx.mock
async def test_get_release_success(http_client):
    respx.get("https://musicbrainz.org/ws/2/release/mbid-1").mock(
        return_value=httpx.Response(
            200,
            json={
                "id": "mbid-1",
                "title": "The Dark Side of the Moon",
                "date": "1973-03-01",
                "artist-credit": [{"name": "Pink Floyd"}],
                "media": [{"tracks": [{"position": "1", "title": "Speak to Me"}]}],
            },
        )
    )
    result = await MusicBrainzClient("armv3", svc("musicbrainz", http_client)).get_release("mbid-1")
    assert result.title == "The Dark Side of the Moon"
    assert result.year == 1973
    assert result.kind == "music"
    assert result.extension.music.artist == "Pink Floyd"
    assert [t.model_dump() for t in result.extension.music.tracks] == [
        {"title": "Speak to Me", "position": 1, "length_ms": None, "disc_number": 1, "genres": []}
    ]


@respx.mock
async def test_get_release_not_found(http_client):
    respx.get("https://musicbrainz.org/ws/2/release/missing").mock(return_value=httpx.Response(404))
    with pytest.raises(LookupError, match="release not found"):
        await MusicBrainzClient("armv3", svc("musicbrainz", http_client)).get_release("missing")


@respx.mock
async def test_get_release_missing_title_raises(http_client):
    # A 200 release body with no `title` is a degenerate response — get_release
    # must raise the metadata LookupError rather than build a result.
    respx.get("https://musicbrainz.org/ws/2/release/no-title").mock(
        return_value=httpx.Response(200, json={"id": "no-title", "date": "1973"})
    )
    with pytest.raises(LookupError, match="missing title"):
        await MusicBrainzClient("armv3", svc("musicbrainz", http_client)).get_release("no-title")


@respx.mock
async def test_get_release_extracts_length_and_release_fields(http_client):
    respx.get("https://musicbrainz.org/ws/2/release/mbid-2").mock(
        return_value=httpx.Response(
            200,
            json={
                "id": "mbid-2",
                "title": "Abbey Road",
                "date": "1969-09-26",
                "artist-credit": [{"name": "The Beatles"}],
                "country": "GB",
                "barcode": "0094638246619",
                "status": "Official",
                "label-info": [{"catalog-number": "PCS 7088"}],
                "media": [
                    {
                        "format": "CD",
                        "tracks": [
                            {"position": "1", "title": "Come Together", "length": 259000},
                            {"position": "2", "title": "Something", "length": 182000},
                        ],
                    }
                ],
            },
        )
    )
    result = await MusicBrainzClient("armv3", svc("musicbrainz", http_client)).get_release("mbid-2")
    p = result.ref.raw
    assert result.extension.music.tracks[0].model_dump() == {
        "title": "Come Together",
        "position": 1,
        "length_ms": 259000,
        "disc_number": 1,
        "genres": [],
    }
    assert p["country"] == "GB"
    assert p["barcode"] == "0094638246619"
    assert p["status"] == "Official"
    assert not {"catalog_number", "format", "disc_count", "track_count"} & p.keys()
    assert result.extension.release == MusicRelease(
        format="CD",
        country="GB",
        status="Official",
        barcode="0094638246619",
        catalog_number="PCS 7088",
        disc_count=1,
        track_count=2,
    )
    assert result.ref.ref == "mbid-2"


@respx.mock
async def test_get_release_multi_disc_tags_disc_number(http_client):
    respx.get("https://musicbrainz.org/ws/2/release/mbid-3").mock(
        return_value=httpx.Response(
            200,
            json={
                "id": "mbid-3",
                "title": "The Wall",
                "date": "1979",
                "artist-credit": [{"name": "Pink Floyd"}],
                "media": [
                    {"format": "CD", "tracks": [{"position": "1", "title": "In the Flesh?", "length": 199000}]},
                    {"format": "CD", "tracks": [{"position": "1", "title": "Hey You", "length": 280000}]},
                ],
            },
        )
    )
    result = await MusicBrainzClient("armv3", svc("musicbrainz", http_client)).get_release("mbid-3")
    assert result.extension.release is not None and result.extension.release.disc_count == 2
    assert result.extension.release.track_count == 2
    assert [t.disc_number for t in result.extension.music.tracks] == [1, 2]
    assert [t.title for t in result.extension.music.tracks] == ["In the Flesh?", "Hey You"]


@respx.mock
async def test_search_releases_artist_and_track_count_in_query(http_client):
    route = respx.get("https://musicbrainz.org/ws/2/release").mock(
        return_value=httpx.Response(200, json={"releases": []})
    )
    await MusicBrainzClient("armv3", svc("musicbrainz", http_client)).search_releases(
        "Abbey Road", artist="The Beatles", track_count=17
    )
    sent = route.calls.last.request.url.params["query"]
    assert "Abbey Road" in sent
    assert 'artist:"The Beatles"' in sent
    assert "tracks:17" in sent


# ---------------------------------------------------------------------------
# TmdbClient.get_external_ids — per-candidate imdb_id fetch, never raises
# ---------------------------------------------------------------------------


@respx.mock
async def test_tmdb_get_external_ids_movie(http_client) -> None:
    respx.get("https://api.themoviedb.org/3/movie/1726/external_ids").mock(
        return_value=httpx.Response(200, json={"imdb_id": "tt0371746"})
    )
    imdb = await TmdbClient("k", svc("tmdb", http_client)).get_external_ids(1726, "movie")
    assert imdb == "tt0371746"


@respx.mock
async def test_tmdb_get_external_ids_tv(http_client) -> None:
    respx.get("https://api.themoviedb.org/3/tv/1399/external_ids").mock(
        return_value=httpx.Response(200, json={"imdb_id": "tt0944947"})
    )
    imdb = await TmdbClient("k", svc("tmdb", http_client)).get_external_ids(1399, "tv")
    assert imdb == "tt0944947"


@respx.mock
async def test_tmdb_get_external_ids_null_returns_none(http_client) -> None:
    respx.get("https://api.themoviedb.org/3/movie/999/external_ids").mock(
        return_value=httpx.Response(200, json={"imdb_id": None})
    )
    assert await TmdbClient("k", svc("tmdb", http_client)).get_external_ids(999, "movie") is None


@respx.mock
async def test_tmdb_get_external_ids_error_returns_none(http_client) -> None:
    respx.get("https://api.themoviedb.org/3/movie/500/external_ids").mock(return_value=httpx.Response(500))
    # non-200 -> None, NEVER raises (enrichment must not fail the search)
    assert await TmdbClient("k", svc("tmdb", http_client)).get_external_ids(500, "movie") is None


@respx.mock
async def test_tmdb_get_external_ids_transport_error_returns_none(http_client) -> None:
    respx.get("https://api.themoviedb.org/3/movie/501/external_ids").mock(side_effect=httpx.ConnectError("boom"))
    assert await TmdbClient("k", svc("tmdb", http_client)).get_external_ids(501, "movie") is None


@respx.mock
async def test_tmdb_get_external_ids_non_json_returns_none(http_client) -> None:
    # a 200 with a non-JSON body (e.g. a proxy HTML error page) must NOT raise
    respx.get("https://api.themoviedb.org/3/movie/502/external_ids").mock(
        return_value=httpx.Response(200, text="<html>not json</html>")
    )
    assert await TmdbClient("k", svc("tmdb", http_client)).get_external_ids(502, "movie") is None


@respx.mock
async def test_tmdb_get_external_ids_missing_key_returns_none(http_client) -> None:
    # 200 JSON with no imdb_id key -> None
    respx.get("https://api.themoviedb.org/3/movie/503/external_ids").mock(
        return_value=httpx.Response(200, json={"facebook_id": "x"})
    )
    assert await TmdbClient("k", svc("tmdb", http_client)).get_external_ids(503, "movie") is None


@respx.mock
async def test_tmdb_get_external_ids_non_dict_body_returns_none(http_client) -> None:
    # 200 whose body is valid JSON but not an object (a bare array) must NOT raise
    # AttributeError — the never-raises contract covers malformed-but-JSON bodies too.
    respx.get("https://api.themoviedb.org/3/movie/504/external_ids").mock(
        return_value=httpx.Response(200, json=["unexpected"])
    )
    assert await TmdbClient("k", svc("tmdb", http_client)).get_external_ids(504, "movie") is None


# ---------------------------------------------------------------------------
# TmdbClient.find_by_imdb_id — imdb -> TMDb detail via /find
# ---------------------------------------------------------------------------


@respx.mock
async def test_tmdb_find_by_imdb_id_movie(http_client) -> None:
    from arm_backend.metadata.providers.tmdb.client import TmdbClient

    respx.get("https://api.themoviedb.org/3/find/tt0371746").mock(
        return_value=httpx.Response(
            200,
            json={
                "movie_results": [{"id": 1726, "title": "Iron Man", "release_date": "2008-04-30"}],
                "tv_results": [],
            },
        )
    )
    r = await TmdbClient("k", svc("tmdb", http_client)).find_by_imdb_id("tt0371746")
    assert r.title == "Iron Man" and r.year == 2008 and r.kind == "movie"


@respx.mock
async def test_tmdb_find_by_imdb_id_tv(http_client) -> None:
    from arm_backend.metadata.providers.tmdb.client import TmdbClient

    respx.get("https://api.themoviedb.org/3/find/tt0944947").mock(
        return_value=httpx.Response(
            200,
            json={
                "movie_results": [],
                "tv_results": [{"id": 1399, "name": "Game of Thrones", "first_air_date": "2011-04-17"}],
            },
        )
    )
    r = await TmdbClient("k", svc("tmdb", http_client)).find_by_imdb_id("tt0944947")
    assert r.title == "Game of Thrones" and r.year == 2011 and r.kind == "tv"


@respx.mock
async def test_tmdb_find_by_imdb_id_no_match_raises(http_client) -> None:
    import pytest as _pytest
    from arm_backend.external_http import LookupError as MetaLookupError
    from arm_backend.metadata.providers.tmdb.client import TmdbClient

    respx.get("https://api.themoviedb.org/3/find/tt0000000").mock(
        return_value=httpx.Response(200, json={"movie_results": [], "tv_results": []})
    )
    with _pytest.raises(MetaLookupError):
        await TmdbClient("k", svc("tmdb", http_client)).find_by_imdb_id("tt0000000")


@respx.mock
async def test_tmdb_find_by_imdb_id_non_json_raises(http_client) -> None:
    import pytest as _pytest
    from arm_backend.external_http import LookupError as MetaLookupError
    from arm_backend.metadata.providers.tmdb.client import TmdbClient

    # a 200 with a non-JSON body must raise the module LookupError (which the
    # lookup router catches), NOT an uncaught ValueError (-> 500)
    respx.get("https://api.themoviedb.org/3/find/tt0000001").mock(
        return_value=httpx.Response(200, text="<html>not json</html>")
    )
    with _pytest.raises(MetaLookupError):
        await TmdbClient("k", svc("tmdb", http_client)).find_by_imdb_id("tt0000001")


@respx.mock
async def test_tmdb_find_by_imdb_id_auth_401_raises(http_client) -> None:
    import pytest as _pytest
    from arm_backend.external_http import LookupError as MetaLookupError
    from arm_backend.metadata.providers.tmdb.client import TmdbClient

    respx.get("https://api.themoviedb.org/3/find/tt0000002").mock(return_value=httpx.Response(401))
    with _pytest.raises(MetaLookupError, match="auth failed"):
        await TmdbClient("k", svc("tmdb", http_client)).find_by_imdb_id("tt0000002")


@respx.mock
async def test_tmdb_find_by_imdb_id_non_200_raises(http_client) -> None:
    import pytest as _pytest
    from arm_backend.external_http import LookupError as MetaLookupError
    from arm_backend.metadata.providers.tmdb.client import TmdbClient

    respx.get("https://api.themoviedb.org/3/find/tt0000003").mock(return_value=httpx.Response(503))
    with _pytest.raises(MetaLookupError, match="status=503"):
        await TmdbClient("k", svc("tmdb", http_client)).find_by_imdb_id("tt0000003")


@respx.mock
async def test_tmdb_find_by_imdb_id_timeout_raises_lookuptimeout(http_client) -> None:
    import pytest as _pytest
    from arm_backend.external_http import LookupTimeout
    from arm_backend.metadata.providers.tmdb.client import TmdbClient

    respx.get("https://api.themoviedb.org/3/find/tt0000004").mock(side_effect=httpx.TimeoutException("slow"))
    with _pytest.raises(LookupTimeout):
        await TmdbClient("k", svc("tmdb", http_client)).find_by_imdb_id("tt0000004")


@respx.mock
async def test_tmdb_find_by_imdb_id_transport_error_raises(http_client) -> None:
    import pytest as _pytest
    from arm_backend.external_http import LookupError as MetaLookupError
    from arm_backend.metadata.providers.tmdb.client import TmdbClient

    respx.get("https://api.themoviedb.org/3/find/tt0000005").mock(side_effect=httpx.ConnectError("down"))
    with _pytest.raises(MetaLookupError, match="transport error"):
        await TmdbClient("k", svc("tmdb", http_client)).find_by_imdb_id("tt0000005")


@respx.mock
async def test_tmdb_find_by_imdb_id_movie_missing_title_raises(http_client) -> None:
    """A movie_results hit whose record has no title → _parse_one returns None
    → LookupError (not a candidate with an empty title)."""
    import pytest as _pytest
    from arm_backend.external_http import LookupError as MetaLookupError
    from arm_backend.metadata.providers.tmdb.client import TmdbClient

    respx.get("https://api.themoviedb.org/3/find/tt0000006").mock(
        return_value=httpx.Response(
            200,
            json={"movie_results": [{"id": 99, "release_date": "2008-04-30"}], "tv_results": []},
        )
    )
    with _pytest.raises(MetaLookupError, match="missing title"):
        await TmdbClient("k", svc("tmdb", http_client)).find_by_imdb_id("tt0000006")


@respx.mock
async def test_tmdb_find_by_imdb_id_tv_missing_title_raises(http_client) -> None:
    """A tv_results hit whose record has no name → _parse_one returns None
    → LookupError."""
    import pytest as _pytest
    from arm_backend.external_http import LookupError as MetaLookupError
    from arm_backend.metadata.providers.tmdb.client import TmdbClient

    respx.get("https://api.themoviedb.org/3/find/tt0000007").mock(
        return_value=httpx.Response(
            200,
            json={"movie_results": [], "tv_results": [{"id": 42, "first_air_date": "2011-04-17"}]},
        )
    )
    with _pytest.raises(MetaLookupError, match="missing title"):
        await TmdbClient("k", svc("tmdb", http_client)).find_by_imdb_id("tt0000007")


@respx.mock
async def test_tmdb_external_id_map_has_imdb_and_tvdb(http_client) -> None:
    respx.get("https://api.themoviedb.org/3/tv/5084/external_ids").mock(
        return_value=httpx.Response(200, json={"imdb_id": "tt0071003", "tvdb_id": 77170})
    )
    ids = await TmdbClient("k", svc("tmdb", http_client)).get_external_id_map(5084, "tv")
    assert ids == {"imdb_id": "tt0071003", "tvdb_id": "77170"}


@respx.mock
async def test_tmdb_external_id_map_empty_on_failure(http_client) -> None:
    respx.get("https://api.themoviedb.org/3/tv/1/external_ids").mock(return_value=httpx.Response(500))
    assert await TmdbClient("k", svc("tmdb", http_client)).get_external_id_map(1, "tv") == {}


@respx.mock
@pytest.mark.parametrize(
    "response",
    [httpx.Response(200, text="<html>not json</html>"), httpx.Response(200, json=["unexpected"])],
    ids=["non-json", "non-object"],
)
async def test_tmdb_external_id_map_empty_on_a_body_that_is_not_a_json_object(http_client, response) -> None:
    respx.get("https://api.themoviedb.org/3/tv/4/external_ids").mock(return_value=response)
    assert await TmdbClient("k", svc("tmdb", http_client)).get_external_id_map(4, "tv") == {}


@respx.mock
async def test_tmdb_external_id_map_string_tvdb_and_null_values(http_client) -> None:
    respx.get("https://api.themoviedb.org/3/tv/2/external_ids").mock(
        return_value=httpx.Response(200, json={"imdb_id": None, "tvdb_id": "99"})
    )
    respx.get("https://api.themoviedb.org/3/tv/3/external_ids").mock(
        return_value=httpx.Response(200, json={"imdb_id": "", "tvdb_id": None})
    )
    client = TmdbClient("k", svc("tmdb", http_client))
    assert await client.get_external_id_map(2, "tv") == {"tvdb_id": "99"}
    assert await client.get_external_id_map(3, "tv") == {}


@respx.mock
async def test_tmdb_external_ids_carry_every_known_id(http_client) -> None:
    respx.get("https://api.themoviedb.org/3/tv/5084/external_ids").mock(
        return_value=httpx.Response(200, json={"imdb_id": "tt0071003", "tvdb_id": 77170})
    )
    ids = await TmdbClient("k", svc("tmdb", http_client)).external_ids(5084, "tv")
    assert ids == {"imdb": "tt0071003", "tvdb": "77170", "tmdb": "5084", "tmdb_kind": "tv"}


@respx.mock
async def test_tmdb_external_ids_raise_on_failure(http_client) -> None:
    respx.get("https://api.themoviedb.org/3/movie/1/external_ids").mock(return_value=httpx.Response(500))
    with pytest.raises(LookupError):
        await TmdbClient("k", svc("tmdb", http_client)).external_ids(1, "movie")


@respx.mock
async def test_tmdb_tv_candidates_carry_tvdb_id(http_client) -> None:
    respx.get("https://api.themoviedb.org/3/search/tv").mock(
        return_value=httpx.Response(
            200, json={"results": [{"id": 5084, "name": "Kolchak: The Night Stalker", "first_air_date": "1974-09-13"}]}
        )
    )
    respx.get("https://api.themoviedb.org/3/tv/5084").mock(
        return_value=httpx.Response(200, json={"id": 5084, "external_ids": {"imdb_id": "tt0071003", "tvdb_id": 77170}})
    )
    [hit] = await TmdbClient("k", svc("tmdb", http_client)).search_tv_candidates("kolchak")
    assert (hit.ids.get("imdb"), hit.ids.get("tvdb")) == ("tt0071003", "77170")


@respx.mock
async def test_tmdb_find_escapes_imdb_id_in_path(http_client):
    """?imdb_id= from /api/metadata/lookup cannot inject path or query."""
    route = respx.get(url__startswith="https://api.themoviedb.org/3/find/").mock(
        return_value=httpx.Response(200, json={"movie_results": [{"id": 1, "title": "X", "release_date": "2000"}]})
    )
    await TmdbClient("k", svc("tmdb", http_client)).find_by_imdb_id("tt1/../x?y=1")
    assert route.calls.last.request.url.raw_path.startswith(b"/3/find/tt1%2F..%2Fx%3Fy%3D1?external_source=imdb_id")


@respx.mock
async def test_get_release_escapes_release_id_in_path(http_client):
    """The release id path param cannot inject path or query."""
    route = respx.get(url__startswith="https://musicbrainz.org/ws/2/release/").mock(
        return_value=httpx.Response(200, json={"id": "x", "title": "T"})
    )
    await MusicBrainzClient("armv3", svc("musicbrainz", http_client)).get_release("abc?inc=x")
    assert route.calls.last.request.url.raw_path.startswith(b"/ws/2/release/abc%3Finc%3Dx?")


_TOC = "1 2 200000 150 100000"


def _fuzzy_release(rid, title, tracks=2, media=None):
    return {
        "id": rid,
        "title": title,
        "date": "2001-05-01",
        "artist-credit": [{"name": "Band", "joinphrase": ""}],
        "media": media
        if media is not None
        else [{"position": 1, "track-count": tracks, "tracks": [{"title": "t1", "position": 1, "length": 1}]}],
    }


@respx.mock
async def test_musicbrainz_toc_exact_hit_makes_no_fuzzy_call(http_client):
    exact = respx.get("https://musicbrainz.org/ws/2/discid/abc").mock(
        return_value=httpx.Response(200, json={"releases": [_fuzzy_release("r1", "Exact")]})
    )
    fuzzy = respx.get("https://musicbrainz.org/ws/2/discid/-").mock(return_value=httpx.Response(404))
    result = await MusicBrainzClient("arm/test", svc("musicbrainz", http_client)).lookup_disc_id("abc", _TOC)
    assert result.title == "Exact"
    assert exact.called and not fuzzy.called
    assert result.extension.toc_candidates == []


@respx.mock
async def test_musicbrainz_toc_404_falls_back_to_fuzzy_single_release(http_client):
    respx.get("https://musicbrainz.org/ws/2/discid/abc").mock(return_value=httpx.Response(404))
    fuzzy = respx.get("https://musicbrainz.org/ws/2/discid/-").mock(
        return_value=httpx.Response(200, json={"releases": [_fuzzy_release("r1", "Other Pressing")]})
    )
    result = await MusicBrainzClient("arm/test", svc("musicbrainz", http_client)).lookup_disc_id("abc", _TOC)
    assert result.title == "Other Pressing"
    assert "toc_match" not in result.ref.raw
    assert result.extension.toc_candidates == []
    assert "toc_candidates" not in result.ref.raw
    params = dict(fuzzy.calls.last.request.url.params)
    assert params["toc"] == "1 2 200000 150 100000"
    assert "toc=1+2+200000+150+100000" in str(fuzzy.calls.last.request.url)
    assert params["cdstubs"] == "no"
    assert params["inc"] == "artists+recordings+release-groups+genres"
    assert params["fmt"] == "json"
    assert fuzzy.calls.last.request.headers["User-Agent"] == "arm/test"


@respx.mock
async def test_musicbrainz_toc_no_releases_falls_back_to_fuzzy(http_client):
    respx.get("https://musicbrainz.org/ws/2/discid/abc").mock(return_value=httpx.Response(200, json={"releases": []}))
    respx.get("https://musicbrainz.org/ws/2/discid/-").mock(
        return_value=httpx.Response(200, json={"releases": [_fuzzy_release("r1", "Fuzzy")]})
    )
    result = await MusicBrainzClient("arm/test", svc("musicbrainz", http_client)).lookup_disc_id("abc", _TOC)
    assert "toc_match" not in result.ref.raw


@respx.mock
async def test_musicbrainz_toc_several_releases_capped_candidates(http_client):
    respx.get("https://musicbrainz.org/ws/2/discid/abc").mock(return_value=httpx.Response(404))
    releases = [_fuzzy_release(f"r{i}", f"Album {i}") for i in range(7)]
    respx.get("https://musicbrainz.org/ws/2/discid/-").mock(
        return_value=httpx.Response(200, json={"releases": releases})
    )
    result = await MusicBrainzClient("arm/test", svc("musicbrainz", http_client)).lookup_disc_id("abc", _TOC)
    assert result.title == "Album 0"
    assert "toc_match" not in result.ref.raw
    cands = result.extension.toc_candidates
    assert "toc_candidates" not in result.ref.raw
    assert [c.id for c in cands] == ["r0", "r1", "r2", "r3", "r4"]
    assert cands[0] == ReportTocCandidate(id="r0", title="Album 0", date="2001-05-01", artist="Band")


@respx.mock
async def test_musicbrainz_lookup_toc_asks_only_the_fuzzy_layout_match(http_client):
    exact = respx.get("https://musicbrainz.org/ws/2/discid/abc").mock(return_value=httpx.Response(404))
    releases = [_fuzzy_release("r0", "Album 0"), _fuzzy_release("r1", "Album 1")]
    fuzzy = respx.get("https://musicbrainz.org/ws/2/discid/-").mock(
        return_value=httpx.Response(200, json={"releases": releases})
    )
    result = await MusicBrainzClient("arm/test", svc("musicbrainz", http_client)).lookup_toc(_TOC)
    assert not exact.called and fuzzy.call_count == 1
    assert result.title == "Album 0"
    assert [c.id for c in result.extension.toc_candidates] == ["r0", "r1"]
    params = dict(fuzzy.calls.last.request.url.params)
    assert params["toc"] == _TOC and params["inc"] == "artists+recordings+release-groups+genres"


@respx.mock
async def test_musicbrainz_lookup_toc_with_no_fitting_release_is_no_match(http_client):
    respx.get("https://musicbrainz.org/ws/2/discid/-").mock(return_value=httpx.Response(200, json={"releases": []}))
    with pytest.raises(LookupMiss):
        await MusicBrainzClient("arm/test", svc("musicbrainz", http_client)).lookup_toc(_TOC)


@respx.mock
async def test_musicbrainz_toc_malformed_candidate_fields_become_none(http_client):
    respx.get("https://musicbrainz.org/ws/2/discid/abc").mock(return_value=httpx.Response(404))
    bad = {**_fuzzy_release("r1", "x"), "id": 5, "title": {"x": 1}, "date": None}
    respx.get("https://musicbrainz.org/ws/2/discid/-").mock(
        return_value=httpx.Response(200, json={"releases": [_fuzzy_release("r0", "Album 0"), bad]})
    )
    result = await MusicBrainzClient("arm/test", svc("musicbrainz", http_client)).lookup_disc_id("abc", _TOC)
    assert result.extension.toc_candidates[1] == ReportTocCandidate(id=None, title=None, date=None, artist="Band")


@respx.mock
async def test_musicbrainz_toc_fuzzy_zero_releases_raises(http_client):
    respx.get("https://musicbrainz.org/ws/2/discid/abc").mock(return_value=httpx.Response(404))
    respx.get("https://musicbrainz.org/ws/2/discid/-").mock(return_value=httpx.Response(200, json={"releases": []}))
    with pytest.raises(LookupMiss, match="no release fits the track layout"):
        await MusicBrainzClient("arm/test", svc("musicbrainz", http_client)).lookup_disc_id("abc", _TOC)


@respx.mock
async def test_musicbrainz_toc_fuzzy_404_raises_toc_not_found(http_client):
    respx.get("https://musicbrainz.org/ws/2/discid/abc").mock(return_value=httpx.Response(404))
    respx.get("https://musicbrainz.org/ws/2/discid/-").mock(return_value=httpx.Response(404))
    with pytest.raises(LookupMiss, match="no release fits the track layout"):
        await MusicBrainzClient("arm/test", svc("musicbrainz", http_client)).lookup_disc_id("abc", _TOC)


@respx.mock
async def test_musicbrainz_no_toc_keeps_current_behaviour(http_client):
    respx.get("https://musicbrainz.org/ws/2/discid/abc").mock(return_value=httpx.Response(404))
    fuzzy = respx.get("https://musicbrainz.org/ws/2/discid/-").mock(return_value=httpx.Response(200, json={}))
    with pytest.raises(LookupError, match="disc_id not found"):
        await MusicBrainzClient("arm/test", svc("musicbrainz", http_client)).lookup_disc_id("abc")
    assert not fuzzy.called


@respx.mock
async def test_musicbrainz_toc_fuzzy_picks_medium_by_track_count(http_client):
    respx.get("https://musicbrainz.org/ws/2/discid/abc").mock(return_value=httpx.Response(404))
    media = [
        {"position": 1, "track-count": 9, "tracks": [{"title": "nine", "position": 1}]},
        {"position": 2, "track-count": 2, "tracks": [{"title": "two", "position": 1}]},
    ]
    respx.get("https://musicbrainz.org/ws/2/discid/-").mock(
        return_value=httpx.Response(200, json={"releases": [_fuzzy_release("r1", "Box", media=media)]})
    )
    result = await MusicBrainzClient("arm/test", svc("musicbrainz", http_client)).lookup_disc_id("abc", _TOC)
    assert result.extension.disc_number == 2
    assert result.extension.music.tracks[0].title == "two"


@respx.mock
async def test_musicbrainz_toc_fuzzy_no_matching_medium_uses_first(http_client):
    respx.get("https://musicbrainz.org/ws/2/discid/abc").mock(return_value=httpx.Response(404))
    media = [{"position": 1, "track-count": 9, "tracks": [{"title": "nine", "position": 1}]}]
    respx.get("https://musicbrainz.org/ws/2/discid/-").mock(
        return_value=httpx.Response(200, json={"releases": [_fuzzy_release("r1", "Box", media=media)]})
    )
    result = await MusicBrainzClient("arm/test", svc("musicbrainz", http_client)).lookup_disc_id("abc", _TOC)
    assert result.extension.disc_number == 1


# Two tracks of 180 s and 200 s (75 sectors per second).
_TOC_180_200 = "1 2 28650 150 13650"


def _medium(position, lengths_ms):
    return {
        "position": position,
        "track-count": len(lengths_ms),
        "tracks": [
            {"title": f"d{position}t{i + 1}", "position": i + 1, "length": ms} for i, ms in enumerate(lengths_ms)
        ],
    }


@respx.mock
async def test_musicbrainz_toc_fuzzy_picks_medium_by_track_lengths(http_client):
    respx.get("https://musicbrainz.org/ws/2/discid/abc").mock(return_value=httpx.Response(404))
    media = [_medium(1, [100_000, 300_000]), _medium(2, [180_500, 199_000])]
    respx.get("https://musicbrainz.org/ws/2/discid/-").mock(
        return_value=httpx.Response(200, json={"releases": [_fuzzy_release("r1", "Box", media=media)]})
    )
    result = await MusicBrainzClient("arm/test", svc("musicbrainz", http_client)).lookup_disc_id("abc", _TOC_180_200)
    assert result.extension.disc_number == 2
    assert [t.title for t in result.extension.music.tracks] == ["d2t1", "d2t2"]
    assert {t.disc_number for t in result.extension.music.tracks} == {2}


@respx.mock
async def test_musicbrainz_toc_fuzzy_missing_length_is_penalised(http_client):
    respx.get("https://musicbrainz.org/ws/2/discid/abc").mock(return_value=httpx.Response(404))
    media = [_medium(1, [180_000, 200_000]), _medium(2, [100_000, 300_000])]
    del media[0]["tracks"][1]["length"]
    respx.get("https://musicbrainz.org/ws/2/discid/-").mock(
        return_value=httpx.Response(200, json={"releases": [_fuzzy_release("r1", "Box", media=media)]})
    )
    result = await MusicBrainzClient("arm/test", svc("musicbrainz", http_client)).lookup_disc_id("abc", _TOC_180_200)
    assert result.extension.disc_number == 2


@respx.mock
async def test_musicbrainz_toc_fuzzy_ranks_releases_by_track_lengths(http_client):
    respx.get("https://musicbrainz.org/ws/2/discid/abc").mock(return_value=httpx.Response(404))
    releases = [
        _fuzzy_release("far", "Far", media=[_medium(1, [120_000, 260_000])]),
        _fuzzy_release("nocount", "No Count", media=[_medium(1, [180_000, 200_000, 10_000])]),
        _fuzzy_release("close", "Close", media=[_medium(1, [9_000, 9_000]), _medium(2, [181_000, 200_000])]),
    ]
    respx.get("https://musicbrainz.org/ws/2/discid/-").mock(
        return_value=httpx.Response(200, json={"releases": releases})
    )
    result = await MusicBrainzClient("arm/test", svc("musicbrainz", http_client)).lookup_disc_id("abc", _TOC_180_200)
    assert result.title == "Close"
    assert result.extension.disc_number == 2
    assert [c.id for c in result.extension.toc_candidates] == ["close", "far", "nocount"]


@respx.mock
async def test_musicbrainz_toc_malformed_falls_back_to_first_medium(http_client):
    respx.get("https://musicbrainz.org/ws/2/discid/abc").mock(return_value=httpx.Response(404))
    media = [_medium(1, [100_000, 300_000]), _medium(2, [180_000, 200_000])]
    respx.get("https://musicbrainz.org/ws/2/discid/-").mock(
        return_value=httpx.Response(200, json={"releases": [_fuzzy_release("r1", "Box", media=media)]})
    )
    result = await MusicBrainzClient("arm/test", svc("musicbrainz", http_client)).lookup_disc_id("abc", "1 two x")
    assert result.extension.disc_number == 1
    assert result.extension.music.tracks[0].title == "d1t1"


@pytest.mark.parametrize("toc", ["1 2 x 150 13650", "1 2 28650 150", "2 1 28650 150 13650"])
@respx.mock
async def test_musicbrainz_toc_unreadable_offsets_use_first_count_match(http_client, toc):
    respx.get("https://musicbrainz.org/ws/2/discid/abc").mock(return_value=httpx.Response(404))
    media = [_medium(1, [1_000]), _medium(2, [100_000, 300_000]), _medium(3, [180_000, 200_000])]
    respx.get("https://musicbrainz.org/ws/2/discid/-").mock(
        return_value=httpx.Response(200, json={"releases": [_fuzzy_release("r1", "Box", media=media)]})
    )
    result = await MusicBrainzClient("arm/test", svc("musicbrainz", http_client)).lookup_disc_id("abc", toc)
    # "2 1 …" has no positive track count, so it keeps the first medium.
    assert result.extension.disc_number == (1 if toc.startswith("2 1") else 2)


@respx.mock
async def test_tmdb_find_by_imdb_id_keeps_the_queried_imdb_id(http_client) -> None:
    from arm_backend.metadata.providers.tmdb.client import TmdbClient

    respx.get("https://api.themoviedb.org/3/find/tt0371746").mock(
        return_value=httpx.Response(
            200, json={"movie_results": [{"id": 1726, "title": "Iron Man", "release_date": "2008-04-30"}]}
        )
    )
    r = await TmdbClient("k", svc("tmdb", http_client)).find_by_imdb_id("tt0371746")
    assert r.ids.get("imdb") == "tt0371746"
    assert "imdb_id" not in r.ref.raw  # the payload stays as TMDb sent it


@respx.mock
async def test_tmdb_find_by_imdb_id_leaves_the_raw_imdb_id_key_alone(http_client) -> None:
    from arm_backend.metadata.providers.tmdb.client import TmdbClient

    respx.get("https://api.themoviedb.org/3/find/tt1").mock(
        return_value=httpx.Response(
            200, json={"tv_results": [{"id": 9, "name": "X", "first_air_date": "2011-01-01", "imdb_id": "tt2"}]}
        )
    )
    r = await TmdbClient("k", svc("tmdb", http_client)).find_by_imdb_id("tt1")
    assert r.ref.raw["imdb_id"] == "tt2"  # TMDb's own key is untouched
    assert r.ids.get("imdb") == "tt1"  # the typed id is the one looked up


@respx.mock
async def test_musicbrainz_toc_fuzzy_release_without_media_has_no_tracks(http_client):
    """A fuzzy hit whose release lists no media still identifies the album:
    no medium to read tracks or a disc number from."""
    respx.get("https://musicbrainz.org/ws/2/discid/abc").mock(return_value=httpx.Response(404))
    respx.get("https://musicbrainz.org/ws/2/discid/-").mock(
        return_value=httpx.Response(200, json={"releases": [_fuzzy_release("r1", "Bare", media=[])]})
    )
    result = await MusicBrainzClient("arm/test", svc("musicbrainz", http_client)).lookup_disc_id("abc", _TOC)
    assert result.title == "Bare"
    assert result.extension.music is not None and result.extension.music.tracks == []
    assert result.extension.disc_number is None


# --- the shared handler: retries and key hygiene --------------------------------

_SECRET = "s3cr3t-key-VALUE"


@respx.mock
async def test_tmdb_503_then_200_is_retried(http_client):
    route = respx.get("https://api.themoviedb.org/3/search/movie").mock(
        side_effect=[httpx.Response(503), httpx.Response(200, json={"results": [{"title": "Dune", "id": 1}]})]
    )
    [result] = await TmdbClient("k", svc("tmdb", http_client)).search_movie_candidates("dune", enrich=False)
    assert result.title == "Dune"
    assert route.call_count == 2


@respx.mock
async def test_omdb_503_then_200_is_retried(http_client):
    route = respx.get("https://www.omdbapi.com/").mock(
        side_effect=[
            httpx.Response(503),
            httpx.Response(200, json={"Response": "True", "Title": "Dune", "Year": "1984"}),
        ]
    )
    result = await OmdbClient("k", svc("omdb", http_client)).lookup_by_imdb_id("tt0087182")
    assert result.title == "Dune"
    assert route.call_count == 2


def _our_log(caplog) -> str:
    """What ARM logged. httpx's own request line (it carries the query string)
    is silenced in production by QUIET_LOGGERS, so it is not ours to assert on."""
    return "\n".join(r.getMessage() for r in caplog.records if r.name.startswith("arm_backend"))


def _leaky(request):
    # An httpx error whose text carries the full request URL, as real ones can.
    raise httpx.ConnectError(f"cannot reach {request.url}", request=request)


@respx.mock
async def test_tmdb_never_logs_api_key(http_client, caplog):
    caplog.set_level(logging.DEBUG)
    respx.get("https://api.themoviedb.org/3/search/movie").mock(side_effect=_leaky)
    with pytest.raises(LookupError) as exc:
        await TmdbClient(_SECRET, svc("tmdb", http_client)).search_movie_candidates("x", enrich=False)
    respx.get("https://api.themoviedb.org/3/search/movie").mock(return_value=httpx.Response(401))
    with pytest.raises(LookupError) as auth:
        await TmdbClient(_SECRET, svc("tmdb", http_client)).search_movie_candidates("x", enrich=False)
    assert str(exc.value) == "tmdb transport error: ConnectError"
    assert _SECRET not in _our_log(caplog)
    assert "auth_failed provider=" in _our_log(caplog)
    assert _SECRET not in str(exc.value) + str(auth.value)


@respx.mock
async def test_omdb_never_logs_api_key(http_client, caplog):
    caplog.set_level(logging.DEBUG)
    respx.get("https://www.omdbapi.com/").mock(side_effect=_leaky)
    with pytest.raises(LookupError) as exc:
        await OmdbClient(_SECRET, svc("omdb", http_client)).search_candidates("x")
    respx.get("https://www.omdbapi.com/").mock(return_value=httpx.Response(401))
    with pytest.raises(LookupError) as auth:
        await OmdbClient(_SECRET, svc("omdb", http_client)).search_candidates("x")
    assert str(exc.value) == "omdb transport error: ConnectError"
    assert _SECRET not in _our_log(caplog)
    assert "auth_failed provider=" in _our_log(caplog)
    assert _SECRET not in str(exc.value) + str(auth.value)


@respx.mock
async def test_omdb_not_found_is_a_miss(http_client):
    respx.get("https://www.omdbapi.com/").mock(
        return_value=httpx.Response(200, json={"Response": "False", "Error": "Movie not found!"})
    )
    with pytest.raises(LookupMiss, match="omdb miss: Movie not found!"):
        await OmdbClient("k", svc("omdb", http_client)).lookup_by_imdb_id("tt1")


@respx.mock
async def test_tmdb_find_without_results_is_a_miss(http_client):
    respx.get("https://api.themoviedb.org/3/find/tt9").mock(
        return_value=httpx.Response(200, json={"movie_results": [], "tv_results": []})
    )
    with pytest.raises(LookupMiss, match="tmdb find no results for tt9"):
        await TmdbClient("k", svc("tmdb", http_client)).find_by_imdb_id("tt9")


@respx.mock
async def test_omdb_ids(http_client):
    respx.get("https://www.omdbapi.com/").mock(
        return_value=httpx.Response(
            200,
            json={
                "Response": "True",
                "Title": "The Matrix",
                "Year": "1999",
                "imdbID": "tt1",
                "Search": [
                    {"Title": "The Matrix", "Year": "1999", "imdbID": "tt1"},
                    {"Title": "No Id", "Year": "2000", "imdbID": "N/A"},
                ],
            },
        )
    )
    client = OmdbClient("k", svc("omdb", http_client))
    assert (await client.lookup_by_imdb_id("tt1")).ids == {"imdb": "tt1"}
    found, no_id = await client.search_candidates("matrix")
    assert found.ids == {"imdb": "tt1"}
    assert no_id.ids == {}


@respx.mock
async def test_search_row_release_fields(http_client):
    respx.get("https://musicbrainz.org/ws/2/release").mock(
        return_value=httpx.Response(
            200,
            json={
                "releases": [
                    {
                        "id": "rel-1",
                        "title": "Greatest Hits",
                        "country": "GB",
                        "status": "Official",
                        "track-count": 12,
                        "release-group": {"primary-type": "Album"},
                        "media": [{"format": "CD"}],
                    }
                ]
            },
        )
    )
    (r,) = await MusicBrainzClient("armv3", svc("musicbrainz", http_client)).search_releases("hits")
    assert r.extension.release == MusicRelease(
        release_type="Album", format="CD", country="GB", status="Official", track_count=12
    )
    assert r.ref.ref == "rel-1"
    assert "format" not in r.ref.raw


@respx.mock
async def test_malformed_release_values_are_dropped(http_client):
    respx.get("https://musicbrainz.org/ws/2/release").mock(
        return_value=httpx.Response(
            200,
            json={
                "releases": [
                    {
                        "id": "rel-2",
                        "title": "Odd",
                        "country": 5,
                        "status": {"id": 1},
                        "track-count": "12",
                        "release-group": "nope",
                        "media": [{"format": ["CD"]}],
                    },
                    {"id": "rel-3", "title": "Odder", "track-count": True, "media": "x"},
                ]
            },
        )
    )
    odd, odder = await MusicBrainzClient("armv3", svc("musicbrainz", http_client)).search_releases("odd")
    assert odd.extension.release == MusicRelease()
    assert odder.extension.release == MusicRelease()


@respx.mock
async def test_disc_lookup_sets_provider_ref_and_release(http_client):
    respx.get("https://musicbrainz.org/ws/2/discid/abc").mock(
        return_value=httpx.Response(
            200,
            json={
                "releases": [
                    {
                        "id": "rel-9",
                        "title": "T",
                        "country": "US",
                        "media": [{"format": "CD", "discs": [{"id": "abc"}]}],
                    }
                ]
            },
        )
    )
    result = await MusicBrainzClient("armv3", svc("musicbrainz", http_client)).lookup_disc_id("abc")
    assert result.ref.ref == "rel-9"
    assert result.extension.release == MusicRelease(format="CD", country="US")


def test_provider_id_is_imdb_first_then_provider_ref():
    from arm_backend.metadata.base import ProviderRecord

    r = ProviderRecord(title="T", year=None, kind="tv", ref=ProviderRef(ref="5"))
    assert r.lookup_id == "5"
    r.ids["imdb"] = "tt1"
    assert r.lookup_id == "tt1"
    assert ProviderRecord(title="T", year=None, kind="tv").lookup_id is None


def _mb_release(**over):
    release = {
        "id": "rel-1",
        "title": "Album",
        "date": "2000",
        "artist-credit": [{"name": "Artist"}],
        "media": [
            {"position": 2, "discs": [{"id": "d1"}], "tracks": [{"position": "1", "title": "One", "length": 1000}]}
        ],
    }
    release.update(over)
    return release


@respx.mock
async def test_disc_lookup_sets_music_and_disc_number(http_client):
    respx.get("https://musicbrainz.org/ws/2/discid/d1").mock(
        return_value=httpx.Response(200, json={"releases": [_mb_release(artist="RAW", album="RAW", tracks=["x"])]})
    )
    r = await MusicBrainzClient("arm/test", svc("musicbrainz", http_client)).lookup_disc_id("d1")
    assert r.extension.music == MusicMeta(
        artist="Artist", album="Album", tracks=[MusicTrackMeta(title="One", position=1, length_ms=1000, disc_number=2)]
    )
    assert r.extension.disc_number == 2  # the tracks and the result agree on the medium's position
    assert r.ref.raw["artist"] == "RAW"  # raw means raw: the provider's own key, untouched


@respx.mock
async def test_disc_lookup_payload_carries_no_arm_derived_keys(http_client):
    respx.get("https://musicbrainz.org/ws/2/discid/d1").mock(
        return_value=httpx.Response(200, json={"releases": [_mb_release()]})
    )
    r = await MusicBrainzClient("arm/test", svc("musicbrainz", http_client)).lookup_disc_id("d1")
    assert not {"artist", "album", "tracks", "disc"} & r.ref.raw.keys()


@respx.mock
async def test_raw_release_keys_never_override_computed_music(http_client):
    respx.get("https://musicbrainz.org/ws/2/release/mbid-raw").mock(
        return_value=httpx.Response(
            200,
            json=_mb_release(
                **{"artist-credit": [{"name": "Joined", "joinphrase": " & "}, {"name": "Credit"}]},
                artist="RAW",
                tracks=["x"],
            ),
        )
    )
    r = await MusicBrainzClient("arm/test", svc("musicbrainz", http_client)).get_release("mbid-raw")
    assert r.extension.music.artist == "Joined & Credit" and r.extension.music.tracks[0].title == "One"


@respx.mock
@pytest.mark.parametrize("position", ["2", True, None, 0, 1.5])
async def test_non_int_or_bool_medium_position_gives_no_disc_number(http_client, position):
    media = [{"position": position, "discs": [{"id": "d1"}], "tracks": []}]
    respx.get("https://musicbrainz.org/ws/2/discid/d1").mock(
        return_value=httpx.Response(200, json={"releases": [_mb_release(media=media)]})
    )
    r = await MusicBrainzClient("arm/test", svc("musicbrainz", http_client)).lookup_disc_id("d1")
    assert r.extension.disc_number is None


@respx.mock
async def test_malformed_track_values_give_none_fields(http_client):
    tracks = [{"title": "T", "position": True, "length": True}, {"title": "U", "position": "x", "length": "5"}]
    media = [{"position": 1, "discs": [{"id": "d1"}], "tracks": tracks}]
    respx.get("https://musicbrainz.org/ws/2/discid/d1").mock(
        return_value=httpx.Response(200, json={"releases": [_mb_release(media=media)]})
    )
    r = await MusicBrainzClient("arm/test", svc("musicbrainz", http_client)).lookup_disc_id("d1")
    assert [(t.position, t.length_ms) for t in r.extension.music.tracks] == [(None, None), (None, None)]


@respx.mock
async def test_non_string_album_gives_no_album(http_client):
    respx.get("https://musicbrainz.org/ws/2/discid/d1").mock(
        return_value=httpx.Response(200, json={"releases": [_mb_release(title=7)]})
    )
    r = await MusicBrainzClient("arm/test", svc("musicbrainz", http_client)).lookup_disc_id("d1")
    assert r.extension.music.album is None


@respx.mock
async def test_empty_artist_credit_gives_no_artist(http_client):
    respx.get("https://musicbrainz.org/ws/2/discid/d1").mock(
        return_value=httpx.Response(200, json={"releases": [_mb_release(**{"artist-credit": []})]})
    )
    r = await MusicBrainzClient("arm/test", svc("musicbrainz", http_client)).lookup_disc_id("d1")
    assert r.extension.music.artist is None
    assert r.extension.music.album == _mb_release()["title"]


@respx.mock
async def test_search_and_release_results_carry_music(http_client):
    two_media = [
        {"position": 1, "tracks": [{"position": "1", "title": "A"}]},
        {"position": 2, "tracks": [{"position": "1", "title": "B"}]},
    ]
    respx.get("https://musicbrainz.org/ws/2/release/mbid-2").mock(
        return_value=httpx.Response(200, json=_mb_release(media=two_media))
    )
    respx.get("https://musicbrainz.org/ws/2/release").mock(
        return_value=httpx.Response(200, json={"releases": [_mb_release()]})
    )
    client = MusicBrainzClient("arm/test", svc("musicbrainz", http_client))
    search_hit = (await client.search_releases("album"))[0]
    detail = await client.get_release("mbid-2")
    assert search_hit.extension.music.album == "Album" and search_hit.extension.music.tracks == []
    assert detail.extension.music.tracks[-1].disc_number == 2


@respx.mock
async def test_disc_lookup_tracks_fall_back_to_the_media_index_without_a_position(http_client):
    media = [
        {"position": 1, "discs": [{"id": "other"}], "tracks": []},
        {"discs": [{"id": "d1"}], "tracks": [{"position": "1", "title": "One"}]},
    ]
    respx.get("https://musicbrainz.org/ws/2/discid/d1").mock(
        return_value=httpx.Response(200, json={"releases": [_mb_release(media=media)]})
    )
    r = await MusicBrainzClient("arm/test", svc("musicbrainz", http_client)).lookup_disc_id("d1")
    assert [t.disc_number for t in r.extension.music.tracks] == [2]
    assert r.extension.disc_number is None


@respx.mock
async def test_get_release_track_disc_numbers_follow_medium_positions(http_client):
    media = [
        {"position": 2, "tracks": [{"position": "1", "title": "Second"}]},
        {"position": 1, "tracks": [{"position": "1", "title": "First"}]},
        {"tracks": [{"position": "1", "title": "Unpositioned"}]},
    ]
    respx.get("https://musicbrainz.org/ws/2/release/rel-1").mock(
        return_value=httpx.Response(200, json=_mb_release(media=media))
    )
    r = await MusicBrainzClient("arm/test", svc("musicbrainz", http_client)).get_release("rel-1")
    assert [(t.title, t.disc_number) for t in r.extension.music.tracks] == [
        ("Second", 2),
        ("First", 1),
        ("Unpositioned", 3),
    ]


@respx.mock
@pytest.mark.parametrize("position", ["\u00b2", "\u2460"])
async def test_digit_like_track_position_gives_no_position(http_client, position):
    """isdigit() accepts these, int() does not: the track keeps no position."""
    media = [{"position": 1, "discs": [{"id": "d1"}], "tracks": [{"title": "T", "position": position}]}]
    respx.get("https://musicbrainz.org/ws/2/discid/d1").mock(
        return_value=httpx.Response(200, json={"releases": [_mb_release(media=media)]})
    )
    r = await MusicBrainzClient("arm/test", svc("musicbrainz", http_client)).lookup_disc_id("d1")
    assert [(t.title, t.position) for t in r.extension.music.tracks] == [("T", None)]


@respx.mock
@pytest.mark.parametrize("media", [{}, "CD", 3, [None, "x"]])
async def test_get_release_tolerates_malformed_media(http_client, media):
    respx.get("https://musicbrainz.org/ws/2/release/rel-1").mock(
        return_value=httpx.Response(200, json=_mb_release(media=media, **{"label-info": {"x": 1}}))
    )
    r = await MusicBrainzClient("arm/test", svc("musicbrainz", http_client)).get_release("rel-1")
    assert r.extension.music.tracks == []
    assert (
        r.extension.release is not None
        and r.extension.release.disc_count == 0
        and r.extension.release.catalog_number is None
    )


@respx.mock
@pytest.mark.parametrize("media", [{}, "CD", [None, "x"]])
async def test_disc_lookup_tolerates_malformed_media(http_client, media):
    respx.get("https://musicbrainz.org/ws/2/discid/d1").mock(
        return_value=httpx.Response(200, json={"releases": [_mb_release(media=media)]})
    )
    r = await MusicBrainzClient("arm/test", svc("musicbrainz", http_client)).lookup_disc_id("d1")
    assert r.extension.music.tracks == [] and r.extension.disc_number is None


@respx.mock
async def test_tmdb_details_alternative_titles(http_client):
    movie = respx.get("https://api.themoviedb.org/3/movie/194").mock(
        return_value=httpx.Response(
            200,
            json={
                "id": 194,
                "title": "Amelie",
                "original_title": "Le Fabuleux Destin d'Amélie Poulain",
                "production_countries": [{"iso_3166_1": "fr"}, {"iso_3166_1": "DE"}, {"iso_3166_1": "FRA"}],
                "alternative_titles": {
                    "titles": [{"title": "AMELIE"}, {"title": "Amélie"}, {"title": "amélie"}, {"title": ""}, {}]
                },
            },
        )
    )
    tv = respx.get("https://api.themoviedb.org/3/tv/1972").mock(
        return_value=httpx.Response(
            200,
            json={
                "id": 1972,
                "name": "Battlestar Galactica",
                "original_name": "Battlestar Galactica",
                "origin_country": ["US", "us", 5],
                "alternative_titles": {"results": [{"title": "BSG"}]},
            },
        )
    )
    client = TmdbClient("k", svc("tmdb", http_client))
    result = await client.detail_result(194, "movie")
    assert result.titles == ("Le Fabuleux Destin d'Amélie Poulain", "Amélie")
    assert video_extension(result).origin_countries == ("FR", "DE")
    assert movie.calls.call_count == 1
    assert movie.calls.last.request.url.params["append_to_response"] == "external_ids,credits,alternative_titles"
    show = await client.detail_result(1972, "tv")
    assert show.titles == ("BSG",)
    assert video_extension(show).origin_countries == ("US",)
    assert tv.calls.call_count == 1


@respx.mock
async def test_tmdb_tv_search_origin_country(http_client):
    respx.get("https://api.themoviedb.org/3/search/tv").mock(
        return_value=httpx.Response(
            200,
            json={
                "results": [
                    {"name": "Les Revenants", "original_name": "Les Revenants", "origin_country": ["FR"], "id": 1},
                    {"name": "The Returned", "original_name": "Les Revenants", "origin_country": "FR", "id": 2},
                ]
            },
        )
    )
    client = TmdbClient("k", svc("tmdb", http_client))
    first, second = await client.search_tv_candidates("revenants", enrich=False)
    assert video_extension(first).origin_countries == ("FR",)
    assert first.titles == ()
    assert video_extension(second).origin_countries == ()
    assert second.titles == ("Les Revenants",)


@respx.mock
async def test_omdb_has_no_titles(http_client):
    respx.get("https://www.omdbapi.com/").mock(
        return_value=httpx.Response(
            200,
            json={"Response": "True", "Title": "The Matrix", "Year": "1999", "imdbID": "tt0133093", "Country": "USA"},
        )
    )
    result = await OmdbClient("k", svc("omdb", http_client)).lookup_by_imdb_id("tt0133093")
    assert result.titles == ()
    assert video_extension(result).origin_countries == ()


def test_omdb_runtime_reads_hours_and_minutes() -> None:
    from arm_backend.metadata.providers.omdb.client import omdb_runtime

    assert omdb_runtime("164 min") == 164.0
    assert omdb_runtime("2 h 44 min") == 164.0
    assert omdb_runtime("N/A") is None
    assert omdb_runtime(None) is None


def test_http_url_keeps_only_http_strings() -> None:
    from arm_backend.metadata.base import http_url

    assert http_url("https://img.test/p.jpg") == "https://img.test/p.jpg"
    assert http_url("N/A") is None and http_url(None) is None and http_url(5) is None
