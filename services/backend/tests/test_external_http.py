"""ExternalHttp: rate limit, TTL cache, deadline-bounded retries, error mapping, backoff."""

import asyncio
import logging
import math

import httpx
import pytest
import respx

from arm_backend.external_http import (
    ExternalHttp,
    LookupBackingOff,
    LookupError,
    LookupMiss,
    LookupTimeout,
    BACKOFF_AFTER,
    BACKOFF_FIRST_S,
    BACKOFF_MAX_S,
    JITTER,
    MIN_ATTEMPT_S,
    RETRY_PAUSES_S,
    ServicePolicy,
    Admission,
    admission,
    call_deadline,
    capped_by_caller,
    next_skip,
    time_left,
    wait_estimate,
)

URL = "https://example.test/x"


class Clock:
    def __init__(self) -> None:
        self.t = 1000.0
        self.slept: list[float] = []

    def now(self) -> float:
        return self.t

    async def sleep(self, s: float) -> None:
        self.slept.append(s)
        self.t += s


class TickingClock(Clock):
    """Like a real monotonic clock: every read is a little later than the last."""

    def now(self) -> float:
        self.t += 0.001
        return self.t


def hang(c: Clock):
    """A send that hangs for its whole timeout window, then times out."""

    def side_effect(request):
        c.t += request.extensions["timeout"]["read"]
        raise httpx.ReadTimeout("slow")

    return side_effect


@pytest.fixture
async def http_client():
    async with httpx.AsyncClient(timeout=5.0) as client:
        yield client


def make(http_client, clock, rand=lambda: 0.5, **kw) -> ExternalHttp:
    kw.setdefault("min_interval_s", 0.5)
    return ExternalHttp(http_client, "tmdb", ServicePolicy(**kw), clock=clock.now, sleep=clock.sleep, rand=rand)


@respx.mock
async def test_second_call_is_cached(http_client) -> None:
    route = respx.get(URL).mock(return_value=httpx.Response(200, json={"a": 1}))
    c = Clock()
    s = make(http_client, c)
    assert await s.get_json(URL, cache=True) == {"a": 1}
    assert await s.get_json(URL, cache=True) == {"a": 1}
    assert route.call_count == 1


@respx.mock
async def test_cached_value_is_not_corrupted_by_caller_mutation(http_client) -> None:
    """A caller (provider/stage) mutating a returned payload in place must
    never corrupt the cached value for later callers — the cache must hand
    out (and store) independent copies, not shared references."""
    respx.get(URL).mock(return_value=httpx.Response(200, json={"a": [1, 2, 3]}))
    c = Clock()
    s = make(http_client, c)

    first = await s.get_json(URL, cache=True)
    first["a"].append(999)  # mutate the freshly fetched value in place
    first["b"] = "poison"

    second = await s.get_json(URL, cache=True)  # cache hit
    assert second == {"a": [1, 2, 3]}
    assert first is not second

    second["a"].append(-1)  # mutate a cache-hit value in place too
    third = await s.get_json(URL, cache=True)  # another cache hit
    assert third == {"a": [1, 2, 3]}
    assert second is not third


@respx.mock
async def test_cache_expires(http_client) -> None:
    route = respx.get(URL).mock(return_value=httpx.Response(200, json={"a": 1}))
    c = Clock()
    s = make(http_client, c, cache_ttl_s=10)
    await s.get_json(URL, cache=True)
    c.t += 11
    await s.get_json(URL, cache=True)
    assert route.call_count == 2


@respx.mock
async def test_rate_limit_waits_between_requests(http_client) -> None:
    respx.get(URL, params={"n": "1"}).mock(return_value=httpx.Response(200, json=1))
    respx.get(URL, params={"n": "2"}).mock(return_value=httpx.Response(200, json=2))
    c = Clock()
    s = make(http_client, c)
    await s.get_json(URL, params={"n": "1"})
    await s.get_json(URL, params={"n": "2"})
    assert c.slept and abs(sum(c.slept) - 0.5) < 1e-9


@respx.mock
async def test_404_is_miss_and_5xx_is_error(http_client) -> None:
    respx.get(URL + "/missing").mock(return_value=httpx.Response(404))
    respx.get(URL + "/broken").mock(return_value=httpx.Response(503))
    s = make(http_client, Clock())
    with pytest.raises(LookupMiss):
        await s.get_json(URL + "/missing")
    with pytest.raises(LookupError):
        await s.get_json(URL + "/broken")


@respx.mock
async def test_timeout_and_bad_json_are_errors(http_client) -> None:
    respx.get(URL + "/slow").mock(side_effect=httpx.ReadTimeout("slow"))
    respx.get(URL + "/html").mock(return_value=httpx.Response(200, text="<html>"))
    s = make(http_client, Clock())
    with pytest.raises(LookupError):
        await s.get_json(URL + "/slow")
    with pytest.raises(LookupError):
        await s.get_json(URL + "/html")


