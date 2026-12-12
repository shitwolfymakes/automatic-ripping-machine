"""A catalog providers file served as TMDb, TVmaze, TVDB and OMDb would serve it.

A catalog lists works (movies and shows with their titles, akas, years, ids, runtimes and episodes). Each provider
searches its own names with its own rule (`SEARCH_RULES`): TMDb wants every query token in a title or aka, the last
one possibly as a prefix; OMDb every token; TVmaze and TVDB match any shared token and rank by overlap, so a noisy
query still returns the show and its neighbours. Detail, episode and external-id requests are answered by id. A
request no route answers gets a 404 and is kept in `misses`.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

import httpx

NOT_FOUND: tuple[int, Any] = (404, {})


def fold_tokens(text: str) -> list[str]:
    """`text` as lower-case word tokens with accents stripped (`Amélie: Poulain` -> `["amelie", "poulain"]`)."""
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.findall(r"[^\W_]+", plain.casefold())


def all_tokens(query: list[str], name: list[str], *, prefix_last: bool = False) -> float:
    """1 when every query token is a token of `name` in any order (the last one may only start a token when
    `prefix_last`), scaled down by the name's extra tokens; 0 otherwise."""
    if not query:
        return 0.0
    tokens = set(name)
    *head, last = query
    last_found = last in tokens or (prefix_last and any(t.startswith(last) for t in tokens))
    if not last_found or not set(head) <= tokens:
        return 0.0
    return min(1.0, len(set(query)) / len(tokens))


def prefix_last_tokens(query: list[str], name: list[str]) -> float:
    return all_tokens(query, name, prefix_last=True)


def token_overlap(query: list[str], name: list[str]) -> float:
    """The share of tokens the query and `name` have in common (0 when none)."""
    q, n = set(query), set(name)
    return len(q & n) / len(q | n) if q and n else 0.0


@dataclass(frozen=True)
class Episode:
    season: int
    number: int
    name: str
    airdate: str | None
    runtime: int | None

    def tmdb(self, runtime: int | None) -> dict[str, Any]:
        return {
            "episode_number": self.number,
            "season_number": self.season,
            "name": self.name,
            "air_date": self.airdate,
            "runtime": runtime,
        }

    def tvdb(self, show_id: int) -> dict[str, Any]:
        return {
            "id": show_id * 10_000 + self.season * 100 + self.number,
            "seasonNumber": self.season,
            "number": self.number,
            "name": self.name,
            "aired": self.airdate,
            "runtime": self.runtime,
        }

    def tvmaze(self, show_id: int, runtime: int | None) -> dict[str, Any]:
        return {
            "id": show_id * 10_000 + self.season * 100 + self.number,
            "name": self.name,
            "season": self.season,
            "number": self.number,
            "type": "regular",
            "airdate": self.airdate,
            "runtime": runtime,
        }


@dataclass(frozen=True)
class Work:
    """One movie or show and every provider's ids and facts for it. `date` is TMDb's release or first-air date;
    TVDB and TVmaze keep their own year, premiere date and runtime where they differ, and TMDb lists
    `tmdb_episode_runtime` for every episode when it states one slot value rather than each episode's own."""

    kind: str
    title: str
    date: str
    imdb: str | None
    runtime: int
    tmdb: int | None = None
    akas: tuple[str, ...] = ()
    popularity: float = 1.0
    tvdb: int | None = None
    tvdb_name: str | None = None
    tvdb_year: str | None = None
    tvdb_aliases: tuple[str, ...] = ()
    tvmaze: int | None = None
    tvmaze_premiered: str | None = None
    tvmaze_runtime: int | None = None
    tvmaze_weight: int = 0
    tmdb_episode_runtime: int | None = None
    episodes: tuple[Episode, ...] = field(default=())

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> Work:
        fields = {k: v for k, v in data.items() if k not in ("akas", "tvdb_aliases", "episodes")}
        return cls(
            **fields,
            akas=tuple(data.get("akas", ())),
            tvdb_aliases=tuple(data.get("tvdb_aliases", ())),
            episodes=tuple(Episode(**e) for e in data.get("episodes", ())),
        )

    @property
    def year(self) -> int:
        return int(self.date[:4])

    def own_names(self) -> tuple[str, ...]:
        """The names TMDb, TVmaze and OMDb know the work by."""
        return (self.title, *self.akas)

    def tvdb_names(self) -> tuple[str, ...]:
        """TVDB's name, its aliases and the English (translated) title."""
        return (self.tvdb_name or self.title, *self.tvdb_aliases, self.title)

    def air_years(self) -> set[int]:
        """Every year the work aired in: its own and each episode's."""
        return {self.year} | {int(e.airdate[:4]) for e in self.episodes if e.airdate}

    def seasons(self) -> list[int]:
        return sorted({e.season for e in self.episodes})

    def season(self, number: int) -> list[Episode]:
        return [e for e in self.episodes if e.season == number]


