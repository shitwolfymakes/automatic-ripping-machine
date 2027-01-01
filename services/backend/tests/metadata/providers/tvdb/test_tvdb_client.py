"""TVDB v4 title-search methods. respx-mocked; no network."""

import os

os.environ.setdefault("DATABASE_URL", "postgresql://x:x@localhost/x")
os.environ.setdefault("ARM_SERVICE_TOKEN", "tok-service")

import httpx  # noqa: E402
import pytest  # noqa: E402
import respx  # noqa: E402

from arm_backend.external_http import LookupError, LookupMiss, LookupTimeout  # noqa: E402
from arm_backend.metadata.base import video_extension  # noqa: E402
from arm_backend.metadata.providers.tvdb.client import TvdbClient, series_to_result  # noqa: E402
from arm_backend.metadata.providers.tvdb.session import TvdbSession  # noqa: E402
from tests._services import svc  # noqa: E402

_BASE = "https://api4.thetvdb.com/v4"
_LOGIN = {"status": "success", "data": {"token": "tok-1"}}
_ENTRY = {
    "tvdb_id": "73739",
    "name": "Lost",
    "year": "2004",
    "image_url": "https://artworks.thetvdb.com/banners/posters/73739-1.jpg",
    "remote_ids": [{"id": "tt0411008", "type": 2, "sourceName": "IMDB"}],
}


def _client(http_client: httpx.AsyncClient, key: str) -> TvdbClient:
    return TvdbClient(TvdbSession(svc("tvdb", http_client), key))


@pytest.fixture
async def http_client():
    async with httpx.AsyncClient(timeout=5.0) as client:
        yield client


def test_series_to_result_maps_ids_year_and_poster():
    result = series_to_result(_ENTRY)
    assert result is not None
    assert (result.title, result.year, result.kind) == ("Lost", 2004, "tv")
    assert result.ids.get("tvdb") == "73739"
    assert result.ids.get("imdb") == "tt0411008"
    assert "imdb_id" not in result.ref.raw  # ARM-derived, not part of the raw entry
    assert result.poster_url is not None and result.poster_url.startswith("https://artworks.thetvdb.com/")
    assert "poster_url" not in result.ref.raw
    assert series_to_result({"tvdb_id": "1"}) is None  # no name
    # The remoteid shape nests the series under "series" with "id" and "image".
    nested = series_to_result({"id": 73739, "name": "Lost", "year": "2004", "image": "https://x/y.jpg"})
    assert (
        nested is not None
        and nested.ids.get("tvdb") == "73739"
        and "tvdb_id" not in nested.ref.raw
        and nested.poster_url == "https://x/y.jpg"
        and "poster_url" not in nested.ref.raw
    )


@pytest.mark.parametrize("entry", [{"name": "Lost"}, {"name": "Lost", "id": ""}])
def test_series_to_result_skips_tvdb_id_when_absent_or_empty(entry):
    result = series_to_result(entry)
    assert result is not None
    assert result.ids.get("tvdb") is None and "tvdb_id" not in result.ref.raw


def test_series_to_result_takes_imdb_id_from_first_imdb_match():
    result = series_to_result(
        {
            "name": "Lost",
            "remote_ids": [
                {"id": "x1", "sourceName": "TheMovieDB.com"},
                {"id": "tt0411008", "sourceName": "imdb"},
                {"id": "tt9999999", "sourceName": "IMDB"},
            ],
        }
    )
    assert result is not None
    assert result.ids.get("imdb") == "tt0411008"


def test_series_to_result_without_a_usable_imdb_remote_id_has_no_imdb_id():
    result = series_to_result(
        {
            "name": "Lost",
            "remote_ids": ["IMDB", {"id": "x1", "sourceName": "TheMovieDB.com"}, {"id": "", "sourceName": "IMDB"}],
        }
    )
    assert result is not None
    assert result.ids.get("imdb") is None and "imdb_id" not in result.ref.raw


