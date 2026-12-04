"""ExternalHttp: a rate-limited, optionally cached, backoff-aware async HTTP
handler, one instance per external service.

Every client of an external service (metadata lookups, episode providers, the
ARM server) goes through its own `ExternalHttp` built from one of the
`SERVICE_POLICIES` below, and reports failures through one error family
(`LookupError` and its subclasses). State is per instance, never shared across
services.

Never logs headers, params or URLs with query strings: those may carry API keys.
"""

import asyncio
import copy
import logging
import random
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

import httpx

logger = logging.getLogger("arm_backend.external_http")


class LookupError(Exception):  # noqa: A001 - the shared error family keeps its established name
    """The service gave no usable answer: timeout, transport error, a bad
    status, an invalid body, or a pause after repeated failures.

    `status` carries the HTTP status code when this error came from a definite
    status-code response (401/403/another non-2xx/404); it stays `None` for
    timeouts, transport errors, invalid JSON, "backing off", and a retried 429
    where there is no single status to report. Callers that need to react to a
    specific status (TVDB re-logging in on a 401) check `.status` rather than
    pattern-matching the message."""

    def __init__(self, message: str, *, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class LookupTimeout(LookupError):
    """The service exceeded its per-call timeout budget."""


class LookupMiss(LookupError):
    """Definitive miss: 404, or another "no such record" response."""


class LookupBackingOff(LookupError):
    """The handler is paused after repeated failures; no request was sent."""

    def __init__(self, message: str, *, retry_in: float) -> None:
        super().__init__(message)
        self.retry_in = retry_in


@dataclass(frozen=True)
class ServicePolicy:
    name: str
    min_interval_s: float
    timeout_s: float = 8.0
    cache_ttl_s: float = 86400
    cache_max: int = 512


SERVICE_POLICIES: dict[str, ServicePolicy] = {
    "tmdb": ServicePolicy(name="tmdb", min_interval_s=0.05),
    "omdb": ServicePolicy(name="omdb", min_interval_s=0.1),
    "tvdb": ServicePolicy(name="tvdb", min_interval_s=0.1),
    "tvmaze": ServicePolicy(name="tvmaze", min_interval_s=0.5),
    "musicbrainz": ServicePolicy(name="musicbrainz", min_interval_s=1.0),
    "arm_server": ServicePolicy(name="arm_server", min_interval_s=0.1),
}

_DEFAULT_RETRY_AFTER = 5
_MAX_RETRY_AFTER = 30
_BACKOFF_AFTER = 3
_BACKOFF_S = 600.0


class ExternalHttp:
    """Per-service async HTTP handler: rate limit, opt-in TTL cache, 429
    retry-once, status-code error mapping, and consecutive-error backoff.

    An `asyncio.Lock` guards the rate-limit spacing wait and cache access only;
    the request itself runs outside it.
    """

    def __init__(
        self,
        http: httpx.AsyncClient,
        policy: ServicePolicy,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        rand: Callable[[], float] = random.random,
    ) -> None:
        self._http = http
        self._policy = policy
        self._clock = clock
        self._sleep = sleep
        self._rand = rand
        self._lock = asyncio.Lock()
        self._last_request_at: float | None = None
        self._cache: dict[str, tuple[float, Any]] = {}
        self._consecutive_errors = 0
        self._backing_off_since: float | None = None

    def retry_in(self) -> float:
        """Seconds until a paused handler sends again; 0.0 when not paused."""
        if self._backing_off_since is None:
            return 0.0
        return max(0.0, self._backing_off_since + _BACKOFF_S - self._clock())

    def backing_off(self) -> bool:
        return self.retry_in() > 0

    async def get_json(
        self,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        cache: bool = False,
        cache_key: str | None = None,
        follow_redirects: bool = False,
    ) -> Any:
        key = cache_key or self._make_cache_key(url, params)
        if cache:
            async with self._lock:
                cached = self._cache_get(key)
            if cached is not _MISSING:
                return cached
        result = await self._execute("GET", url, params=params, headers=headers, follow_redirects=follow_redirects)
        if cache:
            async with self._lock:
                self._cache_put(key, result)
        return result

    async def post_json(
        self,
        url: str,
        *,
        json: dict[str, Any],
        headers: dict[str, str] | None = None,
    ) -> Any:
        return await self._execute("POST", url, json=json, headers=headers)

    async def _execute(self, method: str, url: str, **kwargs: Any) -> Any:
        self._clear_expired_backoff()
        wait = self.retry_in()
        if wait > 0:
            raise LookupBackingOff(
                f"{self._policy.name} backing off, next try in {int(wait)} s",
                retry_in=wait,
            )
        await self._wait_for_rate_limit()
        return await self._request(method, url, **kwargs)

    def _clear_expired_backoff(self) -> None:
        # Once the pause has elapsed the next request starts from a clean
        # slate: the error streak resets too, so one new error does not trip
        # the pause again.
        if self._backing_off_since is not None and self.retry_in() == 0:
            self._backing_off_since = None
            self._consecutive_errors = 0

    async def _wait_for_rate_limit(self) -> None:
        async with self._lock:
            now = self._clock()
            if self._last_request_at is not None:
                remaining = self._policy.min_interval_s - (now - self._last_request_at)
                if remaining > 0:
                    await self._sleep(remaining)
            self._last_request_at = self._clock()

    async def _request(
        self,
        method: str,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        json: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        follow_redirects: bool = False,
    ) -> Any:
        response = await self._send(
            method, url, params=params, json=json, headers=headers, follow_redirects=follow_redirects
        )
        if response.status_code == 429:
            await self._sleep(_parse_retry_after(response.headers.get("Retry-After")))
            response = await self._send(
                method, url, params=params, json=json, headers=headers, follow_redirects=follow_redirects
            )
            if response.status_code == 429:
                self._record_error()
                raise LookupError(f"{self._policy.name} rate limited (429) twice")
        return self._handle_response(response)

    async def _send(
        self,
        method: str,
        url: str,
        *,
        params: dict[str, Any] | None,
        json: dict[str, Any] | None,
        headers: dict[str, str] | None,
        follow_redirects: bool,
    ) -> httpx.Response:
        name = self._policy.name
        try:
            response = await self._http.request(
                method,
                url,
                params=params,
                json=json,
                headers=headers,
                follow_redirects=follow_redirects,
                timeout=self._policy.timeout_s,
            )
        except httpx.TimeoutException as e:
            self._record_error()
            raise LookupTimeout(f"{name} timeout") from e
        except httpx.HTTPError as e:
            self._record_error()
            raise LookupError(f"{name} transport error: {e}") from e
        self._last_request_at = self._clock()
        return response

    def _handle_response(self, response: httpx.Response) -> Any:
        name = self._policy.name
        status = response.status_code
        if status == 404:
            self._record_success()
            raise LookupMiss(f"{name} not found", status=404)
        if status in (401, 403):
            logger.warning("auth_failed service=%s status=%d", name, status)
            self._record_error()
            raise LookupError(f"{name} auth failed", status=status)
        if status < 200 or status >= 300:
            self._record_error()
            raise LookupError(f"{name} status={status}", status=status)
        try:
            body = response.json()
        except ValueError as e:
            self._record_error()
            raise LookupError(f"{name} returned a non-JSON response") from e
        self._record_success()
        return body

    def _record_error(self) -> None:
        self._consecutive_errors += 1
        if self._consecutive_errors >= _BACKOFF_AFTER and self._backing_off_since is None:
            self._backing_off_since = self._clock()
            logger.warning("backing_off service=%s consecutive_errors=%d", self._policy.name, self._consecutive_errors)

    def _record_success(self) -> None:
        self._consecutive_errors = 0
        self._backing_off_since = None

    @staticmethod
    def _make_cache_key(url: str, params: dict[str, Any] | None) -> str:
        if not params:
            return url
        return url + "?" + "&".join(f"{k}={params[k]}" for k in sorted(params))

    def _cache_get(self, key: str) -> Any:
        entry = self._cache.get(key)
        if entry is None:
            return _MISSING
        stored_at, value = entry
        if self._clock() - stored_at >= self._policy.cache_ttl_s:
            del self._cache[key]
            return _MISSING
        # Deep-copy out: callers may mutate the returned JSON in place
        # (sort/pop/append); handing out the stored reference would corrupt the
        # cached value for every other caller for up to cache_ttl_s.
        return copy.deepcopy(value)

    def _cache_put(self, key: str, value: Any) -> None:
        # Drop any existing entry first so a re-put moves it to the end of the
        # dict: eviction (oldest-first) then reflects the latest write.
        self._cache.pop(key, None)
        # Deep-copy in so a caller mutating `value` afterwards cannot corrupt
        # what is cached.
        self._cache[key] = (self._clock(), copy.deepcopy(value))
        while len(self._cache) > self._policy.cache_max:
            del self._cache[next(iter(self._cache))]


class _Missing:
    """Sentinel distinct from a cached `None`/falsy JSON value."""


_MISSING = _Missing()


def _parse_retry_after(raw: str | None) -> float:
    if raw is None:
        return _DEFAULT_RETRY_AFTER
    try:
        value = int(raw)
    except ValueError:
        return _DEFAULT_RETRY_AFTER
    return max(0, min(value, _MAX_RETRY_AFTER))
