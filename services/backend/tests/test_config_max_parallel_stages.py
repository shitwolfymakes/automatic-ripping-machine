"""Parallel stage copies (max_parallel_stages) on the config API: view default, PATCH validation, the reader."""

from __future__ import annotations

import secrets


from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from arm_backend.config import settings
from arm_backend.db import get_session
from arm_backend.transcode_queue import max_parallel_stages
from arm_backend.jwt_utils import issue_access_token
from arm_backend.routers import config as config_router
from arm_backend.constants import CONFIG_SINGLETON_ID
from arm_common import Config, RetentionPolicy, User

from tests._fakes import FakeSession


@pytest.fixture
def signing_key() -> bytes:
    return secrets.token_bytes(32)


def _seed(db: FakeSession) -> None:
    db.rows["config"] = [
        Config(
            id=CONFIG_SINGLETON_ID,
            tmdb_api_key=None,
            omdb_api_key=None,
            musicbrainz_user_agent=None,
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


def _patch(client: TestClient, token: str, body: dict) -> object:
    return client.patch("/api/config", json=body, headers=_auth(token))


def _row(db: FakeSession) -> Config:
    return db.rows["config"][0]


def test_config_view_has_max_parallel_stages_default(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.get("/api/config", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["max_parallel_stages"] == 1


@pytest.mark.parametrize(
    ("host_staging", "expected"),
    [("", False), ("/data/raw/.staging", False), ("/data/staging", True)],
)
def test_config_view_says_whether_a_stage_is_a_copy(
    signing_key: bytes, monkeypatch: pytest.MonkeyPatch, host_staging: str, expected: bool
) -> None:
    """Only staging on its own mount copies; inside raw a stage is a hard link and the limit has nothing to pace."""
    monkeypatch.setattr(settings, "ARM_HOST_RAW_PATH", "/data/raw")
    monkeypatch.setattr(settings, "ARM_HOST_STAGING_PATH", host_staging)
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.get("/api/config", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["stages_copy"] is expected


@pytest.mark.parametrize("value", [0, -1, None, 9, 500])
def test_patch_rejects_a_stage_limit_outside_one_to_eight(signing_key: bytes, value: int | None) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = _patch(client, token, {"max_parallel_stages": value})
    assert r.status_code == 400, r.text
    assert r.json()["detail"] == "max_parallel_stages must be 1 to 8"
    assert _row(db).max_parallel_stages == 1


def test_patch_round_trips_the_stage_limit(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = _patch(client, token, {"max_parallel_stages": 8})
        assert r.status_code == 200, r.text
        assert r.json()["max_parallel_stages"] == 8
        assert client.get("/api/config", headers=_auth(token)).json()["max_parallel_stages"] == 8
    assert _row(db).max_parallel_stages == 8


async def test_the_reader_returns_the_configured_limit() -> None:
    db = FakeSession()
    _seed(db)
    _row(db).max_parallel_stages = 4
    assert await max_parallel_stages(db) == 4  # type: ignore[arg-type]


async def test_the_reader_defaults_to_one_without_a_config_row() -> None:
    assert await max_parallel_stages(FakeSession()) == 1  # type: ignore[arg-type]
