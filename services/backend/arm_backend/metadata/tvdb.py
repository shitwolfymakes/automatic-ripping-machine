from typing import Any
from urllib.parse import quote

from arm_backend.config import settings
from arm_backend.external_http import LookupError
from arm_backend.metadata import facts
from arm_backend.metadata.base import MetadataResult, first_str
from arm_backend.metadata.tvdb_session import TvdbSession
from arm_backend.metadata.years import year_from, year_from_any
from arm_common.schemas import ExternalIds
from arm_common.schemas.job_metadata import IdentityFacts


def _base_url() -> str:
    return settings.ARM_TVDB_BASE_URL


def _tvdb_id_of(entry: dict[str, Any]) -> str | None:
    """The entry's TVDB id as a string (`tvdb_id`, else `id`), or None without a usable one."""
    tvdb_id = entry.get("tvdb_id") or entry.get("id")
    if tvdb_id is not None and str(tvdb_id):
        return str(tvdb_id)
    return None


def _imdb_from_remote_ids(remote_ids: Any) -> str | None:
    """The first IMDb id in a TVDB remote-ids list, or None."""
    for remote in remote_ids or []:
        if isinstance(remote, dict) and str(remote.get("sourceName", "")).upper() == "IMDB" and remote.get("id"):
            return str(remote["id"])
    return None


def _poster_of(entry: dict[str, Any]) -> str | None:
    """The entry's poster URL (`image_url`, else `image`), or None without an http URL."""
    poster = entry.get("image_url") or entry.get("image")
    if isinstance(poster, str) and poster.startswith("http"):
        return poster
    return None


def _tvdb_genres(items: Any) -> list[str]:
    """Search entries list genres as plain strings, detail records as
    {"name": ...} dicts."""
    if not isinstance(items, list):
        return []
    named = [{"name": g} if isinstance(g, str) else g for g in items]
    return facts.names(named)


def tvdb_facts(payload: dict[str, Any]) -> IdentityFacts:
    status = str(facts.as_dict(payload.get("status")).get("name") or "").lower()
    english = next(
        (
            t.get("overview")
            for t in facts.dicts(facts.as_dict(payload.get("translations")).get("overviewTranslations"))
            if t.get("language") == "eng"
        ),
        None,
    )
    people = sorted(facts.dicts(payload.get("characters")), key=lambda c: facts.sort_key(c, "sort"))
    return IdentityFacts(
        end_year=year_from_any(payload.get("lastAired")) if status in facts.ENDED_STATUSES else None,
        overview=facts.text(english) or facts.text(payload.get("overview")),
        genres=_tvdb_genres(payload.get("genres")),
        creators=facts.names([p for p in people if p.get("peopleType") == "Creator"], key="personName"),
        cast=facts.names([p for p in people if p.get("peopleType") == "Actor"], key="personName")[: facts.CAST_LIMIT],
    )


def series_to_result(entry: Any) -> MetadataResult | None:
    """One TVDB search entry (or the `series` object of a remoteid result)
    → MetadataResult, or None without a name."""
    if not isinstance(entry, dict):
        return None
    name = entry.get("name")
    if not isinstance(name, str) or not name:
        return None
    raw_year = entry.get("year")
    year = year_from(str(raw_year)) if raw_year is not None else None
    payload: dict[str, Any] = dict(entry)
    tvdb_id = _tvdb_id_of(entry)
    imdb_id = _imdb_from_remote_ids(entry.get("remote_ids"))
    return MetadataResult(
        title=name,
        year=year,
        kind="tv",
        raw=payload,
        external_ids=ExternalIds(tvdb=tvdb_id, imdb=imdb_id),
        poster_url=_poster_of(entry),
        overview=first_str(entry.get("overview")),
        facts=tvdb_facts(entry),
        provider_ref=first_str(entry.get("id")),
        runtime_minutes=facts.minutes(entry.get("averageRuntime")) or facts.minutes(entry.get("runtime")),
    )


class TVDBClient:
    """TVDB v4 title search, IMDb lookup and series details;
    episode listing lives in identity/episodes/providers/tvdb.py.

    Authentication (login, token, 401 retry) lives in the shared `TvdbSession`
    this client is given, so building a client per call is cheap.
    """

    def __init__(self, session: TvdbSession) -> None:
        self._session = session

    async def _get_authed(self, path: str, params: dict[str, Any] | None = None) -> Any:
        return await self._session.get_json(f"{_base_url()}{path}", params=params)

    async def search_candidates(self, title: str, limit: int = 10, page: int = 1) -> list[MetadataResult]:
        """`page` is a window of `limit` rows: the search is item-offset, so page N starts at (N-1)*limit."""
        params: dict[str, Any] = {"query": title, "type": "series"}
        if page > 1:
            params["offset"] = (page - 1) * limit
        body = await self._get_authed("/search", params)
        data = body.get("data") if isinstance(body, dict) else None
        if not isinstance(data, list):
            raise LookupError("tvdb malformed response")
        out: list[MetadataResult] = []
        for entry in data:
            result = series_to_result(entry)
            if result is not None:
                out.append(result)
            if len(out) >= limit:
                break
        return out

    async def lookup_by_imdb_id(self, imdb_id: str) -> MetadataResult:
        body = await self._get_authed(f"/search/remoteid/{quote(imdb_id, safe='')}")
        data = body.get("data") if isinstance(body, dict) else None
        if not isinstance(data, list):
            raise LookupError("tvdb malformed response")
        for entry in data:
            series = entry.get("series") if isinstance(entry, dict) else None
            result = series_to_result(series)
            if result is not None:
                if result.external_ids.imdb is None:
                    result.external_ids.imdb = imdb_id
                return result
        raise LookupError("tvdb remoteid miss")

    async def series_details(self, tvdb_id: str) -> MetadataResult:
        """`/series/{id}/extended` with translations, characters included
        (no `short`), for the details endpoint."""
        body = await self._get_authed(f"/series/{quote(tvdb_id, safe='')}/extended", {"meta": "translations"})
        data = body.get("data") if isinstance(body, dict) else None
        result = series_to_result(data)
        if result is None or not isinstance(data, dict):
            raise LookupError("tvdb malformed response")
        imdb = _imdb_from_remote_ids(data.get("remoteIds"))
        if imdb is not None:
            result.external_ids.imdb = imdb
        return result
