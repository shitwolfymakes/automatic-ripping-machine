"""Sessions CRUD router tests via TestClient + dep-overridden fake session."""

from __future__ import annotations

import secrets
from typing import Any


from fastapi import FastAPI
from fastapi.testclient import TestClient

import pytest

from arm_backend.db import get_session
from arm_backend.jwt_utils import issue_access_token
from arm_backend.path_template import default_extras_templates
from arm_backend.routers import sessions as sessions_router
from arm_common import (
    ContainerFormat,
    Drive,
    DriveStatus,
    MediaType,
    OutputMode,
    RipPreset,
    Session,
    SessionApplication,
    TrackSelection,
    TranscodePreset,
    TranscodeTool,
    User,
)
from arm_common.models.user import GUEST_ROLE

from tests._fakes import FakeSession


@pytest.fixture
def signing_key() -> bytes:
    return secrets.token_bytes(32)


@pytest.fixture
def admin_user() -> User:
    return User(id="usr_admin", username="admin", password_hash="x", password_must_change=False)


def _movie_rip_preset(builtin: bool = True) -> RipPreset:
    return RipPreset(
        id="rpr_movie",
        name="Movie main feature",
        media_type=MediaType.MOVIE,
        is_builtin=builtin,
        track_selection=TrackSelection.MAIN_FEATURE,
        output_mode=OutputMode.TRACKS,
    )


def _movie_transcode_preset() -> TranscodePreset:
    return TranscodePreset(
        id="tpr_plex",
        name="Plex 1080p H.265",
        media_type=MediaType.MOVIE,
        is_builtin=True,
        tool=TranscodeTool.HANDBRAKE,
        container=ContainerFormat.MKV,
        encoder="preset",
    )


def _tv_rip_preset() -> RipPreset:
    return RipPreset(
        id="rpr_tv",
        name="TV all titles",
        media_type=MediaType.TV,
        is_builtin=True,
        track_selection=TrackSelection.ALL_TRACKS,
        output_mode=OutputMode.TRACKS,
    )


def _tv_transcode_preset() -> TranscodePreset:
    return TranscodePreset(
        id="tpr_tv",
        name="Plex 720p H.265",
        media_type=MediaType.TV,
        is_builtin=True,
        tool=TranscodeTool.HANDBRAKE,
        container=ContainerFormat.MKV,
        encoder="preset",
    )


def _builtin_session() -> Session:
    return Session(
        id="ses_builtin",
        name="Movie to Plex 1080p",
        media_type=MediaType.MOVIE,
        is_builtin=True,
        rip_preset_id="rpr_movie",
        transcode_preset_id="tpr_plex",
        output_path_template="{title} ({year})/{title} - {transcode_slug}.{ext}",
    )


def _make_app(signing_key: bytes, db: FakeSession) -> tuple[FastAPI, str]:
    app = FastAPI()
    app.state.signing_key = signing_key
    app.include_router(sessions_router.router)

    async def _override_session() -> FakeSession:
        return db

    app.dependency_overrides[get_session] = _override_session

    user = db.rows.setdefault("users", [])
    if not user:
        user.append(User(id="usr_admin", username="admin", password_hash="x", password_must_change=False))
    token, _ = issue_access_token("usr_admin", "admin", signing_key)
    return app, token