@respx.mock
async def test_post_json_success(http_client) -> None:
    respx.post(URL).mock(return_value=httpx.Response(200, json={"ok": True}))
    s = make(http_client, Clock())
    assert await s.post_json(URL, json={"q": "x"}) == {"ok": True}


@respx.mock
async def test_post_json_error_mapping(http_client) -> None:
    respx.post(URL + "/missing").mock(return_value=httpx.Response(404))
    respx.post(URL + "/broken").mock(return_value=httpx.Response(503))
    s = make(http_client, Clock())
    with pytest.raises(LookupMiss):
        await s.post_json(URL + "/missing", json={})
    with pytest.raises(LookupError):
        await s.post_json(URL + "/broken", json={})


@respx.mock
async def test_401_is_auth_error(http_client) -> None:
    respx.get(URL).mock(return_value=httpx.Response(401))
    s = make(http_client, Clock())
    with pytest.raises(LookupError, match="auth"):
        await s.get_json(URL)


@respx.mock
async def test_403_is_auth_error(http_client) -> None:
    respx.get(URL).mock(return_value=httpx.Response(403))
    s = make(http_client, Clock())
    with pytest.raises(LookupError, match="auth"):
        await s.get_json(URL)


@respx.mock
async def test_401_error_carries_status(http_client) -> None:
    """`.status` lets a caller (e.g. TVDB's re-login flow) distinguish a 401
    from a 403 — both raise the same "auth" message, so message-matching
    can't tell them apart."""
    respx.get(URL).mock(return_value=httpx.Response(401))
    s = make(http_client, Clock())
    with pytest.raises(LookupError) as exc_info:
        await s.get_json(URL)
    assert exc_info.value.status == 401


@respx.mock
async def test_5xx_error_carries_status(http_client) -> None:
    respx.get(URL).mock(return_value=httpx.Response(503))
    s = make(http_client, Clock())
    with pytest.raises(LookupError) as exc_info:
        await s.get_json(URL)
    assert exc_info.value.status == 503


@respx.mock
async def test_timeout_error_status_is_none(http_client) -> None:
    """No definite status to report for a timeout — `.status` stays None,
    not e.g. 0 or a made-up value."""
    respx.get(URL).mock(side_effect=httpx.ReadTimeout("slow"))
    s = make(http_client, Clock())
    with pytest.raises(LookupError) as exc_info:
        await s.get_json(URL)
    assert exc_info.value.status is None


@respx.mock
async def test_cache_evicts_oldest_beyond_cache_max(http_client) -> None:
    respx.get(URL + "/1").mock(return_value=httpx.Response(200, json=1))
    respx.get(URL + "/2").mock(return_value=httpx.Response(200, json=2))
    respx.get(URL + "/3").mock(return_value=httpx.Response(200, json=3))
    c = Clock()
    s = make(http_client, c, cache_max=2)
    await s.get_json(URL + "/1", cache=True)
    await s.get_json(URL + "/2", cache=True)
    await s.get_json(URL + "/3", cache=True)  # evicts URL + "/1"
    route1 = respx.get(URL + "/1").mock(return_value=httpx.Response(200, json="again"))
    # /1 was evicted, so this must be a fresh request (a still-cached value
    # would still be `1`, not the newly mocked "again").
    assert await s.get_json(URL + "/1", cache=True) == "again"
    assert route1.call_count == 2


@respx.mock
async def test_transport_error_is_lookup_error(http_client) -> None:
    respx.get(URL).mock(side_effect=httpx.ConnectError("refused"))
    s = make(http_client, Clock())
    with pytest.raises(LookupError):
        await s.get_json(URL)


@respx.mock
async def test_post_json_while_backing_off_raises_without_request(http_client) -> None:
    route = respx.get(URL).mock(return_value=httpx.Response(500))
    c = Clock()
    s = make(http_client, c)
    for _ in range(3):
        with pytest.raises(LookupError):
            await s.get_json(URL)
    assert s.backing_off()
    with pytest.raises(LookupBackingOff, match="backing off"):
        await s.post_json(URL, json={})
    assert route.call_count == 12


@respx.mock
async def test_lookup_miss_resets_error_counter(http_client) -> None:
    respx.get(URL + "/err").mock(return_value=httpx.Response(500))
    respx.get(URL + "/miss").mock(return_value=httpx.Response(404))
    c = Clock()
    s = make(http_client, c)
    with pytest.raises(LookupError):
        await s.get_json(URL + "/err")
    with pytest.raises(LookupError):
        await s.get_json(URL + "/err")
    with pytest.raises(LookupMiss):
        await s.get_json(URL + "/miss")
    with pytest.raises(LookupError):
        await s.get_json(URL + "/err")
    with pytest.raises(LookupError):
        await s.get_json(URL + "/err")
    # Only 4 consecutive errors total but a miss reset the streak after the
    # first 2, so backing_off should still be False (need 3 in a row).
    assert not s.backing_off()


