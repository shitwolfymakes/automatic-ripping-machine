"""Hand-built provider bodies and a MockTransport server for the identify retrieval tests."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

import httpx
from arm_common import Config

from arm_backend.metadata.providers.registry import build_online_sources, build_sessions
from arm_backend.metadata.sources import OnlineSource

from tests._services import no_wait_services


TMDB = "api.themoviedb.org"
OMDB = "www.omdbapi.com"
TVMAZE = "api.tvmaze.com"
TVDB = "api4.thetvdb.com"


# --- hand-built provider bodies -------------------------------------------------------------------------------------


def tmdb_movie(tmdb_id: int, title: str, date: str) -> dict[str, Any]:
    return {
        "id": tmdb_id,
        "title": title,
        "original_title": title,
        "release_date": date,
        "overview": "x",
        "poster_path": "/p.jpg",
        "popularity": 1.0,
    }


def tmdb_tv(tmdb_id: int, name: str, date: str) -> dict[str, Any]:
    return {"id": tmdb_id, "name": name, "original_name": name, "first_air_date": date, "poster_path": "/p.jpg"}


def tmdb_movie_detail(tmdb_id: int, title: str, date: str, runtime: int, imdb: str) -> dict[str, Any]:
    return {
        **tmdb_movie(tmdb_id, title, date),
        "runtime": runtime,
        "external_ids": {"imdb_id": imdb, "tvdb_id": None},
        "credits": {"cast": [], "crew": []},
    }


def omdb_row(title: str, year: str, imdb: str, kind: str = "movie") -> dict[str, str]:
    return {"Title": title, "Year": year, "imdbID": imdb, "Type": kind, "Poster": "https://img.example/p.jpg"}


def omdb_detail(title: str, year: str, imdb: str, runtime: str) -> dict[str, str]:
    return {**omdb_row(title, year, imdb), "Runtime": runtime, "Response": "True"}


def tvmaze_show(show_id: int, name: str, premiered: str, runtime: int | None, imdb: str, tvdb: int) -> dict[str, Any]:
    return {
        "score": 1.0,
        "show": {
            "id": show_id,
            "name": name,
            "premiered": premiered,
            "runtime": runtime,
            "averageRuntime": runtime,
            "externals": {"imdb": imdb, "thetvdb": tvdb, "tvrage": None},
            "image": {"medium": "https://img.example/m.jpg"},
        },
    }


def tvdb_row(tvdb_id: int, name: str, year: str, imdb: str) -> dict[str, Any]:
    return {
        "id": f"series-{tvdb_id}",
        "tvdb_id": str(tvdb_id),
        "name": name,
        "year": year,
        "type": "series",
        "remote_ids": [{"id": imdb, "type": 2, "sourceName": "IMDB"}],
        "image_url": "https://img.example/t.jpg",
    }


def _find(table: dict[tuple[str, str], Any], kind: str, query: str) -> Any:
    """The table row for (kind, query), ignoring case: a label's query is upper case."""
    wanted = (kind, query.casefold())
    return next((rows for (k, q), rows in table.items() if (k, q.casefold()) == wanted), None)


def _find_one(table: dict[str, Any], query: str) -> Any:
    return next((rows for q, rows in table.items() if q.casefold() == query.casefold()), None)