@pytest.mark.parametrize(
    ("entry_year", "expected"),
    [
        (None, None),
        ("2004", 2004),
        ("2004-09-22", 2004),
        (2004, 2004),
        (20041, 2004),  # cut to four characters, not rejected
        ("unknown", None),
        ("", None),
    ],
)
def test_series_to_result_year_parsing(entry_year, expected):
    entry = {"name": "Lost"} if entry_year is None else {"name": "Lost", "year": entry_year}
    result = series_to_result(entry)
    assert result is not None
    assert result.year == expected


@respx.mock
async def test_search_candidates_logs_in_then_searches(http_client):
    login = respx.post(f"{_BASE}/login").mock(return_value=httpx.Response(200, json=_LOGIN))
    search = respx.get(f"{_BASE}/search").mock(return_value=httpx.Response(200, json={"data": [_ENTRY]}))
    client = _client(http_client, "key")
    [result] = await client.search_candidates("lost")
    assert result.title == "Lost"
    assert login.call_count == 1
    assert search.calls.last.request.headers["Authorization"] == "Bearer tok-1"
    assert search.calls.last.request.url.params["type"] == "series"
    # A second call on the same client reuses the token.
    await client.search_candidates("lost again")
    assert login.call_count == 1


@respx.mock
async def test_search_candidates_relogs_in_once_on_401(http_client):
    respx.post(f"{_BASE}/login").mock(
        side_effect=[httpx.Response(200, json=_LOGIN), httpx.Response(200, json={"data": {"token": "tok-2"}})]
    )
    search = respx.get(f"{_BASE}/search").mock(
        side_effect=[httpx.Response(401), httpx.Response(200, json={"data": [_ENTRY]})]
    )
    [result] = await _client(http_client, "key").search_candidates("lost")
    assert result.title == "Lost"
    assert search.calls[1].request.headers["Authorization"] == "Bearer tok-2"


@respx.mock
async def test_search_candidates_second_401_is_a_lookup_error(http_client):
    respx.post(f"{_BASE}/login").mock(return_value=httpx.Response(200, json=_LOGIN))
    respx.get(f"{_BASE}/search").mock(return_value=httpx.Response(401))
    with pytest.raises(LookupError, match="tvdb auth failed after re-login"):
        await _client(http_client, "key").search_candidates("lost")


@respx.mock
async def test_tvdb_expired_token_relogs_once(http_client):
    login = respx.post(f"{_BASE}/login").mock(
        side_effect=[httpx.Response(200, json=_LOGIN), httpx.Response(200, json={"data": {"token": "tok-2"}})]
    )
    search = respx.get(f"{_BASE}/search").mock(
        side_effect=[httpx.Response(401), httpx.Response(200, json={"data": [_ENTRY]})]
    )
    [result] = await _client(http_client, "key").search_candidates("lost")
    assert result.title == "Lost"
    assert login.call_count == 2 and search.call_count == 2


@respx.mock
async def test_tvdb_second_401_after_relogin_gives_up(http_client):
    login2 = respx.post(f"{_BASE}/login").mock(return_value=httpx.Response(200, json=_LOGIN))
    respx.get(f"{_BASE}/search").mock(return_value=httpx.Response(401))
    with pytest.raises(LookupError) as exc:
        await _client(http_client, "key").search_candidates("lost")
    assert str(exc.value) == "tvdb auth failed after re-login"
    assert login2.call_count == 2


@respx.mock
async def test_tvdb_login_503_retried(http_client):
    login = respx.post(f"{_BASE}/login").mock(side_effect=[httpx.Response(503), httpx.Response(200, json=_LOGIN)])
    respx.get(f"{_BASE}/search").mock(return_value=httpx.Response(200, json={"data": [_ENTRY]}))
    [result] = await _client(http_client, "key").search_candidates("lost")
    assert result.title == "Lost"
    assert login.call_count == 2


