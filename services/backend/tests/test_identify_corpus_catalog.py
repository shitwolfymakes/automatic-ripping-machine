"""The corpus catalog: each provider's search rule over its own names, and each provider's id endpoints."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from tests.identify_corpus_catalog import (
    Catalog,
    CatalogTransport,
    Work,
    all_tokens,
    fold_tokens,
    prefix_last_tokens,
    token_overlap,
)
from tests.identify_corpus_harness import request_key

TV = frozenset({"tv"})
MOVIE = frozenset({"movie"})

OFFICE_US = {
    "kind": "tv",
    "title": "The Office",
    "date": "2005-03-24",
    "imdb": "tt0386676",
    "tmdb": 2316,
    "runtime": 22,
    "akas": ["The Office (US)"],
    "popularity": 250.0,
    "tvdb": 73244,
    "tvdb_name": "The Office (US)",
    "tvdb_aliases": ["The Office: An American Workplace"],
    "tvmaze": 526,
    "tvmaze_premiered": "2005-03-24",
    "tvmaze_runtime": 30,
    "tvmaze_weight": 99,
    "episodes": [
        {"season": 1, "number": 1, "name": "Pilot", "airdate": "2005-03-24", "runtime": 23},
        {"season": 2, "number": 1, "name": "The Dundies", "airdate": "2005-09-20", "runtime": 22},
        {"season": 2, "number": 2, "name": "Unaired", "airdate": None, "runtime": 22},
    ],
}
OFFICE_UK = {
    "kind": "tv",
    "title": "The Office",
    "date": "2001-07-09",
    "imdb": "tt0290978",
    "tmdb": 2996,
    "runtime": 30,
    "popularity": 60.0,
    "tvdb": 78107,
    "tvdb_name": "The Office (UK)",
    "tvmaze": 1292,
    "tvmaze_weight": 100,
}
# Listed on TVmaze only (no TMDb id), like a short web series.
OFFICE_WEB = {
    "kind": "tv",
    "title": "The Office Webisodes",
    "date": "2006-07-13",
    "imdb": None,
    "runtime": 4,
    "tvmaze": 9000,
    "tvmaze_weight": 50,
}
AMELIE = {"kind": "movie", "title": "Amélie", "date": "2001-04-25", "imdb": "tt0211915", "tmdb": 194, "runtime": 122}
ANNIE = {
    "kind": "movie",
    "title": "Annie",
    "date": "1982-05-21",
    "imdb": "tt0083564",
    "tmdb": 15739,
    "runtime": 127,
    "tvdb": 1234,
}
CATALOG = Catalog([Work.from_json(w) for w in (OFFICE_US, OFFICE_UK, OFFICE_WEB, AMELIE, ANNIE)])


async def _get(url: str, **params: Any) -> tuple[int, Any, CatalogTransport]:
    transport = CatalogTransport(CATALOG, request_key)
    async with httpx.AsyncClient(transport=transport) as http:
        response = await http.get(url, params=params)
    return response.status_code, response.json(), transport


# --- matching ------------------------------------------------------------------------------------------------------


def test_tokens_fold_case_accents_and_punctuation() -> None:
    assert fold_tokens("Amélie: LE_Fabuleux (2001)") == ["amelie", "le", "fabuleux", "2001"]


@pytest.mark.parametrize(
    ("query", "name", "strict", "prefix", "loose"),
    [
        ("the office us", "The Office (US)", 1.0, 1.0, 1.0),
        ("office the", "The Office", 1.0, 1.0, 1.0),
        ("kolchak", "Kolchak: The Night Stalker", 0.25, 0.25, 0.25),
        ("kolchak night stal", "Kolchak: The Night Stalker", 0.0, 0.75, 0.4),
        ("kol night", "Kolchak: The Night Stalker", 0.0, 0.0, 0.2),
        ("the office us", "The Office", 0.0, 0.0, 2 / 3),
        ("disc 1 bd50", "The Office", 0.0, 0.0, 0.0),
        ("", "The Office", 0.0, 0.0, 0.0),
    ],
)
def test_each_rule_scores_a_query_against_a_name(
    query: str, name: str, strict: float, prefix: float, loose: float
) -> None:
    q, n = fold_tokens(query), fold_tokens(name)
    assert (all_tokens(q, n), prefix_last_tokens(q, n), token_overlap(q, n)) == (strict, prefix, loose)


def test_tmdb_needs_every_token_and_ranks_by_popularity() -> None:
    assert [w.year for w in CATALOG.search("tmdb", "the office", TV)] == [2005, 2001]
    assert [w.year for w in CATALOG.search("tmdb", "THE OFFICE US", TV)] == [2005]
    assert CATALOG.search("tmdb", "the office", MOVIE) == []
    assert [w.title for w in CATALOG.search("tmdb", "ame", MOVIE)] == ["Amélie"]


def test_tvmaze_matches_any_shared_token_and_ranks_by_its_weight() -> None:
    # A noisy query still finds every Office, best overlap first; a tie goes to TVmaze's weight (the UK show).
    noisy = "The Office US Season 2 Disc 1"
    assert [w.year for w in CATALOG.search("tvmaze", noisy, TV)] == [2005, 2001, 2006]
    assert [w.year for w in CATALOG.search("tvmaze", "office", TV)] == [2001, 2005, 2006]


def test_only_tvdb_answers_to_tvdb_names() -> None:
    assert [w.year for w in CATALOG.search("tvdb", "an american workplace", TV)] == [2005]
    assert CATALOG.search("tmdb", "an american workplace", TV) == []


def test_find_matches_ids_and_kind() -> None:
    assert CATALOG.find(imdb="tt0211915") is not None
    assert CATALOG.find("tv", tmdb="194") is None
    assert CATALOG.find("movie", tmdb=999) is None


# --- TMDb ----------------------------------------------------------------------------------------------------------


async def test_tmdb_search_years_and_find() -> None:
    url = "https://api.themoviedb.org/3/search/tv"
    _, body, _ = await _get(url, query="The Office", first_air_date_year=2005)
    assert [r["first_air_date"] for r in body["results"]] == ["2005-03-24"]
    # A tv `year` matches any year the show aired in.
    _, body, _ = await _get(url, query="The Office", year=2005)
    assert [r["id"] for r in body["results"]] == [2316]
    _, body, _ = await _get(url, query="The Office", year=1999)
    assert body["results"] == []
    _, body, _ = await _get("https://api.themoviedb.org/3/search/movie", query="annie", year=1982, api_key="k")
    assert [(r["title"], r["release_date"]) for r in body["results"]] == [("Annie", "1982-05-21")]
    _, body, _ = await _get("https://api.themoviedb.org/3/search/movie", query="annie", primary_release_year=1990)
    assert body["results"] == []
    _, body, _ = await _get("https://api.themoviedb.org/3/find/tt0386676", external_source="imdb_id")
    assert ([r["id"] for r in body["tv_results"]], body["movie_results"]) == ([2316], [])


async def test_tmdb_details_external_ids_and_seasons() -> None:
    _, movie, _ = await _get("https://api.themoviedb.org/3/movie/194", append_to_response="external_ids,credits")
    assert (movie["runtime"], movie["external_ids"]["imdb_id"]) == (122, "tt0211915")
    _, show, _ = await _get("https://api.themoviedb.org/3/tv/2316")
    assert (show["episode_run_time"], show["number_of_seasons"]) == ([22], 2)
    _, ids, _ = await _get("https://api.themoviedb.org/3/tv/2316/external_ids")
    assert ids == {"id": 2316, "imdb_id": "tt0386676", "tvdb_id": 73244}
    _, season, _ = await _get("https://api.themoviedb.org/3/tv/2316/season/2")
    assert season["episodes"][0] == {
        "episode_number": 1,
        "season_number": 2,
        "name": "The Dundies",
        "air_date": "2005-09-20",
        "runtime": 22,
    }
    assert (await _get("https://api.themoviedb.org/3/tv/2316/season/9"))[0] == 404
    assert (await _get("https://api.themoviedb.org/3/tv/1/season/1"))[0] == 404
    assert (await _get("https://api.themoviedb.org/3/movie/2316"))[0] == 404


async def test_tmdb_season_states_the_works_slot_runtime_for_every_episode() -> None:
    slotted = Work.from_json({**OFFICE_US, "tmdb_episode_runtime": 30})
    transport = CatalogTransport(Catalog([slotted]), request_key)
    async with httpx.AsyncClient(transport=transport) as http:
        season = (await http.get("https://api.themoviedb.org/3/tv/2316/season/2")).json()
    assert [e["runtime"] for e in season["episodes"]] == [30, 30]


# --- TVmaze --------------------------------------------------------------------------------------------------------


async def test_tvmaze_search_single_search_and_lookup() -> None:
    _, rows, _ = await _get("https://api.tvmaze.com/search/shows", q="the office")
    assert [r["show"]["id"] for r in rows] == [1292, 526, 9000]
    _, show, _ = await _get("https://api.tvmaze.com/singlesearch/shows", q="office us")
    assert (show["id"], show["premiered"], show["runtime"]) == (526, "2005-03-24", 30)
    assert (await _get("https://api.tvmaze.com/singlesearch/shows", q="kolchak"))[0] == 404
    assert (await _get("https://api.tvmaze.com/lookup/shows", imdb="tt0386676"))[1]["id"] == 526
    assert (await _get("https://api.tvmaze.com/lookup/shows", thetvdb="73244"))[1]["id"] == 526
    assert (await _get("https://api.tvmaze.com/lookup/shows", imdb="tt0211915"))[0] == 404  # a movie
    assert (await _get("https://api.tvmaze.com/lookup/shows", imdb="tt0000001"))[0] == 404


async def test_tvmaze_show_and_episodes() -> None:
    _, episodes, _ = await _get("https://api.tvmaze.com/shows/526/episodes", specials="1")
    assert [(e["season"], e["number"], e["runtime"]) for e in episodes] == [(1, 1, 30), (2, 1, 30), (2, 2, 30)]
    _, show, _ = await _get("https://api.tvmaze.com/shows/526", **{"embed[]": ["cast", "episodes"]})
    assert len(show["_embedded"]["episodes"]) == 3
    _, web, _ = await _get("https://api.tvmaze.com/shows/9000")
    assert (web["premiered"], web["runtime"]) == ("2006-07-13", 4)
    assert (await _get("https://api.tvmaze.com/shows/1"))[0] == 404


async def test_tvmaze_akas() -> None:
    _, akas, _ = await _get("https://api.tvmaze.com/shows/526/akas")
    assert akas == [{"name": "The Office (US)", "country": None}]
    assert (await _get("https://api.tvmaze.com/shows/1/akas"))[0] == 404


# --- TVDB ----------------------------------------------------------------------------------------------------------


async def test_tvdb_login_search_and_remote_id() -> None:
    transport = CatalogTransport(CATALOG, request_key)
    async with httpx.AsyncClient(transport=transport) as http:
        login = await http.post("https://api4.thetvdb.com/v4/login", json={"apikey": "k"})
    assert login.json()["data"]["token"] == "catalog"
    _, body, _ = await _get("https://api4.thetvdb.com/v4/search", query="THE OFFICE US", type="series")
    assert [(r["name"], r["year"]) for r in body["data"]] == [("The Office (US)", "2005"), ("The Office (UK)", "2001")]
    _, body, _ = await _get("https://api4.thetvdb.com/v4/search", query="annie", type="movie")
    assert [(r["id"], r["type"]) for r in body["data"]] == [("movie-1234", "movie")]
    _, body, _ = await _get("https://api4.thetvdb.com/v4/search", query="the office annie")
    assert len(body["data"]) == 3  # every type without `type`
    _, body, _ = await _get("https://api4.thetvdb.com/v4/search", query="the office", year="2001")
    assert [r["tvdb_id"] for r in body["data"]] == ["78107"]
    _, body, _ = await _get("https://api4.thetvdb.com/v4/search/remoteid/tt0386676")
    assert body["data"][0]["series"]["id"] == 73244
    _, body, _ = await _get("https://api4.thetvdb.com/v4/search/remoteid/tt0211915")
    assert body["data"] == []


async def test_tvdb_series_and_episodes() -> None:
    _, body, _ = await _get("https://api4.thetvdb.com/v4/series/73244/extended", short="true")
    assert [s["number"] for s in body["data"]["seasons"]] == [1, 2]
    assert (await _get("https://api4.thetvdb.com/v4/series/1"))[0] == 404
    url = "https://api4.thetvdb.com/v4/series/73244/episodes/default"
    _, body, _ = await _get(url, season=2, page=0)
    assert [(e["seasonNumber"], e["number"], e["runtime"]) for e in body["data"]["episodes"]] == [
        (2, 1, 22),
        (2, 2, 22),
    ]
    _, body, _ = await _get(url, season=2, page=1)
    assert body["data"]["episodes"] == [] and body["links"] == {"next": None}
    assert (await _get("https://api4.thetvdb.com/v4/series/1/episodes/default", season=1))[0] == 404


# --- OMDb ----------------------------------------------------------------------------------------------------------


async def test_omdb_search_and_detail() -> None:
    _, body, _ = await _get("https://www.omdbapi.com/", s="annie", type="movie", apikey="k")
    assert [(r["Title"], r["Year"]) for r in body["Search"]] == [("Annie", "1982")]
    _, body, _ = await _get("https://www.omdbapi.com/", s="office the", type="series")
    assert [r["Year"] for r in body["Search"]] == ["2005–", "2001–"]
    _, body, _ = await _get("https://www.omdbapi.com/", s="annie", y="1990")
    assert body == {"Response": "False", "Error": "Movie not found!"}
    _, body, _ = await _get("https://www.omdbapi.com/", s="amelie")
    assert [r["Type"] for r in body["Search"]] == ["movie"]  # every type without `type`
    _, body, _ = await _get("https://www.omdbapi.com/", i="tt0211915")
    assert (body["Runtime"], body["Response"]) == ("122 min", "True")
    _, body, _ = await _get("https://www.omdbapi.com/", i="tt0000001")
    assert body["Response"] == "False"


# --- unanswered requests -------------------------------------------------------------------------------------------


async def test_a_request_no_route_serves_is_a_404_miss() -> None:
    status, _, transport = await _get("https://api.themoviedb.org/3/person/1", api_key="k")
    assert status == 404 and transport.misses == ["tmdb GET /3/person/1?"]
    status, _, transport = await _get("https://musicbrainz.org/ws/2/discid/x")
    assert status == 404 and transport.misses == ["musicbrainz GET /ws/2/discid/x?"]
