"""One TVDB v4 login shared by every TVDB client.

TVDB v4 authenticates via a handshake: `POST /login {"apikey": ...}` returns a
bearer token. `TvdbSession` holds that token for one API key: it logs in on
first use and again once the token is `TOKEN_TTL_S` old (an injected clock, not
TVDB's own expiry, drives the refresh), and on a 401 from an authed call it
logs in again once and retries that call once; a second 401 in a row raises
`LookupError` rather than looping.

`TvdbSessions` hands out the session for the current key. The title-search
client (`metadata.tvdb.TVDBClient`) and the episode-list provider
(`identity.episodes.providers.tvdb.TvdbEpisodes`) both take it from the one
instance built at startup, so they share a single login per key. Transport,
retries, status handling and JSON parsing live in the shared `ExternalHttp`;
the 401 is the one status handled here (403 is not an auth refresh and
propagates).

401 vs. 403 is told apart via `LookupError.status`, not the exception message.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from http import HTTPStatus
from typing import Any

from arm_backend.config import settings
from arm_backend.external_http import ExternalHttp, LookupError
from arm_backend.metadata.base import object_body

TOKEN_TTL_S = 23 * 3600


class TvdbSession:
    """The bearer token for one TVDB API key, plus the authed GET."""

    def __init__(self, service: ExternalHttp, api_key: str, *, clock: Callable[[], float] = time.monotonic) -> None:
        self._service = service
        self._api_key = api_key
        self._clock = clock
        self._token: str | None = None
        self._token_at = 0.0

    async def _login(self) -> str:
        body = await self._service.post_json(f"{settings.ARM_TVDB_BASE_URL}/login", json={"apikey": self._api_key})
        data = object_body(body, self._service.name).get("data")
        token = data.get("token") if isinstance(data, dict) else None
        if not isinstance(token, str) or not token:
            raise LookupError("tvdb login returned no token")
        self._token = token
        self._token_at = self._clock()
        return token

    async def _ensure_token(self) -> str:
        if self._token is None or self._clock() - self._token_at >= TOKEN_TTL_S:
            return await self._login()
        return self._token

    async def _get(self, url: str, params: dict[str, Any] | None, cache: bool, token: str) -> Any:
        return await self._service.get_json(
            url, params=params, headers={"Authorization": f"Bearer {token}"}, cache=cache
        )

    async def get_json(self, url: str, *, params: dict[str, Any] | None = None, cache: bool = False) -> Any:
        """GET `url` with the bearer token. One re-login on a 401; a second
        401 raises `LookupError(status=401)`."""
        token = await self._ensure_token()
        try:
            return await self._get(url, params, cache, token)
        except LookupError as e:
            if e.status != HTTPStatus.UNAUTHORIZED:
                raise
        token = await self._login()  # rejected token: one re-login
        try:
            return await self._get(url, params, cache, token)
        except LookupError as e:
            if e.status == HTTPStatus.UNAUTHORIZED:
                raise LookupError("tvdb auth failed after re-login", status=HTTPStatus.UNAUTHORIZED) from e
            raise


class TvdbSessions:
    """The TVDB session for the configured key: kept while the key is
    unchanged, replaced (the old one dropped) when it changes."""

    def __init__(self, service: ExternalHttp, *, clock: Callable[[], float] = time.monotonic) -> None:
        self._service = service
        self._clock = clock
        self._session: TvdbSession | None = None
        self._api_key: str | None = None

    def for_key(self, api_key: str) -> TvdbSession:
        """The session for `api_key`, surrounding whitespace ignored."""
        api_key = api_key.strip()
        if self._session is None or self._api_key != api_key:
            self._session = TvdbSession(self._service, api_key, clock=self._clock)
            self._api_key = api_key
        return self._session

    def for_optional_key(self, api_key: str | None) -> TvdbSession | None:
        """`for_key`, or None when no key is configured (None or blank)."""
        if not api_key or not api_key.strip():
            return None
        return self.for_key(api_key)
