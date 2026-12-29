"""POST /api/system/thediscdb/refresh: rebuild the TheDiscDB snapshot index on demand."""

from __future__ import annotations

import secrets
from datetime import datetime

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from arm_backend.db import get_session
from arm_backend.jwt_utils import issue_access_token
from arm_backend.metadata.providers.settings_model import settings_for
from arm_backend.metadata.providers.thediscdb import routes
from arm_backend.metadata.providers.thediscdb.settings import TheDiscDbSettings
from arm_common import Config, User
from arm_common.models.user import GUEST_ROLE
from tests._fakes import FakeSession


@pytest.fixture
def signing_key() -> bytes:
    return secrets.token_bytes(32)


def _seed(db: FakeSession) -> None:
    db.rows["users"] = [
        User(id="usr_admin", username="admin", password_hash="x", password_must_change=False),
        User(
            id="usr_guest",
            username="guest",
            password_hash="x",
            password_must_change=False,
            role=GUEST_ROLE,
            disabled=False,
        ),
    ]
    db.rows["config"] = [Config(id=1, provider_settings={"thediscdb": {"refresh_days": 3}})]


def _refreshed_at(db: FakeSession) -> datetime | None:
    return settings_for(db.rows["config"][0], TheDiscDbSettings).refreshed_at


def _make_app(signing_key: bytes, db: FakeSession) -> tuple[FastAPI, str]:
    app = FastAPI()
    app.state.signing_key = signing_key
    app.include_router(routes.router)

    async def _override() -> FakeSession:
        return db

    app.dependency_overrides[get_session] = _override
    token, _ = issue_access_token("usr_admin", "admin", signing_key)
    return app, token


def _auth(t: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {t}"}


def test_thediscdb_refresh_now_returns_count_and_persists_refreshed_at(signing_key: bytes, monkeypatch) -> None:
    async def _fake(http, path):  # noqa: ANN001, ANN202 — matches thediscdb_refresh signature
        assert str(path) == "/srv/thediscdb"
        return 4724

    monkeypatch.setattr(routes, "thediscdb_refresh", _fake)
    monkeypatch.setenv("ARM_THEDISCDB_PATH", "/srv/thediscdb")
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    app.state.http = object()
    with TestClient(app) as c:
        r = c.post("/api/system/thediscdb/refresh", headers=_auth(token))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["discs"] == 4724
    assert datetime.fromisoformat(body["refreshed_at"])
    assert _refreshed_at(db) == datetime.fromisoformat(body["refreshed_at"])
    assert db.rows["config"][0].provider_settings["thediscdb"]["refresh_days"] == 3


def test_thediscdb_refresh_now_maps_failure_to_502(signing_key: bytes, monkeypatch) -> None:
    async def _fake(http, path):  # noqa: ANN001, ANN202 — matches thediscdb_refresh signature
        raise RuntimeError("down")

    monkeypatch.setattr(routes, "thediscdb_refresh", _fake)
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    app.state.http = object()
    with TestClient(app) as c:
        r = c.post("/api/system/thediscdb/refresh", headers=_auth(token))
    assert r.status_code == 502, r.text
    assert _refreshed_at(db) is None


def test_thediscdb_refresh_now_409_when_the_lock_is_taken_after_the_check(signing_key: bytes, monkeypatch) -> None:
    """The daily loop can take the lock between the running check and the
    call; refresh then raises RefreshBusy and the route still answers 409."""

    async def _busy(http, path):  # noqa: ANN001, ANN202 — matches thediscdb_refresh signature
        raise routes.RefreshBusy("thediscdb refresh already in progress")

    monkeypatch.setattr(routes, "thediscdb_refresh", _busy)
    monkeypatch.setattr(routes, "thediscdb_refresh_running", lambda: False)
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    app.state.http = object()
    with TestClient(app) as c:
        r = c.post("/api/system/thediscdb/refresh", headers=_auth(token))
    assert r.status_code == 409
    assert "already in progress" in r.json()["detail"]


def test_thediscdb_refresh_now_409_while_refresh_running(signing_key: bytes, monkeypatch) -> None:
    """A manual refresh during the loop's (or another click's) build is refused."""
    called: list[bool] = []

    async def _fake(http, path):  # noqa: ANN001, ANN202 — matches thediscdb_refresh signature
        called.append(True)
        return 1

    monkeypatch.setattr(routes, "thediscdb_refresh", _fake)
    monkeypatch.setattr(routes, "thediscdb_refresh_running", lambda: True)
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    app.state.http = object()
    with TestClient(app) as c:
        r = c.post("/api/system/thediscdb/refresh", headers=_auth(token))
    assert r.status_code == 409, r.text
    assert "already in progress" in r.json()["detail"]
    assert called == []
    assert _refreshed_at(db) is None


def test_thediscdb_refresh_now_denied_for_guest(signing_key: bytes) -> None:
    """Refresh is a mutating route (network fetch + config write) — guests get 403."""
    db = FakeSession()
    _seed(db)
    app, _ = _make_app(signing_key, db)
    guest_token, _ = issue_access_token("usr_guest", "guest", signing_key)
    with TestClient(app) as c:
        r = c.post("/api/system/thediscdb/refresh", headers=_auth(guest_token))
    assert r.status_code == 403
