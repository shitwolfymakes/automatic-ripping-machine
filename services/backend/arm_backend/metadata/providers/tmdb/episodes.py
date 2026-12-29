"""TMDb episode-list provider.

Show ids come from the `tmdb` id when already known, else are resolved
via TMDb's `/find` endpoint from an IMDb or TVDB id. Auth is the v4 bearer
token in the `Authorization` header — never a query param — so the key never
reaches a URL or a log line (see `ExternalHttp`, which never logs headers).
"""

from __future__ import annotations

from urllib.parse import quote

from arm_common.schemas import ExternalIds

from arm_backend.metadata.providers.tmdb.settings import api_base_url
from arm_backend.identity.episodes.model import Episode
from arm_backend.identity.episodes.source import episode_name, is_int, runtime_s
from arm_backend.external_http import LookupError, ExternalHttp


class TmdbEpisodeSource:
    def __init__(self, http: ExternalHttp, api_key: str | None) -> None:
        self.http = http
        self._api_key = api_key

    @property
    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._api_key}", "Accept": "application/json"}

    async def resolve_show_id(self, ids: ExternalIds) -> str | None:
        if ids.get("tmdb"):
            return ids["tmdb"]
        if imdb := ids.get("imdb"):
            return await self._find(imdb, "imdb_id")
        if tvdb := ids.get("tvdb"):
            return await self._find(tvdb, "tvdb_id")
        return None

    async def _find(self, external_id: str, external_source: str) -> str | None:
        body = await self.http.get_json(
            f"{api_base_url()}/find/{quote(external_id, safe='')}",
            cache=True,
            params={"external_source": external_source},
            headers=self._headers,
        )
        try:
            results = body.get("tv_results") or []
            if not results:
                return None
            return str(results[0]["id"])
        except (KeyError, TypeError, ValueError, AttributeError) as e:
            raise LookupError("tmdb malformed response") from e

    async def seasons(self, show_id: str) -> list[int]:
        body = await self.http.get_json(
            f"{api_base_url()}/tv/{quote(show_id, safe='')}",
            headers=self._headers,
            cache=True,
        )
        try:
            raw_seasons = body.get("seasons", [])
            if not isinstance(raw_seasons, list):
                raise LookupError("tmdb malformed response")
            numbers = [
                s["season_number"]
                for s in raw_seasons
                if isinstance(s, dict) and is_int(s.get("season_number")) and s["season_number"] > 0
            ]
        except (KeyError, TypeError, ValueError, AttributeError) as e:
            raise LookupError("tmdb malformed response") from e
        return sorted(numbers)

    async def season(self, show_id: str, number: int) -> list[Episode]:
        body = await self.http.get_json(
            f"{api_base_url()}/tv/{quote(show_id, safe='')}/season/{number}",
            headers=self._headers,
            cache=True,
        )
        try:
            raw_episodes = body.get("episodes") or []
            if not isinstance(raw_episodes, list):
                raise LookupError("tmdb malformed response")
            episodes = [
                Episode(
                    season=number,
                    number=e["episode_number"],
                    name=episode_name(e.get("name")),
                    runtime_s=runtime_s(e.get("runtime")),
                    special=(number == 0),
                )
                for e in raw_episodes
                if isinstance(e, dict) and is_int(e.get("episode_number"))
            ]
        except (KeyError, TypeError, ValueError, AttributeError) as e:
            raise LookupError("tmdb malformed response") from e
        if not episodes:
            # An existing season with no (usable) episodes is a degenerate/
            # transient response, not a definitive miss — the season
            # route itself 404s when the season truly doesn't exist.
            raise LookupError(f"tmdb season {number} for show {show_id} returned no episodes")
        episodes.sort(key=lambda ep: ep.number)
        return episodes
