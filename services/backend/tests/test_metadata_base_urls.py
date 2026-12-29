"""Each provider's API base URL is its settings' env-overridable field: the public endpoint by default, the
environment variable's value when it is set, and the URL every client of the provider calls."""

import httpx
import pytest
import respx

from arm_backend.metadata.providers.arm_server.client import ArmServerClient
from arm_backend.metadata.providers.arm_server.settings import ArmServerSettings
from arm_backend.metadata.providers.musicbrainz.client import MusicBrainzClient
from arm_backend.metadata.providers.musicbrainz.settings import MusicBrainzSettings
from arm_backend.metadata.providers.omdb.client import OmdbClient
from arm_backend.metadata.providers.omdb.settings import OmdbSettings
from arm_backend.metadata.providers.settings_model import settings_for
from arm_backend.metadata.providers.tmdb.client import TmdbClient
from arm_backend.metadata.providers.tmdb.settings import TmdbSettings
from arm_backend.metadata.providers.tvdb.client import TvdbClient
from arm_backend.metadata.providers.tvdb.session import TvdbSession
from arm_backend.metadata.providers.tvdb.settings import TvdbSettings
from arm_backend.metadata.providers.tvmaze.settings import TvmazeSettings
from arm_common import Config
from tests._services import svc


@pytest.fixture
async def http_client():  # type: ignore[no-untyped-def]
    async with httpx.AsyncClient(timeout=5.0) as client:
        yield client


@pytest.mark.parametrize(
    ("model", "url"),
    [
        (TmdbSettings, "https://api.themoviedb.org/3"),
        (OmdbSettings, "https://www.omdbapi.com/"),
        (TvdbSettings, "https://api4.thetvdb.com/v4"),
        (TvmazeSettings, "https://api.tvmaze.com"),
        (MusicBrainzSettings, "https://musicbrainz.org/ws/2"),
        (ArmServerSettings, "https://1337server.pythonanywhere.com/api/v1/"),
    ],
)
def test_base_url_defaults_are_the_public_endpoints(model, url) -> None:
    assert settings_for(None, model).base_url == url


def test_base_url_overridable_via_env_and_never_stored(monkeypatch) -> None:
    monkeypatch.setenv("ARM_TMDB_BASE_URL", "http://tmdb-mirror.lan/3")
    stored = Config(id=1, provider_settings={"tmdb": {"base_url": "http://stale.lan"}})
    assert settings_for(stored, TmdbSettings).base_url == "http://tmdb-mirror.lan/3"
    monkeypatch.delenv("ARM_TMDB_BASE_URL")
    assert settings_for(stored, TmdbSettings).base_url == "https://api.themoviedb.org/3"


@respx.mock
async def test_tmdb_uses_overridden_base_url(monkeypatch, http_client) -> None:
    monkeypatch.setenv("ARM_TMDB_BASE_URL", "http://tmdb.lan/3")
    route = respx.get("http://tmdb.lan/3/search/movie").mock(
        return_value=httpx.Response(200, json={"results": [{"title": "Movie", "release_date": "2010-01-01"}]})
    )
    await TmdbClient("k", svc("tmdb", http_client)).search_movie_candidates("x", enrich=False)
    assert route.called


@respx.mock
async def test_omdb_uses_overridden_base_url(monkeypatch, http_client) -> None:
    monkeypatch.setenv("ARM_OMDB_BASE_URL", "http://omdb.lan/")
    route = respx.get("http://omdb.lan/").mock(
        return_value=httpx.Response(200, json={"Response": "True", "Title": "Movie", "Year": "2010"})
    )
    await OmdbClient("k", svc("omdb", http_client)).search_candidates("x")
    assert route.called


@respx.mock
async def test_tvdb_uses_overridden_base_url(monkeypatch, http_client) -> None:
    monkeypatch.setenv("ARM_TVDB_BASE_URL", "http://tvdb.lan/v4")
    login = respx.post("http://tvdb.lan/v4/login").mock(return_value=httpx.Response(200, json={"data": {"token": "t"}}))
    search = respx.get("http://tvdb.lan/v4/search").mock(return_value=httpx.Response(200, json={"data": []}))
    await TvdbClient(TvdbSession(svc("tvdb", http_client), "k")).search_candidates("x")
    assert login.called and search.called


@respx.mock
async def test_musicbrainz_uses_overridden_base_url(monkeypatch, http_client) -> None:
    monkeypatch.setenv("ARM_MUSICBRAINZ_BASE_URL", "http://mb.lan/ws/2")
    route = respx.get("http://mb.lan/ws/2/discid/d1").mock(
        return_value=httpx.Response(200, json={"releases": [{"title": "Album", "date": "2001-05-01"}]})
    )
    await MusicBrainzClient("ua/1.0", svc("musicbrainz", http_client)).lookup_disc_id("d1")
    assert route.called


@respx.mock
async def test_arm_server_uses_overridden_base_url(monkeypatch, http_client) -> None:
    monkeypatch.setenv("ARM_ARMSERVER_BASE_URL", "http://arm.lan/api/v1/")
    route = respx.get("http://arm.lan/api/v1/").mock(
        return_value=httpx.Response(200, json={"success": True, "results": {"0": {"title": "Sintel", "year": 2010}}})
    )
    await ArmServerClient(svc("arm_server", http_client)).lookup_by_crc64("c1")
    assert route.called
