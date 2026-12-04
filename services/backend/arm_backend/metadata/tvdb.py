from http import HTTPStatus
from typing import Any
from urllib.parse import quote

from arm_backend.config import settings
from arm_backend.external_http import ExternalHttp, LookupError
from arm_backend.metadata.base import MetadataResult, object_body
from arm_backend.metadata.years import year_from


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
    if tvdb_id is not None:
        payload["tvdb_id"] = tvdb_id
    imdb_id = _imdb_from_remote_ids(entry.get("remote_ids"))
    if imdb_id is not None:
        payload["imdb_id"] = imdb_id
    poster = _poster_of(entry)
    if poster is not None:
        payload["poster_url"] = poster
    return MetadataResult(title=name, year=year, kind="tv", payload=payload)


class TVDBClient:
    """TVDB v4 client. Key validation plus TV title search;
    episode listing lives in identity/episodes/providers/tvdb.py.

    TVDB v4 authenticates via a login handshake: POST /v4/login with the
    API key returns a bearer token, cached on the instance for its lifetime.
    Transport, retries, status handling and JSON parsing live in the shared
    handler; a 401 on an authed call is the one status handled here.
    """

    def __init__(self, api_key: str, service: ExternalHttp) -> None:
        self._api_key = api_key
        self._service = service
        # Per instance: the bearer token from the last successful login, so
        # one client serves many calls on a single handshake. The adapter
        # (metadata.sources.TvdbSource) holds one client per key for that.
        self._token: str | None = None

    async def _login(self) -> str:
        body = await self._service.post_json(f"{_base_url()}/login", json={"apikey": self._api_key})
        data = object_body(body, self._service.name).get("data")
        token = data.get("token") if isinstance(data, dict) else None
        if not isinstance(token, str) or not token:
            raise LookupError("tvdb login returned no token")
        self._token = token
        return token

    async def _get_authed(self, path: str, params: dict[str, Any] | None = None) -> Any:
        token = self._token or await self._login()
        try:
            return await self._get(path, params, token)
        except LookupError as e:
            if e.status != HTTPStatus.UNAUTHORIZED:
                raise
        token = await self._login()  # expired token: one re-login
        try:
            return await self._get(path, params, token)
        except LookupError as e:
            if e.status == HTTPStatus.UNAUTHORIZED:
                raise LookupError("tvdb auth failed after re-login", status=HTTPStatus.UNAUTHORIZED) from e
            raise

    async def _get(self, path: str, params: dict[str, Any] | None, token: str) -> Any:
        return await self._service.get_json(
            f"{_base_url()}{path}", params=params, headers={"Authorization": f"Bearer {token}"}
        )

    async def search_candidates(self, title: str, limit: int = 10) -> list[MetadataResult]:
        body = await self._get_authed("/search", {"query": title, "type": "series"})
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

    async def search_series(self, title: str) -> MetadataResult:
        results = await self.search_candidates(title, limit=1)
        if not results:
            raise LookupError("tvdb search no results")
        return results[0]

    async def lookup_by_imdb_id(self, imdb_id: str) -> MetadataResult:
        body = await self._get_authed(f"/search/remoteid/{quote(imdb_id, safe='')}")
        data = body.get("data") if isinstance(body, dict) else None
        if not isinstance(data, list):
            raise LookupError("tvdb malformed response")
        for entry in data:
            series = entry.get("series") if isinstance(entry, dict) else None
            result = series_to_result(series)
            if result is not None:
                result.payload.setdefault("imdb_id", imdb_id)
                return result
        raise LookupError("tvdb remoteid miss")

    async def validate_key(self) -> None:
        """POST /v4/login. Returns None on success; raises LookupError on
        auth/transport failure, LookupTimeout on timeout."""
        await self._login()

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
            result.payload["imdb_id"] = imdb
        return result
