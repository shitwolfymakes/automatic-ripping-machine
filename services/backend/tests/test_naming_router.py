"""GET /api/naming/variables and GET /api/jobs/{id}/naming-preview."""

from __future__ import annotations

import secrets


import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from arm_backend.db import get_session
from arm_backend.jwt_utils import issue_access_token
from arm_backend.routers import naming as naming_router
from arm_common import (
    Config,
    Drive,
    ContainerFormat,
    Job,
    MediaType,
    Session,
    SessionApplication,
    SessionApplicationStatus,
    Track,
    TranscodePreset,
    TranscodeTool,
    User,
)
from arm_common.enums import DiscType, JobStatus, TrackKind, TrackRole
from arm_common.models.user import GUEST_ROLE

from tests._fakes import FakeSession

# Valid ULID-shaped IDs (prefix + 26 Crockford base32 chars)
_JOB_ID_1 = "job_00000000000000000000000001"
_JOB_ID_2 = "job_00000000000000000000000002"
_JOB_ID_3 = "job_00000000000000000000000003"
_JOB_ID_4 = "job_00000000000000000000000004"
_TRK_ID_1 = "trk_00000000000000000000000001"
_TRK_ID_2 = "trk_00000000000000000000000002"
_TRK_ID_3 = "trk_00000000000000000000000003"
_TRK_ID_4 = "trk_00000000000000000000000004"
_SES_ID = "ses_00000000000000000000000001"
_SES_ID_2 = "ses_00000000000000000000000002"
_SES_ID_3 = "ses_00000000000000000000000003"
_TPR_ID = "tpr_00000000000000000000000001"
_TPR_ID_2 = "tpr_00000000000000000000000002"


@pytest.fixture
def signing_key() -> bytes:
    return secrets.token_bytes(32)


def _guest_user() -> User:
    return User(
        id="usr_guest",
        username="guest",
        password_hash="x",
        password_must_change=False,
        role=GUEST_ROLE,
        disabled=False,
    )


def _seed(db: FakeSession) -> None:
    db.rows["users"] = [
        User(id="usr_admin", username="admin", password_hash="x", password_must_change=False),
        _guest_user(),
    ]