@respx.mock
async def test_tvdb_non_401_error_after_relogin_propagates(http_client):
    respx.post(f"{_BASE}/login").mock(return_value=httpx.Response(200, json=_LOGIN))
    respx.get(f"{_BASE}/search").mock(side_effect=[httpx.Response(401), httpx.Response(400)])
    with pytest.raises(LookupError) as exc:
        await _client(http_client, "key").search_candidates("lost")
    assert str(exc.value) == "tvdb status=400" and exc.value.status == 400


@respx.mock
async def test_search_candidates_empty_data_is_no_candidates(http_client):
    respx.post(f"{_BASE}/login").mock(return_value=httpx.Response(200, json=_LOGIN))
    respx.get(f"{_BASE}/search").mock(return_value=httpx.Response(200, json={"data": []}))
    assert await _client(http_client, "key").search_candidates("nothing") == []


@respx.mock
async def test_search_candidates_and_limit(http_client):
    respx.post(f"{_BASE}/login").mock(return_value=httpx.Response(200, json=_LOGIN))
    respx.get(f"{_BASE}/search").mock(
        return_value=httpx.Response(200, json={"data": [_ENTRY, {**_ENTRY, "name": "Lost 2"}]})
    )
    results = await _client(http_client, "key").search_candidates("lost", limit=1)
    assert [r.title for r in results] == ["Lost"]


@respx.mock
async def test_lookup_by_imdb_id_uses_remoteid(http_client):
    respx.post(f"{_BASE}/login").mock(return_value=httpx.Response(200, json=_LOGIN))
    respx.get(f"{_BASE}/search/remoteid/tt0411008").mock(
        return_value=httpx.Response(200, json={"data": [{"series": {"id": 73739, "name": "Lost", "year": "2004"}}]})
    )
    result = await _client(http_client, "key").lookup_by_imdb_id("tt0411008")
    assert result.ids == {"tvdb": "73739", "imdb": "tt0411008"}
    assert "tvdb_id" not in result.ref.raw and "imdb_id" not in result.ref.raw


@respx.mock
async def test_login_failure_and_timeout(http_client):
    respx.post(f"{_BASE}/login").mock(return_value=httpx.Response(401))
    with pytest.raises(LookupError):
        await _client(http_client, "bad").search_candidates("lost")
    respx.post(f"{_BASE}/login").mock(side_effect=httpx.ReadTimeout("slow"))
    with pytest.raises(LookupTimeout):
        await _client(http_client, "key").search_candidates("lost")


@respx.mock
async def test_lookup_by_imdb_id_empty_data_is_a_miss(http_client):
    respx.post(f"{_BASE}/login").mock(return_value=httpx.Response(200, json=_LOGIN))
    respx.get(f"{_BASE}/search/remoteid/tt1").mock(return_value=httpx.Response(200, json={"data": []}))
    with pytest.raises(LookupError):
        await _client(http_client, "key").lookup_by_imdb_id("tt1")


@respx.mock
async def test_lookup_by_imdb_id_nameless_series_is_a_miss(http_client):
    respx.post(f"{_BASE}/login").mock(return_value=httpx.Response(200, json=_LOGIN))
    respx.get(f"{_BASE}/search/remoteid/tt1").mock(return_value=httpx.Response(200, json={"data": [{"series": {}}]}))
    with pytest.raises(LookupError):
        await _client(http_client, "key").lookup_by_imdb_id("tt1")


@respx.mock
async def test_malformed_login_body_is_a_lookup_error(http_client):
    respx.post(f"{_BASE}/login").mock(return_value=httpx.Response(200, json={"data": {}}))
    with pytest.raises(LookupError):
        await _client(http_client, "key").search_candidates("lost")


