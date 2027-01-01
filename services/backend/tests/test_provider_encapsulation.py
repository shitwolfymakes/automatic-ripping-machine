"""A provider is one package and one registration: a keyed provider registered only here, with its own settings
model (an API key, a switch and an env-overridable base URL) and an adapter over the real HTTP layer, has its
settings typed in the config API and its OpenAPI types, masked and patched like every provider's, listed with the
provider, and its environment variable composed into the environment report; it is offered and accepted by the
settings, searched and detailed by the job page, searched, detailed and asked for akas and ids by identify, places
episodes, answers fingerprints, has its image host allowed by the image proxy and its background job started by the
app, with no change anywhere else; and nothing outside the provider packages names a provider or imports one."""

from __future__ import annotations

import ast
import asyncio
import importlib
import secrets
from collections.abc import Iterator
from functools import partial
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from arm_common import Config, DiscType, Job, JobStatus, User
from arm_common.schemas import ExternalIds
from arm_common.secrets import HIDDEN_SECRET
from pydantic import BaseModel, SecretStr

from arm_backend.config_validation import validate_config_update
from arm_backend.db import get_session
from arm_backend.external_http import ExternalHttp, ServicePolicy
from arm_backend.identify.place.episode_runtime import EpisodeRuntimePlacer
from arm_backend.identify.place.runner import PlacementRunner
from arm_backend.identify.profiles import PROFILES, IdentifyProfileId
from arm_backend.identify.resolve.ids import usable_listers
from arm_backend.identify.work.ids import fill_ids
from arm_backend.identify.work.model import ScoredCandidate, WorkMatchKind, WorkVerdict
from arm_backend.identify.work.provider_calls import ProviderCalls
from arm_backend.identify.work.queries import build_queries
from arm_backend.identify.work.retrieve import clear_cache, retrieve
from arm_backend.identify.work.strategies.fingerprint import FingerprintStrategy
from arm_backend.identify.work.strategy import record_candidate
from arm_backend.identity.episodes.model import Episode
from arm_backend.jwt_utils import issue_access_token
from arm_backend.metadata.base import ProviderRecord, ProviderRef
from arm_backend.metadata.providers import registry
from arm_backend.metadata.providers.id_keys import checked_ids
from arm_backend.metadata.providers.registry import ProviderSessions, ProviderSpec, ScheduledJob, Services
from arm_backend.metadata.providers.settings_model import env_setting, setting, settings_for
from arm_backend.metadata.sources import OnlineSourceBase, Kind
from arm_backend.provider_fields import config_field_meta
from arm_backend.provider_jobs import start_scheduled_jobs, stop_scheduled_jobs
from arm_backend.routers import images as images_router
from arm_backend.routers import metadata as metadata_router
from tests._episode_fakes import DISTINCT, episode_ctx, episode_facts
from tests._fakes import FakeSession
from tests._identify_work import disc, text
from tests._strategy_fakes import video_disc
from arm_common.schemas.video_extension import VideoExtension

FAKE = "fakeprov"
ALGO = "fakefp"
BASE = "https://fakeprov.test/api"
BASE_ENV = "ARM_FAKEPROV_BASE_URL"
TOKEN_ENV = "ARM_FAKEPROV_TOKEN"
# The id key of its own ids differs from its provider id: every path finds the provider by its id and its ids by
# the key.
KEY = "fakeshow"
IMAGE_HOST = "img.fakeprov.test"
ARM_BACKEND = Path(__file__).resolve().parents[1] / "arm_backend"

# --- the provider: what its own module would hold ----------------------------------------------------------------


class FakeprovSettings(BaseModel):
    api_key: SecretStr | None = setting(None, label="Fake API key", signup_url="https://fakeprov.test/keys")
    enabled: bool = setting(True, label="Use the fake provider")
    base_url: str = env_setting(BASE_ENV, BASE, label="Fake API base URL", secret=False)
    # Not declared public: the environment report masks it.
    token: str = env_setting(TOKEN_ENV, "", label="Fake service token", url=False)


def _base() -> str:
    return settings_for(None, FakeprovSettings).base_url


