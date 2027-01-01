"""GET /api/config masks secret-tier fields with HIDDEN_SECRET.

Non-set (None) secrets remain None; set secrets become '<hidden>'.
The secret-key set is derived from the registry, not hardcoded.
"""

from __future__ import annotations

import secrets
from datetime import datetime, timezone


from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from arm_backend.db import get_session
from arm_backend.jwt_utils import issue_access_token
from arm_backend.routers import config as config_router
from arm_backend.constants import CONFIG_SINGLETON_ID
from arm_common import Config, DiscType, Job, JobStatus, User
from arm_common.secrets import HIDDEN_SECRET

from tests._fakes import FakeSession


@pytest.fixture
def signing_key() -> bytes:
    return secrets.token_bytes(32)


def _seed(db: FakeSession, **kwargs) -> None:
    keys = {p: {"api_key": kwargs.pop(f"{p}_key")} for p in ("tmdb", "omdb", "tvdb") if f"{p}_key" in kwargs}
    row = Config(
        id=CONFIG_SINGLETON_ID,
        provider_settings=keys,
        makemkv_key=kwargs.pop("makemkv_key", None),
        auto_transcode_on_idle=False,
        auto_rip_on_insert=True,
        block_on_miss=True,
        notification_apprise_urls=[],
        notifications_enabled=False,
    )
    for k, v in kwargs.items():
        setattr(row, k, v)
    db.rows["config"] = [row]
    db.rows.setdefault("users", []).append(
        User(id="usr_admin", username="admin", password_hash="x", password_must_change=False)
    )


def _stored_key(db: FakeSession, provider: str) -> str | None:
    return db.rows["config"][0].provider_settings.get(provider, {}).get("api_key")


def _make_app(signing_key: bytes, db: FakeSession) -> tuple[FastAPI, str]:
    app = FastAPI()
    app.state.signing_key = signing_key
    app.include_router(config_router.router)

    async def _override_session() -> FakeSession:
        return db

    app.dependency_overrides[get_session] = _override_session
    token, _ = issue_access_token("usr_admin", "admin", signing_key)
    return app, token


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_get_config_masks_set_secrets(signing_key):
    db = FakeSession()
    _seed(db, tmdb_key="sk-real", omdb_key="omdb-real", makemkv_key="M-real")
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get("/api/config", headers=_auth(token))
    body = r.json()
    assert r.status_code == 200, r.text
    assert body["provider_settings"]["tmdb"]["api_key"] == HIDDEN_SECRET
    assert body["provider_settings"]["omdb"]["api_key"] == HIDDEN_SECRET
    assert body["makemkv_key"] == HIDDEN_SECRET
    assert body["search_provider_movie"] != HIDDEN_SECRET  # non-secret never masked
    # Deployment configuration (a provider's API base URL) is no provider setting: never in the view.
    assert body["provider_settings"]["tmdb"] == {"api_key": HIDDEN_SECRET}
    assert "tvmaze" not in body["provider_settings"]


def test_env_urls_with_credentials_appear_nowhere(signing_key, monkeypatch):
    """A mirror URL may carry credentials; neither the config view nor the provider list ever shows an
    env-overridable field."""
    monkeypatch.setenv("ARM_TMDB_BASE_URL", "https://user:s3cret@mirror.lan/3")
    monkeypatch.setenv("arm_tvmaze_base_url", "https://tv:s3cret@mirror.lan")
    monkeypatch.setenv("ARM_THEDISCDB_PATH", "/srv/s3cret")
    from arm_backend.routers import metadata as metadata_router

    db = FakeSession()
    _seed(db, tmdb_key="sk-real")
    app, token = _make_app(signing_key, db)
    app.include_router(metadata_router.router)
    with TestClient(app) as c:
        config = c.get("/api/config", headers=_auth(token))
        providers = c.get("/api/metadata/providers", headers=_auth(token))
    assert config.status_code == providers.status_code == 200
    for body in (config.text, providers.text):
        assert "s3cret" not in body and "mirror.lan" not in body and "base_url" not in body