@respx.mock
async def test_series_details_reads_extended_with_translations(http_client):
    respx.post(f"{_BASE}/login").mock(return_value=httpx.Response(200, json=_LOGIN))
    route = respx.get(f"{_BASE}/series/77170/extended").mock(
        return_value=httpx.Response(
            200,
            json={
                "data": {
                    "id": 77170,
                    "name": "Kolchak: The Night Stalker",
                    "year": "1974",
                    "image": "https://artworks.thetvdb.com/banners/posters/77170-1.jpg",
                    "remoteIds": [
                        "junk",
                        {"id": "5", "sourceName": "TheMovieDB.com"},
                        {"id": "tt0071003", "sourceName": "IMDB"},
                    ],
                    "characters": [{"personName": "Darren McGavin", "peopleType": "Actor", "sort": 0}],
                }
            },
        )
    )
    result = await _client(http_client, "k").series_details("77170")
    assert route.calls.last.request.url.params["meta"] == "translations"
    assert "short" not in route.calls.last.request.url.params
    assert (result.title, result.year) == ("Kolchak: The Night Stalker", 1974)
    assert result.ids == {"tvdb": "77170", "imdb": "tt0071003"}
    assert "imdb_id" not in result.ref.raw
    assert result.poster_url is not None and result.poster_url.startswith("https://artworks.thetvdb.com/")
    assert "poster_url" not in result.ref.raw


@respx.mock
async def test_series_details_without_imdb_remote_id_skips_it(http_client):
    respx.post(f"{_BASE}/login").mock(return_value=httpx.Response(200, json=_LOGIN))
    respx.get(f"{_BASE}/series/2/extended").mock(
        return_value=httpx.Response(
            200, json={"data": {"id": 2, "name": "X", "remoteIds": [{"id": "1", "sourceName": "Other"}]}}
        )
    )
    result = await _client(http_client, "k").series_details("2")
    assert result.ids.get("imdb") is None and "imdb_id" not in result.ref.raw


@respx.mock
async def test_series_details_malformed_is_a_lookup_error(http_client):
    respx.post(f"{_BASE}/login").mock(return_value=httpx.Response(200, json=_LOGIN))
    respx.get(f"{_BASE}/series/1/extended").mock(return_value=httpx.Response(200, json={"data": []}))
    with pytest.raises(LookupError):
        await _client(http_client, "k").series_details("1")


@respx.mock
async def test_series_details_missing_name_is_a_lookup_error(http_client):
    respx.post(f"{_BASE}/login").mock(return_value=httpx.Response(200, json=_LOGIN))
    respx.get(f"{_BASE}/series/1/extended").mock(return_value=httpx.Response(200, json={"data": {"id": 1}}))
    with pytest.raises(LookupError):
        await _client(http_client, "k").series_details("1")


@respx.mock
async def test_get_authed_timeout_is_a_lookup_timeout(http_client):
    login = respx.post(f"{_BASE}/login").mock(return_value=httpx.Response(200, json=_LOGIN))
    respx.get(f"{_BASE}/search").mock(side_effect=httpx.ReadTimeout("slow"))
    with pytest.raises(LookupTimeout) as exc:
        await _client(http_client, "k").search_candidates("lost")
    assert str(exc.value) == "tvdb timeout"
    assert login.call_count == 1


@respx.mock
async def test_get_authed_transport_error_is_a_lookup_error(http_client):
    respx.post(f"{_BASE}/login").mock(return_value=httpx.Response(200, json=_LOGIN))
    respx.get(f"{_BASE}/search").mock(side_effect=httpx.ConnectError("refused"))
    with pytest.raises(LookupError) as exc:
        await _client(http_client, "k").search_candidates("lost")
    assert not isinstance(exc.value, LookupTimeout)
    assert str(exc.value) == "tvdb transport error: ConnectError"


