"""Transcode-presets CRUD: list/get/create/patch/delete, built-in protection,
and the session-reference delete guard. Mirrors test_rip_presets_router.py."""

from __future__ import annotations

import secrets
from typing import Any


from fastapi import FastAPI
from fastapi.testclient import TestClient

import pytest

from arm_backend.db import get_session
from arm_backend.handbrake_schema_store import SchemaStore
from arm_backend.jwt_utils import issue_access_token
from arm_backend.routers import transcode_presets as tp_router
from arm_common import (
    ContainerFormat,
    MediaType,
    Session,
    TranscodePreset,
    TranscodeTool,
    User,
)

from tests._fakes import FakeSession


@pytest.fixture
def signing_key() -> bytes:
    return secrets.token_bytes(32)


def _make_app(signing_key: bytes, db: FakeSession) -> tuple[FastAPI, str]:
    app = FastAPI()
    app.state.signing_key = signing_key
    app.state.handbrake_schema_store = SchemaStore()
    app.include_router(tp_router.router)

    async def _override_session() -> FakeSession:
        return db

    app.dependency_overrides[get_session] = _override_session
    db.rows.setdefault("users", []).append(
        User(id="usr_admin", username="admin", password_hash="x", password_must_change=False)
    )
    token, _ = issue_access_token("usr_admin", "admin", signing_key)
    return app, token


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _preset(
    preset_id: str = "tpr_x",
    *,
    name: str = "x",
    media_type: MediaType = MediaType.MOVIE,
    is_builtin: bool = False,
) -> TranscodePreset:
    return TranscodePreset(
        id=preset_id,
        name=name,
        media_type=media_type,
        is_builtin=is_builtin,
        tool=TranscodeTool.HANDBRAKE,
        preset_ref="Fast 1080p30",
        container=ContainerFormat.MKV,
    )


_CREATE_BODY = {
    "name": "Custom HB",
    "media_type": "movie",
    "tool": "handbrake",
    "preset_ref": "Fast 1080p30",
    "container": "mkv",
}