def test_get_config_unset_secret_is_null_not_hidden(signing_key):
    db = FakeSession()
    _seed(db, tmdb_key=None)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get("/api/config", headers=_auth(token))
    assert r.json()["provider_settings"]["tmdb"]["api_key"] is None
    assert r.json()["provider_settings"]["tvdb"]["api_key"] is None


def test_secret_keys_match_registry():
    from arm_backend.routers.config import _SECRET_KEYS

    # Provider keys are masked by their settings' `SecretStr` fields, not by this column list.
    assert _SECRET_KEYS == {"makemkv_key"}


def test_tvdb_api_key_is_masked(signing_key):
    db = FakeSession()
    _seed(db, tvdb_key="tvdb-real")
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get("/api/config", headers=_auth(token))
    assert r.json()["provider_settings"]["tvdb"]["api_key"] == HIDDEN_SECRET


def _patch_key(signing_key: bytes, db: FakeSession, value: str | None) -> None:
    app, token = _make_app(signing_key, db)
    body = {"provider_settings": {"tmdb": {"api_key": value}}}
    with TestClient(app) as c:
        r = c.patch("/api/config", json=body, headers=_auth(token))
    assert r.status_code == 200, r.text


def test_patch_hidden_preserves_stored_secret(signing_key):
    db = FakeSession()
    _seed(db, tmdb_key="sk-real", omdb_key="omdb-real")
    _patch_key(signing_key, db, HIDDEN_SECRET)
    assert _stored_key(db, "tmdb") == "sk-real"  # preserved, NOT "<hidden>"
    assert _stored_key(db, "omdb") == "omdb-real"  # a provider the body leaves out keeps its settings


def test_patch_real_value_updates_secret(signing_key):
    db = FakeSession()
    _seed(db, tmdb_key="sk-real")
    _patch_key(signing_key, db, "sk-new")
    assert _stored_key(db, "tmdb") == "sk-new"


@pytest.mark.parametrize("value", ["", None])
def test_patch_empty_clears_secret(signing_key, value):
    db = FakeSession()
    _seed(db, tmdb_key="sk-real")
    _patch_key(signing_key, db, value)
    assert _stored_key(db, "tmdb") is None


def test_patch_hidden_preserves_the_stored_makemkv_key(signing_key):
    db = FakeSession()
    _seed(db, makemkv_key="M-real")
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.patch("/api/config", json={"makemkv_key": HIDDEN_SECRET}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["makemkv_key"] == HIDDEN_SECRET
    assert db.rows["config"][0].makemkv_key == "M-real"  # preserved, NOT "<hidden>"


# --- timed review gate: un-pause resets held discs' countdown -----------------


def _held_job(job_id: str) -> Job:
    return Job(
        id=job_id,
        drive_id="drv_x",
        disc_type=DiscType.DVD,
        status=JobStatus.AWAITING_REVIEW,
        wait_start_time=datetime(2020, 1, 1, tzinfo=timezone.utc),  # long-expired
    )


def test_unpause_resets_held_review_countdowns(signing_key):
    """Flipping ripping_paused ON -> OFF gives held awaiting_review discs a FRESH
    wait_start_time so they don't auto-rip instantly on un-pause."""
    db = FakeSession()
    _seed(db, ripping_paused=True, hold_for_review=True)
    held = _held_job("job_01JZXR7K3M5Q8N4VWA0000U01")
    db.rows["jobs"] = [held]
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.patch("/api/config", json={"ripping_paused": False}, headers=_auth(token))
    assert r.status_code == 200, r.text
    # wait_start_time was bumped to ~now (no longer the 2020 expired anchor).
    assert held.wait_start_time > datetime(2025, 1, 1, tzinfo=timezone.utc)


def test_pause_does_not_touch_countdowns(signing_key):
    """Pausing (OFF -> ON), or any non-unpause PATCH, leaves wait_start_time alone."""
    db = FakeSession()
    _seed(db, ripping_paused=False, hold_for_review=True)
    held = _held_job("job_01JZXR7K3M5Q8N4VWA0000U02")
    original = held.wait_start_time
    db.rows["jobs"] = [held]
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.patch("/api/config", json={"ripping_paused": True}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert held.wait_start_time == original  # unchanged on pause