def _result(row: dict[str, Any]) -> ProviderRecord:
    return ProviderRecord(
        title=row["name"],
        year=row.get("year"),
        kind="tv",
        ids={KEY: str(row["id"])},
        ref=ProviderRef(ref=str(row["id"])),
        extension=VideoExtension(kind="video", runtime_minutes=row.get("runtime")),
    )


class FakeprovSource(OnlineSourceBase):
    async def search_candidates(self, cfg: Config | None, kind: Kind, title: str, *_a: Any, **_kw: Any) -> list[Any]:
        body = await self._service.get_json(f"{_base()}/search", params={"q": title})
        return [_result(row) for row in body]

    async def details(self, cfg: Config | None, kind: Kind, ref: str) -> ProviderRecord:
        return _result(await self._service.get_json(f"{_base()}/shows/{ref}"))

    async def akas(self, cfg: Config | None, ref: str) -> tuple[str, ...]:
        return tuple(await self._service.get_json(f"{_base()}/shows/{ref}/akas"))

    async def external_ids(self, cfg: Config | None, kind: Kind, ref: str) -> ExternalIds:
        return dict(await self._service.get_json(f"{_base()}/shows/{ref}/ids"))

    async def lookup_fingerprint(self, cfg: Config | None, algo: str, value: str) -> ProviderRecord:
        return _result(await self._service.get_json(f"{_base()}/fingerprints/{algo}/{value}"))


class FakeprovEpisodes:
    def __init__(self, http: ExternalHttp, session: object) -> None:
        self.http = http
        self.session = session

    async def resolve_show_id(self, ids: ExternalIds) -> str | None:
        return ids.get(KEY)

    async def seasons(self, show_id: str) -> list[int]:
        return list(await self.http.get_json(f"{_base()}/shows/{show_id}/seasons"))

    async def season(self, show_id: str, number: int) -> list[Episode]:
        rows = await self.http.get_json(f"{_base()}/shows/{show_id}/seasons/{number}")
        return [Episode(season=number, number=r["n"], name=r["name"], runtime_s=r["seconds"]) for r in rows]


SESSION = object()


def _spec() -> ProviderSpec:
    return ProviderSpec(
        id=FAKE,
        label="Fake provider",
        service=FAKE,
        http_policy=ServicePolicy(min_interval_s=0.0),
        id_key=KEY,
        kinds=frozenset({"tv"}),
        detail_key=KEY,
        settings_lists=frozenset({"episode_sources"}),
        fingerprint_algos=frozenset({ALGO}),
        fills_ids=True,
        settings_model=FakeprovSettings,
        requires_key="api_key",
        enabled=lambda cfg: settings_for(cfg, FakeprovSettings).enabled,
        online_source=_source,
        episode_provider=_episodes,
        sessions_factory=lambda services: SESSION,
        image_hosts=frozenset({IMAGE_HOST}),
        scheduled=(ScheduledJob("fakeprov refresh", _refresh, 3600.0),),
    )


REFRESHED: list[object] = []


async def _refresh(http: httpx.AsyncClient) -> None:
    REFRESHED.append(http)


def _source(services: Services, sessions: ProviderSessions) -> FakeprovSource:
    return FakeprovSource(registry.spec(FAKE), services)  # type: ignore[arg-type]


def _episodes(services: Services, cfg: Config, sessions: ProviderSessions) -> FakeprovEpisodes:
    return FakeprovEpisodes(services[FAKE], sessions[FAKE])


# --- the provider's web service --------------------------------------------------------------------------------

_SHOW = {"id": 7, "name": "Night Stalker", "year": 1974}
_ROUTES: dict[str, Any] = {
    "/api/search": [_SHOW],
    "/api/shows/7": {**_SHOW, "runtime": 50},
    "/api/shows/7/akas": ["Kolchak"],
    "/api/shows/7/ids": {"imdb": "tt0071003"},
    f"/api/fingerprints/{ALGO}/abc": {"id": 8, "name": "Kolchak"},
    "/api/shows/7/seasons": [1],
    "/api/shows/7/seasons/1": [{"n": i, "name": f"Name {i}", "seconds": s} for i, s in enumerate(DISTINCT, 1)],
}


