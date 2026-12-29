"""TVDB v4 episode-list provider (source `episodes_tvdb`).

Authenticated calls go through the `TvdbSession` it is given: the same
session (login, token, 23h refresh, one re-login on a 401) the title-search
client uses, shared per API key by `TvdbSessions`. This provider only adds
`cache=True` on its GETs and maps the responses to episodes.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

from arm_common import Config
from arm_common.schemas import ExternalIds

from arm_backend.config import settings
from arm_backend.identity.episodes.model import Episode
from arm_backend.identity.episodes.providers.base import episode_name, is_int, runtime_s
from arm_backend.external_http import ExternalHttp, LookupError, LookupMiss
from arm_backend.metadata.tvdb_session import TvdbSession

_MAX_PAGES = 10


class TvdbEpisodes:
    source_id = "episodes_tvdb"
    id_field = "tvdb"

    def __init__(self, http: ExternalHttp, session: TvdbSession | None) -> None:
        # `http` is the shared TVDB handler the stage reads for back-off state;
        # `session` (None without a key) does the authed GETs over that same handler.
        self.http = http
        self._session = session

    def configured(self, cfg: Config) -> str | None:
        # `cfg` is accepted to satisfy EpisodeListProvider's shape; the session
        # bound at construction (None without a key) is authoritative, not
        # whatever `cfg.tvdb_api_key` currently holds.
        del cfg
        if self._session is None:
            return "no TVDB key"
        return None

    async def _get_authed(self, url: str, *, params: dict[str, Any] | None = None) -> Any:
        # `configured()` gates every call, so a session is bound by here.
        assert self._session is not None
        return await self._session.get_json(url, params=params, cache=True)

    # -- EpisodeListProvider ---------------------------------------------

    async def resolve_show_id(self, ids: ExternalIds) -> str | None:
        if ids.tvdb:
            return ids.tvdb
        if not ids.imdb:
            return None
        try:
            body = await self._get_authed(f"{settings.ARM_TVDB_BASE_URL}/search/remoteid/{quote(ids.imdb, safe='')}")
        except LookupMiss:
            return None
        try:
            results = body["data"]
            if not isinstance(results, list):
                raise LookupError("tvdb malformed response")
            for entry in results:
                if isinstance(entry, dict) and isinstance(entry.get("series"), dict):
                    return str(entry["series"]["id"])
            return None
        except (KeyError, TypeError, ValueError, AttributeError) as e:
            raise LookupError("tvdb malformed response") from e

    async def seasons(self, show_id: str) -> list[int]:
        body = await self._get_authed(
            f"{settings.ARM_TVDB_BASE_URL}/series/{quote(show_id, safe='')}/extended", params={"short": "true"}
        )
        try:
            data = body["data"]
            if not isinstance(data, dict):
                raise LookupError("tvdb malformed response")
            raw_seasons = data["seasons"]
            if not isinstance(raw_seasons, list):
                raise LookupError("tvdb malformed response")
            numbers = {
                s["number"]
                for s in raw_seasons
                if isinstance(s, dict)
                and isinstance(s.get("type"), dict)
                and s["type"].get("type") == "official"
                and is_int(s.get("number"))
                and s["number"] > 0
            }
        except (KeyError, TypeError, ValueError, AttributeError) as e:
            raise LookupError("tvdb malformed response") from e
        return sorted(numbers)

    async def season(self, show_id: str, number: int) -> list[Episode]:
        episodes = self._map_episodes(await self._collect_pages(show_id, number, "dvd"), number)
        if not episodes:
            episodes = self._map_episodes(await self._collect_pages(show_id, number, "default"), number)
        if not episodes:
            raise LookupMiss(f"tvdb season {number} for show {show_id} not found")
        episodes.sort(key=lambda ep: ep.number)
        return episodes

    async def _collect_pages(self, show_id: str, season_number: int, order: str) -> list[Any]:
        episodes: list[Any] = []
        page = 0
        while page < _MAX_PAGES:
            try:
                body = await self._get_authed(
                    f"{settings.ARM_TVDB_BASE_URL}/series/{quote(show_id, safe='')}/episodes/{order}",
                    params={"season": season_number, "page": page},
                )
            except LookupMiss:
                break
            try:
                data = body["data"]
                if not isinstance(data, dict):
                    raise LookupError("tvdb malformed response")
                page_episodes = data["episodes"]
                if not isinstance(page_episodes, list):
                    raise LookupError("tvdb malformed response")
                episodes.extend(page_episodes)
                links = body.get("links")
                has_next = bool(isinstance(links, dict) and links.get("next"))
            except (KeyError, TypeError, ValueError, AttributeError) as e:
                raise LookupError("tvdb malformed response") from e
            if not has_next:
                break
            page += 1
        return episodes

    @staticmethod
    def _map_episodes(raw: list[Any], number: int) -> list[Episode]:
        return [
            Episode(
                season=number,
                number=e["number"],
                name=episode_name(e.get("name")),
                runtime_s=runtime_s(e.get("runtime")),
            )
            for e in raw
            if isinstance(e, dict) and is_int(e.get("number"))
        ]