@respx.mock
async def test_get_json_does_not_cache_unless_asked(http_client) -> None:
    route = respx.get(URL).mock(side_effect=[httpx.Response(200, json={"n": 1}), httpx.Response(200, json={"n": 2})])
    s = make(http_client, Clock())
    assert await s.get_json(URL) == {"n": 1}
    assert await s.get_json(URL) == {"n": 2}
    assert route.call_count == 2


@respx.mock
async def test_get_json_caches_when_asked(http_client) -> None:
    route = respx.get(URL).mock(return_value=httpx.Response(200, json={"n": 1}))
    s = make(http_client, Clock())
    await s.get_json(URL, cache=True)
    assert await s.get_json(URL, cache=True) == {"n": 1}
    assert route.call_count == 1


@respx.mock
async def test_miss_is_a_lookup_error_with_status_404(http_client) -> None:
    respx.get(URL).mock(return_value=httpx.Response(404))
    s = make(http_client, Clock())
    with pytest.raises(LookupMiss, match="tmdb not found") as exc:
        await s.get_json(URL)
    assert isinstance(exc.value, LookupError)
    assert exc.value.status == 404


@respx.mock
async def test_timeout_is_a_lookup_timeout(http_client) -> None:
    respx.get(URL).mock(side_effect=httpx.ReadTimeout("slow"))
    s = make(http_client, Clock())
    with pytest.raises(LookupTimeout, match="tmdb timeout"):
        await s.get_json(URL)


@respx.mock
async def test_error_messages_are_prefixed_with_the_service_name(http_client) -> None:
    respx.get(URL + "/auth").mock(return_value=httpx.Response(401))
    respx.get(URL + "/html").mock(return_value=httpx.Response(200, text="<html>"))
    s = make(http_client, Clock())
    with pytest.raises(LookupError, match="tmdb auth failed") as auth:
        await s.get_json(URL + "/auth")
    assert auth.value.status == 401
    with pytest.raises(LookupError, match="tmdb returned a non-JSON response"):
        await s.get_json(URL + "/html")


# --- deadline-bounded retries -------------------------------------------------
# min_interval_s=0 and rand=0.5 (zero jitter) keep `slept` to the retry pauses.


def quiet(http_client, c, **kw) -> ExternalHttp:
    return make(http_client, c, min_interval_s=0.0, **kw)


@respx.mock
async def test_503_retried_with_doubling_pauses_then_succeeds(http_client) -> None:
    route = respx.get(URL).mock(
        side_effect=[httpx.Response(503), httpx.Response(503), httpx.Response(200, json={"ok": 1})]
    )
    c = Clock()
    assert await quiet(http_client, c).get_json(URL) == {"ok": 1}
    assert c.slept == [0.5, 1.0]
    assert route.call_count == 3


@pytest.mark.parametrize("status", [500, 502, 503, 504, 429])
@respx.mock
async def test_each_retry_status_is_retried(http_client, status) -> None:
    route = respx.get(URL).mock(side_effect=[httpx.Response(status), httpx.Response(200, json=1)])
    assert await quiet(http_client, Clock()).get_json(URL) == 1
    assert route.call_count == 2


@respx.mock
async def test_timeout_is_not_retried(http_client) -> None:
    route = respx.get(URL).mock(side_effect=httpx.ReadTimeout("slow"))
    c = Clock()
    with pytest.raises(LookupTimeout):
        await quiet(http_client, c).get_json(URL)
    assert route.call_count == 1
    assert c.slept == []


@respx.mock
async def test_connect_error_is_retried(http_client) -> None:
    route = respx.get(URL).mock(side_effect=[httpx.ConnectError("refused"), httpx.Response(200, json=2)])
    assert await quiet(http_client, Clock()).get_json(URL) == 2
    assert route.call_count == 2


@pytest.mark.parametrize("status", [400, 404, 401])
@respx.mock
async def test_client_errors_are_not_retried(http_client, status) -> None:
    route = respx.get(URL).mock(return_value=httpx.Response(status))
    with pytest.raises(LookupError):
        await quiet(http_client, Clock()).get_json(URL)
    assert route.call_count == 1


@respx.mock
async def test_four_sends_max_then_last_real_error(http_client) -> None:
    route = respx.get(URL).mock(return_value=httpx.Response(503))
    c = Clock()
    with pytest.raises(LookupError, match="tmdb status=503") as exc:
        await quiet(http_client, c).get_json(URL)
    assert exc.value.status == 503
    assert route.call_count == 4
    assert c.slept == list(RETRY_PAUSES_S)


