"""TVmaze title search. Keyless; TVmaze asks for at most 20
requests per 10 s, which a search box and identify stay well under.
Episode listing lives in identity/episodes/providers/tvmaze.py."""

import logging
import re
from difflib import SequenceMatcher
from typing import Any

import httpx

from arm_backend.config import settings
from arm_backend.external_http import LookupError, LookupTimeout
from arm_backend.metadata.base import MetadataResult
from arm_backend.metadata.years import year_from

logger = logging.getLogger("arm_backend.metadata.tvmaze")


def _base_url() -> str:
    return settings.ARM_TVMAZE_BASE_URL


def _normalise(text: str) -> str:
    return " ".join(re.sub(r"[^\w]+", " ", text.casefold()).replace("_", " ").split())


def title_is_close(query: str, name: str) -> bool:
    """True when `name` is a credible answer to `query`: equal after
    normalisation, one contains the other as whole words, or the two are
    at least 75% similar (difflib). Used by the automatic identify path
    only; the search box shows every candidate and lets the operator pick."""
    q, n = _normalise(query), _normalise(name)
    if not q or not n:
        return False
    if q == n:
        return True
    qw, nw = set(q.split()), set(n.split())
    if qw <= nw or nw <= qw:
        return True
    return SequenceMatcher(None, q, n).ratio() >= 0.75


def _externals_to_ids(raw_externals: Any) -> dict[str, str]:
    """The IMDb and TVDB ids a TVmaze `externals` object carries, under the payload keys `external_ids_of` reads."""
    externals: dict[str, Any] = raw_externals if isinstance(raw_externals, dict) else {}
    ids: dict[str, str] = {}
    imdb = externals.get("imdb")
    if isinstance(imdb, str) and imdb:
        ids["imdb_id"] = imdb
    tvdb = externals.get("thetvdb")
    if isinstance(tvdb, int) or (isinstance(tvdb, str) and tvdb):
        ids["tvdb_id"] = str(tvdb)
    return ids


def _poster_of(raw_image: Any) -> str | None:
    """The show's poster URL (medium, else original), or None without an http URL."""
    image: dict[str, Any] = raw_image if isinstance(raw_image, dict) else {}
    poster = image.get("medium") or image.get("original")
    if isinstance(poster, str) and poster.startswith("http"):
        return poster
    return None


def show_to_result(show: Any) -> MetadataResult | None:
    """One TVmaze show object → MetadataResult, or None without a name.
    Ids and the poster are normalised into the keys `external_ids_of` and
    `extract_poster_url` read; the raw object is kept alongside."""
    if not isinstance(show, dict):
        return None
    name = show.get("name")
    if not isinstance(name, str) or not name:
        return None
    premiered = show.get("premiered") or ""
    year = year_from(premiered) if isinstance(premiered, str) else None
    payload: dict[str, Any] = dict(show)
    if show.get("id") is not None:
        payload["tvmaze_id"] = str(show["id"])
    payload.update(_externals_to_ids(show.get("externals")))
    poster = _poster_of(show.get("image"))
    if poster is not None:
        payload["poster_url"] = poster
    return MetadataResult(title=name, year=year, kind="tv", payload=payload)


class TVMazeClient:
    def __init__(self, http: httpx.AsyncClient) -> None:
        self._http = http

    async def _get(self, path: str, params: dict[str, Any]) -> Any:
        try:
            r = await self._http.get(f"{_base_url()}{path}", params=params, follow_redirects=True)
        except httpx.TimeoutException as e:
            raise LookupTimeout("tvmaze timeout") from e
        except httpx.HTTPError as e:
            raise LookupError(f"tvmaze transport error: {e}") from e
        if r.status_code == 404:
            raise LookupError("tvmaze miss")
        if r.status_code != 200:
            raise LookupError(f"tvmaze status={r.status_code}")
        try:
            return r.json()
        except ValueError as e:
            raise LookupError("tvmaze malformed response") from e

    async def search_show(self, title: str) -> MetadataResult:
        result = show_to_result(await self._get("/singlesearch/shows", {"q": title}))
        if result is None:
            raise LookupError("tvmaze hit missing name")
        if not title_is_close(title, result.title):
            raise LookupError(f"tvmaze best match {result.title!r} is not close to {title!r}")
        return result

    async def search_candidates(self, title: str, limit: int = 10) -> list[MetadataResult]:
        body = await self._get("/search/shows", {"q": title})
        if not isinstance(body, list):
            raise LookupError("tvmaze malformed response")
        out: list[MetadataResult] = []
        for entry in body:
            result = show_to_result(entry.get("show") if isinstance(entry, dict) else None)
            if result is not None:
                out.append(result)
            if len(out) >= limit:
                break
        return out

    async def lookup_by_imdb_id(self, imdb_id: str) -> MetadataResult:
        result = show_to_result(await self._get("/lookup/shows", {"imdb": imdb_id}))
        if result is None:
            raise LookupError("tvmaze lookup missing name")
        return result

    async def show_details(self, tvmaze_id: str) -> MetadataResult:
        """One show with its cast and episode list embedded (details endpoint)."""
        result = show_to_result(await self._get(f"/shows/{tvmaze_id}", {"embed[]": ["cast", "episodes"]}))
        if result is None:
            raise LookupError("tvmaze show missing name")
        return result