def _seed(db: FakeSession) -> None:
    db.rows["rip_presets"] = [_movie_rip_preset()]
    db.rows["transcode_presets"] = [_movie_transcode_preset()]
    db.rows["sessions"] = [_builtin_session()]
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


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_list_sessions_returns_seeded_rows(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.get("/api/sessions", headers=_auth(token))
    assert r.status_code == 200
    body = r.json()
    assert len(body) == 1
    assert body[0]["name"] == "Movie to Plex 1080p"


def test_get_session_404(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.get("/api/sessions/ses_does_not_exist", headers=_auth(token))
    assert r.status_code == 404


def test_create_session_happy_path(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    body: dict[str, Any] = {
        "name": "My Plex 1080p",
        "media_type": "movie",
        "rip_preset_id": "rpr_movie",
        "transcode_preset_id": "tpr_plex",
        "output_path_template": "{title} ({year})/{title} - {transcode_slug}.{ext}",
    }
    with TestClient(app) as client:
        r = client.post("/api/sessions", json=body, headers=_auth(token))
    assert r.status_code == 201, r.text
    out = r.json()
    assert out["name"] == "My Plex 1080p"
    assert out["is_builtin"] is False
    assert out["created_by_user_id"] == "usr_admin"
    # Raw cleanup on completion defaults on.
    assert out["remove_raw_on_complete"] is True


def test_create_session_with_raw_cleanup_off(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    body: dict[str, Any] = {
        "name": "Keep raw",
        "media_type": "movie",
        "rip_preset_id": "rpr_movie",
        "transcode_preset_id": "tpr_plex",
        "output_path_template": "{title} ({year})/{title} - {transcode_slug}.{ext}",
        "remove_raw_on_complete": False,
    }
    with TestClient(app) as client:
        r = client.post("/api/sessions", json=body, headers=_auth(token))
    assert r.status_code == 201, r.text
    assert r.json()["remove_raw_on_complete"] is False
    assert db.rows["sessions"][-1].remove_raw_on_complete is False


def test_create_session_rejects_template_with_unknown_token(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    body = {
        "name": "Bad",
        "media_type": "movie",
        "rip_preset_id": "rpr_movie",
        "output_path_template": "{nope}.mkv",
    }
    with TestClient(app) as client:
        r = client.post("/api/sessions", json=body, headers=_auth(token))
    assert r.status_code == 422


def test_create_session_rejects_media_type_mismatch(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    body = {
        "name": "Mismatch",
        "media_type": "tv",
        "rip_preset_id": "rpr_movie",
        "output_path_template": "{show}/{track}.{ext}",
    }
    with TestClient(app) as client:
        r = client.post("/api/sessions", json=body, headers=_auth(token))
    assert r.status_code == 400


def test_patch_builtin_name_409(signing_key: bytes) -> None:
    # The seeder re-syncs a built-in's name on every boot, so a rename would
    # silently revert; the router refuses it instead.
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.patch(
            "/api/sessions/ses_builtin",
            json={"name": "Renamed"},
            headers=_auth(token),
        )
    assert r.status_code == 409
    assert "read-only" in r.json()["detail"]
    assert next(s for s in db.rows["sessions"] if s.id == "ses_builtin").name != "Renamed"


def test_patch_builtin_other_field_409(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.patch(
            "/api/sessions/ses_builtin",
            json={"output_path_template": "{title}.{ext}"},
            headers=_auth(token),
        )
    assert r.status_code == 409


def test_delete_builtin_409(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.delete("/api/sessions/ses_builtin", headers=_auth(token))
    assert r.status_code == 409


def test_delete_session_referenced_by_drive_409(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    db.rows["sessions"].append(
        Session(
            id="ses_user",
            name="My session",
            media_type=MediaType.MOVIE,
            is_builtin=False,
            rip_preset_id="rpr_movie",
            transcode_preset_id="tpr_plex",
            output_path_template="{title}.{ext}",
        )
    )
    db.rows["drives"] = [
        Drive(
            id="drv_x",
            hostname="arm-ripper-sr0",
            device_path="/dev/sr0",
            display_name="LG Drive",
            status=DriveStatus.ONLINE,
            default_session_id="ses_user",
        )
    ]
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.delete("/api/sessions/ses_user", headers=_auth(token))
    assert r.status_code == 409
    assert "default" in r.json()["detail"].lower()


def test_delete_session_with_applications_409(signing_key: bytes) -> None:
    # session_applications.session_id is ON DELETE RESTRICT, so a session
    # that was ever applied must be refused with a 409, not left to 500.
    db = FakeSession()
    _seed(db)
    db.rows["sessions"].append(
        Session(
            id="ses_user",
            name="Used session",
            media_type=MediaType.MOVIE,
            is_builtin=False,
            rip_preset_id="rpr_movie",
            transcode_preset_id="tpr_plex",
            output_path_template="{title}.{ext}",
        )
    )
    db.rows["session_applications"] = [
        SessionApplication(id="sap_1", session_id="ses_user", job_id="job_a", overwrite=False),
        SessionApplication(id="sap_2", session_id="ses_user", job_id="job_a", overwrite=True),
        SessionApplication(id="sap_3", session_id="ses_user", job_id="job_b", overwrite=False),
        SessionApplication(id="sap_4", session_id="ses_other", job_id="job_c", overwrite=False),
    ]
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.delete("/api/sessions/ses_user", headers=_auth(token))
    assert r.status_code == 409
    assert "2 job(s)" in r.json()["detail"]
    assert any(s.id == "ses_user" for s in db.rows["sessions"])


def test_clone_session_creates_non_builtin(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.post(
            "/api/sessions/ses_builtin/clone",
            json={"name": "My Clone"},
            headers=_auth(token),
        )
    assert r.status_code == 201
    out = r.json()
    assert out["name"] == "My Clone"
    assert out["is_builtin"] is False
    assert out["created_by_user_id"] == "usr_admin"


def _create_body(**extra: Any) -> dict[str, Any]:
    return {
        "name": "Versions",
        "media_type": "movie",
        "rip_preset_id": "rpr_movie",
        "transcode_preset_id": "tpr_plex",
        "output_path_template": "{title} ({year})/{title} - {transcode_slug}.{ext}",
        **extra,
    }


def test_a_session_ticks_one_version_by_default(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.post("/api/sessions", json=_create_body(), headers=_auth(token))
    assert r.status_code == 201, r.text
    assert r.json()["tick_one_version"] is True


def test_the_versions_default_round_trips_through_create_patch_and_clone(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        created = client.post("/api/sessions", json=_create_body(tick_one_version=False), headers=_auth(token))
        assert created.status_code == 201, created.text
        sid = created.json()["id"]
        assert created.json()["tick_one_version"] is False
        assert client.get(f"/api/sessions/{sid}", headers=_auth(token)).json()["tick_one_version"] is False
        patched = client.patch(f"/api/sessions/{sid}", json={"tick_one_version": True}, headers=_auth(token))
        assert patched.status_code == 200, patched.text
        assert patched.json()["tick_one_version"] is True
        client.patch(f"/api/sessions/{sid}", json={"tick_one_version": False}, headers=_auth(token))
        clone = client.post(f"/api/sessions/{sid}/clone", json={"name": "Copy"}, headers=_auth(token))
    assert clone.status_code == 201, clone.text
    assert clone.json()["tick_one_version"] is False


def test_the_versions_default_cannot_be_cleared(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        sid = client.post("/api/sessions", json=_create_body(), headers=_auth(token)).json()["id"]
        r = client.patch(f"/api/sessions/{sid}", json={"tick_one_version": None}, headers=_auth(token))
    assert r.status_code == 422


def test_preview_template_returns_synthetic_expansion(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.post(
            "/api/sessions/preview",
            json={
                "template": "{title} ({year}).{ext}",
                "media_type": "movie",
                "has_transcode_preset": True,
            },
            headers=_auth(token),
        )
    assert r.status_code == 200
    assert r.json()["expansion"] == "Iron Man (2008).mkv"
    assert r.json()["expansion_without_optional"] is None


def test_preview_template_returns_expansion_without_optional(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.post(
            "/api/sessions/preview",
            json={"template": "{title} ({year?}).{ext}", "media_type": "movie", "has_transcode_preset": True},
            headers=_auth(token),
        )
    assert r.status_code == 200
    assert r.json() == {"expansion": "Iron Man (2008).mkv", "expansion_without_optional": "Iron Man.mkv"}


def test_preview_template_422_on_bad_token(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.post(
            "/api/sessions/preview",
            json={"template": "{show}.{ext}", "media_type": "movie", "has_transcode_preset": True},
            headers=_auth(token),
        )
    assert r.status_code == 422


def test_get_session_happy_path(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.get("/api/sessions/ses_builtin", headers=_auth(token))
    assert r.status_code == 200
    body = r.json()
    assert body["id"] == "ses_builtin"
    assert body["name"] == "Movie to Plex 1080p"
    assert body["is_builtin"] is True
    assert body["rip_preset_id"] == "rpr_movie"
    assert body["transcode_preset_id"] == "tpr_plex"


def test_list_sessions_requires_auth(signing_key: bytes) -> None:
    """No Authorization header falls back to the guest account (read-only route)."""
    db = FakeSession()
    _seed(db)
    app, _token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.get("/api/sessions")  # no Authorization header
    assert r.status_code == 200


def test_create_rejects_unknown_rip_preset(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    body = {
        "name": "Bogus rip preset",
        "media_type": "movie",
        "rip_preset_id": "rpr_does_not_exist",
        "transcode_preset_id": "tpr_plex",
        "output_path_template": "{title} ({year}).{ext}",
    }
    with TestClient(app) as client:
        r = client.post("/api/sessions", json=body, headers=_auth(token))
    assert r.status_code == 400
    assert "unknown rip_preset_id" in r.json()["detail"]


def test_create_rejects_unknown_transcode_preset(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    body = {
        "name": "Bogus transcode preset",
        "media_type": "movie",
        "rip_preset_id": "rpr_movie",
        "transcode_preset_id": "tpr_does_not_exist",
        "output_path_template": "{title} ({year}).{ext}",
    }
    with TestClient(app) as client:
        r = client.post("/api/sessions", json=body, headers=_auth(token))
    assert r.status_code == 400
    assert "unknown transcode_preset_id" in r.json()["detail"]


def test_create_accepts_a_tv_transcode_preset_on_a_movie_session(signing_key: bytes) -> None:
    """Encoding settings do not depend on movie vs TV: a preset of either fits a session of either."""
    db = FakeSession()
    _seed(db)
    db.rows["transcode_presets"].append(_tv_transcode_preset())
    app, token = _make_app(signing_key, db)
    body = {
        "name": "Movie session w/ TV transcode",
        "media_type": "movie",
        "rip_preset_id": "rpr_movie",
        "transcode_preset_id": "tpr_tv",
        "output_path_template": "{title} ({year}).{ext}",
    }
    with TestClient(app) as client:
        r = client.post("/api/sessions", json=body, headers=_auth(token))
    assert r.status_code == 201, r.text
    assert r.json()["transcode_preset_id"] == "tpr_tv"


def test_create_rejects_a_music_transcode_preset_on_a_movie_session(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    db.rows["transcode_presets"].append(
        TranscodePreset(
            id="tpr_flac",
            name="FLAC",
            media_type=MediaType.MUSIC,
            is_builtin=True,
            tool=TranscodeTool.ABCDE,
            container=ContainerFormat.FLAC,
            encoder="preset",
        )
    )
    app, token = _make_app(signing_key, db)
    body = {
        "name": "Movie session w/ FLAC",
        "media_type": "movie",
        "rip_preset_id": "rpr_movie",
        "transcode_preset_id": "tpr_flac",
        "output_path_template": "{title} ({year}).{ext}",
    }
    with TestClient(app) as client:
        r = client.post("/api/sessions", json=body, headers=_auth(token))
    assert r.status_code == 400
    assert "transcode_preset.media_type=music" in r.json()["detail"]


def test_patch_accepts_a_tv_transcode_preset_on_a_movie_session(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    db.rows["transcode_presets"].append(_tv_transcode_preset())
    db.rows["sessions"].append(
        Session(
            id="ses_movie_user",
            name="Mine",
            media_type=MediaType.MOVIE,
            is_builtin=False,
            rip_preset_id="rpr_movie",
            transcode_preset_id=None,
            output_path_template="{title} ({year}).mkv",
            extras_templates=default_extras_templates(MediaType.MOVIE, False),
        )
    )
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.patch("/api/sessions/ses_movie_user", json={"transcode_preset_id": "tpr_tv"}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["transcode_preset_id"] == "tpr_tv"


def test_create_without_transcode_preset(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    body = {
        "name": "Rip-only movie",
        "media_type": "movie",
        "rip_preset_id": "rpr_movie",
        # transcode_preset_id omitted → None
        "output_path_template": "{title} ({year})/{track}",
    }
    with TestClient(app) as client:
        r = client.post("/api/sessions", json=body, headers=_auth(token))
    assert r.status_code == 201, r.text
    out = r.json()
    assert out["transcode_preset_id"] is None
    assert out["is_builtin"] is False


def test_patch_non_builtin_updates_all_fields(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    db.rows["sessions"].append(
        Session(
            id="ses_user",
            name="Original",
            media_type=MediaType.MOVIE,
            is_builtin=False,
            rip_preset_id="rpr_movie",
            transcode_preset_id="tpr_plex",
            output_path_template="{title}.{ext}",
            extras_templates=default_extras_templates(MediaType.MOVIE, True),
            overrides_json=None,
        )
    )
    app, token = _make_app(signing_key, db)
    body = {
        "name": "Renamed",
        "output_path_template": "{title} ({year}).{ext}",
        "overrides_json": {"crf": 22},
        "remove_raw_on_complete": False,
    }
    with TestClient(app) as client:
        r = client.patch("/api/sessions/ses_user", json=body, headers=_auth(token))
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["name"] == "Renamed"
    assert out["output_path_template"] == "{title} ({year}).{ext}"
    assert out["overrides_json"] == {"crf": 22}
    assert out["remove_raw_on_complete"] is False
    assert out["is_builtin"] is False


def test_patch_session_404(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.patch(
            "/api/sessions/ses_missing",
            json={"name": "Renamed"},
            headers=_auth(token),
        )
    assert r.status_code == 404


def test_patch_template_revalidated_on_transcode_change(signing_key: bytes) -> None:
    # Drop the transcode preset while the template still references {ext} →
    # validate_template should reject because {ext} requires has_transcode_preset.
    db = FakeSession()
    _seed(db)
    db.rows["sessions"].append(
        Session(
            id="ses_user",
            name="Has transcode",
            media_type=MediaType.MOVIE,
            is_builtin=False,
            rip_preset_id="rpr_movie",
            transcode_preset_id="tpr_plex",
            output_path_template="{title}.{ext}",
            overrides_json=None,
        )
    )
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.patch(
            "/api/sessions/ses_user",
            json={"transcode_preset_id": None},
            headers=_auth(token),
        )
    assert r.status_code == 422
    assert "{ext}" in r.json()["detail"]


def test_patch_rejects_rip_preset_media_mismatch(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    db.rows["rip_presets"].append(_tv_rip_preset())
    db.rows["sessions"].append(
        Session(
            id="ses_user",
            name="Movie session",
            media_type=MediaType.MOVIE,
            is_builtin=False,
            rip_preset_id="rpr_movie",
            transcode_preset_id="tpr_plex",
            output_path_template="{title}.{ext}",
            overrides_json=None,
        )
    )
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.patch(
            "/api/sessions/ses_user",
            json={"rip_preset_id": "rpr_tv"},
            headers=_auth(token),
        )
    assert r.status_code == 400
    assert "rip_preset.media_type=tv" in r.json()["detail"]


def test_delete_non_builtin_204(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    db.rows["sessions"].append(
        Session(
            id="ses_user",
            name="Disposable",
            media_type=MediaType.MOVIE,
            is_builtin=False,
            rip_preset_id="rpr_movie",
            transcode_preset_id="tpr_plex",
            output_path_template="{title}.{ext}",
            overrides_json=None,
        )
    )
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.delete("/api/sessions/ses_user", headers=_auth(token))
    assert r.status_code == 204
    assert all(s.id != "ses_user" for s in db.rows["sessions"])


def test_delete_session_404(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.delete("/api/sessions/ses_missing", headers=_auth(token))
    assert r.status_code == 404


def test_clone_session_404(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.post(
            "/api/sessions/ses_missing/clone",
            json={"name": "Won't get here"},
            headers=_auth(token),
        )
    assert r.status_code == 404


def test_clone_preserves_overrides_json(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    db.rows["sessions"].append(
        Session(
            id="ses_with_overrides",
            name="With overrides",
            media_type=MediaType.MOVIE,
            is_builtin=False,
            rip_preset_id="rpr_movie",
            transcode_preset_id="tpr_plex",
            output_path_template="{title}.{ext}",
            overrides_json={"crf": 18, "preset": "veryslow"},
            remove_raw_on_complete=False,
        )
    )
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.post(
            "/api/sessions/ses_with_overrides/clone",
            json={"name": "Cloned"},
            headers=_auth(token),
        )
    assert r.status_code == 201, r.text
    out = r.json()
    assert out["overrides_json"] == {"crf": 18, "preset": "veryslow"}
    assert out["remove_raw_on_complete"] is False
    # Clone should not share the same dict object as the source — router does
    # `dict(src.overrides_json)` to defend against later mutation.
    src = next(s for s in db.rows["sessions"] if s.id == "ses_with_overrides")
    clone = next(s for s in db.rows["sessions"] if s.id == out["id"])
    assert clone.overrides_json is not src.overrides_json


def _movie_body(**extra: Any) -> dict[str, Any]:
    return {
        "name": "With extras",
        "media_type": "movie",
        "rip_preset_id": "rpr_movie",
        "transcode_preset_id": "tpr_plex",
        "output_path_template": "{title} ({year})/{title} - {transcode_slug}.{ext}",
        **extra,
    }


def test_create_movie_session_starts_from_the_folder_defaults(signing_key: bytes) -> None:
    from arm_backend.path_template import DEFAULT_EXTRAS_TEMPLATES

    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.post("/api/sessions", json=_movie_body(), headers=_auth(token))
    assert r.status_code == 201, r.text
    assert r.json()["extras_templates"] == DEFAULT_EXTRAS_TEMPLATES


def test_create_movie_session_keeps_the_extras_templates_it_is_given(signing_key: bytes) -> None:
    from arm_backend.path_template import DEFAULT_EXTRAS_TEMPLATES

    suffix = "{title} ({year?})/{extra_title} - {transcode_slug}-trailer.{ext}"
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    body = _movie_body(extras_templates={**DEFAULT_EXTRAS_TEMPLATES, "trailer": suffix})
    with TestClient(app) as client:
        r = client.post("/api/sessions", json=body, headers=_auth(token))
    assert r.status_code == 201, r.text
    assert r.json()["extras_templates"]["trailer"] == suffix


def test_create_rejects_a_bad_extras_template(signing_key: bytes) -> None:
    from arm_backend.path_template import DEFAULT_EXTRAS_TEMPLATES

    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    body = _movie_body(extras_templates={**DEFAULT_EXTRAS_TEMPLATES, "short": "{title}/{nope}.{ext}"})
    with TestClient(app) as client:
        r = client.post("/api/sessions", json=body, headers=_auth(token))
    assert r.status_code == 422
    assert "extras_templates[short]" in r.json()["detail"]


def test_create_rejects_extra_title_in_the_main_template(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    body = _movie_body(output_path_template="{title}/{extra_title}.{ext}")
    with TestClient(app) as client:
        r = client.post("/api/sessions", json=body, headers=_auth(token))
    assert r.status_code == 422


def test_create_tv_session_starts_from_the_show_folder_defaults(signing_key: bytes) -> None:
    from arm_backend.path_template import DEFAULT_EXTRAS_TEMPLATES, DEFAULT_TV_EXTRAS_TEMPLATES

    db = FakeSession()
    _seed(db)
    db.rows["rip_presets"].append(_tv_rip_preset())
    db.rows["transcode_presets"].append(_tv_transcode_preset())
    app, token = _make_app(signing_key, db)
    body = {
        "name": "TV",
        "media_type": "tv",
        "rip_preset_id": "rpr_tv",
        "transcode_preset_id": "tpr_tv",
        "output_path_template": "{show}/Season {season}/{show} - S{season}E{episode}.{ext}",
    }
    with TestClient(app) as client:
        ok = client.post("/api/sessions", json=body, headers=_auth(token))
        bad = client.post(
            "/api/sessions", json={**body, "extras_templates": DEFAULT_EXTRAS_TEMPLATES}, headers=_auth(token)
        )
    assert ok.status_code == 201, ok.text
    assert ok.json()["extras_templates"] == DEFAULT_TV_EXTRAS_TEMPLATES
    assert ok.json()["extras_templates"]["featurette"].startswith("{show} ({year?})/Featurettes/")
    # A movie's templates use {title}, which a TV session does not have.
    assert bad.status_code == 422


def test_patch_validates_and_stores_extras_templates(signing_key: bytes) -> None:
    from arm_backend.path_template import DEFAULT_EXTRAS_TEMPLATES

    db = FakeSession()
    _seed(db)
    mine = _builtin_session()
    mine.id, mine.is_builtin = "ses_mine", False
    mine.extras_templates = dict(DEFAULT_EXTRAS_TEMPLATES)
    db.rows["sessions"].append(mine)
    app, token = _make_app(signing_key, db)
    new = {**DEFAULT_EXTRAS_TEMPLATES, "interview": "{title} ({year?})/Interviews/{extra_title}.{ext}"}
    with TestClient(app) as client:
        ok = client.patch("/api/sessions/ses_mine", json={"extras_templates": new}, headers=_auth(token))
        bad = client.patch(
            "/api/sessions/ses_mine", json={"extras_templates": {"trailer": new["trailer"]}}, headers=_auth(token)
        )
        cleared = client.patch("/api/sessions/ses_mine", json={"extras_templates": None}, headers=_auth(token))
    assert ok.status_code == 200, ok.text
    assert ok.json()["extras_templates"]["interview"].endswith("{extra_title}.{ext}")
    assert bad.status_code == 422
    assert cleared.status_code == 422


def _ui_session_body(transcode_preset_id: str | None) -> dict[str, object]:
    """What the session form sends on every save: every field, never the extras map."""
    return {
        "name": "Mine",
        "rip_preset_id": "rpr_movie",
        "transcode_preset_id": transcode_preset_id,
        "output_path_template": "{title} ({year?}).mkv",
        "overrides_json": None,
        "remove_raw_on_complete": False,
    }


def _user_movie_session(transcode_preset_id: str | None, extras: dict[str, str]) -> Session:
    return Session(
        id="ses_mine",
        name="Mine",
        media_type=MediaType.MOVIE,
        is_builtin=False,
        rip_preset_id="rpr_movie",
        transcode_preset_id=transcode_preset_id,
        output_path_template="{title} ({year?}).mkv",
        extras_templates=extras,
    )


@pytest.mark.parametrize(("stored_preset", "new_preset"), [("tpr_plex", None), (None, "tpr_plex")])
def test_patch_moves_a_default_extras_map_with_the_transcode_preset(
    signing_key: bytes, stored_preset: str | None, new_preset: str | None
) -> None:
    """The form never sends the map; a default map follows the preset, so clearing it does not fail on
    `{transcode_slug}` and adding one gives the extras their extension."""
    db = FakeSession()
    _seed(db)
    db.rows["sessions"].append(
        _user_movie_session(stored_preset, default_extras_templates(MediaType.MOVIE, stored_preset is not None))
    )
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.patch("/api/sessions/ses_mine", json=_ui_session_body(new_preset), headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["transcode_preset_id"] == new_preset
    assert r.json()["extras_templates"] == default_extras_templates(MediaType.MOVIE, new_preset is not None)


def test_patch_leaves_a_customised_extras_map_alone_when_the_preset_goes(signing_key: bytes) -> None:
    """A map the operator changed is kept and validated as it is: with `{transcode_slug}` in it, the preset cannot
    be cleared without editing the map."""
    db = FakeSession()
    _seed(db)
    custom = {
        **default_extras_templates(MediaType.MOVIE, True),
        "interview": "{title} ({year?})/Talks/{extra_title} - {transcode_slug}.{ext}",
    }
    db.rows["sessions"].append(_user_movie_session("tpr_plex", dict(custom)))
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.patch("/api/sessions/ses_mine", json=_ui_session_body(None), headers=_auth(token))
    assert r.status_code == 422
    assert "transcode_slug" in r.json()["detail"]
    assert db.rows["sessions"][-1].extras_templates == custom


def test_patch_with_a_map_and_a_changed_preset_stores_the_map_as_sent(signing_key: bytes) -> None:
    """The editor sends the map it switched itself; the backend's switch runs only for a PATCH without one."""
    db = FakeSession()
    _seed(db)
    db.rows["sessions"].append(_user_movie_session("tpr_plex", default_extras_templates(MediaType.MOVIE, True)))
    app, token = _make_app(signing_key, db)
    sent = {**default_extras_templates(MediaType.MOVIE, False), "trailer": "{title} ({year?})/Promos/{extra_title}"}
    with TestClient(app) as client:
        r = client.patch(
            "/api/sessions/ses_mine",
            json={"transcode_preset_id": None, "extras_templates": sent},
            headers=_auth(token),
        )
    assert r.status_code == 200, r.text
    assert r.json()["extras_templates"] == sent


def test_patch_keeps_a_default_map_when_the_preset_only_changes_to_another(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    db.rows["transcode_presets"].append(_tv_transcode_preset())
    db.rows["sessions"].append(_user_movie_session("tpr_plex", default_extras_templates(MediaType.MOVIE, True)))
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.patch("/api/sessions/ses_mine", json=_ui_session_body("tpr_tv"), headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["extras_templates"] == default_extras_templates(MediaType.MOVIE, True)


def test_clone_copies_the_extras_templates(signing_key: bytes) -> None:
    from arm_backend.path_template import DEFAULT_EXTRAS_TEMPLATES

    db = FakeSession()
    _seed(db)
    db.rows["sessions"][0].extras_templates = dict(DEFAULT_EXTRAS_TEMPLATES)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.post("/api/sessions/ses_builtin/clone", json={"name": "Copy"}, headers=_auth(token))
    assert r.status_code == 201
    assert r.json()["extras_templates"] == DEFAULT_EXTRAS_TEMPLATES


def test_preview_template_with_extras_scope_knows_extra_title(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    payload = {"template": "{title}/Other/{extra_title}.{ext}", "media_type": "movie", "scope": "extra"}
    with TestClient(app) as client:
        ok = client.post("/api/sessions/preview", json=payload, headers=_auth(token))
        main = client.post("/api/sessions/preview", json={**payload, "scope": "main"}, headers=_auth(token))
    assert ok.status_code == 200
    assert ok.json()["expansion"] == "Iron Man/Other/Theatrical Trailer.mkv"
    assert main.status_code == 422


def test_patch_dropping_the_transcode_preset_moves_preset_extras_to_the_rip_only_variant(signing_key: bytes) -> None:
    from arm_backend.path_template import (
        DEFAULT_EXTRAS_TEMPLATES,
        DEFAULT_EXTRAS_TEMPLATES_NO_PRESET,
        suffix_extras_templates,
    )

    custom = "{title} ({year?})/My Trailers/{extra_title} - {transcode_slug}.{ext}"
    db = FakeSession()
    _seed(db)
    mine = _builtin_session()
    mine.id, mine.is_builtin, mine.transcode_preset_id = "ses_mine", False, "tpr_plex"
    mine.extras_templates = {
        **DEFAULT_EXTRAS_TEMPLATES,
        "trailer": custom,
        "short": suffix_extras_templates(MediaType.MOVIE, True)["short"],
    }
    db.rows["sessions"].append(mine)
    app, token = _make_app(signing_key, db)
    rip_only = {"transcode_preset_id": None, "output_path_template": "{title} ({year?})/{title}"}
    with TestClient(app) as client:
        r = client.patch("/api/sessions/ses_mine", json=rip_only, headers=_auth(token))
    # The custom trailer template uses tokens a rip-only session lacks, so it is validated and refused.
    assert r.status_code == 422
    assert "extras_templates[trailer]" in r.json()["detail"]

    mine.extras_templates = {
        **DEFAULT_EXTRAS_TEMPLATES,
        "short": suffix_extras_templates(MediaType.MOVIE, True)["short"],
    }
    with TestClient(app) as client:
        r = client.patch("/api/sessions/ses_mine", json=rip_only, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["extras_templates"] == {
        **DEFAULT_EXTRAS_TEMPLATES_NO_PRESET,
        "short": suffix_extras_templates(MediaType.MOVIE, False)["short"],
    }


def test_patch_dropping_a_tv_sessions_preset_moves_its_extras_to_the_rip_only_variant(signing_key: bytes) -> None:
    """The switch works on the row's own media type: a TV map matches the TV presets, not the movie ones."""
    db = FakeSession()
    _seed(db)
    db.rows["rip_presets"].append(_tv_rip_preset())
    db.rows["transcode_presets"].append(_tv_transcode_preset())
    db.rows["sessions"].append(
        Session(
            id="ses_tv",
            name="Shows",
            media_type=MediaType.TV,
            is_builtin=False,
            rip_preset_id="rpr_tv",
            transcode_preset_id="tpr_tv",
            output_path_template="{show} ({year?})/Season {season}/{show} - S{season}E{episode} - {transcode_slug}.{ext}",
            extras_templates=default_extras_templates(MediaType.TV, True),
        )
    )
    app, token = _make_app(signing_key, db)
    rip_only = {
        "transcode_preset_id": None,
        "output_path_template": "{show} ({year?})/Season {season}/{show} - S{season}E{episode}",
    }
    with TestClient(app) as client:
        r = client.patch("/api/sessions/ses_tv", json=rip_only, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["extras_templates"] == default_extras_templates(MediaType.TV, False)


def test_patch_gaining_a_transcode_preset_moves_rip_only_extras_to_the_matching_variant(signing_key: bytes) -> None:
    from arm_backend.path_template import DEFAULT_EXTRAS_TEMPLATES, DEFAULT_EXTRAS_TEMPLATES_NO_PRESET

    custom = "{title} ({year?})/My Trailers/{extra_title}"
    db = FakeSession()
    _seed(db)
    mine = _builtin_session()
    mine.id, mine.is_builtin, mine.transcode_preset_id = "ses_mine", False, None
    mine.output_path_template = "{title} ({year?})/{title}"
    mine.extras_templates = {**DEFAULT_EXTRAS_TEMPLATES_NO_PRESET, "trailer": custom}
    db.rows["sessions"].append(mine)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.patch(
            "/api/sessions/ses_mine",
            json={"transcode_preset_id": "tpr_plex", "output_path_template": "{title} - {transcode_slug}.{ext}"},
            headers=_auth(token),
        )
    assert r.status_code == 200, r.text
    assert r.json()["extras_templates"] == {**DEFAULT_EXTRAS_TEMPLATES, "trailer": custom}


@pytest.mark.parametrize("template", ["/{title}.mkv", "../{title}.mkv", "{title}/../../{title}.mkv"])
def test_create_session_rejects_template_escaping_the_media_root(signing_key: bytes, template: str) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    body = {
        "name": "Bad",
        "media_type": "movie",
        "rip_preset_id": "rpr_movie",
        "output_path_template": template,
    }
    with TestClient(app) as client:
        r = client.post("/api/sessions", json=body, headers=_auth(token))
    assert r.status_code == 422
    assert "media root" in r.text