@respx.mock
async def test_transport_error_exhausts_retries_with_no_status(http_client) -> None:
    route = respx.get(URL).mock(side_effect=httpx.ConnectError("refused"))
    with pytest.raises(LookupError, match="tmdb transport error") as exc:
        await quiet(http_client, Clock()).get_json(URL)
    # The class name only: httpx exception text can carry the URL, and with it an API key.
    assert str(exc.value) == "tmdb transport error: ConnectError"
    assert exc.value.status is None
    assert route.call_count == 4


@pytest.mark.parametrize(("rand", "first"), [(1.0, 0.6), (0.0, 0.4)])
@respx.mock
async def test_jitter_spreads_pause(http_client, rand, first) -> None:
    respx.get(URL).mock(side_effect=[httpx.Response(503), httpx.Response(200, json=1)])
    c = Clock()
    await quiet(http_client, c, rand=lambda: rand).get_json(URL)
    assert c.slept == [pytest.approx(first)]
    assert JITTER == 0.2


@respx.mock
async def test_retry_that_does_not_fit_deadline_fails_with_real_status(http_client) -> None:
    c = Clock()

    def slow_503(request):
        c.t += 0.5
        return httpx.Response(503)

    route = respx.get(URL).mock(side_effect=slow_503)
    with call_deadline(1.0, c.now), pytest.raises(LookupError, match="tmdb status=503") as exc:
        await quiet(http_client, c).get_json(URL)
    assert exc.value.status == 503
    assert route.call_count == 1
    assert c.slept == []
    assert MIN_ATTEMPT_S == 0.5


@respx.mock
async def test_attempt_timeout_is_capped_by_time_left(http_client) -> None:
    route = respx.get(URL).mock(return_value=httpx.Response(200, json=1))
    c = Clock()
    with call_deadline(3.0, c.now):
        await quiet(http_client, c).get_json(URL)
    assert route.calls.last.request.extensions["timeout"]["read"] == 3.0


@respx.mock
async def test_attempt_timeout_is_policy_timeout_when_time_is_plentiful(http_client) -> None:
    route = respx.get(URL).mock(return_value=httpx.Response(200, json=1))
    with call_deadline(100.0, Clock().now):
        await quiet(http_client, Clock(), timeout_s=4.0).get_json(URL)
    assert route.calls.last.request.extensions["timeout"]["read"] == 4.0


@respx.mock
async def test_retry_after_used_when_longer_and_fits(http_client) -> None:
    respx.get(URL).mock(side_effect=[httpx.Response(503, headers={"Retry-After": "2"}), httpx.Response(200, json=1)])
    c = Clock()
    await quiet(http_client, c).get_json(URL)
    assert c.slept == [2.0]


@respx.mock
async def test_retry_after_shorter_than_backoff_is_ignored(http_client) -> None:
    respx.get(URL).mock(side_effect=[httpx.Response(503, headers={"Retry-After": "0.1"}), httpx.Response(200, json=1)])
    c = Clock()
    await quiet(http_client, c).get_json(URL)
    assert c.slept == [0.5]


@respx.mock
async def test_retry_after_too_long_ends_call_now(http_client) -> None:
    route = respx.get(URL).mock(return_value=httpx.Response(503, headers={"Retry-After": "30"}))
    c = Clock()
    with call_deadline(3.0, c.now), pytest.raises(LookupError, match="status=503"):
        await quiet(http_client, c).get_json(URL)
    assert route.call_count == 1
    assert c.slept == []


@pytest.mark.parametrize("raw", ["-5", "0", "nan", "inf", "1e309", "Wed, 21 Oct 2026 07:28:00 GMT", "", "abc"])
@respx.mock
async def test_garbage_retry_after_falls_back_to_backoff(http_client, raw) -> None:
    respx.get(URL).mock(side_effect=[httpx.Response(429, headers={"Retry-After": raw}), httpx.Response(200, json=1)])
    c = Clock()
    await quiet(http_client, c).get_json(URL)
    assert c.slept == [0.5]
    assert not math.isnan(c.t)


@respx.mock
async def test_missing_retry_after_falls_back_to_backoff(http_client) -> None:
    respx.get(URL).mock(side_effect=[httpx.Response(429), httpx.Response(200, json=1)])
    c = Clock()
    await quiet(http_client, c).get_json(URL)
    assert c.slept == [0.5]


@respx.mock
async def test_deadline_already_spent_sends_nothing(http_client) -> None:
    route = respx.get(URL).mock(return_value=httpx.Response(200, json=1))
    c = Clock()
    with call_deadline(1.0, c.now):
        c.t += 2.0
        with pytest.raises(LookupTimeout, match="tmdb no time left"):
            await quiet(http_client, c).get_json(URL)
    assert route.call_count == 0


def test_nested_deadline_takes_the_earlier() -> None:
    c = Clock()
    assert time_left(c.now) is None
    with call_deadline(25.0, c.now):
        assert time_left(c.now) == 25.0
        with call_deadline(8.0, c.now):
            assert time_left(c.now) == 8.0
            with call_deadline(30.0, c.now):
                assert time_left(c.now) == 8.0
            with call_deadline(2.0, c.now):
                assert time_left(c.now) == 2.0
            assert time_left(c.now) == 8.0
        assert time_left(c.now) == 25.0
    assert time_left(c.now) is None