@respx.mock
async def test_get_authed_404_is_a_miss(http_client):
    respx.post(f"{_BASE}/login").mock(return_value=httpx.Response(200, json=_LOGIN))
    respx.get(f"{_BASE}/series/1/extended").mock(return_value=httpx.Response(404))
    with pytest.raises(LookupMiss) as exc:
        await _client(http_client, "k").series_details("1")
    assert str(exc.value) == "tvdb not found"


@respx.mock
async def test_get_authed_other_status_is_a_lookup_error(http_client):
    respx.post(f"{_BASE}/login").mock(return_value=httpx.Response(200, json=_LOGIN))
    respx.get(f"{_BASE}/search").mock(return_value=httpx.Response(500))
    with pytest.raises(LookupError) as exc:
        await _client(http_client, "k").search_candidates("lost")
    assert str(exc.value) == "tvdb status=500"


@respx.mock
async def test_get_authed_non_json_200_is_malformed(http_client):
    respx.post(f"{_BASE}/login").mock(return_value=httpx.Response(200, json=_LOGIN))
    respx.get(f"{_BASE}/search").mock(return_value=httpx.Response(200, content=b"<html>nope</html>"))
    with pytest.raises(LookupError) as exc:
        await _client(http_client, "k").search_candidates("lost")
    assert str(exc.value) == "tvdb returned a non-JSON response"


@respx.mock
@pytest.mark.parametrize("token", ["", None, 123])
async def test_login_without_a_usable_token_is_a_lookup_error(http_client, token):
    respx.post(f"{_BASE}/login").mock(return_value=httpx.Response(200, json={"data": {"token": token}}))
    with pytest.raises(LookupError, match="returned no token"):
        await _client(http_client, "key").search_candidates("lost")


@respx.mock
@pytest.mark.parametrize("body", [{"data": {}}, {"data": {"name": "Lost"}}, ["not", "a", "dict"]])
async def test_search_candidates_non_list_data_is_malformed(http_client, body):
    respx.post(f"{_BASE}/login").mock(return_value=httpx.Response(200, json=_LOGIN))
    respx.get(f"{_BASE}/search").mock(return_value=httpx.Response(200, json=body))
    with pytest.raises(LookupError, match="tvdb malformed response"):
        await _client(http_client, "k").search_candidates("lost")


@respx.mock
async def test_search_candidates_skips_nameless_entries(http_client):
    respx.post(f"{_BASE}/login").mock(return_value=httpx.Response(200, json=_LOGIN))
    respx.get(f"{_BASE}/search").mock(return_value=httpx.Response(200, json={"data": [{"year": "2004"}, _ENTRY]}))
    results = await _client(http_client, "k").search_candidates("lost")
    assert [r.title for r in results] == ["Lost"]


@respx.mock
@pytest.mark.parametrize("body", [{"data": {}}, {"data": {"series": {"name": "Lost"}}}, "not a dict"])
async def test_lookup_by_imdb_id_non_list_data_is_malformed(http_client, body):
    respx.post(f"{_BASE}/login").mock(return_value=httpx.Response(200, json=_LOGIN))
    respx.get(f"{_BASE}/search/remoteid/tt1").mock(return_value=httpx.Response(200, json=body))
    with pytest.raises(LookupError, match="tvdb malformed response"):
        await _client(http_client, "k").lookup_by_imdb_id("tt1")


def test_tvdb_ids_from_the_entry():
    result = series_to_result(_ENTRY)
    assert result is not None
    assert result.ids == {"tvdb": "73739", "imdb": "tt0411008"}
    bare = series_to_result({"name": "X"})
    assert bare is not None and bare.ids == {}