def test_list_all_and_filter_by_media_type(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    db.rows["transcode_presets"] = [
        _preset("tpr_movie", name="movie", media_type=MediaType.MOVIE),
        _preset("tpr_tv", name="tv", media_type=MediaType.TV),
    ]
    with TestClient(app) as client:
        all_rows = client.get("/api/transcode-presets", headers=_auth(token))
        filtered = client.get("/api/transcode-presets?media_type=tv", headers=_auth(token))
    assert all_rows.status_code == 200
    assert len(all_rows.json()) == 2
    assert filtered.status_code == 200
    # A movie preset fits a TV session too, so it is listed for TV.
    assert sorted(r["media_type"] for r in filtered.json()) == ["movie", "tv"]


def test_filter_by_music_lists_only_music(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    db.rows["transcode_presets"] = [
        _preset("tpr_movie", name="movie", media_type=MediaType.MOVIE),
        _preset("tpr_flac", name="flac", media_type=MediaType.MUSIC),
    ]
    with TestClient(app) as client:
        r = client.get("/api/transcode-presets?media_type=music", headers=_auth(token))
    assert [row["media_type"] for row in r.json()] == ["music"]


def test_get_found_and_404(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    db.rows["transcode_presets"] = [_preset("tpr_a", name="a")]
    with TestClient(app) as client:
        found = client.get("/api/transcode-presets/tpr_a", headers=_auth(token))
        missing = client.get("/api/transcode-presets/tpr_missing", headers=_auth(token))
    assert found.status_code == 200
    assert found.json()["id"] == "tpr_a"
    assert missing.status_code == 404
    assert "unknown transcode_preset_id" in missing.json()["detail"]


def test_create_201(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.post("/api/transcode-presets", json=_CREATE_BODY, headers=_auth(token))
    assert r.status_code == 201
    out = r.json()
    assert out["name"] == "Custom HB"
    assert out["is_builtin"] is False
    assert out["created_by_user_id"] == "usr_admin"
    # Omitted encoder: the HandBrake preset's own encoder.
    assert out["encoder"] == "preset"


def test_create_persists_encoder(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    _with_schema(app)
    body = {**_CREATE_BODY, "preset_ref": "H.265 QSV 1080p", "encoder": "qsv_h265"}
    with TestClient(app) as client:
        r = client.post("/api/transcode-presets", json=body, headers=_auth(token))
    assert r.status_code == 201
    assert r.json()["encoder"] == "qsv_h265"
    assert db.rows["transcode_presets"][0].encoder == "qsv_h265"


def test_create_unknown_encoder_422(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.post("/api/transcode-presets", json={**_CREATE_BODY, "encoder": "vce_h265"}, headers=_auth(token))
    assert r.status_code == 422
    assert "unknown encoder" in r.json()["detail"]
    assert db.rows.get("transcode_presets", []) == []


def test_create_non_handbrake_tool_rejects_codec_encoder_422(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    body = {**_CREATE_BODY, "tool": "abcde", "media_type": "music", "container": "flac", "encoder": "cpu_h265"}
    with TestClient(app) as client:
        r = client.post("/api/transcode-presets", json=body, headers=_auth(token))
    assert r.status_code == 422
    assert r.json()["detail"] == "encoder 'cpu_h265' is not valid for tool abcde; only 'preset' is"


def test_vaapi_encoder_with_webm_is_refused_on_create_and_patch(signing_key: bytes) -> None:
    """The ffmpeg VAAPI engine muxes only MKV/MP4, so the pairing would
    fail every task at run time; refuse it whichever field the patch changes."""
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    _with_schema(app)
    db.rows["transcode_presets"] = [_preset("tpr_enc", name="enc")]
    db.rows["transcode_presets"][0].encoder = "vaapi_av1"
    detail = "encoder 'vaapi_av1' cannot write webm; AMD VAAPI encoders write mkv or mp4"
    with TestClient(app) as client:
        create = client.post(
            "/api/transcode-presets",
            json={**_CREATE_BODY, "container": "webm", "encoder": "vaapi_av1"},
            headers=_auth(token),
        )
        to_webm = client.patch("/api/transcode-presets/tpr_enc", json={"container": "webm"}, headers=_auth(token))
        any_webm = client.post(
            "/api/transcode-presets",
            json={**_CREATE_BODY, "container": "webm", "encoder": "any_av1", "preset_ref": "AV1 MKV 2160p60 4K"},
            headers=_auth(token),
        )
    assert create.status_code == 422 and create.json()["detail"] == detail
    assert to_webm.status_code == 422 and to_webm.json()["detail"] == detail
    assert db.rows["transcode_presets"][0].container == ContainerFormat.MKV
    # any_* resolves at claim time, which skips VAAPI devices for WebM.
    assert any_webm.status_code == 201


def test_patch_encoder_validated_against_stored_tool(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    _with_schema(app)
    db.rows["transcode_presets"] = [_preset("tpr_enc", name="enc")]
    with TestClient(app) as client:
        ok = client.patch("/api/transcode-presets/tpr_enc", json={"encoder": "cpu_h264"}, headers=_auth(token))
        unknown = client.patch("/api/transcode-presets/tpr_enc", json={"encoder": "nope"}, headers=_auth(token))
    assert ok.status_code == 200
    assert ok.json()["encoder"] == "cpu_h264"
    assert unknown.status_code == 422
    assert "unknown encoder" in unknown.json()["detail"]
    assert db.rows["transcode_presets"][0].encoder == "cpu_h264"


def test_patch_encoder_validated_against_requested_tool(signing_key: bytes) -> None:
    """Switching the tool away from HandBrake while keeping a codec encoder is
    rejected; switching tool and encoder together to `preset` is accepted."""
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    row = _preset("tpr_sw", name="sw")
    row.encoder = "any_h265"
    db.rows["transcode_presets"] = [row]
    with TestClient(app) as client:
        rejected = client.patch(
            "/api/transcode-presets/tpr_sw", json={"tool": "none", "encoder": "any_h265"}, headers=_auth(token)
        )
        rejected_tool_only = client.patch("/api/transcode-presets/tpr_sw", json={"tool": "none"}, headers=_auth(token))
        ok = client.patch(
            "/api/transcode-presets/tpr_sw", json={"tool": "none", "encoder": "preset"}, headers=_auth(token)
        )
    assert rejected.status_code == 422
    assert "not valid for tool none" in rejected.json()["detail"]
    assert rejected_tool_only.status_code == 422
    assert ok.status_code == 200
    assert ok.json()["tool"] == "none"
    assert ok.json()["encoder"] == "preset"


def test_patch_null_encoder_leaves_it_unchanged(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    row = _preset("tpr_null", name="null")
    row.encoder = "cpu_h264"
    db.rows["transcode_presets"] = [row]
    with TestClient(app) as client:
        r = client.patch(
            "/api/transcode-presets/tpr_null", json={"name": "renamed", "encoder": None}, headers=_auth(token)
        )
    assert r.status_code == 200
    assert r.json()["encoder"] == "cpu_h264"
    assert r.json()["name"] == "renamed"


def test_patch_null_not_null_fields_leaves_them_unchanged(signing_key: bytes) -> None:
    # Tool/container/name are nullable in the update schema but NOT
    # NULL in the table; an explicit null must not reach the row (500).
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    row = _preset("tpr_nulls", name="keep")
    db.rows["transcode_presets"] = [row]
    before = (row.tool, row.container)
    with TestClient(app) as client:
        r = client.patch(
            "/api/transcode-presets/tpr_nulls",
            json={"name": None, "tool": None, "container": None, "extra_args": None},
            headers=_auth(token),
        )
    assert r.status_code == 200, r.text
    assert r.json()["name"] == "keep"
    assert (row.tool, row.container) == before
    assert row.extra_args is None


def test_create_empty_encoder_422(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.post("/api/transcode-presets", json={**_CREATE_BODY, "encoder": ""}, headers=_auth(token))
    assert r.status_code == 422
    assert db.rows.get("transcode_presets", []) == []


def test_patch_empty_encoder_422_leaves_row_unchanged(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    row = _preset("tpr_empty", name="empty")
    row.encoder = "cpu_h265"
    db.rows["transcode_presets"] = [row]
    with TestClient(app) as client:
        r = client.patch("/api/transcode-presets/tpr_empty", json={"encoder": ""}, headers=_auth(token))
    assert r.status_code == 422
    assert db.rows["transcode_presets"][0].encoder == "cpu_h265"


def test_patch_builtin_encoder_409(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    db.rows["transcode_presets"] = [_preset("tpr_bi", name="builtin", is_builtin=True)]
    with TestClient(app) as client:
        r = client.patch("/api/transcode-presets/tpr_bi", json={"encoder": "cpu_h265"}, headers=_auth(token))
    assert r.status_code == 409
    assert "read-only" in r.json()["detail"]


def test_patch_updates_fields(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    db.rows["transcode_presets"] = [_preset("tpr_e", name="old")]
    with TestClient(app) as client:
        r = client.patch(
            "/api/transcode-presets/tpr_e",
            json={"name": "new", "extra_args": "--quality 20"},
            headers=_auth(token),
        )
    assert r.status_code == 200
    assert r.json()["name"] == "new"
    assert r.json()["extra_args"] == "--quality 20"


def test_patch_404(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.patch("/api/transcode-presets/tpr_missing", json={"name": "x"}, headers=_auth(token))
    assert r.status_code == 404


def test_patch_builtin_is_read_only(signing_key: bytes) -> None:
    # `name` included: the seeder re-syncs it on every boot.
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    db.rows["transcode_presets"] = [_preset("tpr_b", name="builtin", is_builtin=True)]
    with TestClient(app) as client:
        renamed = client.patch("/api/transcode-presets/tpr_b", json={"name": "renamed"}, headers=_auth(token))
        rejected = client.patch(
            "/api/transcode-presets/tpr_b",
            json={"extra_args": "--nope"},
            headers=_auth(token),
        )
    assert renamed.status_code == 409
    assert db.rows["transcode_presets"][0].name == "builtin"
    assert rejected.status_code == 409
    assert "read-only" in rejected.json()["detail"]


def test_delete_404(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.delete("/api/transcode-presets/tpr_missing", headers=_auth(token))
    assert r.status_code == 404


def test_delete_builtin_409(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    db.rows["transcode_presets"] = [_preset("tpr_b", name="builtin", is_builtin=True)]
    with TestClient(app) as client:
        r = client.delete("/api/transcode-presets/tpr_b", headers=_auth(token))
    assert r.status_code == 409
    assert "built-in" in r.json()["detail"]


def test_delete_referenced_by_session_409(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    db.rows["transcode_presets"] = [_preset("tpr_ref", name="ref")]
    db.rows["sessions"] = [
        Session(
            id="ses_r",
            name="referrer",
            media_type=MediaType.MOVIE,
            is_builtin=False,
            rip_preset_id="rpr_any",
            transcode_preset_id="tpr_ref",
            output_path_template="{title}.{ext}",
        )
    ]
    with TestClient(app) as client:
        r = client.delete("/api/transcode-presets/tpr_ref", headers=_auth(token))
    assert r.status_code == 409
    assert "referenced by session" in r.json()["detail"]
    assert "referrer" in r.json()["detail"]


def test_delete_success_204(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    db.rows["transcode_presets"] = [_preset("tpr_del", name="del")]
    db.rows["sessions"] = []
    with TestClient(app) as client:
        r = client.delete("/api/transcode-presets/tpr_del", headers=_auth(token))
    assert r.status_code == 204


# --- family bases, behaviours and the import marker ------------------------------------------


def _with_schema(app: FastAPI) -> None:
    from tests._hb_schema import fixture_schema

    app.state.handbrake_schema_store.replace(fixture_schema())


_H265_BODY = {**_CREATE_BODY, "preset_ref": "H.265 MKV 1080p30", "encoder": "any_h265"}


def test_create_rejects_a_family_base_of_another_family(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    _with_schema(app)
    body = {**_H265_BODY, "family_bases": {"nvenc_h265": "H.265 QSV 1080p"}}
    with TestClient(app) as client:
        r = client.post("/api/transcode-presets", json=body, headers=_auth(token))
    assert r.status_code == 422
    assert [issue["code"] for issue in r.json()["detail"]["issues"]] == ["base_family_mismatch"]
    assert r.json()["detail"]["issues"][0]["key"] == "family_bases.nvenc_h265"
    assert db.rows.get("transcode_presets", []) == []


def test_create_rejects_an_unknown_family_base(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    _with_schema(app)
    body = {**_H265_BODY, "family_bases": {"nvenc_h265": "No Such Preset"}}
    with TestClient(app) as client:
        r = client.post("/api/transcode-presets", json=body, headers=_auth(token))
    assert r.status_code == 422
    assert [issue["code"] for issue in r.json()["detail"]["issues"]] == ["unknown_base_preset"]


def test_create_with_family_bases_needs_a_schema(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    body = {**_H265_BODY, "family_bases": {"nvenc_h265": "H.265 NVENC 1080p"}}
    with TestClient(app) as client:
        r = client.post("/api/transcode-presets", json=body, headers=_auth(token))
    assert r.status_code == 503


def test_create_stores_family_bases_and_behaviours(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    _with_schema(app)
    body = {
        **_H265_BODY,
        "family_bases": {"nvenc_h265": "H.265 NVENC 1080p"},
        "behaviours": {"deinterlace": "always"},
    }
    with TestClient(app) as client:
        r = client.post("/api/transcode-presets", json=body, headers=_auth(token))
    assert r.status_code == 201
    out = r.json()
    assert out["family_bases"] == {"nvenc_h265": "H.265 NVENC 1080p"}
    assert out["behaviours"] == {"deinterlace": "always", "hw_decode": None, "ten_bit": None, "language_lists": None}
    assert out["imported"] is False
    row = db.rows["transcode_presets"][0]
    assert row.family_bases == {"nvenc_h265": "H.265 NVENC 1080p"}
    assert row.behaviours == {"deinterlace": "always", "hw_decode": None, "ten_bit": None, "language_lists": None}


def test_create_rejects_an_unknown_behaviour_value(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.post(
            "/api/transcode-presets",
            json={**_CREATE_BODY, "behaviours": {"deinterlace": "sometimes"}},
            headers=_auth(token),
        )
    assert r.status_code == 422


def test_import_create_starts_with_behaviours_off(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.post("/api/transcode-presets", json={**_CREATE_BODY, "imported": True}, headers=_auth(token))
    assert r.status_code == 201
    assert r.json()["behaviours"] == {
        "deinterlace": "off",
        "hw_decode": "off",
        "ten_bit": None,
        "language_lists": "leave",
    }
    assert r.json()["imported"] is True
    assert db.rows["transcode_presets"][0].imported is True


def test_import_create_keeps_the_exports_hardware_decoding(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    _with_schema(app)
    body = {**_CREATE_BODY, "imported": True, "handbrake_settings": {"common": {"VideoHWDecode": 4}}}
    with TestClient(app) as client:
        r = client.post("/api/transcode-presets", json=body, headers=_auth(token))
    assert r.status_code == 201
    behaviours = r.json()["behaviours"]
    assert (behaviours["deinterlace"], behaviours["hw_decode"]) == ("off", "auto")


def test_import_create_keeps_the_behaviours_it_is_given(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    body = {**_CREATE_BODY, "imported": True, "behaviours": {"hw_decode": "auto"}}
    with TestClient(app) as client:
        r = client.post("/api/transcode-presets", json=body, headers=_auth(token))
    assert r.json()["behaviours"] == {"deinterlace": None, "hw_decode": "auto", "ten_bit": None, "language_lists": None}


def test_patch_cannot_clear_the_import_marker(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    row = _preset("tpr_i")
    row.imported = True
    db.rows["transcode_presets"] = [row]
    with TestClient(app) as client:
        r = client.patch("/api/transcode-presets/tpr_i", json={"imported": False, "name": "n"}, headers=_auth(token))
    assert r.status_code == 200
    assert r.json()["imported"] is True
    assert row.imported is True


def test_patch_validates_family_bases(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    _with_schema(app)
    db.rows["transcode_presets"] = [_preset("tpr_f")]
    with TestClient(app) as client:
        bad = client.patch(
            "/api/transcode-presets/tpr_f", json={"family_bases": {"x265": "H.265 NVENC 1080p"}}, headers=_auth(token)
        )
        good = client.patch(
            "/api/transcode-presets/tpr_f",
            json={"family_bases": {"nvenc_h265": "H.265 NVENC 1080p"}, "behaviours": {"hw_decode": "off"}},
            headers=_auth(token),
        )
    assert bad.status_code == 422
    assert bad.json()["detail"]["issues"][0]["code"] == "base_family_mismatch"
    assert good.status_code == 200
    assert good.json()["family_bases"] == {"nvenc_h265": "H.265 NVENC 1080p"}
    assert db.rows["transcode_presets"][0].behaviours == {
        "deinterlace": None,
        "hw_decode": "off",
        "ten_bit": None,
        "language_lists": None,
    }


def test_stored_behaviours_round_trip_into_the_view(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    row = _preset("tpr_b")
    row.behaviours = {"deinterlace": "auto", "hw_decode": "off", "ten_bit": None, "language_lists": None}
    db.rows["transcode_presets"] = [row]
    with TestClient(app) as client:
        r = client.get("/api/transcode-presets/tpr_b", headers=_auth(token))
    assert r.json()["behaviours"] == {
        "deinterlace": "auto",
        "hw_decode": "off",
        "ten_bit": None,
        "language_lists": None,
    }


def test_stored_behaviours_validate_into_preset_behaviours() -> None:
    from arm_common.enums import DeinterlaceBehaviour
    from arm_common.schemas import TranscodePresetView
    from arm_common.transcode_behaviours import PresetBehaviours

    row = _preset("tpr_b")
    row.imported = False
    row.behaviours = {"deinterlace": "always"}
    view = TranscodePresetView.model_validate(row)
    assert view.behaviours == PresetBehaviours(deinterlace=DeinterlaceBehaviour.ALWAYS)
    assert isinstance(view.behaviours, PresetBehaviours)
    assert view.behaviours.hw_decode is None


def test_create_on_a_stock_base_fills_the_gpu_bases(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    _with_schema(app)
    with TestClient(app) as client:
        r = client.post("/api/transcode-presets", json=_H265_BODY, headers=_auth(token))
    assert r.status_code == 201, r.text
    expected = {"nvenc_h265": "H.265 NVENC 1080p", "qsv_h265": "H.265 QSV 1080p"}
    assert r.json()["family_bases"] == expected
    assert db.rows["transcode_presets"][0].family_bases == expected


def test_create_with_null_family_bases_fills_the_gpu_bases(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    _with_schema(app)
    with TestClient(app) as client:
        r = client.post("/api/transcode-presets", json={**_H265_BODY, "family_bases": None}, headers=_auth(token))
    assert r.status_code == 201, r.text
    assert r.json()["family_bases"] == {"nvenc_h265": "H.265 NVENC 1080p", "qsv_h265": "H.265 QSV 1080p"}


def test_create_with_explicit_empty_family_bases_stays_empty(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    _with_schema(app)
    with TestClient(app) as client:
        r = client.post("/api/transcode-presets", json={**_H265_BODY, "family_bases": {}}, headers=_auth(token))
    assert r.status_code == 201, r.text
    assert r.json()["family_bases"] == {}


def test_patch_preset_ref_to_a_stock_base_fills_the_gpu_bases(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    db.rows["transcode_presets"] = [_preset("tpr_s")]
    with TestClient(app) as client:
        r = client.patch(
            "/api/transcode-presets/tpr_s", json={"preset_ref": "H.265 MKV 2160p60 4K"}, headers=_auth(token)
        )
    assert r.status_code == 200, r.text
    assert r.json()["family_bases"] == {"nvenc_h265": "H.265 NVENC 2160p 4K", "qsv_h265": "H.265 QSV 2160p 4K"}


def test_patch_preset_ref_with_explicit_family_bases_keeps_them(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    db.rows["transcode_presets"] = [_preset("tpr_s")]
    with TestClient(app) as client:
        r = client.patch(
            "/api/transcode-presets/tpr_s",
            json={"preset_ref": "H.265 MKV 2160p60 4K", "family_bases": {}},
            headers=_auth(token),
        )
    assert r.status_code == 200, r.text
    assert r.json()["family_bases"] == {}


def test_a_non_handbrake_profile_cannot_carry_family_bases(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    body = {**_CREATE_BODY, "tool": "none", "preset_ref": None, "family_bases": {"nvenc_h265": "H.265 NVENC 1080p"}}
    with TestClient(app) as client:
        r = client.post("/api/transcode-presets", json=body, headers=_auth(token))
    assert r.status_code == 422
    assert db.rows.get("transcode_presets", []) == []


def test_a_non_handbrake_create_needs_no_schema(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    body = {**_CREATE_BODY, "tool": "none", "preset_ref": "H.265 MKV 1080p30", "family_bases": {}}
    with TestClient(app) as client:
        r = client.post("/api/transcode-presets", json=body, headers=_auth(token))
    assert r.status_code == 201, r.text
    assert r.json()["family_bases"] in (None, {})


def _stock_row(preset_id: str, family_bases: dict[str, str] | None) -> TranscodePreset:
    row = _preset(preset_id)
    row.preset_ref = "H.265 MKV 1080p30"
    row.encoder = "any_h265"
    row.family_bases = family_bases
    return row


def _patch_ref(signing_key: bytes, row: TranscodePreset, preset_ref: str) -> Any:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    _with_schema(app)
    db.rows["transcode_presets"] = [row]
    with TestClient(app) as client:
        return client.patch(f"/api/transcode-presets/{row.id}", json={"preset_ref": preset_ref}, headers=_auth(token))


_STOCK_1080 = {"nvenc_h265": "H.265 NVENC 1080p", "qsv_h265": "H.265 QSV 1080p"}


def test_patch_from_one_stock_preset_to_another_swaps_the_stock_bases(signing_key: bytes) -> None:
    r = _patch_ref(signing_key, _stock_row("tpr_s", dict(_STOCK_1080)), "H.265 MKV 2160p60 4K")
    assert r.status_code == 200, r.text
    assert r.json()["family_bases"] == {"nvenc_h265": "H.265 NVENC 2160p 4K", "qsv_h265": "H.265 QSV 2160p 4K"}


def test_patch_from_a_stock_preset_to_one_without_gpu_bases_clears_them(signing_key: bytes) -> None:
    r = _patch_ref(signing_key, _stock_row("tpr_s", dict(_STOCK_1080)), "H.265 MKV 720p30")
    assert r.status_code == 200, r.text
    assert r.json()["family_bases"] is None


def test_patch_preset_ref_keeps_customised_bases(signing_key: bytes) -> None:
    custom = {"nvenc_h265": "H.265 NVENC 2160p 4K"}
    r = _patch_ref(signing_key, _stock_row("tpr_s", dict(custom)), "H.265 MKV 720p30")
    assert r.status_code == 200, r.text
    assert r.json()["family_bases"] == custom


# --- an encoder the base preset does not encode with ------------------------------------------------

_MISMATCHED = [
    ("any_h264", "H.265 MKV 1080p30"),
    ("any_h265", "H.264 MKV 1080p30"),
    ("cpu_h265", "H.264 MKV 1080p30"),
    ("nvenc_h265", "H.265 MKV 720p30"),
]


@pytest.mark.parametrize(("encoder", "preset_ref"), _MISMATCHED)
def test_create_refuses_a_base_that_does_not_encode_with_the_encoder(
    signing_key: bytes, encoder: str, preset_ref: str
) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    _with_schema(app)
    with TestClient(app) as client:
        r = client.post(
            "/api/transcode-presets",
            json={**_CREATE_BODY, "encoder": encoder, "preset_ref": preset_ref},
            headers=_auth(token),
        )
    assert r.status_code == 422, r.text
    [issue] = r.json()["detail"]["issues"]
    assert (issue["key"], issue["code"]) == ("preset_ref", "no_base_for_family")
    assert issue["message"].startswith(f"'{preset_ref}' does not encode with ")
    assert db.rows.get("transcode_presets", []) == []


def test_the_refusal_names_a_base_for_the_encoder(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    _with_schema(app)
    body = {**_CREATE_BODY, "encoder": "nvenc_h265", "preset_ref": "H.265 MKV 720p30"}
    with TestClient(app) as client:
        r = client.post("/api/transcode-presets", json=body, headers=_auth(token))
    [issue] = r.json()["detail"]["issues"]
    assert issue["message"] == (
        "'H.265 MKV 720p30' does not encode with nvenc_h265; "
        "choose a base preset that does, such as 'H.265 NVENC 1080p', and set the resolution you want"
    )


def test_a_mismatch_hides_the_settings_issues(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    _with_schema(app)
    body = {
        **_CREATE_BODY,
        "encoder": "cpu_h265",
        "preset_ref": "H.264 MKV 1080p30",
        "handbrake_settings": {"encoders": {"x265": {"VideoPreset": "warp"}}},
    }
    with TestClient(app) as client:
        r = client.post("/api/transcode-presets", json=body, headers=_auth(token))
    assert [issue["key"] for issue in r.json()["detail"]["issues"]] == ["preset_ref"]


def test_patch_of_the_encoder_alone_refuses_a_mismatch_and_leaves_the_row(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    _with_schema(app)
    row = _stock_row("tpr_s", dict(_STOCK_1080))
    db.rows["transcode_presets"] = [row]
    with TestClient(app) as client:
        r = client.patch("/api/transcode-presets/tpr_s", json={"encoder": "any_h264"}, headers=_auth(token))
    assert r.status_code == 422, r.text
    assert r.json()["detail"]["issues"][0]["code"] == "no_base_for_family"
    assert row.encoder == "any_h265"


@pytest.mark.parametrize(
    ("encoder", "preset_ref"),
    [
        ("nvenc_h265", "H.265 MKV 1080p30"),  # ARM fills the stock NVENC base
        ("any_h265", "H.265 MKV 720p30"),  # the CPU family is served
        ("any_h265", "H.265 NVENC 1080p"),  # the NVENC family is served
        ("preset", "H.264 MKV 1080p30"),
        ("vaapi_h264", "H.265 MKV 1080p30"),  # ffmpeg ignores the base
    ],
)
def test_create_accepts_a_profile_some_encoder_can_run(signing_key: bytes, encoder: str, preset_ref: str) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    _with_schema(app)
    with TestClient(app) as client:
        r = client.post(
            "/api/transcode-presets",
            json={**_CREATE_BODY, "encoder": encoder, "preset_ref": preset_ref},
            headers=_auth(token),
        )
    assert r.status_code == 201, r.text
    assert r.json()["issues"] == []


def test_create_with_a_codec_encoder_on_a_base_needs_a_schema(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.post("/api/transcode-presets", json=_H265_BODY, headers=_auth(token))
    assert r.status_code == 503
    assert db.rows.get("transcode_presets", []) == []


def test_a_mismatch_already_saved_can_be_renamed_and_says_to_delete_it(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    _with_schema(app)
    row = _preset("tpr_s")
    row.preset_ref, row.encoder = "H.264 MKV 1080p30", "cpu_h265"
    db.rows["transcode_presets"] = [row]
    with TestClient(app) as client:
        r = client.patch("/api/transcode-presets/tpr_s", json={"name": "n"}, headers=_auth(token))
    assert r.status_code == 200, r.text
    [issue] = r.json()["issues"]
    assert issue["message"] == (
        "'H.264 MKV 1080p30' does not encode with x265, so this profile cannot run. "
        "Delete it, then import it or create it again."
    )


def test_the_refusal_for_an_encoder_without_any_base_says_to_leave_it_empty(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    _with_schema(app)
    body = {**_CREATE_BODY, "encoder": "nvenc_h264", "preset_ref": "H.264 MKV 1080p30"}
    with TestClient(app) as client:
        r = client.post("/api/transcode-presets", json=body, headers=_auth(token))
    [issue] = r.json()["detail"]["issues"]
    assert issue["message"] == (
        "'H.264 MKV 1080p30' does not encode with nvenc_h264; "
        "HandBrake has no preset that does, so leave the base preset empty and choose the encoder's settings"
    )


def test_create_with_a_codec_encoder_refuses_an_unknown_base(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    _with_schema(app)
    body = {**_CREATE_BODY, "encoder": "cpu_h265", "preset_ref": "No Such Preset"}
    with TestClient(app) as client:
        r = client.post("/api/transcode-presets", json=body, headers=_auth(token))
    assert r.status_code == 422
    [issue] = r.json()["detail"]["issues"]
    assert (issue["key"], issue["code"]) == ("preset_ref", "not_in_list")


# --- a HandBrake profile with neither a base preset nor settings ---------------------------------------


@pytest.mark.parametrize("encoder", ["preset", "cpu_h265", "any_h265"])
def test_create_refuses_a_handbrake_profile_with_nothing_to_run(signing_key: bytes, encoder: str) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    body = {**_CREATE_BODY, "preset_ref": None, "encoder": encoder}
    with TestClient(app) as client:
        r = client.post("/api/transcode-presets", json=body, headers=_auth(token))
    assert r.status_code == 422, r.text
    (issue,) = r.json()["detail"]["issues"]
    assert (issue["key"], issue["code"]) == ("preset_ref", "missing_base")
    assert issue["message"] == "No base preset or setting is chosen; choose a base preset or change a setting"
    assert db.rows.get("transcode_presets", []) == []


@pytest.mark.parametrize("over", [{"encoder": "vaapi_h265"}, {"tool": "none"}])
def test_create_accepts_no_base_where_handbrake_does_not_run(signing_key: bytes, over: dict[str, str]) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.post(
            "/api/transcode-presets", json={**_CREATE_BODY, "preset_ref": None, **over}, headers=_auth(token)
        )
    assert r.status_code == 201, r.text


def test_patch_refuses_to_clear_the_only_base(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    db.rows["transcode_presets"] = [_preset("tpr_1", name="x")]
    with TestClient(app) as client:
        r = client.patch("/api/transcode-presets/tpr_1", json={"preset_ref": None}, headers=_auth(token))
    assert r.status_code == 422, r.text
    assert r.json()["detail"]["issues"][0]["code"] == "missing_base"


def test_a_saved_profile_with_nothing_to_run_is_marked_and_can_be_renamed(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    row = _preset("tpr_1", name="x")
    row.preset_ref = None
    db.rows["transcode_presets"] = [row]
    with TestClient(app) as client:
        r = client.patch("/api/transcode-presets/tpr_1", json={"name": "y"}, headers=_auth(token))
    assert r.status_code == 200, r.text
    (issue,) = r.json()["issues"]
    assert issue["message"] == (
        "No base preset or setting is chosen, so this profile cannot run. Delete it, then import it or create it again."
    )


# --- a patch re-drains the applications the encode gate holds ---------------------------------


@pytest.mark.parametrize(
    ("body", "redrains"),
    [
        ({"encoder": "cpu_h265"}, True),
        ({"preset_ref": "H.265 MKV 2160p60 4K"}, True),
        ({"family_bases": {"nvenc_h265": "H.265 NVENC 2160p 4K"}}, True),
        ({"handbrake_settings": {"common": {"PictureWidth": 1280}, "encoders": {}}}, True),
        ({"behaviours": {"deinterlace": "off"}}, True),
        ({"container": "mp4"}, True),
        ({"name": "renamed"}, False),
        ({"extra_args": "--verbose=1"}, False),
        ({"media_type": "tv"}, False),
    ],
    ids=lambda value: next(iter(value)) if isinstance(value, dict) else None,
)
def test_a_patch_redrains_only_when_it_can_change_what_the_encode_gate_decides(
    signing_key: bytes, monkeypatch: pytest.MonkeyPatch, body: dict[str, Any], redrains: bool
) -> None:
    """The gate reads the encoder, the bases, the settings, the behaviours and the container (a device that
    cannot write the container is no candidate), so an edit of any of them may free a held session."""
    triggers: list[str] = []

    async def _redrain(_db: object, _hub: object, *, trigger: str) -> int:
        triggers.append(trigger)
        return 0

    monkeypatch.setattr(tp_router, "redrain_parked_applications", _redrain)
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    _with_schema(app)
    db.rows["transcode_presets"] = [_stock_row("tpr_g", dict(_STOCK_1080))]
    with TestClient(app) as client:
        r = client.patch("/api/transcode-presets/tpr_g", json=body, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert triggers == (["preset edited"] if redrains else [])