def test_call_deadline_restores_after_an_exception() -> None:
    c = Clock()
    with pytest.raises(RuntimeError), call_deadline(5.0, c.now):
        raise RuntimeError
    assert time_left(c.now) is None


@respx.mock
async def test_default_deadline_is_policy_timeout_outside_call_deadline(http_client) -> None:
    respx.get(URL).mock(return_value=httpx.Response(503))
    c = Clock()
    s = quiet(http_client, c, timeout_s=1.2)
    with pytest.raises(LookupError, match="status=503"):
        await s.get_json(URL)
    # 0.5 pause fits (0.5 + 0.5 <= 1.2); the next 1.0 pause does not.
    assert c.slept == [0.5]


@respx.mock
async def test_cancel_mid_pause_releases_lock_and_counts_nothing(http_client) -> None:
    respx.get(URL).mock(side_effect=[httpx.Response(503), httpx.Response(200, json=1)])
    c = Clock()
    pausing = asyncio.Event()

    async def never(_s: float) -> None:
        pausing.set()
        await asyncio.Event().wait()

    s = quiet(http_client, c)
    s._streak = 2
    s._sleep = never
    task = asyncio.ensure_future(s.get_json(URL))
    await pausing.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert s._streak == 2
    s._sleep = c.sleep
    assert await s.get_json(URL) == 1
    assert not s.backing_off()


@respx.mock
async def test_cancel_during_rate_limit_wait_releases_lock(http_client) -> None:
    respx.get(URL).mock(return_value=httpx.Response(200, json=1))
    c = Clock()
    waiting = asyncio.Event()
    s = make(http_client, c)
    await s.get_json(URL)

    async def never(_s: float) -> None:
        waiting.set()
        await asyncio.Event().wait()

    s._sleep = never
    task = asyncio.ensure_future(s.get_json(URL))
    await waiting.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not s._lock.locked()
    assert s._streak == 0


@respx.mock
async def test_retried_call_counts_once_toward_the_error_streak(http_client) -> None:
    respx.get(URL).mock(return_value=httpx.Response(503))
    s = quiet(http_client, Clock())
    for _ in range(2):
        with pytest.raises(LookupError):
            await s.get_json(URL)
    assert s._streak == 2
    assert not s.backing_off()


@respx.mock
async def test_each_retry_logged_without_params(http_client, caplog) -> None:
    respx.get(URL, params={"apikey": "SECRET"}).mock(
        side_effect=[httpx.Response(503), httpx.ConnectError("boom"), httpx.Response(200, json=1)]
    )
    with caplog.at_level(logging.INFO, logger="arm_backend.external_http"):
        await quiet(http_client, Clock()).get_json(URL, params={"apikey": "SECRET"})
    text = caplog.text
    assert "provider=tmdb attempt=1/4 status=503 pause=0.5" in text
    assert "provider=tmdb attempt=2/4 error=transport pause=1.0" in text
    assert "apikey" not in text
    assert "SECRET" not in text


@respx.mock
async def test_spent_deadline_records_no_outcome_and_skips_the_rate_limit(http_client) -> None:
    c = Clock()
    s = make(http_client, c)
    s._streak = 2
    s._last_request_at = 5.0
    with call_deadline(1.0, c.now):
        c.t += 2.0
        with pytest.raises(LookupTimeout, match="no time left"):
            await s.get_json(URL)
    assert s._streak == 2
    assert s._last_request_at == 5.0
    assert c.slept == []


@respx.mock
async def test_deadline_spent_during_rate_limit_wait_records_no_outcome(http_client) -> None:
    respx.get(URL).mock(return_value=httpx.Response(200, json=1))
    c = Clock()
    s = make(http_client, c, min_interval_s=5.0)
    await s.get_json(URL)
    s._streak = 2
    with call_deadline(1.0, c.now), pytest.raises(LookupTimeout, match="no time left"):
        await s.get_json(URL)  # the 5 s spacing wait outlasts the 1 s budget
    assert s._streak == 2


@respx.mock
async def test_timeout_capped_by_the_deadline_records_no_outcome(http_client) -> None:
    route = respx.get(URL)
    c = TickingClock()
    route.mock(side_effect=hang(c))
    s = quiet(http_client, c)
    s._streak = 2
    with call_deadline(3.0, c.now), pytest.raises(LookupTimeout, match="tmdb timeout"):
        await s.get_json(URL)
    assert route.call_count == 1
    assert s._streak == 2


