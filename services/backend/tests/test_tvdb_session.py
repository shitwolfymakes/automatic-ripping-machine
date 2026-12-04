"""TvdbSession / TvdbSessions: the one TVDB login shared by both TVDB clients.
respx-mocked; injected clock, no sleeping."""

import asyncio
from http import HTTPStatus

import httpx
import pytest
import respx
from arm_common import ExternalService

from arm_backend.external_http import ExternalHttp, LookupError, ServicePolicy
from arm_backend.identity.episodes.providers.tvdb import TvdbEpisodes
from arm_backend.metadata.tvdb import TVDBClient
from arm_backend.metadata.tvdb_session import TOKEN_TTL_S, TvdbSession, TvdbSessions

BASE = "https://api4.thetvdb.com/v4"
URL = f"{BASE}/series/1/extended"
OK = {"data": {"seasons": []}}


async def _no_sleep(_seconds: float) -> None:
    return None


class Clock:
    def __init__(self) -> None:
        self.t = 1000.0

    def now(self) -> float:
        return self.t


@pytest.fixture
async def http_client():
    async with httpx.AsyncClient(timeout=5.0) as client:
        yield client


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def service(http_client, clock):
    return ExternalHttp(
        http_client, ExternalService.TVDB, ServicePolicy(min_interval_s=0), clock=clock.now, sleep=_no_sleep
    )


@pytest.fixture
def session(service, clock):
    return TvdbSession(service, "the-key", clock=clock.now)


def _login_route(token: str = "tok-1"):
    return respx.post(f"{BASE}/login").mock(return_value=httpx.Response(200, json={"data": {"token": token}}))


@respx.mock
async def test_login_posts_the_key_once_for_several_calls(session):
    login = _login_route()
    respx.get(URL).mock(return_value=httpx.Response(200, json=OK))
    for _ in range(3):
        assert await session.get_json(URL) == OK
    assert login.call_count == 1
    assert login.calls.last.request.content == b'{"apikey":"the-key"}'


@respx.mock
async def test_token_rides_as_bearer_and_params_pass_through(session):
    _login_route("tok-x")
    route = respx.get(URL).mock(return_value=httpx.Response(200, json=OK))
    await session.get_json(URL, params={"short": "true"})
    request = route.calls.last.request
    assert request.headers["Authorization"] == "Bearer tok-x"
    assert request.url.params["short"] == "true"


@respx.mock
async def test_cache_flag_serves_repeats_from_the_response_cache(session):
    login = _login_route()
    route = respx.get(URL).mock(return_value=httpx.Response(200, json=OK))
    await session.get_json(URL, cache=True)
    await session.get_json(URL, cache=True)
    assert route.call_count == 1
    await session.get_json(URL)
    await session.get_json(URL)
    assert route.call_count == 3
    assert login.call_count == 1


@respx.mock
async def test_token_refreshed_after_23_hours(session, clock):
    login = _login_route()
    respx.get(URL).mock(return_value=httpx.Response(200, json=OK))
    await session.get_json(URL)
    clock.t += TOKEN_TTL_S
    await session.get_json(URL)
    assert login.call_count == 2


@respx.mock
async def test_token_not_refreshed_before_23_hours(session, clock):
    login = _login_route()
    respx.get(URL).mock(return_value=httpx.Response(200, json=OK))
    await session.get_json(URL)
    clock.t += TOKEN_TTL_S - 1
    await session.get_json(URL)
    assert login.call_count == 1


@respx.mock
async def test_calls_after_token_expiry_use_the_fresh_token(session, clock):
    tokens = iter(["tok-old", "tok-new", "tok-new", "tok-new"])
    respx.post(f"{BASE}/login").mock(
        side_effect=lambda request: httpx.Response(200, json={"data": {"token": next(tokens)}})
    )
    for n in (0, 1, 2):  # distinct URLs: none is served from the response cache
        respx.get(f"{BASE}/series/{n}/extended").mock(return_value=httpx.Response(200, json=OK))
    await session.get_json(f"{BASE}/series/0/extended")  # primes "tok-old"
    clock.t += TOKEN_TTL_S
    before = len(respx.calls)
    await asyncio.gather(session.get_json(f"{BASE}/series/1/extended"), session.get_json(f"{BASE}/series/2/extended"))
    gets = [c for c in respx.calls[before:] if c.request.method == "GET"]
    assert len(gets) == 2
    assert all(c.request.headers["Authorization"] == "Bearer tok-new" for c in gets)


@respx.mock
async def test_401_relogs_in_once_and_retries(session):
    respx.post(f"{BASE}/login").mock(
        side_effect=[
            httpx.Response(200, json={"data": {"token": "tok-1"}}),
            httpx.Response(200, json={"data": {"token": "tok-2"}}),
        ]
    )
    route = respx.get(URL).mock(side_effect=[httpx.Response(401), httpx.Response(200, json=OK)])
    assert await session.get_json(URL) == OK
    assert route.call_count == 2
    assert route.calls.last.request.headers["Authorization"] == "Bearer tok-2"


