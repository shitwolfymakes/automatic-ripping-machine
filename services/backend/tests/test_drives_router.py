"""Drives router: GET list + PATCH default_session_id / display_name."""

from __future__ import annotations

import secrets
from datetime import datetime, timedelta, timezone


import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from arm_backend.db import get_session
from arm_backend.jwt_utils import issue_access_token
from arm_backend.routers import drives as drives_router
from arm_common import (
    ContainerFormat,
    DiscType,
    Drive,
    DriveKind,
    DriveLifecycle,
    DriveMode,
    DriveSourceKind,
    DriveStatus,
    IdentificationMode,
    Job,
    JobStatus,
    MediaType,
    OutputMode,
    RipMethod,
    RipPreset,
    Session,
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
    db.rows["drives"] = [
        Drive(
            id="drv_x",
            hostname="ripper-host",
            device_path="/dev/sr0",
            display_name=None,
            status=DriveStatus.ONLINE,
            default_session_id=None,
        )
    ]
    db.rows["rip_presets"] = [
        RipPreset(
            id="rpr_movie",
            name="Movie main",
            media_type=MediaType.MOVIE,
            is_builtin=True,
            track_selection=TrackSelection.MAIN_FEATURE,
            identification_mode=IdentificationMode.REQUIRED,
            output_mode=OutputMode.TRACKS,
        )
    ]
    db.rows["transcode_presets"] = [
        TranscodePreset(
            id="tpr_plex",
            name="Plex 1080p H.265",
            media_type=MediaType.MOVIE,
            is_builtin=True,
            tool=TranscodeTool.HANDBRAKE,
            container=ContainerFormat.MKV,
            encoder="preset",
        )
    ]
    db.rows["sessions"] = [
        Session(
            id="ses_x",
            name="My Plex",
            media_type=MediaType.MOVIE,
            is_builtin=False,
            rip_preset_id="rpr_movie",
            transcode_preset_id="tpr_plex",
            output_path_template="{title} ({year})/{title}.mkv",
        )
    ]


def _make_app(signing_key: bytes, db: FakeSession) -> tuple[FastAPI, str]:
    app = FastAPI()
    app.state.signing_key = signing_key
    app.include_router(drives_router.router)

    async def _override_session() -> FakeSession:
        return db

    app.dependency_overrides[get_session] = _override_session
    token, _ = issue_access_token("usr_admin", "admin", signing_key)
    return app, token


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _drive(
    *,
    id: str = "drv_v",
    kind: DriveKind = DriveKind.OPTICAL,
    lifecycle: DriveLifecycle = DriveLifecycle.DETECTED,
    source_kind: DriveSourceKind | None = None,
    source_path: str | None = None,
    hostname: str = "scan-drv_v",
    device_path: str = "/dev/sr0",
    present: bool = True,
) -> Drive:
    return Drive(
        id=id,
        hostname=hostname,
        device_path=device_path,
        status=DriveStatus.ONLINE,
        lifecycle=lifecycle,
        kind=kind,
        source_kind=source_kind,
        source_path=source_path,
        present=present,
    )


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("post", "/api/drives/{id}/enroll"),
        ("post", "/api/drives/{id}/ignore"),
        ("post", "/api/drives/{id}/unignore"),
        ("post", "/api/drives/{id}/unenroll"),
        ("patch", "/api/drives/{id}"),
        ("delete", "/api/drives/{id}"),
    ],
)
def test_virtual_drive_refused_by_optical_endpoints(signing_key: bytes, method: str, path: str) -> None:
    db = FakeSession()
    db.rows["users"] = [User(id="usr_admin", username="admin", password_hash="x", password_must_change=False)]
    drive = _drive(
        id="drv_iso",
        kind=DriveKind.VIRTUAL,
        lifecycle=DriveLifecycle.ENROLLED,
        source_kind=DriveSourceKind.ISO,
        source_path="Movies/x.iso",
        hostname="iso-abc",
        device_path="/source/x.iso",
    )
    db.rows["drives"] = [drive]
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        kwargs: dict[str, object] = {"headers": _auth(token)}
        if method == "patch":
            kwargs["json"] = {}
        r = getattr(client, method)(path.format(id=drive.id), **kwargs)
    assert r.status_code == 409, r.text
    assert "ISO rip drive" in r.json()["detail"]