@respx.mock
async def test_full_window_timeout_counts_toward_the_streak(http_client) -> None:
    # The clock moves between working out the deadline and the send, so the
    # send's window is a hair under timeout_s: still the provider's timeout.
    route = respx.get(URL)
    c = TickingClock()
    route.mock(side_effect=hang(c))
    s = quiet(http_client, c)
    s._streak = 1
    with pytest.raises(LookupTimeout, match="tmdb timeout"):
        await s.get_json(URL)
    assert route.calls.last.request.extensions["timeout"]["read"] < 8.0
    assert s._streak == 2


@respx.mock
async def test_full_window_timeout_inside_a_generous_deadline_counts(http_client) -> None:
    route = respx.get(URL)
    c = TickingClock()
    route.mock(side_effect=hang(c))
    s = quiet(http_client, c)
    s._streak = 1
    with call_deadline(25.0, c.now), pytest.raises(LookupTimeout, match="tmdb timeout"):
        await s.get_json(URL)
    assert s._streak == 2


@respx.mock
async def test_three_hung_calls_start_a_skip(http_client) -> None:
    route = respx.get(URL)
    c = TickingClock()
    route.mock(side_effect=hang(c))
    s = quiet(http_client, c)
    for _ in range(BACKOFF_AFTER):
        with pytest.raises(LookupTimeout):
            await s.get_json(URL)
    assert s.backing_off()
    with pytest.raises(LookupBackingOff):
        await s.get_json(URL)
    assert route.call_count == BACKOFF_AFTER


@respx.mock
async def test_timeout_after_a_provider_fault_counts_even_when_capped(http_client) -> None:
    route = respx.get(URL)
    c = TickingClock()
    timed_out = hang(c)
    route.mock(side_effect=[httpx.Response(503), timed_out])
    s = quiet(http_client, c)
    s._streak = 1
    with call_deadline(3.0, c.now), pytest.raises(LookupTimeout, match="tmdb timeout"):
        await s.get_json(URL)
    assert route.call_count == 2
    assert s._streak == 2


@respx.mock
async def test_budget_spent_after_a_transport_error_counts(http_client) -> None:
    route = respx.get(URL).mock(side_effect=[httpx.ConnectError("refused"), httpx.Response(200, json=1)])
    c = Clock()
    s = make(http_client, c, min_interval_s=5.0)
    s._streak = 1
    with call_deadline(3.0, c.now), pytest.raises(LookupTimeout, match="no time left"):
        await s.get_json(URL)  # the 0.5 s pause fits; the 5 s spacing wait then spends the budget
    assert route.call_count == 1
    assert s._streak == 2


@pytest.mark.parametrize(
    ("enclosing_left", "capped"),
    [
        (None, False),
        (25.0, False),
        (8.0 - MIN_ATTEMPT_S, False),
        (8.0 - MIN_ATTEMPT_S - 0.001, True),
        (3.0, True),
    ],
)
def test_capped_by_caller(enclosing_left, capped) -> None:
    assert capped_by_caller(enclosing_left, 8.0) is capped


@respx.mock
async def test_decoding_error_is_sent_once_and_not_retried(http_client) -> None:
    route = respx.get(URL).mock(side_effect=httpx.DecodingError("bad gzip"))
    c = Clock()
    with pytest.raises(LookupError, match="tmdb transport error") as exc:
        await quiet(http_client, c).get_json(URL)
    assert str(exc.value) == "tmdb transport error: DecodingError"
    assert exc.value.status is None
    assert route.call_count == 1
    assert c.slept == []


# --- short exponential provider backoff ---------------------------------------


async def trip(s: ExternalHttp) -> None:
    for _ in range(BACKOFF_AFTER):
        with pytest.raises(LookupError):
            await s.get_json(URL)


@respx.mock
async def test_three_failed_calls_start_a_5s_skip(http_client) -> None:
    route = respx.get(URL).mock(return_value=httpx.Response(503))
    s = quiet(http_client, Clock())
    for _ in range(2):
        with pytest.raises(LookupError):
            await s.get_json(URL)
    assert not s.backing_off()
    with pytest.raises(LookupError):
        await s.get_json(URL)
    assert s.backing_off()
    assert s.retry_in() == 5.0
    assert route.call_count == 12


@respx.mock
async def test_timeouts_and_bad_bodies_count_as_failures(http_client) -> None:
    respx.get(URL + "/slow").mock(side_effect=httpx.ReadTimeout("slow"))
    respx.get(URL + "/html").mock(return_value=httpx.Response(200, text="<html>"))
    s = quiet(http_client, Clock())
    with pytest.raises(LookupError):
        await s.get_json(URL + "/slow")
    with pytest.raises(LookupError):
        await s.get_json(URL + "/html")
    assert not s.backing_off()
    with pytest.raises(LookupError):
        await s.get_json(URL + "/slow")
    assert s.backing_off()