@respx.mock
async def test_double_401_raises_with_status_401(session):
    login = _login_route()
    route = respx.get(URL).mock(return_value=httpx.Response(401))
    with pytest.raises(LookupError, match="tvdb auth failed after re-login") as exc:
        await session.get_json(URL)
    assert exc.value.status == HTTPStatus.UNAUTHORIZED
    assert login.call_count == 2
    assert route.call_count == 2


@respx.mock
async def test_403_is_not_retried_as_auth(session):
    login = _login_route()
    route = respx.get(URL).mock(return_value=httpx.Response(403))
    with pytest.raises(LookupError) as exc:
        await session.get_json(URL)
    assert exc.value.status == HTTPStatus.FORBIDDEN
    assert login.call_count == 1
    assert route.call_count == 1


@respx.mock
async def test_non_401_error_after_relogin_propagates(session):
    login = _login_route()
    respx.get(URL).mock(side_effect=[httpx.Response(401), *[httpx.Response(503)] * 4])
    with pytest.raises(LookupError, match="status=503"):
        await session.get_json(URL)
    assert login.call_count == 2


@respx.mock
async def test_first_call_5xx_propagates_without_relogin(session):
    login = _login_route()
    route = respx.get(URL).mock(return_value=httpx.Response(503))
    with pytest.raises(LookupError, match="status=503"):
        await session.get_json(URL)
    assert login.call_count == 1
    assert route.call_count == 4  # the transport's own retries


@pytest.mark.parametrize(
    "login_body", [{"data": {}}, {"data": {"token": ""}}, {"data": {"token": 5}}, {"data": []}, {}]
)
@respx.mock
async def test_malformed_login_body_raises_no_token(session, login_body):
    respx.post(f"{BASE}/login").mock(return_value=httpx.Response(200, json=login_body))
    with pytest.raises(LookupError, match="tvdb login returned no token"):
        await session.get_json(URL)


@respx.mock
async def test_non_object_login_body_is_a_lookup_error(session):
    respx.post(f"{BASE}/login").mock(return_value=httpx.Response(200, json=["x"]))
    with pytest.raises(LookupError):
        await session.get_json(URL)


@respx.mock
async def test_login_rejection_surfaces_without_looping(session):
    login = respx.post(f"{BASE}/login").mock(return_value=httpx.Response(401))
    with pytest.raises(LookupError):
        await session.get_json(URL)
    assert login.call_count == 1


# -- TvdbSessions ------------------------------------------------------


def test_for_key_returns_the_same_session_while_the_key_is_unchanged(service):
    sessions = TvdbSessions(service)
    first = sessions.for_key("k1")
    assert sessions.for_key("k1") is first


def test_for_key_ignores_surrounding_whitespace(service):
    sessions = TvdbSessions(service)
    assert sessions.for_key(" k ") is sessions.for_key("k")


@pytest.mark.parametrize("blank", [None, "", "  "])
def test_for_optional_key_is_none_without_a_key(service, blank):
    assert TvdbSessions(service).for_optional_key(blank) is None


def test_for_optional_key_shares_the_session_with_for_key(service):
    sessions = TvdbSessions(service)
    assert sessions.for_optional_key(" k ") is sessions.for_key("k")


def test_for_key_builds_a_new_session_when_the_key_changes(service):
    sessions = TvdbSessions(service)
    first = sessions.for_key("k1")
    second = sessions.for_key("k2")
    assert second is not first
    assert sessions.for_key("k2") is second


@respx.mock
async def test_both_clients_share_one_login(service, clock):
    login = _login_route()
    respx.get(f"{BASE}/search").mock(return_value=httpx.Response(200, json={"data": []}))
    respx.get(URL).mock(return_value=httpx.Response(200, json=OK))
    sessions = TvdbSessions(service, clock=clock.now)
    await TVDBClient(sessions.for_key("k")).search_candidates("lost")
    await TvdbEpisodes(service, sessions.for_key("k")).seasons("1")
    await TVDBClient(sessions.for_key("k")).search_candidates("lost again")
    assert login.call_count == 1


@respx.mock
async def test_key_change_logs_in_again(service, clock):
    login = _login_route()
    respx.get(URL).mock(return_value=httpx.Response(200, json=OK))
    sessions = TvdbSessions(service, clock=clock.now)
    await sessions.for_key("k1").get_json(URL)
    await sessions.for_key("k2").get_json(URL)
    assert login.call_count == 2
    assert [c.request.content for c in login.calls] == [b'{"apikey":"k1"}', b'{"apikey":"k2"}']
