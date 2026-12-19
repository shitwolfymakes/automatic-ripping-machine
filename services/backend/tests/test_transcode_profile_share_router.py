"""Sharing a transcode profile: the export route and the import parse of an ARM profile file."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from arm_common import TranscodePreset
from tests._fakes import FakeSession
from tests.test_transcode_presets_router import _auth, _make_app, _preset, _with_schema

_KEY = b"k" * 32
_PARSE = "/api/transcode-presets/import/parse"


def _client(*rows: TranscodePreset, schema: bool = True) -> tuple[TestClient, dict[str, str]]:
    db = FakeSession()
    app, token = _make_app(_KEY, db)
    db.rows["transcode_presets"] = list(rows)
    if schema:
        _with_schema(app)
    return TestClient(app), _auth(token)


def _file(**profile: Any) -> dict[str, Any]:
    client, headers = _client(_preset())
    body: dict[str, Any] = client.get("/api/transcode-presets/tpr_x/export", headers=headers).json()
    body["profile"].update(profile)
    return body


def _parse(body: dict[str, Any], *rows: TranscodePreset, schema: bool = True) -> Any:
    client, headers = _client(*rows, schema=schema)
    return client.post(_PARSE, json=body, headers=headers)


def test_export_needs_a_login_and_a_known_profile() -> None:
    client, headers = _client()
    assert client.get("/api/transcode-presets/tpr_x/export", headers=_auth("not-a-login")).status_code == 401
    assert client.get("/api/transcode-presets/tpr_x/export", headers=headers).status_code == 404


def test_export_names_the_handbrake_version_when_known() -> None:
    assert _file()["handbrake_version"] == "1.11.1"
    client, headers = _client(_preset(), schema=False)
    assert client.get("/api/transcode-presets/tpr_x/export", headers=headers).json()["handbrake_version"] is None


def test_a_builtin_can_be_exported_and_saved_again() -> None:
    client, headers = _client(_preset(is_builtin=True))
    file = client.get("/api/transcode-presets/tpr_x/export", headers=headers).json()
    shared = _parse(file).json()["shared"]
    assert shared == {"profile": file["profile"], "warnings": [], "issues": []}
    other, other_headers = _client()
    saved = other.post("/api/transcode-presets", json=shared["profile"], headers=other_headers)
    assert saved.status_code == 201
    assert {k: saved.json()[k] for k in file["profile"]} == file["profile"]
    assert saved.json()["is_builtin"] is False


def test_a_taken_name_gets_a_suffix() -> None:
    assert _parse(_file(), _preset()).json()["shared"]["profile"]["name"] == "x (imported)"
    again = _parse(_file(), _preset(), _preset("tpr_y", name="x (imported)"))
    assert again.json()["shared"]["profile"]["name"] == "x (imported 2)"


def test_another_handbrake_version_is_a_warning() -> None:
    warnings = _parse({**_file(), "handbrake_version": "1.9.0"}).json()["shared"]["warnings"]
    assert warnings == ["Exported with HandBrake 1.9.0; this ARM uses 1.11.1. Some settings may differ."]


def test_settings_this_handbrake_refuses_come_back_as_issues() -> None:
    settings = {"common": {"NoSuchKey": 1}, "encoders": {}}
    issues = _parse(_file(handbrake_settings=settings)).json()["shared"]["issues"]
    assert [i["key"] for i in issues] == ["NoSuchKey"]


def test_an_unknown_base_preset_is_an_issue() -> None:
    issues = _parse(_file(preset_ref="Not A Preset")).json()["shared"]["issues"]
    assert [(i["key"], i["code"]) for i in issues] == [("preset_ref", "unknown_base_preset")]


def test_a_profile_with_nothing_to_run_is_an_issue() -> None:
    issues = _parse(_file(preset_ref=None)).json()["shared"]["issues"]
    assert [i["code"] for i in issues] == ["missing_base"]


@pytest.mark.parametrize(
    ("change", "text"),
    [({"version": 9}, "Update ARM"), ({"profile": None}, "no profile")],
)
def test_an_unreadable_file_is_refused(change: dict[str, Any], text: str) -> None:
    response = _parse({**_file(), **change})
    assert response.status_code == 422
    assert text in response.json()["detail"]


def test_an_encoder_the_container_cannot_hold_is_refused() -> None:
    response = _parse(_file(encoder="vaapi_h264", container="webm"))
    assert response.status_code == 422


def test_a_profile_without_handbrake_needs_no_schema() -> None:
    body = _file(tool="none", preset_ref=None, encoder="preset")
    response = _parse(body, schema=False)
    assert response.status_code == 200
    assert response.json()["shared"]["issues"] == []


def test_a_handbrake_profile_needs_the_schema() -> None:
    assert _parse(_file(), schema=False).status_code == 503


def test_a_handbrake_export_has_no_shared_profile() -> None:
    response = _parse({"PresetList": [{"PresetName": "a", "VideoEncoder": "x264", "FileFormat": "av_mkv"}]})
    assert response.json()["shared"] is None
    assert len(response.json()["presets"]) == 1