@respx.mock
async def test_miss_resets_streak_and_ends_backoff(http_client) -> None:
    respx.get(URL + "/err").mock(return_value=httpx.Response(500))
    respx.get(URL + "/miss").mock(return_value=httpx.Response(404))
    c = Clock()
    s = quiet(http_client, c)
    for _ in range(2):
        with pytest.raises(LookupError):
            await s.get_json(URL + "/err")
    with pytest.raises(LookupMiss):
        await s.get_json(URL + "/miss")
    for _ in range(2):
        with pytest.raises(LookupError):
            await s.get_json(URL + "/err")
    assert not s.backing_off()  # the miss reset the streak
    with pytest.raises(LookupError):
        await s.get_json(URL + "/err")
    assert s.backing_off()
    c.t += 5.0
    with pytest.raises(LookupMiss):
        await s.get_json(URL + "/miss")  # the probe gets a miss: healthy
    assert s._skip_until is None
    assert s._streak == 0


@respx.mock
async def test_skipped_call_raises_backing_off_without_sending(http_client) -> None:
    route = respx.get(URL).mock(return_value=httpx.Response(503))
    c = Clock()
    s = quiet(http_client, c)
    await trip(s)
    sent = route.call_count
    c.t += 1.5
    with pytest.raises(LookupBackingOff, match="tmdb backing off, next try in 4 s") as exc:
        await s.get_json(URL)
    assert exc.value.retry_in == 3.5
    with pytest.raises(LookupBackingOff, match="backing off"):
        await s.post_json(URL, json={})
    assert route.call_count == sent
    assert s.backing_off_detail() == "tmdb backing off, next try in 4 s"


@respx.mock
async def test_probe_is_one_send_without_retries(http_client) -> None:
    route = respx.get(URL).mock(return_value=httpx.Response(503))
    c = Clock()
    s = quiet(http_client, c)
    await trip(s)
    sent = route.call_count
    c.t += 5.0
    assert not s.backing_off()
    with pytest.raises(LookupError, match="status=503"):
        await s.get_json(URL)
    assert route.call_count == sent + 1
    assert s.retry_in() == 10.0
    assert not s._probing


@respx.mock
async def test_skip_doubles_to_60_ceiling(http_client) -> None:
    respx.get(URL).mock(return_value=httpx.Response(503))
    c = Clock()
    s = quiet(http_client, c)
    await trip(s)
    skips = [s.retry_in()]
    for _ in range(5):
        c.t += s.retry_in()
        with pytest.raises(LookupError):
            await s.get_json(URL)
        skips.append(s.retry_in())
    assert skips == [5.0, 10.0, 20.0, 40.0, BACKOFF_MAX_S, BACKOFF_MAX_S]


@respx.mock
async def test_successful_probe_resets_at_once(http_client) -> None:
    route = respx.get(URL).mock(
        side_effect=[httpx.Response(503)] * 12 + [httpx.Response(200, json=1)] + [httpx.Response(503)] * 4
    )
    c = Clock()
    s = quiet(http_client, c)
    await trip(s)
    c.t += 5.0
    assert await s.get_json(URL) == 1
    assert not s.backing_off()
    assert s._streak == 0
    with pytest.raises(LookupError):
        await s.get_json(URL)
    assert route.call_count == 17  # the next call got its full four sends
    assert not s.backing_off()


@respx.mock
async def test_only_one_probe_when_several_callers_arrive(http_client) -> None:
    release = asyncio.Event()
    entered = asyncio.Event()
    respx.get(URL).mock(return_value=httpx.Response(503))
    c = Clock()
    s = quiet(http_client, c)
    await trip(s)
    c.t += 5.0
    sends = 0
    real = s._send_once

    async def slow_send(*a, **kw):
        nonlocal sends
        sends += 1
        entered.set()
        await release.wait()
        return await real(*a, **kw)

    s._send_once = slow_send
    probe = asyncio.ensure_future(s.get_json(URL))
    await entered.wait()
    for _ in range(2):
        with pytest.raises(LookupBackingOff) as exc:
            await s.get_json(URL)
        assert exc.value.retry_in == 5.0  # outcome unknown: the current skip
        assert s.backing_off()
        assert s.retry_in() == 5.0
    release.set()
    with pytest.raises(LookupError, match="status=503"):
        await probe
    assert sends == 1
    assert s.retry_in() == 10.0


@respx.mock
async def test_in_flight_call_failure_does_not_double_the_skip(http_client) -> None:
    respx.get(URL).mock(return_value=httpx.Response(503))
    s = quiet(http_client, Clock())
    await trip(s)
    # A call admitted before the trip fails afterwards: it only adds to the streak.
    s._record_failure(False)
    assert s.retry_in() == 5.0
    assert s._streak == 4