@respx.mock
async def test_tvdb_ids_and_imdb_fill(http_client):
    """lookup_by_imdb_id keeps an entry's own imdb and fills a missing one."""
    respx.post(f"{_BASE}/login").mock(return_value=httpx.Response(200, json=_LOGIN))
    respx.get(f"{_BASE}/search/remoteid/tt0411008").mock(
        return_value=httpx.Response(200, json={"data": [{"series": {"id": 73739, "name": "Lost"}}]})
    )
    filled = await _client(http_client, "key").lookup_by_imdb_id("tt0411008")
    assert filled.ids == {"tvdb": "73739", "imdb": "tt0411008"}
    respx.get(f"{_BASE}/search/remoteid/tt0000001").mock(
        return_value=httpx.Response(200, json={"data": [{"series": _ENTRY}]})
    )
    kept = await _client(http_client, "key").lookup_by_imdb_id("tt0000001")
    assert kept.ids.get("imdb") == "tt0411008"


@respx.mock
async def test_tvdb_series_details_ids(http_client):
    respx.post(f"{_BASE}/login").mock(return_value=httpx.Response(200, json=_LOGIN))
    respx.get(f"{_BASE}/series/1/extended").mock(
        return_value=httpx.Response(
            200, json={"data": {"id": 1, "name": "X", "remoteIds": [{"id": "tt7", "sourceName": "IMDB"}]}}
        )
    )
    assert (await _client(http_client, "k").series_details("1")).ids == {"tvdb": "1", "imdb": "tt7"}
    respx.get(f"{_BASE}/series/2/extended").mock(
        return_value=httpx.Response(200, json={"data": {"id": 2, "name": "Y", "remoteIds": []}})
    )
    assert (await _client(http_client, "k").series_details("2")).ids == {"tvdb": "2"}


@respx.mock
async def test_tvdb_series_details_imdb_overrides_the_entrys_own(http_client):
    respx.post(f"{_BASE}/login").mock(return_value=httpx.Response(200, json=_LOGIN))
    respx.get(f"{_BASE}/series/3/extended").mock(
        return_value=httpx.Response(
            200,
            json={
                "data": {
                    "id": 3,
                    "name": "Z",
                    "remote_ids": [{"id": "tt1", "sourceName": "IMDB"}],
                    "remoteIds": [{"id": "tt2", "sourceName": "IMDB"}],
                }
            },
        )
    )
    result = await _client(http_client, "k").series_details("3")
    assert result.ids == {"tvdb": "3", "imdb": "tt2"}


def test_series_to_result_overview():
    base = {"name": "S", "tvdb_id": "1"}
    assert series_to_result({**base, "overview": "About."}).overview == "About."
    assert series_to_result({**base, "overview": "N/A"}).overview is None


def test_series_to_result_provider_ref_is_the_raw_id():
    r = series_to_result({"name": "Show", "id": "series-81189", "tvdb_id": "81189"})
    assert r is not None and r.ref.ref == "series-81189"


def test_tvdb_search_aliases_and_country():
    search = series_to_result({**_ENTRY, "aliases": ["Lost", "Perdidos", "perdidos", 3], "country": "usa"})
    assert search is not None
    assert search.titles == ("Perdidos",)
    assert video_extension(search).origin_countries == ("US",)
    details = series_to_result(
        {**_ENTRY, "aliases": [{"language": "spa", "name": "Perdidos"}, {"name": "LOST"}], "originalCountry": "zzz"}
    )
    assert details is not None
    assert details.titles == ("Perdidos",)
    assert video_extension(details).origin_countries == ()
    bare = series_to_result({**_ENTRY, "aliases": "x"})
    assert bare is not None and bare.titles == ()


def test_tvdb_alpha3_country_maps_to_alpha_2():
    mapped = series_to_result({**_ENTRY, "country": "USA", "originalCountry": "gbr"})
    unknown = series_to_result({**_ENTRY, "country": "zzz", "originalCountry": 5})
    assert mapped is not None and video_extension(mapped).origin_countries == ("US", "GB")
    assert unknown is not None and video_extension(unknown).origin_countries == ()


def test_tvdb_canada_alpha3_maps_to_ca():
    mapped = series_to_result({**_ENTRY, "country": "can"})
    assert mapped is not None and video_extension(mapped).origin_countries == ("CA",)