@dataclass(frozen=True)
class SearchRule:
    """How one provider's search matches and ranks: the names it searches, the score a name gets for the query
    tokens, the popularity it breaks ties with, the id a work needs to be listed there, and how many rows it returns."""

    names: Callable[[Work], tuple[str, ...]]
    score: Callable[[list[str], list[str]], float]
    weight: Callable[[Work], float]
    listed: Callable[[Work], bool]
    limit: int


SEARCH_RULES: dict[str, SearchRule] = {
    "tmdb": SearchRule(Work.own_names, prefix_last_tokens, lambda w: w.popularity, lambda w: w.tmdb is not None, 20),
    "omdb": SearchRule(Work.own_names, all_tokens, lambda w: w.popularity, lambda w: w.imdb is not None, 10),
    "tvmaze": SearchRule(Work.own_names, token_overlap, lambda w: w.tvmaze_weight, lambda w: w.tvmaze is not None, 10),
    "tvdb": SearchRule(Work.tvdb_names, token_overlap, lambda w: w.popularity, lambda w: w.tvdb is not None, 20),
}


class Catalog:
    def __init__(self, works: list[Work]) -> None:
        self.works = works

    def search(
        self, provider: str, query: str, kinds: frozenset[str], year_ok: Callable[[Work], bool] = lambda _w: True
    ) -> list[Work]:
        """The works of `kinds` that `provider`'s search returns for `query`, best match first."""
        rule = SEARCH_RULES[provider]
        tokens = fold_tokens(query)
        scored = []
        for order, work in enumerate(self.works):
            if work.kind not in kinds or not rule.listed(work) or not year_ok(work):
                continue
            score = max(rule.score(tokens, fold_tokens(name)) for name in rule.names(work))
            if score > 0:
                scored.append((-score, -rule.weight(work), order, work))
        return [work for *_, work in sorted(scored, key=lambda row: row[:3])][: rule.limit]

    def find(self, kind: str | None = None, **ids: Any) -> Work | None:
        """The work whose ids equal `ids` (compared as text), of `kind` when given."""
        for work in self.works:
            if kind not in (None, work.kind):
                continue
            if all(str(getattr(work, name)) == str(value) for name, value in ids.items()):
                return work
        return None


def _released_in(year: str | None) -> Callable[[Work], bool]:
    return lambda work: not year or str(work.year) == year


def _aired_in(year: str | None) -> Callable[[Work], bool]:
    return lambda work: not year or int(year) in work.air_years()


# --- TMDb ---------------------------------------------------------------------------------------------------------


def _tmdb_row(work: Work) -> dict[str, Any]:
    common = {"id": work.tmdb, "overview": "", "poster_path": f"/{work.tmdb}.jpg", "popularity": work.popularity}
    if work.kind == "movie":
        return {**common, "title": work.title, "original_title": work.title, "release_date": work.date}
    return {**common, "name": work.title, "original_name": work.title, "first_air_date": work.date}


def _tmdb_detail(work: Work) -> dict[str, Any]:
    body = _tmdb_row(work)
    body["external_ids"] = {"imdb_id": work.imdb, "tvdb_id": work.tvdb}
    body["credits"] = body["aggregate_credits"] = {"cast": [], "crew": []}
    if work.kind == "movie":
        return {**body, "runtime": work.runtime}
    seasons = [{"season_number": n, "episode_count": len(work.season(n))} for n in work.seasons()]
    return {**body, "episode_run_time": [work.runtime], "number_of_seasons": len(seasons), "seasons": seasons}