@respx.mock
async def test_probe_that_spends_its_budget_records_nothing_and_frees_the_slot(http_client) -> None:
    route = respx.get(URL).mock(side_effect=httpx.ReadTimeout("slow"))
    c = Clock()
    s = quiet(http_client, c)
    s._streak = BACKOFF_AFTER
    s._skip_until = c.t - 1
    s._skip_s = 5.0
    with call_deadline(3.0, c.now), pytest.raises(LookupTimeout):
        await s.get_json(URL)
    assert route.call_count == 1
    assert not s._probing
    assert (s._streak, s._skip_s) == (BACKOFF_AFTER, 5.0)
    respx.get(URL).mock(return_value=httpx.Response(200, json=1))
    assert await s.get_json(URL) == 1  # the next caller probes
    assert not s.backing_off()


@respx.mock
async def test_cancelled_probe_records_nothing_and_frees_the_slot(http_client) -> None:
    respx.get(URL).mock(return_value=httpx.Response(200, json=1))
    c = Clock()
    s = make(http_client, c)
    s._streak = BACKOFF_AFTER
    s._skip_until = c.t - 1
    s._skip_s = 5.0
    waiting = asyncio.Event()

    async def never(_s: float) -> None:
        waiting.set()
        await asyncio.Event().wait()

    s._last_request_at = c.t
    s._sleep = never
    task = asyncio.ensure_future(s.get_json(URL))
    await waiting.wait()
    assert s._probing
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not s._probing
    assert (s._streak, s._skip_s) == (BACKOFF_AFTER, 5.0)


@respx.mock
async def test_backing_off_has_no_side_effects(http_client) -> None:
    respx.get(URL).mock(return_value=httpx.Response(503))
    c = Clock()
    s = quiet(http_client, c)
    await trip(s)
    c.t += 6.0
    before = (s._streak, s._skip_until, s._skip_s, s._down_since, s._probing)
    for _ in range(3):
        assert not s.backing_off()
        assert s.retry_in() == 0.0
        s.backing_off_detail()
    assert (s._streak, s._skip_until, s._skip_s, s._down_since, s._probing) == before


@respx.mock
async def test_backoff_logging(http_client, caplog) -> None:
    respx.get(URL).mock(side_effect=[httpx.Response(503)] * 13 + [httpx.Response(200, json=1)])
    c = Clock()
    s = quiet(http_client, c)
    with caplog.at_level(logging.DEBUG, logger="arm_backend.external_http"):
        await trip(s)
        c.t += 2.0
        with pytest.raises(LookupBackingOff):
            await s.get_json(URL)
        refused = [r for r in caplog.records if "refused" in r.getMessage()]
        c.t += 3.0
        with pytest.raises(LookupError):
            await s.get_json(URL)
        c.t += 10.0
        assert await s.get_json(URL) == 1
    warnings = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert warnings == [
        "provider=tmdb backing off streak=3 next_probe_in=5",
        "provider=tmdb backing off streak=4 next_probe_in=10",
    ]
    assert [r.levelno for r in refused] == [logging.DEBUG]
    infos = [r.getMessage() for r in caplog.records if r.levelno == logging.INFO and "recovered" in r.getMessage()]
    assert len(infos) == 1 and infos[0].startswith("provider=tmdb recovered after ")
    assert "recovered after 15 s" in infos[0]


@pytest.mark.parametrize(
    ("skip_until", "skip_s", "probing", "now", "wait"),
    [
        (None, 0.0, False, 10.0, 0.0),
        (20.0, 5.0, False, 12.0, 8.0),
        (20.0, 5.0, True, 12.0, 8.0),
        (20.0, 5.0, False, 20.0, 0.0),
        (20.0, 5.0, True, 25.0, 5.0),
    ],
)
def test_wait_estimate(skip_until, skip_s, probing, now, wait) -> None:
    assert wait_estimate(skip_until, skip_s, probing, now) == wait


def test_next_skip_doubles_to_the_ceiling() -> None:
    assert next_skip(None) == BACKOFF_FIRST_S
    assert next_skip(5.0) == 10.0
    assert next_skip(40.0) == BACKOFF_MAX_S
    assert next_skip(BACKOFF_MAX_S) == BACKOFF_MAX_S


@pytest.mark.parametrize(
    ("skip_until", "probing", "now", "verdict"),
    [
        (None, False, 10.0, Admission.SEND),
        (20.0, False, 10.0, Admission.REFUSE),
        (20.0, False, 20.0, Admission.PROBE),
        (20.0, True, 25.0, Admission.REFUSE),
    ],
)
def test_admission(skip_until, probing, now, verdict) -> None:
    assert admission(skip_until, probing, now) is verdict


def test_build_service_http_one_handler_per_service() -> None:
    from arm_backend.metadata.providers.registry import build_service_http, specs

    services = build_service_http(httpx.AsyncClient())
    calling = [s for s in specs() if s.service is not None]
    assert set(services) == {s.service for s in calling} and len(calling) < len(specs())
    assert len({id(h) for h in services.values()}) == len(calling)
    assert all(services[s.service]._policy is s.http_policy for s in calling)
