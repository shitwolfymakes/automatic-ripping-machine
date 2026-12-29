"""TheDiscDB's settings (`provider_settings.thediscdb`) and the disc-reading switches round-trip through GET/PATCH
/api/config; the refresh time TheDiscDB writes itself is shown but never patched."""

from __future__ import annotations

import secrets
from datetime import datetime, timezone


from fastapi import FastAPI
from fastapi.testclient import TestClient

import pytest

from arm_backend.db import get_session
from arm_backend.jwt_utils import issue_access_token
from arm_backend.routers import config as config_router
from arm_common import Config, User

from tests._fakes import FakeSession


@pytest.fixture
def signing_key() -> bytes:
    return secrets.token_bytes(32)


def _seed(db: FakeSession) -> None:
    db.rows["config"] = [
        Config(
            id=1,
            provider_settings={"thediscdb": {"enabled": True, "refresh_days": 7}},
            auto_transcode_on_idle=False,
            auto_rip_on_insert=True,
            block_on_miss=True,
            notification_apprise_urls=[],
            notifications_enabled=False,
        )
    ]
    db.rows.setdefault("users", []).append(
        User(id="usr_admin", username="admin", password_hash="x", password_must_change=False)
    )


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


def _thediscdb(db: FakeSession) -> dict:
    return db.rows["config"][0].provider_settings["thediscdb"]


def test_get_config_reflects_thediscdb_enabled(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    refreshed = datetime(2026, 12, 1, tzinfo=timezone.utc)
    db.rows["config"][0].provider_settings = {"thediscdb": {"enabled": False, "refreshed_at": refreshed.isoformat()}}
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get("/api/config", headers=_auth(token))
    assert r.status_code == 200, r.text
    got = r.json()["provider_settings"]["thediscdb"]
    assert (got["enabled"], got["refresh_days"]) == (False, 7)
    assert datetime.fromisoformat(got["refreshed_at"]) == refreshed


def test_thediscdb_enabled_round_trips(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    body = {"provider_settings": {"thediscdb": {"enabled": False}}}
    with TestClient(app) as c:
        patched = c.patch("/api/config", json=body, headers=_auth(token))
        got = c.get("/api/config", headers=_auth(token))
    assert patched.status_code == 200, patched.text
    # The write stores the real value, and leaves the other settings as they were.
    assert _thediscdb(db) == {"enabled": False, "refresh_days": 7}
    assert got.json()["provider_settings"]["thediscdb"]["enabled"] is False


def test_thediscdb_refresh_days_round_trips(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    body = {"provider_settings": {"thediscdb": {"refresh_days": 3}}}
    with TestClient(app) as c:
        patched = c.patch("/api/config", json=body, headers=_auth(token))
        got = c.get("/api/config", headers=_auth(token))
    assert patched.status_code == 200, patched.text
    assert _thediscdb(db)["refresh_days"] == 3
    assert got.json()["provider_settings"]["thediscdb"]["refresh_days"] == 3


def test_a_patch_never_writes_the_refresh_time(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    body = {"provider_settings": {"thediscdb": {"refreshed_at": "2020-01-01T00:00:00Z", "path": "/elsewhere"}}}
    with TestClient(app) as c:
        patched = c.patch("/api/config", json=body, headers=_auth(token))
    assert patched.status_code == 200, patched.text
    assert _thediscdb(db) == {"enabled": True, "refresh_days": 7}
    assert "path" not in patched.json()["provider_settings"]["thediscdb"]


@pytest.mark.parametrize("sent", [{"refresh_days": 0}, {"refresh_days": None}, {"enabled": None}])
def test_a_bad_thediscdb_setting_is_refused(signing_key: bytes, sent: dict) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.patch("/api/config", json={"provider_settings": {"thediscdb": sent}}, headers=_auth(token))
    assert r.status_code == 422, r.text
    # The message names the setting, as the column-era 400 did.
    [name] = sent
    assert r.json()["detail"][0]["msg"].startswith(f"thediscdb.{name}: ")
    assert _thediscdb(db) == {"enabled": True, "refresh_days": 7}


def test_rip_end_on_completion_message_defaults_off_and_round_trips(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        before = c.get("/api/config", headers=_auth(token))
        patched = c.patch("/api/config", json={"rip_end_on_completion_message": True}, headers=_auth(token))
        got = c.get("/api/config", headers=_auth(token))
    assert before.json()["rip_end_on_completion_message"] is False
    assert patched.status_code == 200, patched.text
    assert db.rows["config"][0].rip_end_on_completion_message is True
    assert got.json()["rip_end_on_completion_message"] is True


def test_rip_end_on_completion_message_rejects_a_non_bool(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.patch("/api/config", json={"rip_end_on_completion_message": "maybe"}, headers=_auth(token))
    assert r.status_code == 422


def test_rip_method_defaults_to_mkv_all_and_round_trips(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        before = c.get("/api/config", headers=_auth(token))
        patched = c.patch("/api/config", json={"rip_method": "per_title"}, headers=_auth(token))
        got = c.get("/api/config", headers=_auth(token))
    assert before.json()["rip_method"] == "mkv_all"
    assert patched.status_code == 200, patched.text
    assert db.rows["config"][0].rip_method == "per_title"
    assert got.json()["rip_method"] == "per_title"


@pytest.mark.parametrize("value", ["sometimes", None])
def test_rip_method_rejects_an_unknown_value_and_null(signing_key: bytes, value: str | None) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.patch("/api/config", json={"rip_method": value}, headers=_auth(token))
    assert r.status_code in (400, 422)
    assert db.rows["config"][0].rip_method == "mkv_all"


def test_rip_auto_full_disc_percent_defaults_to_50_and_round_trips(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        before = c.get("/api/config", headers=_auth(token))
        patched = [
            c.patch("/api/config", json={"rip_auto_full_disc_percent": v}, headers=_auth(token)).status_code
            for v in (0, 100, 40)
        ]
        got = c.get("/api/config", headers=_auth(token))
    assert before.json()["rip_auto_full_disc_percent"] == 50
    assert patched == [200, 200, 200]
    assert got.json()["rip_auto_full_disc_percent"] == 40


@pytest.mark.parametrize("value", [-1, 101, None])
def test_rip_auto_full_disc_percent_rejects_what_is_no_percentage(signing_key: bytes, value: int | None) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.patch("/api/config", json={"rip_auto_full_disc_percent": value}, headers=_auth(token))
    assert r.status_code == 400
    assert db.rows["config"][0].rip_auto_full_disc_percent == 50