def _tmdb_year_filter(kind: str, params: httpx.QueryParams) -> Callable[[Work], bool]:
    """TMDb's movie `year`/`primary_release_year` and tv `first_air_date_year` match the release year; a tv
    `year` matches any year the show aired."""
    if kind == "tv" and "first_air_date_year" not in params:
        return _aired_in(params.get("year"))
    return _released_in(params.get("year") or params.get("primary_release_year") or params.get("first_air_date_year"))


def tmdb_search(catalog: Catalog, m: re.Match[str], params: httpx.QueryParams) -> tuple[int, Any]:
    kind = m["kind"]
    works = catalog.search("tmdb", params.get("query", ""), frozenset({kind}), _tmdb_year_filter(kind, params))
    rows = [_tmdb_row(w) for w in works]
    return 200, {"page": 1, "results": rows, "total_results": len(rows), "total_pages": 1}


def tmdb_find(catalog: Catalog, m: re.Match[str], _params: httpx.QueryParams) -> tuple[int, Any]:
    hits = [w for w in catalog.works if w.imdb == m["imdb"] and w.tmdb is not None]
    return 200, {
        "movie_results": [_tmdb_row(w) for w in hits if w.kind == "movie"],
        "tv_results": [_tmdb_row(w) for w in hits if w.kind == "tv"],
    }


def tmdb_work(catalog: Catalog, m: re.Match[str], _params: httpx.QueryParams) -> tuple[int, Any]:
    work = catalog.find(m["kind"], tmdb=m["id"])
    if work is None:
        return NOT_FOUND
    if m["external_ids"]:
        return 200, {"id": work.tmdb, "imdb_id": work.imdb, "tvdb_id": work.tvdb}
    return 200, _tmdb_detail(work)


def tmdb_season(catalog: Catalog, m: re.Match[str], _params: httpx.QueryParams) -> tuple[int, Any]:
    work = catalog.find("tv", tmdb=m["id"])
    episodes = work.season(int(m["season"])) if work else []
    if not episodes:
        return NOT_FOUND
    runtime = work.tmdb_episode_runtime if work else None
    return 200, {"season_number": int(m["season"]), "episodes": [e.tmdb(runtime or e.runtime) for e in episodes]}


# --- TVmaze -------------------------------------------------------------------------------------------------------


def _tvmaze_show(work: Work) -> dict[str, Any]:
    runtime = work.tvmaze_runtime or work.runtime
    return {
        "id": work.tvmaze,
        "name": work.title,
        "type": "Scripted",
        "language": "English",
        "premiered": work.tvmaze_premiered or work.date,
        "runtime": runtime,
        "averageRuntime": runtime,
        "externals": {"imdb": work.imdb, "thetvdb": work.tvdb, "tvrage": None},
        "image": {"medium": f"https://static.tvmaze.com/{work.tvmaze}.jpg"},
    }


def _tvmaze_episodes(work: Work) -> list[dict[str, Any]]:
    return [e.tvmaze(work.tvmaze or 0, work.tvmaze_runtime or work.runtime) for e in work.episodes]


def _tvmaze_shows(catalog: Catalog, params: httpx.QueryParams) -> list[Work]:
    return catalog.search("tvmaze", params.get("q", ""), frozenset({"tv"}))


def tvmaze_search(catalog: Catalog, _m: re.Match[str], params: httpx.QueryParams) -> tuple[int, Any]:
    return 200, [{"score": 1.0, "show": _tvmaze_show(w)} for w in _tvmaze_shows(catalog, params)]


def tvmaze_single(catalog: Catalog, _m: re.Match[str], params: httpx.QueryParams) -> tuple[int, Any]:
    shows = _tvmaze_shows(catalog, params)
    return (200, _tvmaze_show(shows[0])) if shows else NOT_FOUND


