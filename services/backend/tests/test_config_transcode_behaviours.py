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
from arm_common import Config, User
from arm_common.config_metadata import CONFIG_FIELD_META, ConfigFieldMeta
from arm_common.enums import DeinterlaceBehaviour, HwDecodeBehaviour, LanguageListsBehaviour, TenBitBehaviour
from arm_common.transcode_behaviours import GlobalBehaviours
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


def test_config_round_trips_the_new_settings(signing_key: bytes) -> None:
    db = FakeSession()
    client, auth = _client(signing_key, db)
    body = {
        "transcode_ten_bit": "require_10bit",
        "transcode_language_lists": "leave",
        "audio_languages": ["eng", "jpn"],
    }
    with client:
        patched = client.patch("/api/config", json=body, headers=auth)
        read = client.get("/api/config", headers=auth)
    assert patched.status_code == 200, patched.text
    assert read.json() | body == read.json()
    assert read.json()["subtitle_languages"] == []
    assert db.rows["config"][0].transcode_ten_bit == TenBitBehaviour.REQUIRE_10BIT
    assert db.rows["config"][0].transcode_language_lists == LanguageListsBehaviour.LEAVE


def test_config_rejects_a_bad_language_code(signing_key: bytes) -> None:
    client, auth = _client(signing_key, FakeSession())
    with client:
        r = client.patch("/api/config", json={"subtitle_languages": ["english"]}, headers=auth)
    assert r.status_code == 400
    assert "subtitle_languages: not ISO 639-2 code(s) ['english']" == r.json()["detail"]


def test_config_rejects_a_code_with_a_trailing_newline(signing_key: bytes) -> None:
    client, auth = _client(signing_key, FakeSession())
    with client:
        r = client.patch("/api/config", json={"audio_languages": ["eng\n"]}, headers=auth)
    assert r.status_code == 400
    assert "not ISO 639-2" in r.json()["detail"]


def test_config_rejects_duplicate_languages(signing_key: bytes) -> None:
    client, auth = _client(signing_key, FakeSession())
    with client:
        r = client.patch("/api/config", json={"audio_languages": ["eng", "eng"]}, headers=auth)
    assert r.status_code == 400
    assert r.json()["detail"] == "audio_languages: duplicate values"


def test_config_rejects_a_null_language_list(signing_key: bytes) -> None:
    client, auth = _client(signing_key, FakeSession())
    with client:
        r = client.patch("/api/config", json={"audio_languages": None}, headers=auth)
    assert r.status_code == 400
    assert r.json()["detail"] == "audio_languages must be a list"


def test_config_rejects_an_unknown_ten_bit_value(signing_key: bytes) -> None:
    client, auth = _client(signing_key, FakeSession())
    with client:
        r = client.patch("/api/config", json={"transcode_ten_bit": "sometimes"}, headers=auth)
    assert r.status_code == 422


def test_ten_bit_metadata() -> None:
    meta = _meta("transcode_ten_bit")
    assert (meta.group, meta.tier, meta.type, meta.editable) == ("Transcoding", "operator", "enum", True)
    assert meta.label == "10-bit on a GPU without 10-bit"
    assert meta.enum_values == ["allow_8bit", "require_10bit"]
    assert meta.enum_labels == {"allow_8bit": "Allow 8-bit (logged)", "require_10bit": "Require 10-bit"}


def test_language_metadata() -> None:
    lists = _meta("transcode_language_lists")
    assert (lists.type, lists.label) == ("enum", "Language lists")
    assert lists.enum_values == ["fill", "leave"]
    for key, label in (
        ("audio_languages", "Preferred audio languages"),
        ("subtitle_languages", "Preferred subtitle languages"),
    ):
        meta = _meta(key)
        assert (meta.group, meta.tier, meta.type, meta.label, meta.editable) == (
            "Transcoding",
            "operator",
            "languages",
            label,
            True,
        )
        assert meta.help.startswith("In order of preference; codes such as ")
        assert "Empty keeps every language; listing languages keeps only those." in meta.help
    assert "foreign-audio scan" in _meta("subtitle_languages").help
    assert "stereo AAC track beside each" in _meta("audio_languages").help


def test_global_behaviours_defaults_match_the_config_defaults() -> None:
    columns = Config.__table__.columns  # type: ignore[attr-defined]
    server = {
        "deinterlace": columns["transcode_deinterlace"].server_default.arg,
        "hw_decode": columns["transcode_hw_decode"].server_default.arg,
        "ten_bit": columns["transcode_ten_bit"].server_default.arg,
        "language_lists": columns["transcode_language_lists"].server_default.arg,
    }
    defaults = GlobalBehaviours()
    for field, value in server.items():
        assert getattr(defaults, field).value == value, field
    assert columns["audio_languages"].server_default.arg == "{}" and defaults.audio_languages == []
    assert columns["subtitle_languages"].server_default.arg == "{}" and defaults.subtitle_languages == []


def test_global_behaviours_reads_the_config_row() -> None:
    from arm_backend.transcode_globals import global_behaviours

    assert global_behaviours(None) == GlobalBehaviours()
    cfg = Config(
        id=CONFIG_SINGLETON_ID,
        transcode_deinterlace=DeinterlaceBehaviour.OFF,
        transcode_hw_decode=HwDecodeBehaviour.OFF,
        transcode_ten_bit=TenBitBehaviour.REQUIRE_10BIT,
        transcode_language_lists=LanguageListsBehaviour.LEAVE,
        audio_languages=["eng"],
        subtitle_languages=["jpn"],
    )
    assert global_behaviours(cfg) == GlobalBehaviours(
        deinterlace=DeinterlaceBehaviour.OFF,
        hw_decode=HwDecodeBehaviour.OFF,
        ten_bit=TenBitBehaviour.REQUIRE_10BIT,
        language_lists=LanguageListsBehaviour.LEAVE,
        audio_languages=["eng"],
        subtitle_languages=["jpn"],
    )
