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
import math
import random
import time
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from enum import StrEnum
from http import HTTPStatus
from typing import Any

import httpx
from arm_common import ExternalService

logger = logging.getLogger("arm_backend.external_http")


class LookupError(Exception):  # noqa: A001 - the shared error family keeps its established name
    """The service gave no usable answer: timeout, transport error, a bad
    status, an invalid body, or a pause after repeated failures.

    `status` carries the HTTP status code when this error came from a definite
    status-code response (401/403/another non-2xx/404); it stays `None` for
    timeouts, transport errors, invalid JSON and "backing off". Callers that need to react to a
    specific status (TVDB re-logging in on a 401) check `.status` rather than
    pattern-matching the message."""

    def __init__(self, message: str, *, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class LookupTimeout(LookupError):
    """The service exceeded its per-call timeout budget."""


class _BudgetSpent(LookupTimeout):
    """The caller's deadline ran out before or during a send. Raised as a
    `LookupTimeout`. It records no outcome (the provider is not at fault)
    unless an earlier send of the same call hit a provider fault
    (`after_fault`)."""

    after_fault = False


class LookupMiss(LookupError):
    """Definitive miss: 404, or another "no such record" response."""


class LookupBackingOff(LookupError):
    """The handler is paused after repeated failures; no request was sent."""

    def __init__(self, message: str, *, retry_in: float) -> None:
        super().__init__(message)
        self.retry_in = retry_in


# One external call may take this long unless a service policy says otherwise;
# the metadata dispatcher bounds its provider calls with the same number.
DEFAULT_TIMEOUT_S = 8.0


@dataclass(frozen=True)
class ServicePolicy:
    min_interval_s: float
    timeout_s: float = DEFAULT_TIMEOUT_S
    cache_ttl_s: float = 86400
    cache_max: int = 512


SERVICE_POLICIES: dict[ExternalService, ServicePolicy] = {
    ExternalService.TMDB: ServicePolicy(min_interval_s=0.05),
    ExternalService.OMDB: ServicePolicy(min_interval_s=0.1),
    ExternalService.TVDB: ServicePolicy(min_interval_s=0.1),
    ExternalService.TVMAZE: ServicePolicy(min_interval_s=0.5),
    ExternalService.MUSICBRAINZ: ServicePolicy(min_interval_s=1.0),
    ExternalService.ARM_SERVER: ServicePolicy(min_interval_s=0.1),
}

RETRY_STATUSES = frozenset(
    {
        HTTPStatus.INTERNAL_SERVER_ERROR,
        HTTPStatus.BAD_GATEWAY,
        HTTPStatus.SERVICE_UNAVAILABLE,
        HTTPStatus.GATEWAY_TIMEOUT,
        HTTPStatus.TOO_MANY_REQUESTS,
    }
)
AUTH_STATUSES = frozenset({HTTPStatus.UNAUTHORIZED, HTTPStatus.FORBIDDEN})
RETRY_PAUSES_S = (0.5, 1.0, 2.0)
MAX_SENDS = len(RETRY_PAUSES_S) + 1
JITTER = 0.2
MIN_ATTEMPT_S = 0.5
BACKOFF_AFTER = 3
BACKOFF_FIRST_S = 5.0
BACKOFF_MAX_S = 60.0


def next_skip(current_skip_s: float | None) -> float:
    """The next skip length: the first one, then doubling up to the ceiling."""
    if current_skip_s is None:
        return BACKOFF_FIRST_S
    return min(current_skip_s * 2, BACKOFF_MAX_S)


def capped_by_caller(enclosing_left: float | None, timeout_s: float) -> bool:
    """Whether a send timeout was the caller's doing: an enclosing
    `call_deadline` left less than a full attempt window at the send. A timeout
    with the full window (or outside any `call_deadline`) is the provider's."""
    return enclosing_left is not None and enclosing_left < timeout_s - MIN_ATTEMPT_S


def wait_estimate(skip_until: float | None, skip_s: float, probing: bool, now: float) -> float:
    """Seconds a caller should wait before trying again; 0.0 when a call would
    go out now. While the probe is out its outcome is unknown, so the estimate
    is the current skip."""
    if skip_until is None:
        return 0.0
    left = skip_until - now
    if left > 0:
        return left
    return skip_s if probing else 0.0


class Admission(StrEnum):
    """Whether a call may go out."""

    SEND = "send"  # healthy
    PROBE = "probe"  # the skip is over; this call is the single probe
    REFUSE = "refuse"  # still skipping, or the probe is already out


def admission(skip_until: float | None, probing: bool, now: float) -> Admission:
    """The `Admission` for a call made at `now`."""
    if skip_until is None:
        return Admission.SEND
    if now < skip_until or probing:
        return Admission.REFUSE
    return Admission.PROBE


class ExternalHttp:
    """Per-service async HTTP handler: rate limit, opt-in TTL cache,
    deadline-bounded retries, status-code error mapping, and short exponential provider backoff.

    An `asyncio.Lock` guards the rate-limit spacing wait and cache access only;
    the request itself runs outside it.
    """

    def __init__(
        self,
        http: httpx.AsyncClient,
        name: ExternalService,
        policy: ServicePolicy,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        rand: Callable[[], float] = random.random,
    ) -> None:
        self._http = http
        self.name = name
        self._policy = policy
        self._clock = clock
        self._sleep = sleep
        self._rand = rand
        self._lock = asyncio.Lock()
        self._last_request_at: float | None = None
        self._cache: dict[str, tuple[float, Any]] = {}
        self._streak = 0
        self._skip_until: float | None = None
        self._skip_s = 0.0
        self._down_since: float | None = None
        self._probing = False

    def retry_in(self) -> float:
        """Seconds until a call would go out again; 0.0 when one would go out
        now. No side effects."""
        return wait_estimate(self._skip_until, self._skip_s, self._probing, self._clock())

    def backing_off(self) -> bool:
        """True whenever a call would be refused: skipping, or the probe is out."""
        return self.retry_in() > 0

    def backing_off_detail(self) -> str:
        return _backing_off_message(self.name, self.retry_in())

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
        probe = self._admit()
        # One call-level outcome for the failure streak, however many sends the
        # retries took. A cancellation is not an outcome and counts nothing.
        try:
            body = await self._send_with_retries(method, url, max_sends=1 if probe else MAX_SENDS, **kwargs)
        except LookupMiss:
            self._record_healthy()
            raise
        except _BudgetSpent as e:
            # The caller's deadline ran out: no outcome, unless the provider
            # had already failed a send of this call.
            if e.after_fault:
                self._record_failure(probe)
            raise
        except LookupError:
            self._record_failure(probe)
            raise
        else:
            self._record_healthy()
            return body
        finally:
            if probe:
                self._probing = False

    def _admit(self) -> bool:
        """Raise `LookupBackingOff` for a refused call; True when this call is the probe."""
        verdict = admission(self._skip_until, self._probing, self._clock())
        if verdict is Admission.REFUSE:
            wait = self.retry_in()
            logger.debug("provider=%s call refused next_probe_in=%.1f", self.name, wait)
            raise LookupBackingOff(_backing_off_message(self.name, wait), retry_in=wait)
        if verdict is Admission.PROBE:
            self._probing = True
        return verdict is Admission.PROBE

    async def _wait_for_rate_limit(self) -> None:
        async with self._lock:
            now = self._clock()
            if self._last_request_at is not None:
                remaining = self._policy.min_interval_s - (now - self._last_request_at)
                if remaining > 0:
                    await self._sleep(remaining)
            self._last_request_at = self._clock()

    def _call_deadline(self) -> float:
        left = time_left(self._clock)
        return self._clock() + (self._policy.timeout_s if left is None else left)

    def _time_left_or_raise(self, deadline: float) -> float:
        left = deadline - self._clock()
        if left <= 0:
            raise _BudgetSpent(f"{self.name} no time left")
        return left

    async def _send_with_retries(self, method: str, url: str, *, max_sends: int = MAX_SENDS, **kwargs: Any) -> Any:
        deadline = self._call_deadline()
        attempt = 0
        while True:
            attempt += 1
            try:
                response, failure = await self._attempt(method, url, deadline, **kwargs)
            except _BudgetSpent as e:
                # Only a retryable provider fault leads to a second attempt.
                e.after_fault = attempt > 1
                raise
            if failure is None:
                return self._parse_response(response)
            if attempt == max_sends:
                raise failure
            pause = self._retry_pause(response, attempt)
            if not self._fits(pause, deadline):
                raise failure
            logger.info(
                "retry provider=%s attempt=%d/%d %s pause=%.1f",
                self.name,
                attempt,
                MAX_SENDS,
                _failure_label(failure),
                pause,
            )
            await self._sleep(pause)

    async def _attempt(
        self, method: str, url: str, deadline: float, **kwargs: Any
    ) -> tuple[httpx.Response | None, LookupError | None]:
        self._time_left_or_raise(deadline)
        await self._wait_for_rate_limit()
        left = self._time_left_or_raise(deadline)
        capped = capped_by_caller(time_left(self._clock), self._policy.timeout_s)
        return await self._send_once(method, url, timeout=min(self._policy.timeout_s, left), capped=capped, **kwargs)

    async def _send_once(
        self,
        method: str,
        url: str,
        *,
        timeout: float,
        capped: bool,
        params: dict[str, Any] | None = None,
        json: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        follow_redirects: bool = False,
    ) -> tuple[httpx.Response | None, LookupError | None]:
        """One send. Returns (response, None) when the response is final,
        (response or None, failure) when the failure is retryable; a timeout
        raises (never retried). `capped`: the caller's deadline cut this
        send's window short, so a timeout is not the provider's fault."""
        name = self.name
        try:
            response = await self._http.request(
                method,
                url,
                params=params,
                json=json,
                headers=headers,
                follow_redirects=follow_redirects,
                timeout=timeout,
            )
        except httpx.TimeoutException as e:
            if capped:
                raise _BudgetSpent(f"{name} timeout") from e
            raise LookupTimeout(f"{name} timeout") from e
        except httpx.TransportError as e:
            return None, LookupError(f"{name} transport error: {type(e).__name__}")
        except httpx.HTTPError as e:
            # A bad body, too many redirects, an unsupported protocol: a retry
            # would get the same answer.
            raise LookupError(f"{name} transport error: {type(e).__name__}") from e
        self._last_request_at = self._clock()
        if response.status_code in RETRY_STATUSES:
            status = response.status_code
            return response, LookupError(f"{name} status={status}", status=status)
        return response, None

    def _retry_pause(self, response: httpx.Response | None, attempt: int) -> float:
        spread = 1 + (self._rand() * 2 - 1) * JITTER
        pause = RETRY_PAUSES_S[attempt - 1] * spread
        advised = _retry_after(response)
        return pause if advised is None else max(pause, advised)

    def _fits(self, pause: float, deadline: float) -> bool:
        return self._clock() + pause + MIN_ATTEMPT_S <= deadline

    def _parse_response(self, response: httpx.Response | None) -> Any:
        assert response is not None
        name = self.name
        status = response.status_code
        if status == HTTPStatus.NOT_FOUND:
            raise LookupMiss(f"{name} not found", status=HTTPStatus.NOT_FOUND)
        if status in AUTH_STATUSES:
            logger.warning("auth_failed provider=%s status=%d", name, status)
            raise LookupError(f"{name} auth failed", status=status)
        if status < 200 or status >= 300:
            raise LookupError(f"{name} status={status}", status=status)
        try:
            return response.json()
        except ValueError as e:
            raise LookupError(f"{name} returned a non-JSON response") from e

    def _record_failure(self, probe: bool) -> None:
        self._streak += 1
        # A call that was already in flight when another tripped the backoff
        # finishes on its own; only a probe moves the skip on.
        if self._streak < BACKOFF_AFTER or (self._skip_until is not None and not probe):
            return
        now = self._clock()
        self._skip_s = next_skip(self._skip_s or None)
        self._skip_until = now + self._skip_s
        if self._down_since is None:
            self._down_since = now
        logger.warning("provider=%s backing off streak=%d next_probe_in=%g", self.name, self._streak, self._skip_s)

    def _record_healthy(self) -> None:
        if self._down_since is not None:
            logger.info("provider=%s recovered after %.0f s", self.name, self._clock() - self._down_since)
        self._streak = 0
        self._skip_until = None
        self._skip_s = 0.0
        self._down_since = None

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


def build_service_http(http: httpx.AsyncClient) -> dict[ExternalService, ExternalHttp]:
    """One handler per service, all sharing `http`. Built once at startup: the
    rate limit, cache and backoff state of a service must be one object."""
    return {name: ExternalHttp(http, name, policy) for name, policy in SERVICE_POLICIES.items()}


class _Missing:
    """Sentinel distinct from a cached `None`/falsy JSON value."""


_MISSING = _Missing()


def _retry_after(response: httpx.Response | None) -> float | None:
    """Retry-After in seconds when it is a finite, positive number; else None."""
    if response is None:
        return None
    try:
        value = float(response.headers.get("Retry-After", ""))
    except ValueError:
        return None
    return value if math.isfinite(value) and value > 0 else None


def _backing_off_message(name: ExternalService, wait: float) -> str:
    return f"{name} backing off, next try in {math.ceil(wait)} s"


def _failure_label(failure: LookupError) -> str:
    return f"status={failure.status}" if failure.status is not None else "error=transport"


_call_deadline_var: ContextVar[float | None] = ContextVar("external_http_call_deadline", default=None)


@contextmanager
def call_deadline(seconds: float, clock: Callable[[], float] = time.monotonic) -> Iterator[None]:
    """Bound every external call made inside the block to `seconds` from now
    (never later than an enclosing deadline)."""
    deadline = clock() + seconds
    existing = _call_deadline_var.get()
    token = _call_deadline_var.set(deadline if existing is None else min(existing, deadline))
    try:
        yield
    finally:
        _call_deadline_var.reset(token)


def time_left(clock: Callable[[], float] = time.monotonic) -> float | None:
    """Seconds left on the enclosing `call_deadline`, or None outside one."""
    deadline = _call_deadline_var.get()
    return None if deadline is None else deadline - clock()
