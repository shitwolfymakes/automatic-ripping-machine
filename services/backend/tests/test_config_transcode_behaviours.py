"""The global transcode behaviours on the config API and their settings metadata."""

from __future__ import annotations

import secrets

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from arm_backend.constants import CONFIG_SINGLETON_ID
from arm_backend.db import get_session
from arm_backend.jwt_utils import issue_access_token
from arm_backend.routers import config as config_router
from arm_common import Config, RetentionPolicy, User
from arm_common.config_metadata import CONFIG_FIELD_META, ConfigFieldMeta
from arm_common.enums import DeinterlaceBehaviour, HwDecodeBehaviour
from tests._fakes import FakeSession


@pytest.fixture
def signing_key() -> bytes:
    return secrets.token_bytes(32)


def _client(signing_key: bytes, db: FakeSession) -> tuple[TestClient, dict[str, str]]:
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
    db.rows["users"] = [User(id="usr_admin", username="admin", password_hash="x", password_must_change=False)]
    app = FastAPI()
    app.state.signing_key = signing_key
    app.include_router(config_router.router)

    async def _override_session() -> FakeSession:
        return db

    app.dependency_overrides[get_session] = _override_session
    token, _ = issue_access_token("usr_admin", "admin", signing_key)
    return TestClient(app), {"Authorization": f"Bearer {token}"}


def test_config_accepts_the_two_behaviours(signing_key: bytes) -> None:
    db = FakeSession()
    client, auth = _client(signing_key, db)
    with client:
        patched = client.patch(
            "/api/config", json={"transcode_deinterlace": "always", "transcode_hw_decode": "off"}, headers=auth
        )
        read = client.get("/api/config", headers=auth)
    assert patched.status_code == 200, patched.text
    assert read.json()["transcode_deinterlace"] == "always"
    assert read.json()["transcode_hw_decode"] == "off"
    assert db.rows["config"][0].transcode_deinterlace == DeinterlaceBehaviour.ALWAYS
    assert db.rows["config"][0].transcode_hw_decode == HwDecodeBehaviour.OFF


def test_config_rejects_an_unknown_behaviour(signing_key: bytes) -> None:
    client, auth = _client(signing_key, FakeSession())
    with client:
        r = client.patch("/api/config", json={"transcode_deinterlace": "sometimes"}, headers=auth)
    assert r.status_code == 422


def _meta(key: str) -> ConfigFieldMeta:
    return next(f for f in CONFIG_FIELD_META if f.key == key)


def test_deinterlace_metadata() -> None:
    meta = _meta("transcode_deinterlace")
    assert (meta.group, meta.type, meta.label) == ("Transcoding", "enum", "Deinterlacing")
    assert meta.enum_labels == {
        "auto": "Auto (Blu-ray off, other discs on)",
        "always": "Always",
        "off": "Off (the profile decides)",
    }
    assert "profile can override" in meta.help


def test_hw_decode_metadata() -> None:
    meta = _meta("transcode_hw_decode")
    assert (meta.group, meta.type, meta.label) == ("Transcoding", "enum", "Hardware decoding")
    assert meta.enum_labels == {"auto": "Auto (use the GPU's decoder)", "off": "Off"}
    assert "profile can override" in meta.help
