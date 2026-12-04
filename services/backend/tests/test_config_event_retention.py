"""event_retention_days: view default, validation bounds, round-trip."""

from __future__ import annotations

import secrets


import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from arm_backend.db import get_session
from arm_backend.jwt_utils import issue_access_token
from arm_backend.routers import config as config_router
from arm_common import Config, User
from arm_common.enums import RetentionPolicy

from tests._fakes import FakeSession


@pytest.fixture
def signing_key() -> bytes:
    return secrets.token_bytes(32)


def _seed(db: FakeSession) -> Config:
    # A bare in-memory Config carries None for server_default-only columns —
    # exactly the shape the view must coerce to the documented defaults.
    cfg = Config(
        id=1,
        auto_transcode_on_idle=False,
        auto_rip_on_insert=True,
        block_on_miss=True,
        default_retention_policy=RetentionPolicy.PRUNE_AFTER_SESSION,
        notification_apprise_urls=[],
        notifications_enabled=False,
    )
    db.rows["config"] = [cfg]
    db.rows["users"] = [User(id="usr_admin", username="admin", password_hash="x", password_must_change=False)]
    return cfg


def _make_app(signing_key: bytes, db: FakeSession) -> tuple[FastAPI, dict[str, str]]:
    app = FastAPI()
    app.state.signing_key = signing_key
    app.include_router(config_router.router)

    async def _override_session() -> FakeSession:
        return db

    app.dependency_overrides[get_session] = _override_session
    token, _ = issue_access_token("usr_admin", "admin", signing_key)
    return app, {"Authorization": f"Bearer {token}"}


def test_view_exposes_event_retention_default(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    app, auth = _make_app(signing_key, db)
    with TestClient(app) as client:
        body = client.get("/api/config", headers=auth).json()
    assert body["event_retention_days"] == 30


@pytest.mark.parametrize("days", [0, 1, 3650])
def test_update_sets_event_retention(signing_key: bytes, days: int) -> None:
    db = FakeSession()
    cfg = _seed(db)
    app, auth = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.patch("/api/config", json={"event_retention_days": days}, headers=auth)
        assert r.status_code == 200, r.text
        body = client.get("/api/config", headers=auth).json()
    # 0 is a real value (keep forever) and must survive the round-trip.
    assert cfg.event_retention_days == days
    assert body["event_retention_days"] == days


@pytest.mark.parametrize("days", [None, -1, 3651])
def test_update_rejects_out_of_range_event_retention(signing_key: bytes, days: int | None) -> None:
    db = FakeSession()
    cfg = _seed(db)
    app, auth = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.patch("/api/config", json={"event_retention_days": days}, headers=auth)
    assert r.status_code == 400
    assert r.json()["detail"] == "event_retention_days must be 0 to 3650 days"
    assert cfg.event_retention_days == 30
