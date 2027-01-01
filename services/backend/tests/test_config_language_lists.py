"""The preferred-language lists (config.audio_languages / subtitle_languages) through the config API: ISO 639-2/B
codes are stored as the /T codes HandBrake matches; codes HandBrake cannot know are refused."""

from __future__ import annotations

import secrets

from fastapi import FastAPI
from fastapi.testclient import TestClient

from arm_backend.constants import CONFIG_SINGLETON_ID
from arm_backend.db import get_session
from arm_backend.jwt_utils import issue_access_token
from arm_backend.routers import config as config_router
from arm_common import Config, User
from tests._fakes import FakeSession


def _config() -> Config:
    return Config(
        id=CONFIG_SINGLETON_ID,
        auto_transcode_on_idle=False,
        auto_rip_on_insert=True,
        block_on_miss=True,
        notification_apprise_urls=[],
        notifications_enabled=False,
        session_signing_key=b"x" * 32,
    )


def _config_app(db: FakeSession) -> tuple[FastAPI, dict[str, str]]:
    key = secrets.token_bytes(32)
    app = FastAPI()
    app.state.signing_key = key
    app.include_router(config_router.router)

    async def _override_session() -> FakeSession:
        return db

    app.dependency_overrides[get_session] = _override_session
    db.rows.setdefault("users", []).append(
        User(id="usr_admin", username="admin", password_hash="x", password_must_change=False)
    )
    token, _ = issue_access_token("usr_admin", "admin", key)
    return app, {"Authorization": f"Bearer {token}"}


def test_language_lists_normalise_b_codes() -> None:
    db = FakeSession()
    db.rows["config"] = [_config()]
    app, auth = _config_app(db)
    with TestClient(app) as client:
        r = client.patch(
            "/api/config", json={"subtitle_languages": ["fre", "eng"], "audio_languages": ["GER"]}, headers=auth
        )
    assert r.status_code == 200, r.text
    assert r.json()["subtitle_languages"] == ["fra", "eng"]
    assert r.json()["audio_languages"] == ["deu"]
    assert db.rows["config"][0].subtitle_languages == ["fra", "eng"]


def test_language_lists_reject_unknown_codes() -> None:
    db = FakeSession()
    db.rows["config"] = [_config()]
    app, auth = _config_app(db)
    with TestClient(app) as client:
        r = client.patch("/api/config", json={"audio_languages": ["engl"]}, headers=auth)
    assert r.status_code == 400, r.text
    assert "not ISO 639-2" in r.json()["detail"]