def tvmaze_lookup(catalog: Catalog, _m: re.Match[str], params: httpx.QueryParams) -> tuple[int, Any]:
    ids = {"imdb": params["imdb"]} if "imdb" in params else {"tvdb": params.get("thetvdb")}
    work = catalog.find("tv", **ids)
    return (200, _tvmaze_show(work)) if work and work.tvmaze else NOT_FOUND


def tvmaze_show(catalog: Catalog, m: re.Match[str], _params: httpx.QueryParams) -> tuple[int, Any]:
    work = catalog.find("tv", tvmaze=m["id"])
    if work is None:
        return NOT_FOUND
    if m["episodes"]:
        return 200, _tvmaze_episodes(work)
    return 200, {**_tvmaze_show(work), "_embedded": {"cast": [], "episodes": _tvmaze_episodes(work)}}


def tvmaze_akas(catalog: Catalog, m: re.Match[str], _params: httpx.QueryParams) -> tuple[int, Any]:
    work = catalog.find("tv", tvmaze=m["id"])
    if work is None:
        return NOT_FOUND
    return 200, [{"name": aka, "country": None} for aka in work.akas]


# --- TVDB ---------------------------------------------------------------------------------------------------------


def _tvdb_row(work: Work) -> dict[str, Any]:
    kind = "series" if work.kind == "tv" else "movie"
    return {
        "id": f"{kind}-{work.tvdb}",
        "tvdb_id": str(work.tvdb),
        "name": work.tvdb_name or work.title,
        "year": work.tvdb_year or str(work.year),
        "type": kind,
        "first_air_time": work.date,
        "remote_ids": [{"id": work.imdb, "type": 2, "sourceName": "IMDB"}],
        "image_url": f"https://artworks.thetvdb.com/{work.tvdb}.jpg",
    }


def _tvdb_extended(work: Work) -> dict[str, Any]:
    return {
        "id": work.tvdb,
        "name": work.tvdb_name or work.title,
        "year": work.tvdb_year or str(work.year),
        "firstAired": work.date,
        "averageRuntime": work.runtime,
        "remoteIds": [{"id": work.imdb, "type": 2, "sourceName": "IMDB"}],
        "seasons": [{"id": n, "number": n, "type": {"id": 1, "type": "official"}} for n in work.seasons()],
    }


def _success(data: Any, **extra: Any) -> tuple[int, Any]:
    return 200, {"status": "success", "data": data, **extra}


def tvdb_login(_catalog: Catalog, _m: re.Match[str], _params: httpx.QueryParams) -> tuple[int, Any]:
    return _success({"token": "catalog"})


_TVDB_TYPES = {"series": frozenset({"tv"}), "movie": frozenset({"movie"})}


def tvdb_search(catalog: Catalog, _m: re.Match[str], params: httpx.QueryParams) -> tuple[int, Any]:
    kinds = _TVDB_TYPES.get(params.get("type", ""), frozenset({"tv", "movie"}))
    works = catalog.search("tvdb", params.get("query", ""), kinds, _released_in(params.get("year")))
    return _success([_tvdb_row(w) for w in works])


def tvdb_remote_id(catalog: Catalog, m: re.Match[str], _params: httpx.QueryParams) -> tuple[int, Any]:
    work = catalog.find("tv", imdb=m["imdb"])
    return _success([{"series": _tvdb_extended(work)}] if work and work.tvdb else [])


def tvdb_series(catalog: Catalog, m: re.Match[str], _params: httpx.QueryParams) -> tuple[int, Any]:
    work = catalog.find("tv", tvdb=m["id"])
    return _success(_tvdb_extended(work)) if work else NOT_FOUND


def tvdb_episodes(catalog: Catalog, m: re.Match[str], params: httpx.QueryParams) -> tuple[int, Any]:
    work = catalog.find("tv", tvdb=m["id"])
    if work is None:
        return NOT_FOUND
    first_page = params.get("page", "0") == "0"
    episodes = work.season(int(params.get("season", "1"))) if first_page else []
    data = {"series": {"id": work.tvdb}, "episodes": [e.tvdb(work.tvdb or 0) for e in episodes]}
    return _success(data, links={"next": None})


# --- OMDb ---------------------------------------------------------------------------------------------------------