class _Web:
    def __init__(self) -> None:
        self.paths: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        assert request.url.host == "fakeprov.test", request.url
        self.paths.append(request.url.path)
        return httpx.Response(200, json=_ROUTES[request.url.path])


@pytest.fixture
def web() -> Iterator[_Web]:
    registry.register(_spec())
    clear_cache()
    REFRESHED.clear()
    yield _Web()
    registry.unregister(FAKE)
    clear_cache()


def _cfg(*, enabled: bool = True, **fields: Any) -> Config:
    base: dict[str, Any] = {
        "id": 1,
        "episode_sources": [FAKE],
        "movie_sources": [],
        "music_sources": [],
        "search_provider_tv": FAKE,
        "provider_settings": {FAKE: {"api_key": "fk", "enabled": enabled}},
    }
    return Config(**{**base, **fields})


def _wiring(web: _Web) -> tuple[Services, dict[str, Any]]:
    services = registry.build_service_http(httpx.AsyncClient(transport=httpx.MockTransport(web)))
    return services, registry.build_sessions(services)


def _providers(web: _Web) -> ProviderCalls:
    services, sessions = _wiring(web)
    return ProviderCalls.for_config(_cfg(), registry.build_online_sources(services, sessions))


def _verdict(ids: ExternalIds) -> WorkVerdict:
    cand = record_candidate(
        ProviderRecord(title="Night Stalker", year=1974, kind="tv", ids=ids, ref=ProviderRef(provider=FAKE))
    )
    return WorkVerdict(
        WorkMatchKind.ACCEPT,
        "weighted_search",
        IdentifyProfileId.TV,
        (ScoredCandidate(cand, (), 70.0),),
        None,
        (),
        (),
        False,
    )


def _job_page(web: _Web, cfg: Config | None = None) -> tuple[TestClient, dict[str, str]]:
    services, sessions = _wiring(web)
    db = FakeSession()
    db.rows["users"] = [User(id="usr_admin", username="admin", password_hash="x", password_must_change=False)]
    db.rows["config"] = [cfg or _cfg()]
    app = FastAPI()
    key = secrets.token_bytes(32)
    app.state.signing_key = key
    app.state.online_sources = registry.build_online_sources(services, sessions)
    app.include_router(metadata_router.router)

    async def _db() -> FakeSession:
        return db

    app.dependency_overrides[get_session] = _db
    token, _ = issue_access_token("usr_admin", "admin", key)
    return TestClient(app), {"Authorization": f"Bearer {token}"}


# --- the claims -------------------------------------------------------------------------------------------------


def test_a_fresh_install_ranks_the_provider_in_its_lists(web: _Web) -> None:
    """A config that never saved its provider lists ranks every registered provider, the new one included, in
    registration order after the disc map's provider; a saved list stays as saved."""
    from arm_backend.identify.settings import episode_sources_setting, search_provider_setting

    assert episode_sources_setting(Config(id=1)) == ("thediscdb", "tmdb", "tvmaze", "tvdb", FAKE)
    assert search_provider_setting(Config(id=1), "tv") == "tmdb"
    assert FAKE not in episode_sources_setting(Config(id=1, episode_sources=["tvmaze"]))


def test_settings_offer_and_accept_the_provider(web: _Web) -> None:
    by_key = {m.key: m for m in config_field_meta()}
    assert FAKE in (by_key["episode_sources"].enum_values or [])
    assert (by_key["search_provider_tv"].enum_labels or {})[FAKE] == "Fake provider"
    assert (by_key["episode_sources"].enum_requires or {})[FAKE] == f"provider_settings.{FAKE}.api_key"
    fields = {"episode_sources": [FAKE, "tvmaze"], "search_provider_tv": FAKE}
    validate_config_update(fields, dict(fields), _cfg())