class Fake:
    """Answers each provider by host and path from tables the test fills in, and records every request."""

    def __init__(self) -> None:
        self.tmdb_search: dict[tuple[str, str], list[dict[str, Any]]] = {}
        self.tmdb_detail: dict[tuple[str, int], dict[str, Any]] = {}
        self.tmdb_external_ids: dict[tuple[str, int], dict[str, Any]] = {}
        self.omdb_search: dict[tuple[str, str], list[dict[str, str]]] = {}
        self.omdb_detail: dict[str, dict[str, str]] = {}
        self.tvmaze_search: dict[str, list[dict[str, Any]]] = {}
        self.tvdb_search: dict[str, list[dict[str, Any]]] = {}
        self.fail: dict[str, int | str] = {}
        self.requests: list[httpx.Request] = []
        self.delay = 0.0
        self.in_flight: dict[str, int] = {}
        self.peak: dict[str, int] = {}

    def calls(self, host: str) -> list[httpx.Request]:
        return [r for r in self.requests if r.url.host == host]

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        host = request.url.host
        self.requests.append(request)
        self.in_flight[host] = self.in_flight.get(host, 0) + 1
        self.peak[host] = max(self.peak.get(host, 0), self.in_flight[host])
        try:
            if self.delay:
                await asyncio.sleep(self.delay)
            return self._answer(request)
        finally:
            self.in_flight[host] -= 1

    def _answer(self, request: httpx.Request) -> httpx.Response:
        host = request.url.host
        failure = self.fail.get(host)
        if failure == "timeout":
            raise httpx.ReadTimeout("slow", request=request)
        if isinstance(failure, int):
            return httpx.Response(failure, json={})
        handler: dict[str, Callable[[httpx.Request], httpx.Response]] = {
            TMDB: self._tmdb,
            OMDB: self._omdb,
            TVMAZE: self._tvmaze,
            TVDB: self._tvdb,
        }
        return handler[host](request)

    def _tmdb(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix("/3")
        query = request.url.params.get("query", "")
        if path.startswith("/search/"):
            kind = path.rsplit("/", 1)[1]
            year = request.url.params.get("year", "")
            rows = _find(self.tmdb_search, kind, f"{query}|{year}") or _find(self.tmdb_search, kind, query) or []
            return httpx.Response(200, json={"page": 1, "results": rows, "total_results": len(rows)})
        _, kind, raw_id, *tail = path.split("/")
        if tail == ["external_ids"]:
            return httpx.Response(200, json=self.tmdb_external_ids.get((kind, int(raw_id)), {}))
        body = self.tmdb_detail.get((kind, int(raw_id)))
        return httpx.Response(200, json=body) if body is not None else httpx.Response(404, json={})

    def _omdb(self, request: httpx.Request) -> httpx.Response:
        params = request.url.params
        if "s" in params:
            kind = "series" if params.get("type") == "series" else "movie"
            rows = _find(self.omdb_search, kind, params["s"])
            if rows is None:
                return httpx.Response(200, json={"Response": "False", "Error": "Movie not found!"})
            return httpx.Response(200, json={"Search": rows, "totalResults": str(len(rows)), "Response": "True"})
        body = self.omdb_detail.get(params.get("i", ""))
        return httpx.Response(200, json=body or {"Response": "False", "Error": "Incorrect IMDb ID."})

    def _tvmaze(self, request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_find_one(self.tvmaze_search, request.url.params.get("q", "")) or [])

    def _tvdb(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/login"):
            return httpx.Response(200, json={"data": {"token": "t"}})
        rows = _find_one(self.tvdb_search, request.url.params.get("query", "")) or []
        return httpx.Response(200, json={"status": "success", "data": rows})


KEYS: dict[str, dict[str, Any]] = {
    "tmdb": {"api_key": "tmdb-k"},
    "omdb": {"api_key": "omdb-k"},
    "tvdb": {"api_key": "tvdb-k"},
}


def cfg(**kw: Any) -> Config:
    """A config with every keyed provider's key set; `provider_settings` in `kw` replaces single providers'."""
    settings = {**KEYS, **kw.pop("provider_settings", {})}
    return Config(id=1, provider_settings=settings, **kw)


def fake_sources(fake: Fake) -> dict[str, OnlineSource]:
    """Every online source over `fake`, through handlers with no rate-limit or retry pauses."""
    http = httpx.AsyncClient(transport=httpx.MockTransport(fake))
    services = no_wait_services(http)
    return build_online_sources(services, build_sessions(services))


def br2049_fake() -> Fake:
    fake = Fake()
    fake.tmdb_search[("movie", "Blade Runner 2049")] = [
        tmdb_movie(335984, "Blade Runner 2049", "2017-10-04"),
        tmdb_movie(78, "Blade Runner", "1982-06-25"),
        tmdb_movie(500, "Blade Runner Black Out 2022", "2017-09-26"),
    ]
    fake.tmdb_detail[("movie", 335984)] = tmdb_movie_detail(335984, "Blade Runner 2049", "2017-10-04", 164, "tt1856101")
    fake.omdb_search[("movie", "Blade Runner 2049")] = [omdb_row("Blade Runner 2049", "2017", "tt1856101")]
    return fake
