"""The CPU and audio transcode pool limits on the config API, and the ceiling's default."""

from __future__ import annotations

import secrets

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from arm_backend.config import Settings
from arm_backend.constants import CONFIG_SINGLETON_ID
from arm_backend.db import get_session
from arm_backend.jwt_utils import issue_access_token
from arm_backend.routers import config as config_router
from arm_backend.seeders import _seed_config_singleton
from arm_common import Config, RetentionPolicy, User

from tests._fakes import FakeSession

KEYS = ("max_parallel_cpu_transcodes", "max_parallel_audio_transcodes")


def _client(db: FakeSession) -> tuple[TestClient, dict[str, str]]:
    key = secrets.token_bytes(32)
    db.rows["config"] = [
        Config(
            id=CONFIG_SINGLETON_ID,
            auto_transcode_on_idle=False,
            auto_rip_on_insert=True,
            block_on_miss=True,
            default_retention_policy=RetentionPolicy.PRUNE_AFTER_SESSION,
            notification_apprise_urls=[],
            notifications_enabled=False,
        )
    ]
    db.rows.setdefault("users", []).append(
        User(id="usr_admin", username="admin", password_hash="x", password_must_change=False)
    )
    app = FastAPI()
    app.state.signing_key = key
    app.include_router(config_router.router)

    async def _override_session() -> FakeSession:
        return db

    app.dependency_overrides[get_session] = _override_session
    token, _ = issue_access_token("usr_admin", "admin", key)
    return TestClient(app), {"Authorization": f"Bearer {token}"}


def test_pool_settings_round_trip() -> None:
    client, auth = _client(FakeSession())
    with client:
        r = client.patch(
            "/api/config", json={"max_parallel_cpu_transcodes": 2, "max_parallel_audio_transcodes": 4}, headers=auth
        )
        assert r.status_code == 200, r.text
        body = client.get("/api/config", headers=auth).json()
    assert (body["max_parallel_cpu_transcodes"], body["max_parallel_audio_transcodes"]) == (2, 4)


@pytest.mark.parametrize("key", KEYS)
@pytest.mark.parametrize("value", [0, -1, None])
def test_pool_settings_reject_zero_negative_and_null(key: str, value: int | None) -> None:
    client, auth = _client(FakeSession())
    with client:
        r = client.patch("/api/config", json={key: value}, headers=auth)
    assert r.status_code == 400
    assert r.json()["detail"] == f"{key} must be a positive integer"


def test_pool_settings_defaults() -> None:
    client, auth = _client(FakeSession())
    with client:
        body = client.get("/api/config", headers=auth).json()
    assert (body["max_parallel_cpu_transcodes"], body["max_parallel_audio_transcodes"]) == (1, 8)


def test_ceiling_default_is_16() -> None:
    assert Settings.model_fields["MAX_PARALLEL_TRANSCODES"].default == 16


async def test_fresh_seed_stores_the_ceiling_default_and_keeps_an_existing_value(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The seeder reads the loaded settings; pin the ceiling to its default so a
    # MAX_PARALLEL_TRANSCODES in the environment does not leak in.
    from arm_backend import config as config_mod

    monkeypatch.setattr(
        config_mod.settings, "MAX_PARALLEL_TRANSCODES", Settings.model_fields["MAX_PARALLEL_TRANSCODES"].default
    )
    db = FakeSession()
    await _seed_config_singleton(db)  # type: ignore[arg-type]
    (cfg,) = [r for r in db.added if isinstance(r, Config)]
    assert cfg.max_parallel_transcodes == 16

    db2 = FakeSession()
    db2.rows["config"] = [Config(id=CONFIG_SINGLETON_ID, max_parallel_transcodes=1)]
    await _seed_config_singleton(db2)  # type: ignore[arg-type]
    assert db2.rows["config"][0].max_parallel_transcodes == 1