def test_list_hides_retired_unless_asked(signing_key: bytes) -> None:
    db = FakeSession()
    db.rows["users"] = [User(id="usr_admin", username="admin", password_hash="x", password_must_change=False)]
    live = _drive(
        id="drv_live",
        kind=DriveKind.VIRTUAL,
        lifecycle=DriveLifecycle.ENROLLED,
        source_kind=DriveSourceKind.ISO,
        source_path="a.iso",
        hostname="iso-a",
        device_path="/source/a.iso",
    )
    gone = _drive(
        id="drv_gone",
        kind=DriveKind.VIRTUAL,
        lifecycle=DriveLifecycle.RETIRED,
        source_kind=DriveSourceKind.ISO,
        source_path="b.iso",
        hostname="iso-b",
        device_path="/source/b.iso",
    )
    db.rows["drives"] = [live, gone]
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        ids = {d["id"] for d in client.get("/api/drives", headers=_auth(token)).json()}
        assert ids == {live.id}
        ids = {d["id"] for d in client.get("/api/drives?include_retired=true", headers=_auth(token)).json()}
        assert ids == {live.id, gone.id}


def test_patch_display_name_only(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.patch(
            "/api/drives/drv_x",
            json={"display_name": "Living-room ripper"},
            headers=_auth(token),
        )
    assert r.status_code == 200, r.text
    assert r.json()["display_name"] == "Living-room ripper"
    assert r.json()["default_session_id"] is None


def test_patch_default_session_id_to_valid(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.patch(
            "/api/drives/drv_x",
            json={"default_session_id": "ses_x"},
            headers=_auth(token),
        )
    assert r.status_code == 200, r.text
    assert r.json()["default_session_id"] == "ses_x"


def test_patch_default_session_id_to_null_clears(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    db.rows["drives"][0].default_session_id = "ses_x"
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.patch(
            "/api/drives/drv_x",
            json={"default_session_id": None},
            headers=_auth(token),
        )
    assert r.status_code == 200, r.text
    assert r.json()["default_session_id"] is None


def test_patch_default_session_id_to_unknown_returns_400(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.patch(
            "/api/drives/drv_x",
            json={"default_session_id": "ses_does_not_exist"},
            headers=_auth(token),
        )
    assert r.status_code == 400


def test_patch_unknown_drive_returns_404(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.patch(
            "/api/drives/drv_missing",
            json={"display_name": "x"},
            headers=_auth(token),
        )
    assert r.status_code == 404


def test_patch_unauthenticated_denied_as_guest(signing_key: bytes) -> None:
    """No Authorization header falls back to the guest account; PATCH is a
    write route, so guest gets 403, not 401."""
    db = FakeSession()
    _seed(db)
    app, _token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.patch("/api/drives/drv_x", json={"display_name": "x"})
    assert r.status_code == 403
    assert r.json()["detail"] == "read-only role: write access required"


def test_delete_drive_ok(signing_key: bytes) -> None:
    db = FakeSession()
    db.rows["users"] = [User(id="usr_admin", username="admin", password_hash="x", password_must_change=False)]
    db.rows.setdefault("drives", []).append(
        Drive(id="drv_1", device_path="/dev/sr0", hostname="h1", lifecycle=DriveLifecycle.DETECTED)
    )
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.delete("/api/drives/drv_1", headers=_auth(token))
    assert r.status_code == 204
    assert db.rows["drives"] == []


def test_delete_drive_404(signing_key: bytes) -> None:
    db = FakeSession()
    db.rows["users"] = [User(id="usr_admin", username="admin", password_hash="x", password_must_change=False)]
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.delete("/api/drives/drv_x", headers=_auth(token))
    assert r.status_code == 404


def test_delete_drive_with_active_job_409(signing_key: bytes) -> None:
    db = FakeSession()
    db.rows["users"] = [User(id="usr_admin", username="admin", password_hash="x", password_must_change=False)]
    db.rows.setdefault("drives", []).append(
        Drive(id="drv_1", device_path="/dev/sr0", hostname="h1", lifecycle=DriveLifecycle.DETECTED)
    )
    db.rows.setdefault("jobs", []).append(
        Job(id="job_1", drive_id="drv_1", status=JobStatus.RIPPING, disc_type=DiscType.DVD)
    )
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.delete("/api/drives/drv_1", headers=_auth(token))
    assert r.status_code == 409
    assert db.rows["drives"]  # not deleted


def test_delete_drive_with_non_ripping_job_succeeds(signing_key: bytes) -> None:
    """A RIPPED (terminal) job on the drive must NOT block deletion — only
    RIPPING does. On real Postgres this relies on jobs.drive_id being
    `ON DELETE SET NULL` (migration 0016_2_jobs_drive_serial); the previous
    `RESTRICT` FK would raise IntegrityError here, invisible to FakeSession
    since it doesn't model FKs. Job.drive_serial (snapshotted at identify
    time) keeps a permanent record of the physical drive independent of the
    drives row, so the job's history isn't lost either way."""
    db = FakeSession()
    db.rows.setdefault("users", []).append(
        User(id="usr_admin", username="admin", password_hash="x", password_must_change=False)
    )
    db.rows.setdefault("drives", []).append(
        Drive(
            id="drv_1",
            device_path="/dev/sr0",
            hostname="h1",
            serial="SN1",
            lifecycle=DriveLifecycle.DETECTED,
        )
    )
    db.rows.setdefault("jobs", []).append(
        Job(id="job_1", drive_id="drv_1", drive_serial="SN1", status=JobStatus.RIPPED, disc_type=DiscType.DVD)
    )
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.delete("/api/drives/drv_1", headers=_auth(token))
    assert r.status_code == 204, r.text
    assert db.rows["drives"] == []
    # job history untouched by the drive delete
    assert db.rows["jobs"][0].id == "job_1"
    assert db.rows["jobs"][0].drive_serial == "SN1"


def _job(
    job_id: str, *, drive_id: str | None = "drv_x", status: JobStatus, title: str | None = "T", created: int = 0
) -> Job:
    return Job(
        id=job_id,
        drive_id=drive_id,
        disc_type=DiscType.DVD,
        status=status,
        title=title,
        created_at=datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=created),
    )


def test_list_returns_driveview_with_null_tuning(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get("/api/drives", headers=_auth(token))
    assert r.status_code == 200, r.text
    row = r.json()[0]
    for f in (
        "rip_speed",
        "drive_mode",
        "uhd_capable",
        "rip_method",
        "rip_end_on_completion_message",
        "prescan_timeout",
        "scan_idle_timeout_seconds",
    ):
        assert row[f] is None
    for gone in ("prescan_cache_mb", "prescan_retries", "disc_enum_timeout"):
        assert gone not in row, gone
    assert row["current_job"] is None
    assert "rip_params_json" not in row
    assert "last_seen_at" in row  # raw-Drive field preserved in the view (UI renders it)


def test_current_job_is_active_job(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    db.rows["jobs"] = [_job("job_a", status=JobStatus.RIPPING, title="Iron Man")]
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get("/api/drives", headers=_auth(token))
    row = next(d for d in r.json() if d["id"] == "drv_x")
    assert row["current_job"] == {"id": "job_a", "title": "Iron Man", "status": "ripping"}


def test_current_job_none_when_only_terminal(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    db.rows["jobs"] = [
        _job("job_done", status=JobStatus.RIPPED),
        _job("job_fail", status=JobStatus.FAILED),
    ]
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get("/api/drives", headers=_auth(token))
    row = next(d for d in r.json() if d["id"] == "drv_x")
    assert row["current_job"] is None


def test_current_job_none_when_ripped_awaiting_identify(signing_key: bytes) -> None:
    # RIPPED_AWAITING_IDENTIFY is terminal — rip done, drive idle, awaiting a
    # human identify. A drive carrying only this must show current_job=None.
    db = FakeSession()
    _seed(db)
    db.rows["jobs"] = [_job("job_awaiting", status=JobStatus.RIPPED_AWAITING_IDENTIFY)]
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get("/api/drives", headers=_auth(token))
    row = next(d for d in r.json() if d["id"] == "drv_x")
    assert row["current_job"] is None


def test_current_job_picks_most_recent_active(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    db.rows["jobs"] = [
        _job("job_old", status=JobStatus.IDENTIFIED, created=0),
        _job("job_new", status=JobStatus.RIPPING, created=100),
    ]
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get("/api/drives", headers=_auth(token))
    row = next(d for d in r.json() if d["id"] == "drv_x")
    assert row["current_job"]["id"] == "job_new"


def test_list_drives_ignores_jobs_whose_drive_was_deleted(signing_key: bytes) -> None:
    """A job's drive_id is SET NULL when its drive row is deleted (migration
    0016_2). list_drives groups jobs by drive_id in Python — a None
    drive_id must be skipped, not crash the grouping or attach to nothing."""
    db = FakeSession()
    _seed(db)
    db.rows["jobs"] = [_job("job_orphan", drive_id=None, status=JobStatus.RIPPING)]
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get("/api/drives", headers=_auth(token))
    assert r.status_code == 200, r.text
    row = next(d for d in r.json() if d["id"] == "drv_x")
    assert row["current_job"] is None


def test_current_job_grouped_per_drive_no_crossleak(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    db.rows["drives"].append(Drive(id="drv_y", hostname="host-2", device_path="/dev/sr1", status=DriveStatus.ONLINE))
    db.rows["jobs"] = [_job("job_x", drive_id="drv_x", status=JobStatus.RIPPING)]
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get("/api/drives", headers=_auth(token))
    by_id = {d["id"]: d for d in r.json()}
    assert by_id["drv_x"]["current_job"]["id"] == "job_x"
    assert by_id["drv_y"]["current_job"] is None


def test_patch_tuning_fields_persisted(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    body = {
        "rip_speed": 8,
        "drive_mode": "manual",
        "uhd_capable": True,
        "prescan_timeout": 30,
    }
    with TestClient(app) as c:
        r = c.patch("/api/drives/drv_x", json=body, headers=_auth(token))
    assert r.status_code == 200, r.text
    row = r.json()
    for k, v in body.items():
        assert row[k] == v
    assert db.rows["drives"][0].rip_speed == 8
    assert db.rows["drives"][0].drive_mode == DriveMode.MANUAL


@pytest.mark.parametrize("value", [29, 3601, 0])
def test_patch_refuses_a_scan_timeout_outside_30_to_3600(signing_key: bytes, value: int) -> None:
    """#325: the ripper now uses the drive's scan timeout, so it is held to the drive card's 30-3600 s."""
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.patch("/api/drives/drv_x", json={"prescan_timeout": value}, headers=_auth(token))
    assert r.status_code == 422
    assert db.rows["drives"][0].prescan_timeout is None


@pytest.mark.parametrize("value", [30, 3600])
def test_patch_accepts_a_scan_timeout_on_either_bound(signing_key: bytes, value: int) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.patch("/api/drives/drv_x", json={"prescan_timeout": value}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert db.rows["drives"][0].prescan_timeout == value


@pytest.mark.parametrize("value", [29, 3601, 0])
def test_patch_refuses_a_scan_idle_limit_outside_30_to_3600(signing_key: bytes, value: int) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.patch("/api/drives/drv_x", json={"scan_idle_timeout_seconds": value}, headers=_auth(token))
    assert r.status_code == 422
    assert db.rows["drives"][0].scan_idle_timeout_seconds is None


@pytest.mark.parametrize("value", [30, 1200])
def test_patch_accepts_a_scan_idle_limit_up_to_the_default_ceiling(signing_key: bytes, value: int) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.patch("/api/drives/drv_x", json={"scan_idle_timeout_seconds": value}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["scan_idle_timeout_seconds"] == value
    assert db.rows["drives"][0].scan_idle_timeout_seconds == value


def test_patch_refuses_a_scan_idle_limit_above_the_default_ceiling(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.patch("/api/drives/drv_x", json={"scan_idle_timeout_seconds": 1201}, headers=_auth(token))
    assert r.status_code == 422
    assert db.rows["drives"][0].scan_idle_timeout_seconds is None


def test_patch_refuses_a_scan_idle_limit_above_the_drives_own_ceiling(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    db.rows["drives"][0].prescan_timeout = 600
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.patch("/api/drives/drv_x", json={"scan_idle_timeout_seconds": 601}, headers=_auth(token))
        ok = c.patch("/api/drives/drv_x", json={"scan_idle_timeout_seconds": 600}, headers=_auth(token))
    assert r.status_code == 422
    assert ok.status_code == 200, ok.text
    assert db.rows["drives"][0].scan_idle_timeout_seconds == 600


def test_patch_accepts_an_idle_limit_and_a_ceiling_together(signing_key: bytes) -> None:
    """Both are judged as they will be stored, so a higher idle limit may arrive with its higher ceiling."""
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    body = {"prescan_timeout": 3000, "scan_idle_timeout_seconds": 2000}
    with TestClient(app) as c:
        r = c.patch("/api/drives/drv_x", json=body, headers=_auth(token))
    assert r.status_code == 200, r.text


def test_patch_refuses_lowering_the_ceiling_below_the_stored_idle_limit(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    db.rows["drives"][0].scan_idle_timeout_seconds = 300
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.patch("/api/drives/drv_x", json={"prescan_timeout": 200}, headers=_auth(token))
    assert r.status_code == 422
    assert db.rows["drives"][0].prescan_timeout is None


def test_patch_clears_a_scan_idle_limit_with_null(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    db.rows["drives"][0].scan_idle_timeout_seconds = 90
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.patch("/api/drives/drv_x", json={"scan_idle_timeout_seconds": None}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert db.rows["drives"][0].scan_idle_timeout_seconds is None


def test_patch_clears_a_scan_timeout_with_null(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    db.rows["drives"][0].prescan_timeout = 900
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.patch("/api/drives/drv_x", json={"prescan_timeout": None}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert db.rows["drives"][0].prescan_timeout is None


@pytest.mark.parametrize("field", ["prescan_cache_mb", "prescan_retries", "disc_enum_timeout"])
def test_patch_refuses_the_removed_prescan_fields(signing_key: bytes, field: str) -> None:
    """#325: nothing ever read these, so the API no longer takes them."""
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.patch("/api/drives/drv_x", json={field: 5}, headers=_auth(token))
    assert r.status_code == 422


def test_patch_rip_end_on_completion_message_sets_and_clears_the_override(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        on = c.patch("/api/drives/drv_x", json={"rip_end_on_completion_message": True}, headers=_auth(token))
        off = c.patch("/api/drives/drv_x", json={"rip_end_on_completion_message": False}, headers=_auth(token))
        cleared = c.patch("/api/drives/drv_x", json={"rip_end_on_completion_message": None}, headers=_auth(token))
    assert on.json()["rip_end_on_completion_message"] is True
    assert off.json()["rip_end_on_completion_message"] is False
    assert cleared.json()["rip_end_on_completion_message"] is None
    assert db.rows["drives"][0].rip_end_on_completion_message is None


def test_patch_without_rip_end_on_completion_message_leaves_the_override(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    db.rows["drives"][0].rip_end_on_completion_message = True
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.patch("/api/drives/drv_x", json={"rip_speed": 4}, headers=_auth(token))
    assert r.json()["rip_end_on_completion_message"] is True


def test_patch_invalid_rip_end_on_completion_message_422(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.patch("/api/drives/drv_x", json={"rip_end_on_completion_message": "sometimes"}, headers=_auth(token))
    assert r.status_code == 422


def test_patch_invalid_drive_mode_422(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.patch("/api/drives/drv_x", json={"drive_mode": "bogus"}, headers=_auth(token))
    assert r.status_code == 422


def test_patch_partial_leaves_others_untouched(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    db.rows["drives"][0].drive_mode = DriveMode.AUTO
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.patch("/api/drives/drv_x", json={"rip_speed": 4}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["rip_speed"] == 4
    assert r.json()["drive_mode"] == "auto"


def test_patch_explicit_null_clears_tuning(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    db.rows["drives"][0].rip_speed = 9
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.patch("/api/drives/drv_x", json={"rip_speed": None}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["rip_speed"] is None


def test_patch_unknown_tuning_field_422(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.patch("/api/drives/drv_x", json={"bogus_field": 1}, headers=_auth(token))
    assert r.status_code == 422


class _StubScanner:
    def __init__(self, summary) -> None:
        self.summary = summary
        self.calls = 0
        self.prune_now: bool | None = None

    async def scan_once(self, session, *, prune_now: bool = False):
        self.calls += 1
        self.prune_now = prune_now
        return self.summary


class _PruneUnavailableStubScanner:
    """scan_once raises PruneUnavailable when prune_now, as the real
    DriveScanner does on a degraded host enumeration."""

    async def scan_once(self, session, *, prune_now: bool = False):
        if prune_now:
            from arm_backend.drive_scanner import PruneUnavailable

            raise PruneUnavailable("x")
        raise AssertionError("not exercised by this test")


def test_rescan_runs_the_scanner_and_reports_counts(signing_key: bytes) -> None:
    from arm_backend.drive_scanner import ScanSummary

    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    scanner = _StubScanner(ScanSummary(detected=2, ignored=1, enrolled=1, absent=1, pruned=0))
    app.state.drive_scanner = scanner
    with TestClient(app) as client:
        r = client.post("/api/drives/rescan", headers=_auth(token))
    assert r.status_code == 200
    body = r.json()
    assert scanner.calls == 1
    assert (body["detected"], body["ignored"], body["enrolled"], body["absent"], body["pruned"]) == (2, 1, 1, 1, 0)
    assert "online" in body and "stale" in body


def test_rescan_stale_counts_only_enrolled_drives(signing_key: bytes) -> None:
    from datetime import datetime, timezone

    from arm_backend.drive_scanner import ScanSummary

    db = FakeSession()
    _seed(db)
    fresh = _drive(id="drv_up", lifecycle=DriveLifecycle.ENROLLED)
    fresh.media_status_at = datetime.now(timezone.utc)
    db.rows["drives"] = [
        fresh,
        _drive(id="drv_old", lifecycle=DriveLifecycle.ENROLLED),
        _drive(id="drv_new", lifecycle=DriveLifecycle.DETECTED),
        _drive(id="drv_off", lifecycle=DriveLifecycle.IGNORED),
    ]
    app, token = _make_app(signing_key, db)
    app.state.drive_scanner = _StubScanner(ScanSummary(detected=1, ignored=1, enrolled=2, absent=0, pruned=0))
    with TestClient(app) as client:
        body = client.post("/api/drives/rescan", headers=_auth(token)).json()
    assert (body["online"], body["stale"]) == (1, 1)


def test_rescan_without_scanner_is_503(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.post("/api/drives/rescan", headers=_auth(token))
    assert r.status_code == 503


def test_rescan_force_prunes_now_for_admins(signing_key: bytes) -> None:
    from arm_backend.drive_scanner import ScanSummary

    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    stub = _StubScanner(ScanSummary(detected=0, ignored=0, enrolled=1, absent=0, pruned=2))
    app.state.drive_scanner = stub
    with TestClient(app) as client:
        r = client.post("/api/drives/rescan?force=true", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["pruned"] == 2
    assert stub.prune_now is True


def test_rescan_without_force_keeps_the_window(signing_key: bytes) -> None:
    from arm_backend.drive_scanner import ScanSummary

    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    stub = _StubScanner(ScanSummary(detected=0, ignored=0, enrolled=0, absent=0, pruned=0))
    app.state.drive_scanner = stub
    with TestClient(app) as client:
        r = client.post("/api/drives/rescan", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert stub.prune_now is False


def test_rescan_force_prune_unavailable_is_409(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    app.state.drive_scanner = _PruneUnavailableStubScanner()
    with TestClient(app) as client:
        r = client.post("/api/drives/rescan?force=true", headers=_auth(token))
    assert r.status_code == 409
    assert "cannot remove missing drives: x" in r.json()["detail"]


def test_rescan_force_is_403_for_a_read_only_role(signing_key: bytes) -> None:
    from arm_backend.drive_scanner import ScanSummary

    db = FakeSession()
    _seed(db)
    app, _token = _make_app(signing_key, db)
    stub = _StubScanner(ScanSummary(detected=0, ignored=0, enrolled=0, absent=0, pruned=0))
    app.state.drive_scanner = stub
    guest_token, _ = issue_access_token("usr_guest", "guest", signing_key)
    with TestClient(app) as client:
        r = client.post("/api/drives/rescan?force=true", headers=_auth(guest_token))
    assert r.status_code == 403
    assert "write access" in r.json()["detail"]
    assert stub.calls == 0


def test_current_job_handles_none_created_at(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    # One active job with created_at=None (fresh row, unstamped) + one with a
    # real timestamp. The None-created_at job must sort to the epoch-min
    # sentinel (not crash), so the timestamped job wins.
    db.rows["jobs"] = [
        Job(
            id="job_none",
            drive_id="drv_x",
            disc_type=DiscType.DVD,
            status=JobStatus.RIPPING,
            title="no-ts",
            created_at=None,
        ),
        _job("job_ts", status=JobStatus.IDENTIFIED, title="has-ts", created=50),
    ]
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get("/api/drives", headers=_auth(token))
    assert r.status_code == 200, r.text
    row = next(d for d in r.json() if d["id"] == "drv_x")
    assert row["current_job"]["id"] == "job_ts"  # real timestamp beats the None-sentinel


def test_patch_drive_mode_null_returns_to_global_default(signing_key: bytes) -> None:
    """drive_mode NULL means "follow the global auto-rip default";
    an explicit null must clear an override, not be ignored."""
    db = FakeSession()
    _seed(db)
    db.rows["drives"][0].drive_mode = DriveMode.MANUAL
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.patch("/api/drives/drv_x", json={"drive_mode": None}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["drive_mode"] is None
    assert db.rows["drives"][0].drive_mode is None


@pytest.mark.parametrize(
    ("by_id", "expected"),
    [
        ("usb-HL-DT-ST_BD-RE_WH16NS60_KLAM6E92143-0:0", "usb"),
        ("ata-ASUS_DRW-24B1ST_K8D0CL123456", "sata"),
        ("scsi-SATA_something", "other"),
        (None, None),
    ],
)
def test_drive_view_connection_from_by_id_prefix(by_id: str | None, expected: str | None) -> None:
    """The setup drive card's USB / SATA chip: derived, not stored."""
    from arm_backend.routers import drives as drives_router

    d = Drive(id="drv_1", hostname="h", device_path="/dev/sr0", status=DriveStatus.ONLINE, by_id_name=by_id)
    assert drives_router._to_view(d, []).connection == expected


def test_patch_rip_method_sets_and_clears_the_override(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        per_title = c.patch("/api/drives/drv_x", json={"rip_method": "per_title"}, headers=_auth(token))
        cleared = c.patch("/api/drives/drv_x", json={"rip_method": None}, headers=_auth(token))
    assert per_title.json()["rip_method"] == "per_title"
    assert cleared.json()["rip_method"] is None
    assert db.rows["drives"][0].rip_method is None


def test_patch_without_rip_method_leaves_the_override(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    db.rows["drives"][0].rip_method = RipMethod.MKV_ALL
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.patch("/api/drives/drv_x", json={"rip_speed": 4}, headers=_auth(token))
    assert r.json()["rip_method"] == "mkv_all"


def test_patch_invalid_rip_method_422(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.patch("/api/drives/drv_x", json={"rip_method": "sometimes"}, headers=_auth(token))
    assert r.status_code == 422