@pytest.fixture
def composed(web: _Web) -> Iterator[Any]:
    """The modules that compose the registered providers' settings, imported again with the provider registered (as
    importing the app does once its package is in the provider index); imported once more without it afterwards."""
    from arm_backend import env_registry, system_environment
    from arm_backend.metadata.providers import settings as provider_settings
    from arm_backend.routers import config as config_router

    modules = (provider_settings, env_registry, system_environment, config_router)
    for module in modules:
        importlib.reload(module)
    yield config_router
    registry.unregister(FAKE)
    for module in modules:
        importlib.reload(module)


def _config_api(config_router: Any, db: FakeSession) -> tuple[TestClient, dict[str, str]]:
    db.rows["users"] = [User(id="usr_admin", username="admin", password_hash="x", password_must_change=False)]
    app = FastAPI()
    key = secrets.token_bytes(32)
    app.state.signing_key = key
    app.include_router(config_router.router)

    async def _db() -> FakeSession:
        return db

    app.dependency_overrides[get_session] = _db
    token, _ = issue_access_token("usr_admin", "admin", key)
    return TestClient(app), {"Authorization": f"Bearer {token}"}


def test_settings_reach_the_config_api_masked_and_typed(composed: Any) -> None:
    db = FakeSession()
    cfg = _cfg()
    cfg.auto_transcode_on_idle, cfg.auto_rip_on_insert, cfg.block_on_miss = False, True, True
    db.rows["config"] = [cfg]
    client, auth = _config_api(composed, db)
    sent = {FAKE: {"api_key": HIDDEN_SECRET, "enabled": False, "base_url": "http://elsewhere.lan"}}
    with client:
        got = client.get("/api/config", headers=auth).json()["provider_settings"][FAKE]
        patched = client.patch("/api/config", json={"provider_settings": sent}, headers=auth)
        cleared = client.patch("/api/config", json={"provider_settings": {FAKE: {"api_key": ""}}}, headers=auth)
        schemas = client.app.openapi()["components"]["schemas"]  # type: ignore[attr-defined]
    # Its env-overridable base URL is deployment configuration: neither shown nor taken.
    assert got == {"api_key": HIDDEN_SECRET, "enabled": True}
    assert patched.status_code == 200, patched.text
    assert patched.json()["provider_settings"][FAKE] == {"api_key": HIDDEN_SECRET, "enabled": False}
    assert cleared.json()["provider_settings"][FAKE]["api_key"] is None
    assert db.rows["config"][0].provider_settings[FAKE] == {"enabled": False}
    # Switched off in its settings, identify no longer uses it.
    assert registry.spec(FAKE).configured(db.rows["config"][0]) is False  # type: ignore[union-attr]
    assert schemas["ProviderSettings"]["properties"][FAKE] == {"$ref": "#/components/schemas/FakeprovSettings"}
    assert schemas["FakeprovSettings"]["required"] == ["api_key", "enabled"]
    assert set(schemas["FakeprovSettingsUpdate"]["properties"]) == {"api_key", "enabled"}