_OMDB_KINDS = {"movie": "movie", "series": "tv"}


def _omdb_row(work: Work) -> dict[str, str | None]:
    return {
        "Title": work.title,
        "Year": str(work.year) if work.kind == "movie" else f"{work.year}–",
        "imdbID": work.imdb,
        "Type": "movie" if work.kind == "movie" else "series",
        "Poster": f"https://m.media-amazon.com/images/{work.imdb}.jpg",
    }


def omdb(catalog: Catalog, _m: re.Match[str], params: httpx.QueryParams) -> tuple[int, Any]:
    if "i" in params:
        work = catalog.find(imdb=params["i"])
        if work is None:
            return 200, {"Response": "False", "Error": "Incorrect IMDb ID."}
        return 200, {**_omdb_row(work), "Runtime": f"{work.runtime} min", "Response": "True"}
    kind = _OMDB_KINDS.get(params.get("type", ""))
    kinds = frozenset({kind}) if kind else frozenset(_OMDB_KINDS.values())
    rows = [_omdb_row(w) for w in catalog.search("omdb", params.get("s", ""), kinds, _released_in(params.get("y")))]
    if not rows:
        return 200, {"Response": "False", "Error": "Movie not found!"}
    return 200, {"Search": rows, "totalResults": str(len(rows)), "Response": "True"}


# --- routing ------------------------------------------------------------------------------------------------------

Handler = Callable[[Catalog, re.Match[str], httpx.QueryParams], tuple[int, Any]]
ROUTES: list[tuple[str, re.Pattern[str], Handler]] = [
    (host, re.compile(pattern), handler)
    for host, pattern, handler in [
        ("api.themoviedb.org", r"/3/search/(?P<kind>movie|tv)", tmdb_search),
        ("api.themoviedb.org", r"/3/find/(?P<imdb>tt\d+)", tmdb_find),
        ("api.themoviedb.org", r"/3/tv/(?P<id>\d+)/season/(?P<season>\d+)", tmdb_season),
        ("api.themoviedb.org", r"/3/(?P<kind>movie|tv)/(?P<id>\d+)(?P<external_ids>/external_ids)?", tmdb_work),
        ("api.tvmaze.com", r"/search/shows", tvmaze_search),
        ("api.tvmaze.com", r"/singlesearch/shows", tvmaze_single),
        ("api.tvmaze.com", r"/lookup/shows", tvmaze_lookup),
        ("api.tvmaze.com", r"/shows/(?P<id>\d+)(?P<episodes>/episodes)?", tvmaze_show),
        ("api.tvmaze.com", r"/shows/(?P<id>\d+)/akas", tvmaze_akas),
        ("api4.thetvdb.com", r"/v4/login", tvdb_login),
        ("api4.thetvdb.com", r"/v4/search", tvdb_search),
        ("api4.thetvdb.com", r"/v4/search/remoteid/(?P<imdb>tt\d+)", tvdb_remote_id),
        ("api4.thetvdb.com", r"/v4/series/(?P<id>\d+)(/extended)?", tvdb_series),
        ("api4.thetvdb.com", r"/v4/series/(?P<id>\d+)/episodes/\w+", tvdb_episodes),
        ("www.omdbapi.com", r"/", omdb),
    ]
]


def answer(catalog: Catalog, request: httpx.Request) -> tuple[int, Any] | None:
    """The provider's (status, body) for `request`, or None when no route serves it."""
    for host, pattern, handler in ROUTES:
        m = pattern.fullmatch(request.url.path) if host == request.url.host else None
        if m is not None:
            return handler(catalog, m, request.url.params)
    return None


class CatalogTransport(httpx.AsyncBaseTransport):
    """Serves a catalog as the providers would; a request no route serves gets a 404 and is kept in `misses`."""

    def __init__(self, catalog: Catalog, key: Callable[[httpx.Request], str]) -> None:
        self.catalog = catalog
        self.key = key
        self.misses: list[str] = []

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        answered = answer(self.catalog, request)
        if answered is None:
            self.misses.append(self.key(request))
            answered = NOT_FOUND
        status, body = answered
        return httpx.Response(status, json=body, request=request)