def _make_app(signing_key: bytes, db: FakeSession) -> tuple[FastAPI, str]:
    app = FastAPI()
    app.state.signing_key = signing_key
    app.include_router(naming_router.router)

    async def _override_session() -> FakeSession:
        return db

    app.dependency_overrides[get_session] = _override_session
    token, _ = issue_access_token("usr_admin", "admin", signing_key)
    return app, token


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_variables_returns_all_media_types(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.get("/api/naming/variables", headers=_auth(token))
    assert r.status_code == 200, r.text
    body = r.json()["variables"]
    assert "movie" in body and "tv" in body and "music" in body
    movie_tokens = {v["token"] for v in body["movie"]}
    assert "title" in movie_tokens and "year" in movie_tokens


def test_variables_filter_by_media_type(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.get("/api/naming/variables", params={"media_type": "music"}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert set(r.json()["variables"].keys()) == {"music"}


def test_variables_unauthenticated_reads_as_guest(signing_key: bytes) -> None:
    """No Authorization header falls back to the guest account (read-only route)."""
    db = FakeSession()
    _seed(db)
    app, _ = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.get("/api/naming/variables")
    assert r.status_code == 200


def _seed_job(db: FakeSession) -> None:
    db.rows["sessions"] = [
        Session(
            id=_SES_ID,
            name="Plex",
            media_type=MediaType.MOVIE,
            is_builtin=False,
            rip_preset_id="rpr_x",
            transcode_preset_id=None,
            output_path_template="{title} ({year})/{title}.mkv",
        )
    ]
    db.rows["jobs"] = [
        Job(
            id=_JOB_ID_1,
            drive_id="drv_x",
            disc_type=DiscType.DVD,
            status=JobStatus.IDENTIFIED,
            title="Iron Man",
            year=2008,
            metadata_json={},
            pending_session_id=_SES_ID,
        )
    ]
    db.rows["tracks"] = [
        Track(
            id=_TRK_ID_1,
            job_id=_JOB_ID_1,
            kind=TrackKind.VIDEO_TITLE,
            index=1,
            source_ref="1",
        ),
    ]


def test_job_naming_preview_renders_filenames(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    _seed_job(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.get(f"/api/jobs/{_JOB_ID_1}/naming-preview", headers=_auth(token))
    assert r.status_code == 200, r.text
    body = r.json()
    items = body["items"]
    assert len(items) == 1
    assert items[0]["track_id"] == _TRK_ID_1
    assert "Iron Man" in items[0]["output_path"]
    assert set(items[0]) == {"track_id", "track_number", "output_path", "output_dir", "output_name"}
    assert "job_output_dir" in body
    assert body["job_output_name"] == "Iron Man"
    assert body["routed"] is True


def test_job_naming_preview_names_with_a_session_applied_before_identify(signing_key: bytes) -> None:
    """A session applied by hand and parked until the disc is identified is the one that will name the outputs,
    though nothing routes it: the preview uses it."""
    db = FakeSession()
    _seed(db)
    _seed_job(db)
    db.rows["jobs"][0].pending_session_id = None
    db.rows["session_applications"] = [
        SessionApplication(
            id="sap_1", session_id=_SES_ID, job_id=_JOB_ID_1, status=SessionApplicationStatus.WAITING_IDENTIFY
        )
    ]
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.get(f"/api/jobs/{_JOB_ID_1}/naming-preview", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["routed"] is True
    assert r.json()["session_name"] == "Plex"
    assert r.json()["items"][0]["output_path"] == "Iron Man (2008)/Iron Man.mkv"


def test_job_naming_preview_session_id_overrides_effective_session(signing_key: bytes) -> None:
    """The Apply dialog previews the session the operator is choosing, not the
    job's pending/default one."""
    db = FakeSession()
    _seed(db)
    _seed_job(db)
    db.rows["sessions"].append(
        Session(
            id="ses_flat",
            name="Flat",
            media_type=MediaType.MOVIE,
            is_builtin=False,
            rip_preset_id="rpr_x",
            transcode_preset_id=None,
            output_path_template="flat/{title}.mkv",
        )
    )
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.get(f"/api/jobs/{_JOB_ID_1}/naming-preview", params={"session_id": "ses_flat"}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["items"][0]["output_path"] == "flat/Iron Man.mkv"
    assert r.json()["session_name"] == "Flat"


def test_job_naming_preview_unknown_session_id_404(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    _seed_job(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.get(f"/api/jobs/{_JOB_ID_1}/naming-preview", params={"session_id": "ses_nope"}, headers=_auth(token))
    assert r.status_code == 404
    assert "unknown session_id" in r.json()["detail"]


def test_job_naming_preview_missing_year_422_names_the_token(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    _seed_job(db)
    db.rows["jobs"][0].year = None
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.get(f"/api/jobs/{_JOB_ID_1}/naming-preview", headers=_auth(token))
    assert r.status_code == 422
    assert "token {year} resolved empty" in r.json()["detail"]


def test_job_naming_preview_unknown_job_404(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.get(f"/api/jobs/{_JOB_ID_2}/naming-preview", headers=_auth(token))
    assert r.status_code == 404


def test_job_naming_preview_unauthenticated_reads_as_guest(signing_key: bytes) -> None:
    """No Authorization header falls back to the guest account (read-only
    route). No job row seeded, so it 404s same as it would for an authenticated
    caller — the point is it's not a 401."""
    db = FakeSession()
    _seed(db)
    app, _ = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.get(f"/api/jobs/{_JOB_ID_1}/naming-preview")
    assert r.status_code == 404


def test_job_naming_preview_no_session_is_unrouted_200(signing_key: bytes) -> None:
    """Nothing routed is an ordinary state for a job awaiting review: 200, no paths."""
    db = FakeSession()
    _seed(db)
    db.rows["jobs"] = [
        Job(
            id=_JOB_ID_2,
            drive_id="drv_x",
            disc_type=DiscType.DVD,
            status=JobStatus.IDENTIFIED,
            title="Iron Man",
            year=2008,
            metadata_json={},  # no pending_session_id
        )
    ]
    db.rows["tracks"] = []
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.get(f"/api/jobs/{_JOB_ID_2}/naming-preview", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json() == {
        "routed": False,
        "session_name": None,
        "job_output_dir": "",
        "job_output_name": "",
        "items": [],
    }


def test_job_naming_preview_session_without_template_409_names_the_session(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    _seed_job(db)
    db.rows["sessions"][0].output_path_template = ""
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.get(f"/api/jobs/{_JOB_ID_1}/naming-preview", headers=_auth(token))
    assert r.status_code == 409
    assert r.json()["detail"] == f"session {_SES_ID} has no output template"


def test_job_naming_preview_with_transcode_preset(signing_key: bytes) -> None:
    """When the session references a transcode preset, the preset is resolved and
    {transcode_slug}/{ext} tokens are available in the template."""
    from arm_common import ContainerFormat, TranscodePreset, TranscodeTool

    db = FakeSession()
    _seed(db)
    _tpr_id = "tpr_00000000000000000000000001"
    db.rows["transcode_presets"] = [
        TranscodePreset(
            id=_tpr_id,
            name="Plex 1080p",
            media_type=MediaType.MOVIE,
            is_builtin=True,
            tool=TranscodeTool.HANDBRAKE,
            container=ContainerFormat.MKV,
            encoder="preset",
        )
    ]
    db.rows["sessions"] = [
        Session(
            id=_SES_ID,
            name="Plex",
            media_type=MediaType.MOVIE,
            is_builtin=False,
            rip_preset_id="rpr_x",
            transcode_preset_id=_tpr_id,
            output_path_template="{title} ({year})/{title}.{ext}",
        )
    ]
    db.rows["jobs"] = [
        Job(
            id=_JOB_ID_1,
            drive_id="drv_x",
            disc_type=DiscType.DVD,
            status=JobStatus.IDENTIFIED,
            title="Iron Man",
            year=2008,
            metadata_json={},
            pending_session_id=_SES_ID,
        )
    ]
    db.rows["tracks"] = [
        Track(
            id=_TRK_ID_1,
            job_id=_JOB_ID_1,
            kind=TrackKind.VIDEO_TITLE,
            index=1,
            source_ref="1",
        ),
    ]
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.get(f"/api/jobs/{_JOB_ID_1}/naming-preview", headers=_auth(token))
    assert r.status_code == 200, r.text
    items = r.json()["items"]
    assert len(items) == 1
    assert "Iron Man" in items[0]["output_path"]
    assert "mkv" in items[0]["output_path"]


def test_job_naming_preview_bad_template_422(signing_key: bytes) -> None:
    """A template referencing an empty token raises TemplateValidationError → 422."""
    db = FakeSession()
    _seed(db)
    # Job with no year, but template uses {year} — year resolves empty → 422
    db.rows["sessions"] = [
        Session(
            id=_SES_ID,
            name="Plex",
            media_type=MediaType.MOVIE,
            is_builtin=False,
            rip_preset_id="rpr_x",
            transcode_preset_id=None,
            output_path_template="{title} ({year})/{title}.mkv",
        )
    ]
    db.rows["jobs"] = [
        Job(
            id=_JOB_ID_1,
            drive_id="drv_x",
            disc_type=DiscType.DVD,
            status=JobStatus.IDENTIFIED,
            title="Iron Man",
            year=None,  # year missing → {year} resolves to "" → TemplateValidationError
            metadata_json={},
            pending_session_id=_SES_ID,
        )
    ]
    db.rows["tracks"] = [
        Track(
            id=_TRK_ID_1,
            job_id=_JOB_ID_1,
            kind=TrackKind.VIDEO_TITLE,
            index=1,
            source_ref="1",
        ),
    ]
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.get(f"/api/jobs/{_JOB_ID_1}/naming-preview", headers=_auth(token))
    assert r.status_code == 422, r.text


def test_naming_preview_split_and_job_fields(signing_key: bytes) -> None:
    """TV template with subfolder: per-track output_dir/output_name split + job-level fields."""
    db = FakeSession()
    _seed(db)
    db.rows["transcode_presets"] = [
        TranscodePreset(
            id=_TPR_ID_2,
            name="TV 1080p",
            media_type=MediaType.TV,
            is_builtin=True,
            tool=TranscodeTool.HANDBRAKE,
            container=ContainerFormat.MKV,
            encoder="preset",
        )
    ]
    db.rows["sessions"] = [
        Session(
            id=_SES_ID_2,
            name="TV Plex",
            media_type=MediaType.TV,
            is_builtin=False,
            rip_preset_id="rpr_x",
            transcode_preset_id=_TPR_ID_2,
            output_path_template="{show}/Season {season}/{show} - {track}.{ext}",
        )
    ]
    db.rows["jobs"] = [
        Job(
            id=_JOB_ID_3,
            drive_id="drv_x",
            disc_type=DiscType.BLURAY,
            status=JobStatus.IDENTIFIED,
            title="Battlestar",
            year=2004,
            season=1,
            pending_session_id=_SES_ID_2,
        )
    ]
    db.rows["tracks"] = [
        Track(
            id=_TRK_ID_3,
            job_id=_JOB_ID_3,
            kind=TrackKind.VIDEO_TITLE,
            index=1,
            source_ref="1",
        ),
        Track(
            id=_TRK_ID_4,
            job_id=_JOB_ID_3,
            kind=TrackKind.VIDEO_TITLE,
            index=2,
            source_ref="2",
        ),
    ]
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.get(f"/api/jobs/{_JOB_ID_3}/naming-preview", headers=_auth(token))
    body = r.json()
    assert r.status_code == 200, r.text
    assert set(body["items"][0]) == {"track_id", "track_number", "output_path", "output_dir", "output_name"}
    item = body["items"][0]
    # output_dir must be the directory portion of output_path
    assert item["output_dir"] == item["output_path"].rsplit("/", 1)[0]
    # output_name must be the basename
    assert item["output_name"] == item["output_path"].rsplit("/", 1)[1]
    # track_number is populated
    assert item["track_number"] is not None
    # job-level fields match items
    assert body["job_output_dir"] == body["items"][0]["output_dir"]
    assert body["job_output_name"] == "Battlestar"
    # Two tracks in result
    assert len(body["items"]) == 2


def test_naming_preview_flat_template(signing_key: bytes) -> None:
    """Flat (no-subfolder) template: output_dir is empty string for all items."""
    db = FakeSession()
    _seed(db)
    db.rows["transcode_presets"] = [
        TranscodePreset(
            id=_TPR_ID_2,
            name="Movie 1080p",
            media_type=MediaType.MOVIE,
            is_builtin=True,
            tool=TranscodeTool.HANDBRAKE,
            container=ContainerFormat.MKV,
            encoder="preset",
        )
    ]
    db.rows["sessions"] = [
        Session(
            id=_SES_ID_3,
            name="Flat",
            media_type=MediaType.MOVIE,
            is_builtin=False,
            rip_preset_id="rpr_x",
            transcode_preset_id=_TPR_ID_2,
            output_path_template="{title} ({year}).{ext}",
        )
    ]
    db.rows["jobs"] = [
        Job(
            id=_JOB_ID_4,
            drive_id="drv_x",
            disc_type=DiscType.DVD,
            status=JobStatus.IDENTIFIED,
            title="Iron Man",
            year=2008,
            metadata_json={},
            pending_session_id=_SES_ID_3,
        )
    ]
    db.rows["tracks"] = [
        Track(
            id=_TRK_ID_3,
            job_id=_JOB_ID_4,
            kind=TrackKind.VIDEO_TITLE,
            index=1,
            source_ref="1",
        ),
    ]
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.get(f"/api/jobs/{_JOB_ID_4}/naming-preview", headers=_auth(token))
    body = r.json()
    assert r.status_code == 200, r.text
    assert body["job_output_dir"] == ""
    assert body["items"][0]["output_dir"] == ""
    assert body["items"][0]["output_name"] == body["items"][0]["output_path"]


def test_preview_falls_back_to_drive_default_session(signing_key: bytes) -> None:
    """No pending_session_id: the preview must resolve the drive's default
    session when Config.auto_transcode_on_idle is on — the same resolution
    the real apply path (auto_session.maybe_auto_apply_session) performs."""
    db = FakeSession()
    _seed(db)
    _seed_job(db)
    db.rows["jobs"][0].metadata_json = {}
    db.rows["drives"] = [Drive(id="drv_x", hostname="h", device_path="/dev/sr0", default_session_id=_SES_ID)]
    db.rows["config"] = [Config(id=1, auto_transcode_on_idle=True)]
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.get(f"/api/jobs/{_JOB_ID_1}/naming-preview", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["items"]


def test_preview_drive_default_session_ignores_auto_idle_flag(signing_key: bytes) -> None:
    """The flag gates unattended QUEUEING only. The drive
    default is still the routed session — it shapes the rip and is what an
    operator's Apply would use — so the preview must show it."""
    db = FakeSession()
    _seed(db)
    _seed_job(db)
    db.rows["jobs"][0].metadata_json = {}
    db.rows["drives"] = [Drive(id="drv_x", hostname="h", device_path="/dev/sr0", default_session_id=_SES_ID)]
    db.rows["config"] = [Config(id=1, auto_transcode_on_idle=False)]
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.get(f"/api/jobs/{_JOB_ID_1}/naming-preview", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["items"]


def test_preview_orders_items_by_track_index(signing_key: bytes) -> None:
    """Items must come back in track-index order (the apply path's order),
    not DB insertion order."""
    db = FakeSession()
    _seed(db)
    _seed_job(db)
    db.rows["tracks"] = [
        Track(id=_TRK_ID_2, job_id=_JOB_ID_1, kind=TrackKind.VIDEO_TITLE, index=2, source_ref="2"),
        Track(id=_TRK_ID_1, job_id=_JOB_ID_1, kind=TrackKind.VIDEO_TITLE, index=1, source_ref="1"),
    ]
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.get(f"/api/jobs/{_JOB_ID_1}/naming-preview", headers=_auth(token))
    assert r.status_code == 200, r.text
    numbers = [i["track_number"] for i in r.json()["items"]]
    assert numbers == [1, 2]


def test_naming_validate_ok(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    body = {"template": "{title} ({year}).{ext}", "media_type": "movie", "has_transcode_preset": True}
    with TestClient(app) as client:
        r = client.post("/api/naming/validate", json=body, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json() == {"valid": True}


def test_naming_validate_rejects_unknown_token(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    body = {"template": "{nope}.{ext}", "media_type": "movie", "has_transcode_preset": True}
    with TestClient(app) as client:
        r = client.post("/api/naming/validate", json=body, headers=_auth(token))
    assert r.status_code == 422
    assert "nope" in r.json()["detail"]


def test_naming_validate_requires_auth() -> None:
    """No Authorization header falls back to the guest account (read-only
    route, and /api/naming/validate is intentionally open to guests) — the
    request reaches route logic instead of 401'ing."""
    db = FakeSession()
    db.rows["users"] = [_guest_user()]
    app, _ = _make_app(secrets.token_bytes(32), db)
    with TestClient(app) as client:
        r = client.post("/api/naming/validate", json={"template": "x", "media_type": "movie"})
    assert r.status_code == 200


def test_naming_preview_uses_caller_variables(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    body = {
        "template": "{title} ({year}).{ext}",
        "media_type": "movie",
        "has_transcode_preset": True,
        "variables": {"title": "Blade Runner", "year": "1982", "ext": "mkv"},
    }
    with TestClient(app) as client:
        r = client.post("/api/naming/preview", json=body, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json() == {"rendered": "Blade Runner (1982).mkv"}


def test_naming_preview_falls_back_to_synthetic(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    body = {"template": "{title} ({year}).{ext}", "media_type": "movie", "has_transcode_preset": True}
    with TestClient(app) as client:
        r = client.post("/api/naming/preview", json=body, headers=_auth(token))
    assert r.status_code == 200, r.text
    # synthetic movie ctx: title="Iron Man", year="2008", ext="mkv"
    assert r.json() == {"rendered": "Iron Man (2008).mkv"}


def test_naming_preview_caller_variable_overrides_one_token(signing_key: bytes) -> None:
    # title comes from the caller; year is omitted, so it falls back to the
    # synthetic movie value (2008). Proves {**synthetic, **variables} merge order.
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    body = {
        "template": "{title} ({year})",
        "media_type": "movie",
        "has_transcode_preset": False,
        "variables": {"title": "Alien"},
    }
    with TestClient(app) as client:
        r = client.post("/api/naming/preview", json=body, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json() == {"rendered": "Alien (2008)"}


def test_naming_preview_rejects_unknown_token(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    body = {"template": "{nope}.{ext}", "media_type": "movie", "has_transcode_preset": True}
    with TestClient(app) as client:
        r = client.post("/api/naming/preview", json=body, headers=_auth(token))
    assert r.status_code == 422
    assert "nope" in r.json()["detail"]


def test_naming_preview_preset_gate_blocks_transcode_slug(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    body = {"template": "{title}-{transcode_slug}", "media_type": "movie", "has_transcode_preset": False}
    with TestClient(app) as client:
        r = client.post("/api/naming/preview", json=body, headers=_auth(token))
    assert r.status_code == 422
    assert "transcode_slug" in r.json()["detail"]


def test_naming_preview_ignores_unreferenced_variable(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    body = {
        "template": "{title}",
        "media_type": "movie",
        "has_transcode_preset": False,
        "variables": {"title": "Dune", "bogus": "ignored"},
    }
    with TestClient(app) as client:
        r = client.post("/api/naming/preview", json=body, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json() == {"rendered": "Dune"}


def test_naming_preview_requires_auth() -> None:
    """No Authorization header falls back to the guest account (read-only
    route, and /api/naming/preview is intentionally open to guests) — the
    request reaches route logic instead of 401'ing."""
    db = FakeSession()
    db.rows["users"] = [_guest_user()]
    app, _ = _make_app(secrets.token_bytes(32), db)
    with TestClient(app) as client:
        r = client.post("/api/naming/preview", json={"template": "x", "media_type": "movie"})
    assert r.status_code == 200


def test_naming_validate_rejects_empty_template(signing_key: bytes) -> None:
    """The save path enforces min_length=1 on templates; the validate
    endpoint must not bless an empty template the save will reject."""
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.post(
            "/api/naming/validate",
            json={"template": "", "media_type": "movie", "has_transcode_preset": True},
            headers=_auth(token),
        )
    assert r.status_code == 422


def test_naming_validate_default_matches_preview(signing_key: bytes) -> None:
    """has_transcode_preset defaults True, matching /api/sessions/preview —
    the same template must not validate differently between the two."""
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.post(
            "/api/naming/validate",
            json={"template": "{title} ({year})/{title}.{ext}", "media_type": "movie"},
            headers=_auth(token),
        )
    assert r.status_code == 200, r.text


def test_naming_preview_422_when_optional_tokens_empty_the_path(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    body = {
        "template": "{title}/{year?}",
        "media_type": "movie",
        "has_transcode_preset": True,
        "variables": {"title": "", "year": ""},
    }
    with TestClient(app) as client:
        r = client.post("/api/naming/preview", json=body, headers=_auth(token))
    assert r.status_code == 422, r.text
    assert "empty" in r.json()["detail"]


def test_validate_and_preview_take_a_scope(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    body = {"template": "{title}/Other/{extra_title}.{ext}", "media_type": "movie", "has_transcode_preset": True}
    with TestClient(app) as client:
        assert client.post("/api/naming/validate", json=body, headers=_auth(token)).status_code == 422
        assert (
            client.post("/api/naming/validate", json={**body, "scope": "extra"}, headers=_auth(token)).status_code
            == 200
        )
        preview = client.post("/api/naming/preview", json={**body, "scope": "extra"}, headers=_auth(token))
    assert preview.json()["rendered"] == "Iron Man/Other/Theatrical Trailer.mkv"


_PLEX_SUFFIXES = {
    "trailer": "-trailer",
    "featurette": "-featurette",
    "deleted_scene": "-deleted",
    "behind_the_scenes": "-behindthescenes",
    "interview": "-interview",
    "short": "-short",
    "extra": "-other",
}


def test_extras_presets_end_every_suffix_template_with_plex_s_ending(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        body = client.get("/api/naming/extras-presets", headers=_auth(token)).json()
    for media, parent in (("movie", "{title} ({year?})"), ("tv", "{show} ({year?})")):
        for role, suffix in _PLEX_SUFFIXES.items():
            assert (
                body[media]["transcode"]["suffix"][role]
                == f"{parent}/{{extra_title}} - {{transcode_slug}}{suffix}.{{ext}}"
            )
            assert body[media]["rip_only"]["suffix"][role] == f"{parent}/{{extra_title}}{suffix}.mkv"


def test_naming_validate_rejects_absolute_template(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    body = {"template": "/{title}.{ext}", "media_type": "movie", "has_transcode_preset": True}
    with TestClient(app) as client:
        r = client.post("/api/naming/validate", json=body, headers=_auth(token))
    assert r.status_code == 422
    assert "media root" in r.json()["detail"]


def test_naming_preview_rejects_variables_escaping_the_media_root(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    body = {
        "template": "{title}/{title}.{ext}",
        "media_type": "movie",
        "has_transcode_preset": True,
        "variables": {"title": "../../etc"},
    }
    with TestClient(app) as client:
        r = client.post("/api/naming/preview", json=body, headers=_auth(token))
    assert r.status_code == 422
    assert "media root" in r.json()["detail"]


def test_job_naming_preview_refuses_a_bonus_title_tidied_into_a_parent_segment(signing_key: bytes) -> None:
    """`..-{episode}` passes validation, but a bonus title (no episode) tidies it to `..`: the
    preview refuses it with a 422, as the apply path does, instead of showing a `../` path."""
    db = FakeSession()
    _seed(db)
    db.rows["transcode_presets"] = [
        TranscodePreset(
            id=_TPR_ID_2,
            name="TV 1080p",
            media_type=MediaType.TV,
            is_builtin=True,
            tool=TranscodeTool.HANDBRAKE,
            container=ContainerFormat.MKV,
            encoder="preset",
        )
    ]
    db.rows["sessions"] = [
        Session(
            id=_SES_ID_2,
            name="TV Plex",
            media_type=MediaType.TV,
            is_builtin=False,
            rip_preset_id="rpr_x",
            transcode_preset_id=_TPR_ID_2,
            output_path_template="..-{episode}/{show} - S{season}E{episode}.{ext}",
        )
    ]
    db.rows["jobs"] = [
        Job(
            id=_JOB_ID_3,
            drive_id="drv_x",
            disc_type=DiscType.BLURAY,
            status=JobStatus.IDENTIFIED,
            title="Show",
            season=1,
            pending_session_id=_SES_ID_2,
        )
    ]
    db.rows["tracks"] = [
        Track(
            id=_TRK_ID_3,
            job_id=_JOB_ID_3,
            kind=TrackKind.VIDEO_TITLE,
            index=1,
            source_ref="1",
            role=TrackRole.EXTRA,
        )
    ]
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.get(f"/api/jobs/{_JOB_ID_3}/naming-preview", headers=_auth(token))
    assert r.status_code == 422, r.text
    assert "media root" in r.json()["detail"]


def test_variables_for_extras_scope_add_extra_title_for_movies_and_tv_only(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        main = client.get("/api/naming/variables", headers=_auth(token)).json()["variables"]
        extra = client.get("/api/naming/variables", params={"scope": "extra"}, headers=_auth(token)).json()["variables"]
    assert "extra_title" not in {v["token"] for v in main["movie"]}
    assert set(extra) == {"movie", "tv"}
    assert "extra_title" in {v["token"] for v in extra["movie"]}
    assert "extra_title" in {v["token"] for v in extra["tv"]}


def test_extras_presets_serve_folders_and_suffix_for_both_variants(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.get("/api/naming/extras-presets", headers=_auth(token))
    assert r.status_code == 200, r.text
    body = r.json()
    roles = {"trailer", "featurette", "deleted_scene", "behind_the_scenes", "interview", "short", "extra"}
    assert set(body) == {"movie", "tv"}
    for media in ("movie", "tv"):
        for variant in ("transcode", "rip_only"):
            assert set(body[media][variant]["folders"]) == roles
            assert set(body[media][variant]["suffix"]) == roles
    movie, tv = body["movie"], body["tv"]
    assert movie["transcode"]["folders"]["trailer"] == (
        "{title} ({year?})/Trailers/{extra_title} - {transcode_slug}.{ext}"
    )
    assert movie["transcode"]["suffix"]["trailer"] == (
        "{title} ({year?})/{extra_title} - {transcode_slug}-trailer.{ext}"
    )
    assert movie["rip_only"]["suffix"]["deleted_scene"] == "{title} ({year?})/{extra_title}-deleted.mkv"
    # A show's extras sit in the show folder, not in a season.
    assert tv["transcode"]["folders"]["featurette"] == (
        "{show} ({year?})/Featurettes/{extra_title} - {transcode_slug}.{ext}"
    )
    assert tv["transcode"]["suffix"]["featurette"] == (
        "{show} ({year?})/{extra_title} - {transcode_slug}-featurette.{ext}"
    )
    assert tv["rip_only"]["folders"]["extra"] == "{show} ({year?})/Other/{extra_title}.mkv"