def test_its_env_setting_is_composed_into_the_environment(composed: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from arm_backend import env_registry
    from arm_backend.metadata.providers.settings import env_setting_values, env_settings

    from arm_backend import system_environment

    base = env_registry.ENV_REGISTRY[BASE_ENV]
    assert (base.group, base.url, base.secret) == ("Providers", True, False)
    monkeypatch.setenv(BASE_ENV, "https://fakeprov.test/mirror")
    monkeypatch.setenv(TOKEN_ENV, "s3cret")
    mine = {name: (value, from_env) for name, value, from_env in env_setting_values()}
    assert mine[BASE_ENV] == ("https://fakeprov.test/mirror", True)
    assert _base() == "https://fakeprov.test/mirror"
    # Its token env field, not declared public, is masked in the environment report.
    assert env_registry.ENV_REGISTRY[TOKEN_ENV].secret and env_settings()[TOKEN_ENV].secret
    token = system_environment._view(TOKEN_ENV, mine[TOKEN_ENV][0], True, None, 0)
    assert (token.value, token.secret, token.is_set) == (None, True, True)
    shown = system_environment._view(BASE_ENV, mine[BASE_ENV][0], True, None, 0)
    assert shown.value == "https://fakeprov.test/mirror"


def test_job_page_searches_and_details_the_provider(web: _Web) -> None:
    client, auth = _job_page(web)
    with client:
        found = client.get("/api/metadata/search", params={"title": "night", "type": "tv"}, headers=auth)
        detail = client.get("/api/metadata/details", params={"provider": FAKE, "type": "tv", "id": "7"}, headers=auth)
    assert found.status_code == 200 and [c["title"] for c in found.json()["candidates"]] == ["Night Stalker"]
    assert found.json()["candidates"][0]["provider"] == FAKE
    assert detail.status_code == 200 and detail.json()["candidates"][0]["provider_id"] == "7"
    assert web.paths == ["/api/search", "/api/shows/7"]


def test_provider_list_and_id_keys_take_in_the_provider(web: _Web) -> None:
    client, auth = _job_page(web)
    with client:
        listed = client.get("/api/metadata/providers", headers=auth).json()
    [fake] = [p for p in listed if p["id"] == FAKE]
    assert (fake["label"], fake["id_key"], fake["kinds"]) == ("Fake provider", KEY, ["tv"])
    assert fake["capabilities"] == ["search", "episodes", "fingerprints", "fills_ids"]
    assert [(f["name"], f["type"], f["read_only"]) for f in fake["settings_fields"]] == [
        ("api_key", "secret", False),
        ("enabled", "bool", False),
    ]
    assert (
        fake["requires_key"] == "api_key" and fake["settings_fields"][0]["signup_url"] == "https://fakeprov.test/keys"
    )
    assert checked_ids({KEY: "7", "imdb": "tt0071003"}) == {KEY: "7", "imdb": "tt0071003"}
    assert registry.names_a_show({KEY: "7"})


async def test_fake_provider_needs_no_shared_changes(web: _Web) -> None:
    # Retrieve: searched, its id asks it for details (the runtime), and it answers akas.
    facts = disc(text("NIGHT_STALKER"), p_tv=0.9, episodic=True, episode_seconds=50 * 60)
    [cand] = await retrieve(
        facts, build_queries(facts), ("tv",), _providers(web), profile=PROFILES[IdentifyProfileId.TV]
    )
    assert [m.provider for m in cand.members] == [FAKE]
    assert cand.runtimes == (50.0,) and "Kolchak" in cand.titles
    assert web.paths == ["/api/search", "/api/shows/7", "/api/shows/7/akas"]

    # The id fill: the provider fills ids by its own id.
    filled = await fill_ids(_verdict({KEY: "7"}), _providers(web))
    assert filled.top is not None and filled.top.candidate.ids["imdb"] == "tt0071003"
    assert web.paths[-1] == "/api/shows/7/ids"

    # Episode placement through the runner's provider builder, over the provider's own session.
    services, sessions = _wiring(web)
    runner = PlacementRunner(
        None,  # type: ignore[arg-type]
        settle=None,  # type: ignore[arg-type]
        verdict_loader=None,  # type: ignore[arg-type]
        episode_providers=partial(registry.build_episode_providers, services, sessions=sessions),
    )
    episode_providers = runner.providers(_cfg())
    assert episode_providers[FAKE].session is SESSION  # type: ignore[attr-defined]
    ctx = episode_ctx(cfg=_cfg(), show_ids={KEY: "7"}, episode_providers=dict(episode_providers))
    [placed] = await EpisodeRuntimePlacer().run(episode_facts(), None, ctx)
    assert placed.source == f"placement:episode_runtime:{FAKE}" and placed.status == "ok"
    assert placed.inputs["show_id"] == "7"
    # Pinned, it is asked first even when the operator's list leaves it out.
    pinned_ctx = episode_ctx(
        cfg=_cfg(episode_sources=["tvmaze"]),
        show_ids={KEY: "7"},
        episode_providers=dict(episode_providers),
        pinned=FAKE,
    )
    [pinned] = await EpisodeRuntimePlacer().run(episode_facts(), None, pinned_ctx)
    assert (pinned.source, pinned.status) == (f"placement:episode_runtime:{FAKE}", "ok")
    assert web.paths[-1] == "/api/shows/7/seasons/1"

    # The fingerprint strategy: the disc's fingerprint of the provider's algorithm, looked up there.
    strategy = FingerprintStrategy()
    fp_disc = video_disc(**{ALGO: "abc"})
    assert strategy.applies_to(fp_disc, _cfg()) is None
    found = await strategy.run(fp_disc, _providers(web))
    assert [c.title for c in found.candidates] == ["Kolchak"]
    assert web.paths[-1] == f"/api/fingerprints/{ALGO}/abc"


async def test_switched_off_it_is_absent_from_search_details_placement_and_browse(web: _Web) -> None:
    """The provider's own switch, read from its settings, is honoured on every path that asks it."""
    from fastapi import HTTPException

    from arm_backend.routers import identity as identity_router

    off = _cfg(enabled=False)
    client, auth = _job_page(web, off)
    with client:
        chosen = client.get("/api/metadata/search", params={"title": "x", "type": "tv", "provider": FAKE}, headers=auth)
        ranked = client.get("/api/metadata/search", params={"title": "x", "type": "tv"}, headers=auth)
        detail = client.get("/api/metadata/details", params={"provider": FAKE, "type": "tv", "id": "7"}, headers=auth)
    assert (chosen.status_code, chosen.json()["detail"]) == (400, f"{FAKE} is switched off")
    assert ranked.status_code == 400
    assert detail.json() == {"candidates": [], "detail": f"{FAKE} is switched off", "has_more": False}

    services, sessions = _wiring(web)
    providers = registry.build_episode_providers(services, off, sessions)
    ctx = episode_ctx(cfg=off, show_ids={KEY: "7"}, episode_providers=providers, pinned=FAKE)
    [skipped] = await EpisodeRuntimePlacer().run(episode_facts(), None, ctx)
    assert (skipped.status, skipped.evidence["detail"]) == ("skipped", f"{FAKE} is switched off")

    # The episode match asks it for no show id, and browsing its episodes is refused.
    assert FAKE not in usable_listers(providers, off)
    assert usable_listers(providers, off, only=FAKE) == {}
    assert usable_listers(providers, _cfg(), only=FAKE) == {FAKE: providers[FAKE]}
    job = Job(id="job_1", drive_id="drv_1", disc_type=DiscType.BLURAY, status=JobStatus.IDENTIFIED)
    with pytest.raises(HTTPException) as refused:
        await identity_router._browse_show_id(providers[FAKE], off, job, registry.spec(FAKE))  # type: ignore[arg-type]
    assert (refused.value.status_code, refused.value.detail) == (409, f"{FAKE}: {FAKE} is switched off")
    assert web.paths == []


async def test_image_host_and_scheduled_job_reach_the_proxy_and_startup(web: _Web) -> None:
    assert images_router._host_allowed(IMAGE_HOST)
    assert not images_router._host_allowed(f"evil.{IMAGE_HOST}")
    http = httpx.AsyncClient(transport=httpx.MockTransport(web))
    tasks = start_scheduled_jobs(http)
    assert [t.get_name() for t in tasks] == ["thediscdb refresh", "fakeprov refresh"]
    tasks[0].cancel()  # the real snapshot check is not under test
    for _ in range(3):
        await asyncio.sleep(0)
    await stop_scheduled_jobs(tasks)
    assert REFRESHED == [http]


# --- nothing outside the provider packages names a provider -----------------------------------------------------

PROVIDERS = ARM_BACKEND / "metadata" / "providers"
# The scan covers `arm_backend` only, and matches whole names in string constants, keyword arguments and attributes,
# plus imports. It does not see bare identifiers, fragments of longer strings (f-strings, messages), display labels,
# `arm_common` or ui-neu.
# Strategy ids are stored values (claim sources `work:<strategy>`, profiles); the TheDiscDB release strategy's id is
# also a provider id. "imdb" is also the name of an identification method in the job log.
_STRATEGY_IDS = {
    ("identify/work/strategies/thediscdb.py", "thediscdb"),
    ("identify/profiles.py", "thediscdb"),
    ("identify/events.py", "thediscdb"),
    ("identify/events.py", "imdb"),
    ("job_events.py", "imdb"),
}
# Values in the API contract (OpenAPI enums): the rating sources a record's facts name.
_API_ENUMS = {
    ("metadata/facts.py", "imdb"),
    ("metadata/facts.py", "tmdb"),
    ("metadata/facts.py", "tvmaze"),
}


def _provider_names() -> frozenset[str]:
    names: set[str] = set()
    for provider in registry.specs():
        names |= {provider.id, *provider.aux_id_keys}
        names |= {provider.id_key} if provider.id_key else set()
        names |= {provider.service} if provider.service else set()
    return frozenset(names)


def _named_in(node: ast.AST) -> str | None:
    """The string constant, keyword argument or attribute name `node` is, if any."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.keyword):
        return node.arg
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def _imported(node: ast.AST) -> tuple[str, ...]:
    if isinstance(node, ast.Import):
        return tuple(alias.name for alias in node.names)
    if isinstance(node, ast.ImportFrom) and node.module:
        return (node.module, *(f"{node.module}.{alias.name}" for alias in node.names))
    return ()


def _named(path: Path, names: frozenset[str], root: Path = ARM_BACKEND) -> set[tuple[str, str]]:
    """Every string constant, keyword argument and attribute in `path` that is a provider id or id key."""
    rel = path.relative_to(root).as_posix()
    found = {_named_in(node) for node in ast.walk(ast.parse(path.read_text()))}
    return {(rel, name) for name in found & names}


def _package_imports(path: Path, package_ids: frozenset[str], root: Path = ARM_BACKEND) -> set[tuple[str, str]]:
    """Every import in `path` of a provider package or one of its modules."""
    rel = path.relative_to(root).as_posix()
    prefixes = tuple(f"arm_backend.metadata.providers.{pid}" for pid in package_ids)
    return {
        (rel, module)
        for node in ast.walk(ast.parse(path.read_text()))
        for module in _imported(node)
        if module.startswith(prefixes)
    }


def _outside_the_packages() -> list[Path]:
    return [f for f in sorted(ARM_BACKEND.rglob("*.py")) if not f.is_relative_to(PROVIDERS)]


def test_only_the_provider_packages_name_a_provider() -> None:
    names = _provider_names()
    assert {"tmdb", "tvdb", "tvmaze", "omdb", "musicbrainz", "arm_server", "thediscdb", "imdb", "tmdb_kind"} <= names
    named = set().union(*(_named(f, names) for f in _outside_the_packages()))
    assert named - _STRATEGY_IDS - _API_ENUMS == set()
    # Every allowed entry is still needed: a stale one would let a new provider name slip through unnoticed.
    assert _STRATEGY_IDS | _API_ENUMS <= named


def test_only_the_provider_index_imports_a_provider_package() -> None:
    package_ids = frozenset(p.name for p in PROVIDERS.iterdir() if (p / "__init__.py").exists())
    assert package_ids == {s.id for s in registry.specs()}
    imports = set().union(*(_package_imports(f, package_ids) for f in _outside_the_packages()))
    assert imports == set()


def test_the_scan_sees_names_and_imports(tmp_path: Path) -> None:
    probe = tmp_path / "probe.py"
    probe.write_text(
        "import arm_backend.metadata.providers.tmdb\n"
        "from arm_backend.metadata.providers.tvdb import client\n"
        "from arm_backend.metadata.providers.registry import spec\n"
        "f(tvdb=1).tmdb\n"
        "g('omdb')\n"
    )
    names = frozenset({"tvdb", "tmdb", "omdb"})
    assert _named(probe, names, tmp_path) == {("probe.py", "tvdb"), ("probe.py", "tmdb"), ("probe.py", "omdb")}
    assert {m for _, m in _package_imports(probe, frozenset({"tmdb", "tvdb"}), tmp_path)} == {
        "arm_backend.metadata.providers.tmdb",
        "arm_backend.metadata.providers.tvdb",
        "arm_backend.metadata.providers.tvdb.client",
    }
