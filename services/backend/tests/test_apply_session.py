"""End-to-end tests for `POST /api/jobs/{id}/transcode` (apply-session)."""

from __future__ import annotations

import secrets
from datetime import UTC, datetime
from pathlib import Path


import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError

from arm_backend.db import get_session
from arm_backend.jwt_utils import issue_access_token
from arm_backend.path_template import DEFAULT_EXTRAS_TEMPLATES
from arm_backend.routers import jobs as jobs_router
from arm_common import (
    Config,
    ContainerFormat,
    DiscType,
    Gpu,
    GpuVendor,
    Job,
    JobStatus,
    MediaType,
    OutputMode,
    RipPreset,
    Session,
    SessionApplication,
    SessionApplicationStatus,
    Track,
    TrackKind,
    TrackRole,
    TrackSelection,
    TrackStatus,
    TranscodePreset,
    TranscodeTask,
    TranscodeTaskStatus,
    TranscodeTool,
    User,
)

from arm_common.enums import TenBitBehaviour
from tests._fakes import FakeSession


@pytest.fixture
def signing_key() -> bytes:
    return secrets.token_bytes(32)


def _seed(db: FakeSession, *, job_status: JobStatus = JobStatus.RIPPED) -> None:
    db.rows["users"] = [User(id="usr_admin", username="admin", password_hash="x", password_must_change=False)]
    db.rows["jobs"] = [
        Job(
            id="job_01JZXR7K3M5Q8N4VWA00000001",
            drive_id="drv_x",
            disc_type=DiscType.DVD,
            title="Iron Man",
            year=2008,
            status=job_status,
            metadata_json={},
        )
    ]
    db.rows["rip_presets"] = [
        RipPreset(
            id="rpr_x",
            name="Movie main",
            media_type=MediaType.MOVIE,
            is_builtin=True,
            track_selection=TrackSelection.MAIN_FEATURE,
            output_mode=OutputMode.TRACKS,
        )
    ]
    db.rows["transcode_presets"] = [
        TranscodePreset(
            id="tpr_x",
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
            rip_preset_id="rpr_x",
            transcode_preset_id="tpr_x",
            output_path_template="{title} ({year})/{title} - {transcode_slug}.{ext}",
        )
    ]
    db.rows["tracks"] = [
        Track(
            id="trk_1",
            job_id="job_01JZXR7K3M5Q8N4VWA00000001",
            kind=TrackKind.VIDEO_TITLE,
            index=1,
            source_ref="1",
            expected_duration_seconds=8000,
            status=TrackStatus.DONE,
        )
    ]
    db.rows["transcode_tasks"] = []
    db.rows["session_applications"] = []
    db.rows["drives"] = []


def _seed_config(db: FakeSession, *, transcode_enabled: bool | None) -> None:
    db.rows["config"] = [Config(id=1, transcode_enabled=transcode_enabled)]


class _CapturingHub:
    """Minimal hub stand-in that records emit calls for assertions."""

    def __init__(self) -> None:
        self.events: list[dict[str, object]] = []

    async def emit(
        self,
        topic: str,
        event_type: str,
        payload: dict[str, object],
        *,
        persist: bool = True,
        job_id: str | None = None,
        track_id: str | None = None,
        session: object = None,
    ) -> None:
        self.events.append({"topic": topic, "event_type": event_type, "payload": payload})


def _make_app(
    signing_key: bytes,
    db: FakeSession,
    tmp_media_root: Path,
    *,
    hub: object | None = None,
) -> tuple[FastAPI, str]:
    from arm_backend import config as bcfg

    bcfg.settings.MEDIA_ROOT = str(tmp_media_root)

    app = FastAPI()
    app.state.signing_key = signing_key
    app.state.ws_hub = hub
    app.include_router(jobs_router.router)

    async def _override_session() -> FakeSession:
        return db

    app.dependency_overrides[get_session] = _override_session
    token, _ = issue_access_token("usr_admin", "admin", signing_key)
    return app, token


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_apply_happy_path_creates_application_and_tasks(signing_key: bytes, tmp_path: Path) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db, tmp_path)
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/transcode",
            json={"session_id": "ses_x"},
            headers=_auth(token),
        )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["idempotent"] is False
    assert body["session_application"]["status"] == "queued"
    assert len(body["tasks"]) == 1
    assert body["tasks"][0]["output_path"] == "Iron Man (2008)/Iron Man - plex-1080p-h-265.mkv"
    assert body["tasks"][0]["status"] == "queued"
    assert body["collisions"] == []


def test_manual_reapply_with_existing_done_returns_collisions_for_overwrite_prompt(
    signing_key: bytes, tmp_path: Path
) -> None:
    """Manual apply is non-idempotent: re-clicking Apply on a job whose
    previous application is DONE surfaces a collision (the existing DB row
    at the same output_path), so the UI can show the overwrite confirm
    dialog. The user can then post `overwrite=true` to redo the work
    (separate test below)."""
    db = FakeSession()
    _seed(db)
    db.rows["session_applications"] = [
        SessionApplication(
            id="sap_existing",
            session_id="ses_x",
            job_id="job_01JZXR7K3M5Q8N4VWA00000001",
            status=SessionApplicationStatus.DONE,
            overwrite=False,
        )
    ]
    db.rows["transcode_tasks"] = [
        TranscodeTask(
            id="txt_existing",
            session_application_id="sap_existing",
            source_track_id="trk_1",
            status=TranscodeTaskStatus.DONE,
            output_path="Iron Man (2008)/Iron Man - plex-1080p-h-265.mkv",
            attempts=1,
            progress_pct=100,
        )
    ]
    app, token = _make_app(signing_key, db, tmp_path)
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/transcode",
            json={"session_id": "ses_x"},
            headers=_auth(token),
        )
    assert r.status_code == 409
    detail = r.json()["detail"]
    assert detail["collisions"][0]["existing_task_id"] == "txt_existing"
    assert detail["collisions"][0]["reason"] == "existing_task"


def test_manual_reapply_with_overwrite_evicts_done_tasks_and_creates_new(signing_key: bytes, tmp_path: Path) -> None:
    """`overwrite=true` on a manual re-apply should delete the colliding
    DONE/QUEUED/FAILED tasks (they're history at this point) and create
    a fresh application + tasks. The empty session_application left
    behind also gets cleaned up so the JobDetail page doesn't accumulate
    husk rows."""
    db = FakeSession()
    _seed(db)
    db.rows["session_applications"] = [
        SessionApplication(
            id="sap_existing",
            session_id="ses_x",
            job_id="job_01JZXR7K3M5Q8N4VWA00000001",
            status=SessionApplicationStatus.DONE,
            overwrite=False,
        )
    ]
    db.rows["transcode_tasks"] = [
        TranscodeTask(
            id="txt_existing",
            session_application_id="sap_existing",
            source_track_id="trk_1",
            status=TranscodeTaskStatus.DONE,
            output_path="Iron Man (2008)/Iron Man - plex-1080p-h-265.mkv",
            attempts=1,
            progress_pct=100,
        )
    ]
    app, token = _make_app(signing_key, db, tmp_path)
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/transcode",
            json={"session_id": "ses_x", "overwrite": True},
            headers=_auth(token),
        )
    assert r.status_code == 200
    body = r.json()
    assert body["idempotent"] is False
    # The new application is freshly created, not "sap_existing".
    new_app_id = body["session_application"]["id"]
    assert new_app_id != "sap_existing"
    # Old task was deleted; only the new task remains at this path.
    paths = [t.output_path for t in db.rows["transcode_tasks"]]
    assert paths == ["Iron Man (2008)/Iron Man - plex-1080p-h-265.mkv"]
    assert db.rows["transcode_tasks"][0].id != "txt_existing"
    # Husk session_application got cleaned up.
    assert all(a.id != "sap_existing" for a in db.rows["session_applications"])


def test_manual_reapply_overwrite_refused_when_in_progress(signing_key: bytes, tmp_path: Path) -> None:
    """Don't displace a transcoder that's actively writing — even with
    `overwrite=true`, an IN_PROGRESS collision on the *same* job's own prior
    application is a hard 409 telling the user to cancel the running task
    explicitly first (eviction is scoped to the applying job, but a
    same-job in-progress task is still refused, not silently skipped)."""
    db = FakeSession()
    _seed(db)
    db.rows["session_applications"] = [
        SessionApplication(
            id="sap_other",
            session_id="ses_x",
            job_id="job_01JZXR7K3M5Q8N4VWA00000001",
            status=SessionApplicationStatus.RUNNING,
            overwrite=False,
        )
    ]
    db.rows["transcode_tasks"] = [
        TranscodeTask(
            id="txt_running",
            session_application_id="sap_other",
            source_track_id="trk_other",
            status=TranscodeTaskStatus.IN_PROGRESS,
            output_path="Iron Man (2008)/Iron Man - plex-1080p-h-265.mkv",
            attempts=1,
            progress_pct=42,
            claimed_by="arm-transcode-running",
        )
    ]
    app, token = _make_app(signing_key, db, tmp_path)
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/transcode",
            json={"session_id": "ses_x", "overwrite": True},
            headers=_auth(token),
        )
    assert r.status_code == 409
    assert "in_progress" in r.json()["detail"].lower()


def test_manual_reapply_overwrite_cross_job_in_progress_is_reported_not_refused(
    signing_key: bytes, tmp_path: Path
) -> None:
    """A *different* job's IN_PROGRESS task at the same output_path is never
    reachable by this job's eviction at all — it surfaces as
    an ordinary cross-job `skipped_reason="collisions"` (409 collisions,
    not the in-progress-refusal 409), naming the owning job."""
    db = FakeSession()
    _seed(db)
    db.rows["session_applications"] = [
        SessionApplication(
            id="sap_other",
            session_id="ses_x",
            job_id="job_01JZXR7K3M5Q8N4VWA0000000J",
            status=SessionApplicationStatus.RUNNING,
            overwrite=False,
        )
    ]
    db.rows["transcode_tasks"] = [
        TranscodeTask(
            id="txt_running",
            session_application_id="sap_other",
            source_track_id="trk_other",
            status=TranscodeTaskStatus.IN_PROGRESS,
            output_path="Iron Man (2008)/Iron Man - plex-1080p-h-265.mkv",
            attempts=1,
            progress_pct=42,
            claimed_by="arm-transcode-running",
        )
    ]
    app, token = _make_app(signing_key, db, tmp_path)
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/transcode",
            json={"session_id": "ses_x", "overwrite": True},
            headers=_auth(token),
        )
    assert r.status_code == 409
    detail = r.json()["detail"]
    assert detail["message"] == "output_path collisions detected"
    assert detail["collisions"][0]["existing_job_id"] == "job_01JZXR7K3M5Q8N4VWA0000000J"
    # The other job's in-progress task is untouched.
    assert any(t.id == "txt_running" for t in db.rows["transcode_tasks"])


def test_apply_collision_409_lists_paths(signing_key: bytes, tmp_path: Path) -> None:
    db = FakeSession()
    _seed(db)
    db.rows["transcode_tasks"] = [
        TranscodeTask(
            id="txt_other",
            session_application_id="sap_other",
            source_track_id="trk_other",
            status=TranscodeTaskStatus.QUEUED,
            output_path="Iron Man (2008)/Iron Man - plex-1080p-h-265.mkv",
        )
    ]
    app, token = _make_app(signing_key, db, tmp_path)
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/transcode",
            json={"session_id": "ses_x"},
            headers=_auth(token),
        )
    assert r.status_code == 409
    detail = r.json()["detail"]
    assert detail["message"] == "output_path collisions detected"
    assert detail["collisions"][0]["existing_task_id"] == "txt_other"
    assert detail["collisions"][0]["reason"] == "existing_task"


def test_apply_overwrite_true_clears_collision(signing_key: bytes, tmp_path: Path) -> None:
    """overwrite=True clears a collision owned by THIS job (a prior
    session_application for job_01JZXR7K3M5Q8N4VWA00000001) — the
    same-job case licensed for eviction."""
    db = FakeSession()
    _seed(db)
    db.rows["session_applications"] = [
        SessionApplication(
            id="sap_other",
            session_id="ses_x",
            job_id="job_01JZXR7K3M5Q8N4VWA00000001",
            status=SessionApplicationStatus.DONE,
            overwrite=False,
        )
    ]
    db.rows["transcode_tasks"] = [
        TranscodeTask(
            id="txt_other",
            session_application_id="sap_other",
            source_track_id="trk_other",
            status=TranscodeTaskStatus.QUEUED,
            output_path="Iron Man (2008)/Iron Man - plex-1080p-h-265.mkv",
        )
    ]
    app, token = _make_app(signing_key, db, tmp_path)
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/transcode",
            json={"session_id": "ses_x", "overwrite": True},
            headers=_auth(token),
        )
    assert r.status_code == 200
    assert r.json()["session_application"]["overwrite"] is True


def test_apply_overwrite_true_unowned_task_still_409s(signing_key: bytes, tmp_path: Path) -> None:
    """`overwrite=True` must NOT clear a collision whose owning
    session_application is missing (existing_job_id can't be resolved) —
    an unowned task is treated as cross-job, always reported, never
    evicted, even under overwrite."""
    db = FakeSession()
    _seed(db)
    db.rows["transcode_tasks"] = [
        TranscodeTask(
            id="txt_other",
            session_application_id="sap_missing",  # no matching session_applications row
            source_track_id="trk_other",
            status=TranscodeTaskStatus.QUEUED,
            output_path="Iron Man (2008)/Iron Man - plex-1080p-h-265.mkv",
        )
    ]
    app, token = _make_app(signing_key, db, tmp_path)
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/transcode",
            json={"session_id": "ses_x", "overwrite": True},
            headers=_auth(token),
        )
    assert r.status_code == 409
    assert r.json()["detail"]["collisions"][0]["existing_task_id"] == "txt_other"


def test_apply_filesystem_collision_detected(signing_key: bytes, tmp_path: Path) -> None:
    db = FakeSession()
    _seed(db)
    target = tmp_path / "Iron Man (2008)"
    target.mkdir(parents=True)
    (target / "Iron Man - plex-1080p-h-265.mkv").write_text("pre-existing")
    app, token = _make_app(signing_key, db, tmp_path)
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/transcode",
            json={"session_id": "ses_x"},
            headers=_auth(token),
        )
    assert r.status_code == 409
    detail = r.json()["detail"]
    assert detail["collisions"][0]["on_filesystem"] is True
    assert detail["collisions"][0]["reason"] == "on_disk"


def test_apply_duplicate_in_request_collision_for_multi_track_no_track_token(
    signing_key: bytes, tmp_path: Path
) -> None:
    """Multi-track rip + template without `{track}` → all tracks resolve to same path.

    Surfaces as `reason="duplicate_in_request"` (not `on_disk`), so the dialog
    can tell the user to fix the template instead of pointing at a non-existent file.
    """
    db = FakeSession()
    _seed(db)
    db.rows["tracks"].append(
        Track(
            id="trk_2",
            job_id="job_01JZXR7K3M5Q8N4VWA00000001",
            kind=TrackKind.VIDEO_TITLE,
            index=2,
            source_ref="2",
            expected_duration_seconds=7000,
            status=TrackStatus.DONE,
        )
    )
    app, token = _make_app(signing_key, db, tmp_path)
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/transcode",
            json={"session_id": "ses_x"},
            headers=_auth(token),
        )
    assert r.status_code == 409
    detail = r.json()["detail"]
    assert len(detail["collisions"]) == 1
    c = detail["collisions"][0]
    assert c["reason"] == "duplicate_in_request"
    assert c["existing_task_id"] is None
    assert c["on_filesystem"] is False
    assert c["track_ids"] == ["trk_1", "trk_2"]
    assert c["cause"] == {
        "field": "template",
        "source": None,
        "value": "Iron Man - plex-1080p-h-265.mkv",
        "template_has_track_token": False,
        "cleared_example": None,
    }


def test_overwrite_does_not_license_two_tracks_writing_one_path(signing_key: bytes, tmp_path: Path) -> None:
    """Overwrite replaces earlier output; it cannot settle two new tracks sharing a path."""
    db = FakeSession()
    _seed(db)
    db.rows["tracks"].append(
        Track(
            id="trk_2",
            job_id="job_01JZXR7K3M5Q8N4VWA00000001",
            kind=TrackKind.VIDEO_TITLE,
            index=2,
            source_ref="2",
            expected_duration_seconds=7000,
            status=TrackStatus.DONE,
        )
    )
    app, token = _make_app(signing_key, db, tmp_path)
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/transcode",
            json={"session_id": "ses_x", "overwrite": True},
            headers=_auth(token),
        )
    assert r.status_code == 409
    assert [c["reason"] for c in r.json()["detail"]["collisions"]] == ["duplicate_in_request"]
    assert db.rows["transcode_tasks"] == []
    assert db.rows["session_applications"] == []


def test_overwrite_does_not_settle_a_shared_path_that_is_also_on_disk(signing_key: bytes, tmp_path: Path) -> None:
    """Two tracks share a path a file already sits on: overwrite would replace the file, but the tracks would still
    be written to it twice. The 409 reports the path as on disk, with both tracks and why they share it."""
    db = FakeSession()
    _seed(db)
    db.rows["tracks"].append(
        Track(
            id="trk_2",
            job_id="job_01JZXR7K3M5Q8N4VWA00000001",
            kind=TrackKind.VIDEO_TITLE,
            index=2,
            source_ref="2",
            expected_duration_seconds=7000,
            status=TrackStatus.DONE,
        )
    )
    target = tmp_path / "Iron Man (2008)"
    target.mkdir(parents=True)
    (target / "Iron Man - plex-1080p-h-265.mkv").write_text("pre-existing")
    app, token = _make_app(signing_key, db, tmp_path)
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/transcode",
            json={"session_id": "ses_x", "overwrite": True},
            headers=_auth(token),
        )
    assert r.status_code == 409
    (c,) = r.json()["detail"]["collisions"]
    assert (c["reason"], c["track_ids"]) == ("on_disk", ["trk_1", "trk_2"])
    assert c["cause"]["field"] == "template"
    assert db.rows["transcode_tasks"] == []


def test_apply_409_names_a_shared_filename_override_and_its_source(signing_key: bytes, tmp_path: Path) -> None:
    db = FakeSession()
    _seed(db)
    db.rows["sessions"][0].output_path_template = "{title} ({year})/{title} - T{track}.{ext}"
    first = db.rows["tracks"][0]
    first.custom_filename = "Iron Man Disc"
    first.identity_provenance = {"custom_filename": "manual"}
    db.rows["tracks"].append(
        Track(
            id="trk_2",
            job_id="job_01JZXR7K3M5Q8N4VWA00000001",
            kind=TrackKind.VIDEO_TITLE,
            index=2,
            source_ref="2",
            expected_duration_seconds=7000,
            status=TrackStatus.DONE,
            custom_filename="Iron Man Disc",
            identity_provenance={"custom_filename": "manual"},
        )
    )
    app, token = _make_app(signing_key, db, tmp_path)
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/transcode",
            json={"session_id": "ses_x"},
            headers=_auth(token),
        )
    assert r.status_code == 409
    (c,) = r.json()["detail"]["collisions"]
    assert c["output_path"] == "Iron Man (2008)/Iron Man Disc.mkv"
    assert c["track_ids"] == ["trk_1", "trk_2"]
    assert c["cause"] == {
        "field": "custom_filename",
        "source": "manual",
        "value": "Iron Man Disc",
        "template_has_track_token": True,
        "cleared_example": "Iron Man (2008)/Iron Man - T02.mkv",
    }


def test_apply_409_lists_the_track_on_a_path_already_on_disk(signing_key: bytes, tmp_path: Path) -> None:
    db = FakeSession()
    _seed(db)
    target = tmp_path / "Iron Man (2008)"
    target.mkdir(parents=True)
    (target / "Iron Man - plex-1080p-h-265.mkv").write_text("pre-existing")
    app, token = _make_app(signing_key, db, tmp_path)
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/transcode",
            json={"session_id": "ses_x"},
            headers=_auth(token),
        )
    (c,) = r.json()["detail"]["collisions"]
    assert c["track_ids"] == ["trk_1"]
    assert c["cause"] is None


def test_manual_apply_media_mismatch_is_422(signing_key: bytes, tmp_path: Path) -> None:
    """Applying a movie session to a job identified as music (or vice
    versa) is a client error, not a silent empty fan-out. The detail names
    both types so the operator can see the mismatch."""
    db = FakeSession()
    _seed(db)
    db.rows["jobs"][0].media_type = MediaType.MUSIC
    db.rows["sessions"][0].media_type = MediaType.MOVIE
    app, token = _make_app(signing_key, db, tmp_path)
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/transcode",
            json={"session_id": "ses_x"},
            headers=_auth(token),
        )
    assert r.status_code == 422
    detail = r.json()["detail"]
    assert "media" in detail
    assert "not compatible with" in detail
    assert "movie" in detail
    assert "music" in detail
    assert db.rows["transcode_tasks"] == []
    assert db.rows["session_applications"] == []


def test_manual_apply_video_session_to_an_unidentified_cd_is_422(signing_key: bytes, tmp_path: Path) -> None:
    """A CD MusicBrainz missed has no media_type, but it is
    music all the same; a movie session on it is a mismatch, not an empty
    fan-out."""
    db = FakeSession()
    _seed(db)
    db.rows["jobs"][0].media_type = None
    db.rows["jobs"][0].disc_type = DiscType.CD
    db.rows["sessions"][0].media_type = MediaType.MOVIE
    app, token = _make_app(signing_key, db, tmp_path)
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/transcode",
            json={"session_id": "ses_x"},
            headers=_auth(token),
        )
    assert r.status_code == 422, r.text
    assert r.json()["detail"] == "session media type movie is not compatible with job media type music"
    assert db.rows["session_applications"] == []


def test_manual_apply_media_mismatch_does_not_requery_router_side(
    signing_key: bytes, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The router must build the 422 detail from
    `outcome.error_detail` (computed once inside apply_session_internal at
    the media_mismatch guard site), not by re-SELECTing the Session and
    bare-asserting it's non-None — a concurrent delete (or `python -O`,
    which strips asserts) would turn that re-query path into a 500. Pin the
    structural change two ways: (1) jobs.py no longer imports
    `media_mismatch_detail` at all (asserted here directly against the
    module), and (2) `select` is never called from within the apply_session
    endpoint after apply_session_internal returns a media_mismatch outcome
    (the only pre-fix call site for the re-query)."""
    from arm_backend.routers import jobs as jobs_router_module

    assert not hasattr(jobs_router_module, "media_mismatch_detail"), (
        "jobs.py must not import media_mismatch_detail: the router reads outcome.error_detail instead"
    )

    real_select = jobs_router_module.select
    select_calls_after_mismatch: list[object] = []
    mismatch_reached = False

    def _tracking_select(*args: object, **kwargs: object) -> object:
        if mismatch_reached:
            select_calls_after_mismatch.append(args)
        return real_select(*args, **kwargs)

    db = FakeSession()
    _seed(db)
    db.rows["jobs"][0].media_type = MediaType.MUSIC
    db.rows["sessions"][0].media_type = MediaType.MOVIE
    app, token = _make_app(signing_key, db, tmp_path)

    real_apply_session_internal = jobs_router_module.apply_session_internal

    async def _wrapped_apply(*args: object, **kwargs: object) -> object:
        nonlocal mismatch_reached
        outcome = await real_apply_session_internal(*args, **kwargs)  # type: ignore[arg-type]
        mismatch_reached = outcome.skipped_reason == "media_mismatch"
        return outcome

    monkeypatch.setattr(jobs_router_module, "select", _tracking_select)
    monkeypatch.setattr(jobs_router_module, "apply_session_internal", _wrapped_apply)

    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/transcode",
            json={"session_id": "ses_x"},
            headers=_auth(token),
        )
    assert r.status_code == 422
    assert select_calls_after_mismatch == []
    detail = r.json()["detail"]
    assert "not compatible with" in detail
    assert "movie" in detail
    assert "music" in detail


def test_manual_apply_tv_session_on_movie_job_succeeds(signing_key: bytes, tmp_path: Path) -> None:
    """Movie and tv are the same track kind (VIDEO_TITLE) — a TV session
    manually applied to a job identified as a movie (or vice versa) must
    fan out, not 422 as a mismatch."""
    db = FakeSession()
    _seed(db)
    db.rows["jobs"][0].media_type = MediaType.MOVIE
    db.rows["sessions"][0].media_type = MediaType.TV
    app, token = _make_app(signing_key, db, tmp_path)
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/transcode",
            json={"session_id": "ses_x"},
            headers=_auth(token),
        )
    assert r.status_code == 200, r.text
    body = r.json()
    assert len(body["tasks"]) == 1
    assert body["collisions"] == []


def test_manual_apply_iso_session_on_movie_job_succeeds(signing_key: bytes, tmp_path: Path) -> None:
    """An iso session applied to a movie job must fan out — no
    identified job is ever `iso`, so an iso drive-default/route must still
    apply to a video disc's job or it dead-ends every rip."""
    db = FakeSession()
    _seed(db)
    db.rows["jobs"][0].media_type = MediaType.MOVIE
    db.rows["sessions"][0].media_type = MediaType.ISO
    app, token = _make_app(signing_key, db, tmp_path)
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/transcode",
            json={"session_id": "ses_x"},
            headers=_auth(token),
        )
    assert r.status_code == 200, r.text
    body = r.json()
    assert len(body["tasks"]) == 1
    assert body["collisions"] == []


def test_apply_to_unidentified_job_creates_waiting_identify(signing_key: bytes, tmp_path: Path) -> None:
    db = FakeSession()
    _seed(db, job_status=JobStatus.AWAITING_USER_ID)
    app, token = _make_app(signing_key, db, tmp_path)
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/transcode",
            json={"session_id": "ses_x"},
            headers=_auth(token),
        )
    assert r.status_code == 200
    body = r.json()
    assert body["session_application"]["status"] == "waiting_identify"
    assert body["tasks"] == []


def test_apply_rejects_job_in_bad_status(signing_key: bytes, tmp_path: Path) -> None:
    db = FakeSession()
    _seed(db, job_status=JobStatus.RIPPING)
    app, token = _make_app(signing_key, db, tmp_path)
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/transcode",
            json={"session_id": "ses_x"},
            headers=_auth(token),
        )
    assert r.status_code == 409


def test_apply_bad_status_409_survives_raw_string_status(signing_key: bytes, tmp_path: Path) -> None:
    """A forward-incompatible status (raw str from _StrEnumString) must
    yield the intended 409, not an AttributeError 500 from f-string `.value`."""
    db = FakeSession()
    _seed(db, job_status=JobStatus.RIPPING)
    object.__setattr__(db.rows["jobs"][0], "status", "some_future_status")
    app, token = _make_app(signing_key, db, tmp_path)
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/transcode",
            json={"session_id": "ses_x"},
            headers=_auth(token),
        )
    assert r.status_code == 409
    assert "some_future_status" in r.json()["detail"]


def test_apply_unknown_session_400(signing_key: bytes, tmp_path: Path) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db, tmp_path)
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/transcode",
            json={"session_id": "ses_does_not_exist"},
            headers=_auth(token),
        )
    assert r.status_code == 400


class _InsertRaceSession(FakeSession):
    """A commit with an insert pending loses a partial-unique race. A commit with
    nothing to insert (require_jwt ending its lookup's transaction) can't."""

    async def commit(self) -> None:
        if self.added:
            raise IntegrityError("stmt", {}, Exception("partial unique"))
        await super().commit()


def test_apply_integrity_race_returns_409(signing_key: bytes, tmp_path: Path) -> None:
    db = _InsertRaceSession()
    _seed(db)
    app, token = _make_app(signing_key, db, tmp_path)
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/transcode",
            json={"session_id": "ses_x"},
            headers=_auth(token),
        )
    assert r.status_code == 409
    assert "concurrent" in r.json()["detail"].lower()


def test_apply_emits_session_queued_with_manual_source(signing_key: bytes, tmp_path: Path) -> None:
    db = FakeSession()
    _seed(db)
    hub = _CapturingHub()
    app, token = _make_app(signing_key, db, tmp_path, hub=hub)
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/transcode",
            json={"session_id": "ses_x"},
            headers=_auth(token),
        )
    assert r.status_code == 200, r.text
    queued = [e for e in hub.events if e["event_type"] == "session.queued"]
    assert len(queued) == 1
    payload = queued[0]["payload"]
    assert payload["source"] == "manual"
    assert payload["job_id"] == "job_01JZXR7K3M5Q8N4VWA00000001"
    assert payload["task_count"] == 1


def test_apply_to_identified_unripped_job_parks_as_waiting_identify(signing_key: bytes, tmp_path: Path) -> None:
    """Apply between identify and rip-start: the job is `identified` but has no
    Track rows yet (the ripper persists them at rip-start). The application
    must park rather than fan out an empty `queued` application."""
    db = FakeSession()
    _seed(db, job_status=JobStatus.IDENTIFIED)
    db.rows["tracks"] = []
    app, token = _make_app(signing_key, db, tmp_path)
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/transcode",
            json={"session_id": "ses_x"},
            headers=_auth(token),
        )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["session_application"]["status"] == "waiting_identify"
    assert body["tasks"] == []
    assert len(db.rows["session_applications"]) == 1
    assert db.rows["session_applications"][0].status == SessionApplicationStatus.WAITING_IDENTIFY
    assert db.rows["transcode_tasks"] == []


def _as_review_tracks(db: FakeSession) -> None:
    """Make the seeded Track rows look like identify's hold_for_review rows:
    persisted from the scan (so the review card can list titles) but not
    ripped yet."""
    for track in db.rows["tracks"]:
        track.status = TrackStatus.QUEUED


def test_apply_to_held_review_disc_parks_as_waiting_identify(signing_key: bytes, tmp_path: Path) -> None:
    """A disc held at the review gate already has review Track rows (identify
    persists them under hold_for_review), but it has not been ripped. Apply
    parks the session (fanned out at rip-complete) instead of 409ing or
    queuing tasks against unripped titles."""
    db = FakeSession()
    _seed(db, job_status=JobStatus.AWAITING_REVIEW)
    _as_review_tracks(db)
    assert db.rows["tracks"], "review tracks must be present for this regression"
    app, token = _make_app(signing_key, db, tmp_path)
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/transcode",
            json={"session_id": "ses_x"},
            headers=_auth(token),
        )
    assert r.status_code == 200, r.text
    assert r.json()["session_application"]["status"] == "waiting_identify"
    assert db.rows["transcode_tasks"] == []
    assert db.rows["session_applications"][0].status == SessionApplicationStatus.WAITING_IDENTIFY


def test_apply_to_identified_job_with_tracks_parks_as_waiting_identify(signing_key: bytes, tmp_path: Path) -> None:
    """Rip state, not track presence, decides: an `identified` job that
    already has Track rows (review tracks from a hold that was released, or a
    rip that has not started) still parks until rip-complete."""
    db = FakeSession()
    _seed(db, job_status=JobStatus.IDENTIFIED)
    _as_review_tracks(db)
    app, token = _make_app(signing_key, db, tmp_path)
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/transcode",
            json={"session_id": "ses_x"},
            headers=_auth(token),
        )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["session_application"]["status"] == "waiting_identify"
    assert body["tasks"] == []
    assert db.rows["transcode_tasks"] == []


def test_apply_to_held_disc_without_year_parks_instead_of_422(signing_key: bytes, tmp_path: Path) -> None:
    """Pre-rip applies never resolve output paths: a held disc with review
    tracks but no year parks (the strict {year} is checked at drain time)
    rather than 422ing on a template it cannot fill yet."""
    db = FakeSession()
    _seed(db, job_status=JobStatus.AWAITING_REVIEW)
    _as_review_tracks(db)
    db.rows["jobs"][0].year = None
    app, token = _make_app(signing_key, db, tmp_path)
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/transcode",
            json={"session_id": "ses_x"},
            headers=_auth(token),
        )
    assert r.status_code == 200, r.text
    assert r.json()["session_application"]["status"] == "waiting_identify"
    assert db.rows["transcode_tasks"] == []


def test_apply_records_the_operator(signing_key: bytes, tmp_path: Path) -> None:
    """A manual apply stamps created_by_user_id with the caller, so
    the audit trail can say who queued a transcode (auto stays None)."""
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db, tmp_path)
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/transcode",
            json={"session_id": "ses_x"},
            headers=_auth(token),
        )
    assert r.status_code == 200, r.text
    assert db.rows["session_applications"][0].created_by_user_id == "usr_admin"


def test_apply_to_ripped_awaiting_identify_parks_as_waiting_identify(signing_key: bytes, tmp_path: Path) -> None:
    """A completed placeholder rip still has no identity; applying a
    session parks it exactly like the pre-rip unidentified case, and
    resolve's after-rip pass promotes it."""
    db = FakeSession()
    _seed(db, job_status=JobStatus.RIPPED_AWAITING_IDENTIFY)
    app, token = _make_app(signing_key, db, tmp_path)
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/transcode",
            json={"session_id": "ses_x"},
            headers=_auth(token),
        )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["session_application"]["status"] == "waiting_identify"
    assert body["tasks"] == []


def test_apply_ripped_with_all_tracks_excluded_parks_as_no_outputs_not_no_tracks(
    signing_key: bytes, tmp_path: Path
) -> None:
    """On a RIPPED job whose only track is excluded,
    Track rows DO exist but compute_outputs legitimately resolves zero
    paths. Before the fix, the park decision was keyed on `not resolved`
    (compute_outputs' result) rather than `not tracks`, so this case was
    indistinguishable from the genuine pre-rip "no tracks yet" case and
    reported skipped_reason=no_tracks -- a promise of a rip-complete
    fan-out that can never happen, because the rip is already done and the
    excluded track will never un-exclude itself. It must report the
    distinct, honest "no_outputs" reason instead, and the application must
    never be promoted to queued."""
    db = FakeSession()
    _seed(db, job_status=JobStatus.RIPPED)
    db.rows["tracks"][0].excluded = True
    app, token = _make_app(signing_key, db, tmp_path)
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/transcode",
            json={"session_id": "ses_x"},
            headers=_auth(token),
        )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["session_application"]["status"] == "waiting_identify"
    assert body["tasks"] == []
    assert db.rows["session_applications"][0].status == SessionApplicationStatus.WAITING_IDENTIFY
    assert db.rows["transcode_tasks"] == []

    # The drain must never promote this empty husk to queued: re-running the
    # fan-out (as rip-complete/resolve would) against the same tracks still
    # resolves zero outputs and must leave the application parked.
    import asyncio

    from arm_backend.session_drain import fan_out_waiting_identify_applications

    class _NoopHub:
        async def emit(self, *args: object, **kwargs: object) -> None:
            return None

    job = db.rows["jobs"][0]
    outcomes = asyncio.run(fan_out_waiting_identify_applications(db, job=job, hub=_NoopHub()))  # type: ignore[arg-type]
    assert len(outcomes) == 1
    assert outcomes[0].skipped_reason == "no_outputs"
    assert outcomes[0].application.status == SessionApplicationStatus.WAITING_IDENTIFY
    assert db.rows["session_applications"][0].status == SessionApplicationStatus.WAITING_IDENTIFY
    assert db.rows["transcode_tasks"] == []


def test_encode_apply_refused_when_disabled(signing_key: bytes, tmp_path: Path) -> None:
    """An encode-preset session (HANDBRAKE) is refused with a typed 422 when
    the operator has turned transcoding off; no application row is created."""
    db = FakeSession()
    _seed(db)
    _seed_config(db, transcode_enabled=False)
    app, token = _make_app(signing_key, db, tmp_path)
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/transcode",
            json={"session_id": "ses_x"},
            headers=_auth(token),
        )
    assert r.status_code == 422, r.text
    assert "transcoding is disabled" in r.json()["detail"]
    assert db.rows["session_applications"] == []


@pytest.mark.parametrize("job_status", [JobStatus.AWAITING_USER_ID, JobStatus.RIPPED_AWAITING_IDENTIFY])
def test_encode_apply_refused_when_disabled_even_for_identity_pending_job(
    signing_key: bytes, tmp_path: Path, job_status: JobStatus
) -> None:
    """Identity-pending jobs normally park an apply as WAITING_IDENTIFY; the
    transcode_enabled gate runs first, so an encode apply is still refused
    with the typed 422 instead of being accepted-and-parked."""
    db = FakeSession()
    _seed(db, job_status=job_status)
    _seed_config(db, transcode_enabled=False)
    app, token = _make_app(signing_key, db, tmp_path)
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/transcode",
            json={"session_id": "ses_x"},
            headers=_auth(token),
        )
    assert r.status_code == 422, r.text
    assert "transcoding is disabled" in r.json()["detail"]
    assert db.rows["session_applications"] == []


def test_passthrough_apply_flows_when_disabled(signing_key: bytes, tmp_path: Path) -> None:
    """A passthrough preset (TranscodeTool.NONE) is never gated by the toggle."""
    db = FakeSession()
    _seed(db)
    db.rows["transcode_presets"].append(
        TranscodePreset(
            id="tpr_pass",
            name="Passthrough",
            media_type=MediaType.MOVIE,
            is_builtin=True,
            tool=TranscodeTool.NONE,
            container=ContainerFormat.MKV,
            encoder="preset",
        )
    )
    db.rows["sessions"].append(
        Session(
            id="ses_pass",
            name="Passthrough",
            media_type=MediaType.MOVIE,
            is_builtin=False,
            rip_preset_id="rpr_x",
            transcode_preset_id="tpr_pass",
            output_path_template="{title} ({year})/{title} - {transcode_slug}.{ext}",
        )
    )
    _seed_config(db, transcode_enabled=False)
    app, token = _make_app(signing_key, db, tmp_path)
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/transcode",
            json={"session_id": "ses_pass"},
            headers=_auth(token),
        )
    assert r.status_code == 200, r.text


def test_no_preset_session_flows_when_disabled(signing_key: bytes, tmp_path: Path) -> None:
    """`transcode_preset_id=None` is passthrough by definition (worker main.py:198)."""
    db = FakeSession()
    _seed(db)
    db.rows["sessions"].append(
        Session(
            id="ses_nopreset",
            name="No preset",
            media_type=MediaType.MOVIE,
            is_builtin=False,
            rip_preset_id="rpr_x",
            transcode_preset_id=None,
            output_path_template="{title} ({year})/{title}.mkv",
        )
    )
    _seed_config(db, transcode_enabled=False)
    app, token = _make_app(signing_key, db, tmp_path)
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/transcode",
            json={"session_id": "ses_nopreset"},
            headers=_auth(token),
        )
    assert r.status_code == 200, r.text


def test_null_toggle_column_means_enabled(signing_key: bytes, tmp_path: Path) -> None:
    """`config.transcode_enabled = None` (pre-backfill row) reads as enabled;
    an encode apply must still succeed."""
    db = FakeSession()
    _seed(db)
    _seed_config(db, transcode_enabled=None)
    app, token = _make_app(signing_key, db, tmp_path)
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/transcode",
            json={"session_id": "ses_x"},
            headers=_auth(token),
        )
    assert r.status_code == 200, r.text


def _gpu(gpu_id: str = "gpu_1", vendor: GpuVendor = GpuVendor.QSV, **kw: object) -> Gpu:
    defaults: dict = {
        "id": gpu_id,
        "vendor": vendor,
        "device_path": "/dev/dri/renderD128",
        "encoder_kinds": ["h264", "h265"],
        "enabled": True,
        "probed_at": datetime(2026, 9, 26, 12, 0, tzinfo=UTC),
    }
    defaults.update(kw)
    return Gpu(**defaults)


def _seed_vendor_pinned_session(db: FakeSession, *, encoder: str, handbrake_settings: dict | None = None) -> None:
    db.rows["transcode_presets"].append(
        TranscodePreset(
            id="tpr_vendor",
            name="QSV H.265",
            media_type=MediaType.MOVIE,
            is_builtin=True,
            tool=TranscodeTool.HANDBRAKE,
            container=ContainerFormat.MKV,
            encoder=encoder,
            handbrake_settings=handbrake_settings,
        )
    )
    db.rows["sessions"].append(
        Session(
            id="ses_vendor",
            name="QSV H.265",
            media_type=MediaType.MOVIE,
            is_builtin=False,
            rip_preset_id="rpr_x",
            transcode_preset_id="tpr_vendor",
            output_path_template="{title} ({year})/{title} - {transcode_slug}.{ext}",
        )
    )


def test_encode_apply_refused_when_encoder_unavailable(signing_key: bytes, tmp_path: Path) -> None:
    """A preset pinned to a vendor encoder (qsv_h265) is refused with a typed
    422 when no enabled device's probe has verified that vendor/codec; no
    application row is created."""
    db = FakeSession()
    _seed(db)
    _seed_vendor_pinned_session(db, encoder="qsv_h265")
    app, token = _make_app(signing_key, db, tmp_path)
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/transcode",
            json={"session_id": "ses_vendor"},
            headers=_auth(token),
        )
    assert r.status_code == 422, r.text
    assert (
        r.json()["detail"]
        == "no enabled device has verified qsv_h265; re-probe or enable it in Settings > Transcoding > Transcode GPUs"
    )
    assert db.rows["session_applications"] == []


def test_encode_apply_succeeds_with_eligible_device(signing_key: bytes, tmp_path: Path) -> None:
    """The same vendor-pinned preset succeeds once an enabled, probed QSV
    device verifies h265."""
    db = FakeSession()
    _seed(db)
    _seed_vendor_pinned_session(db, encoder="qsv_h265")
    db.rows["gpus"] = [_gpu()]
    app, token = _make_app(signing_key, db, tmp_path)
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/transcode",
            json={"session_id": "ses_vendor"},
            headers=_auth(token),
        )
    assert r.status_code == 200, r.text


def test_any_encoder_apply_succeeds_without_any_gpu_rows(signing_key: bytes, tmp_path: Path) -> None:
    """`any_h265` is never refused at apply time: it falls back to the CPU
    at dispatch time when nothing eligible shows up."""
    db = FakeSession()
    _seed(db)
    _seed_vendor_pinned_session(db, encoder="any_h265")
    app, token = _make_app(signing_key, db, tmp_path)
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/transcode",
            json={"session_id": "ses_vendor"},
            headers=_auth(token),
        )
    assert r.status_code == 200, r.text


@pytest.mark.parametrize(("awaiting", "expected_status"), [(True, 200), (False, 422)])
def test_encode_apply_with_a_device_awaiting_its_first_probe(
    signing_key: bytes, tmp_path: Path, awaiting: bool, expected_status: int
) -> None:
    """A never-probed matching device whose probe is reserved or running does
    not refuse the vendor-pinned preset: the task queues until the probe
    decides. A never-probed device nobody is probing still refuses."""
    from unittest.mock import MagicMock

    from arm_backend import transcode_dispatcher as td

    db = FakeSession()
    _seed(db)
    _seed_vendor_pinned_session(db, encoder="qsv_h265")
    db.rows["gpus"] = [_gpu(probed_at=None, encoder_kinds=[])]
    dispatcher = MagicMock()
    dispatcher.awaiting_probe.return_value = awaiting
    td.set_active_dispatcher(dispatcher)
    try:
        app, token = _make_app(signing_key, db, tmp_path)
        with TestClient(app) as client:
            r = client.post(
                "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/transcode",
                json={"session_id": "ses_vendor"},
                headers=_auth(token),
            )
    finally:
        td.set_active_dispatcher(None)
    assert r.status_code == expected_status, r.text


@pytest.mark.usefixtures("no_hb_schema")
def test_encode_apply_refused_while_the_handbrake_schema_is_pending(signing_key: bytes, tmp_path: Path) -> None:
    """A profile with HandBrake settings is refused with a typed 422 while no
    HandBrake schema is loaded to check them against; no application row is
    created."""
    db = FakeSession()
    _seed(db)
    _seed_vendor_pinned_session(
        db, encoder="any_h265", handbrake_settings={"common": {}, "encoders": {"x265": {"VideoPreset": "slow"}}}
    )
    app, token = _make_app(signing_key, db, tmp_path)
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/transcode",
            json={"session_id": "ses_vendor"},
            headers=_auth(token),
        )
    assert r.status_code == 422, r.text
    assert r.json()["detail"] == "waiting for the HandBrake schema"
    assert db.rows["session_applications"] == []


def test_encode_apply_refused_when_require_ten_bit_has_no_device(signing_key: bytes, tmp_path: Path) -> None:
    """Under Require 10-bit, a profile whose only device has not verified the
    10-bit variant is refused with a typed 422; no application row is
    created."""
    db = FakeSession()
    _seed(db)
    _seed_vendor_pinned_session(
        db, encoder="nvenc_h265", handbrake_settings={"common": {}, "encoders": {"nvenc_h265": {"bit_depth": 10}}}
    )
    db.rows["gpus"] = [_gpu("gpu_nv", GpuVendor.NVENC, device_path="nvidia://0", encoder_kinds=["h265"])]
    db.rows["config"] = [Config(id=1, transcode_ten_bit=TenBitBehaviour.REQUIRE_10BIT)]
    app, token = _make_app(signing_key, db, tmp_path)
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/transcode",
            json={"session_id": "ses_vendor"},
            headers=_auth(token),
        )
    assert r.status_code == 422, r.text
    assert r.json()["detail"].startswith("Require 10-bit: no enabled device has verified 10-bit h265 for nvenc_h265")
    assert db.rows["session_applications"] == []


def test_transcode_disabled_wins_over_encoder_unavailable(signing_key: bytes, tmp_path: Path) -> None:
    """When both gates would fire (transcoding off AND no eligible device),
    the transcode_disabled gate reports first: it runs before the encoder
    gate."""
    db = FakeSession()
    _seed(db)
    _seed_vendor_pinned_session(db, encoder="qsv_h265")
    _seed_config(db, transcode_enabled=False)
    app, token = _make_app(signing_key, db, tmp_path)
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/transcode",
            json={"session_id": "ses_vendor"},
            headers=_auth(token),
        )
    assert r.status_code == 422, r.text
    assert "transcoding is disabled" in r.json()["detail"]


def test_encode_apply_refused_with_unknown_catalog_encoder(signing_key: bytes, tmp_path: Path) -> None:
    """A preset row carrying an encoder id no longer in the catalog (a stale
    row from a removed encoder) is refused with a typed 422 naming the
    preset, not a 500 from an unguarded catalog lookup."""
    db = FakeSession()
    _seed(db)
    _seed_vendor_pinned_session(db, encoder="removed_encoder")
    app, token = _make_app(signing_key, db, tmp_path)
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/transcode",
            json={"session_id": "ses_vendor"},
            headers=_auth(token),
        )
    assert r.status_code == 422, r.text
    assert r.json()["detail"] == "preset tpr_vendor has unknown encoder 'removed_encoder'"
    assert db.rows["session_applications"] == []


_JOB_URL = "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/transcode"


def _seed_application(db: FakeSession, status: SessionApplicationStatus, *, with_task: bool = False) -> None:
    db.rows["session_applications"] = [
        SessionApplication(
            id="sap_parked",
            session_id="ses_x",
            job_id="job_01JZXR7K3M5Q8N4VWA00000001",
            status=status,
            overwrite=False,
        )
    ]
    if with_task:
        db.rows["transcode_tasks"] = [
            TranscodeTask(
                id="txt_1",
                session_application_id="sap_parked",
                source_track_id="trk_1",
                status=TranscodeTaskStatus.QUEUED,
                output_path="a.mkv",
                attempts=0,
                progress_pct=0,
            )
        ]


def test_cancel_parked_application_settles_cancelled_and_announces(signing_key: bytes, tmp_path: Path) -> None:
    db = FakeSession()
    _seed(db)
    _seed_application(db, SessionApplicationStatus.WAITING_IDENTIFY)
    hub = _CapturingHub()
    app, token = _make_app(signing_key, db, tmp_path, hub=hub)
    with TestClient(app) as client:
        r = client.post(f"{_JOB_URL}/sap_parked/cancel", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "cancelled"
    row = db.rows["session_applications"][0]
    assert row.status == SessionApplicationStatus.CANCELLED
    assert row.completed_at is not None
    assert [e["event_type"] for e in hub.events] == ["session.cancelled"]
    assert hub.events[0]["topic"] == "transcode.events"


def test_cancel_of_an_application_whose_job_row_is_gone_still_settles(signing_key: bytes, tmp_path: Path) -> None:
    """The ticks refresh needs the job; without its row the cancel itself still goes through."""
    db = FakeSession()
    _seed(db)
    _seed_application(db, SessionApplicationStatus.WAITING_IDENTIFY)
    db.rows["jobs"] = []
    app, token = _make_app(signing_key, db, tmp_path, hub=_CapturingHub())
    with TestClient(app) as client:
        r = client.post(f"{_JOB_URL}/sap_parked/cancel", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert db.rows["session_applications"][0].status == SessionApplicationStatus.CANCELLED


def test_cancel_unknown_application_is_404(signing_key: bytes, tmp_path: Path) -> None:
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db, tmp_path, hub=_CapturingHub())
    with TestClient(app) as client:
        r = client.post(f"{_JOB_URL}/sap_missing/cancel", headers=_auth(token))
    assert r.status_code == 404


def test_cancel_application_of_another_job_is_404(signing_key: bytes, tmp_path: Path) -> None:
    db = FakeSession()
    _seed(db)
    _seed_application(db, SessionApplicationStatus.WAITING_IDENTIFY)
    db.rows["session_applications"][0].job_id = "job_other"
    app, token = _make_app(signing_key, db, tmp_path, hub=_CapturingHub())
    with TestClient(app) as client:
        r = client.post(f"{_JOB_URL}/sap_parked/cancel", headers=_auth(token))
    assert r.status_code == 404
    assert db.rows["session_applications"][0].status == SessionApplicationStatus.WAITING_IDENTIFY


@pytest.mark.parametrize(
    ("status", "with_task"),
    [
        (SessionApplicationStatus.DONE, False),
        (SessionApplicationStatus.CANCELLED, False),
        (SessionApplicationStatus.WAITING_IDENTIFY, True),
    ],
)
def test_cancel_refused_with_409_unless_waiting_without_tasks(
    signing_key: bytes, tmp_path: Path, status: SessionApplicationStatus, with_task: bool
) -> None:
    db = FakeSession()
    _seed(db)
    _seed_application(db, status, with_task=with_task)
    hub = _CapturingHub()
    app, token = _make_app(signing_key, db, tmp_path, hub=hub)
    with TestClient(app) as client:
        r = client.post(f"{_JOB_URL}/sap_parked/cancel", headers=_auth(token))
    assert r.status_code == 409
    assert db.rows["session_applications"][0].status == status
    assert hub.events == []


def _put_iron_man_on_disk(tmp_path: Path) -> None:
    target = tmp_path / "Iron Man (2008)"
    target.mkdir(parents=True)
    (target / "Iron Man - plex-1080p-h-265.mkv").write_text("pre-existing")


def test_apply_extra_collision_with_another_jobs_task_still_409s(signing_key: bytes, tmp_path: Path) -> None:
    """An extra's path is protected like the film's: a live task of another job on the same path stops the apply."""
    db = FakeSession()
    _seed(db)
    db.rows["sessions"][0].extras_templates = dict(DEFAULT_EXTRAS_TEMPLATES)
    db.rows["tracks"] = [
        Track(
            id="trk_trailer",
            job_id="job_01JZXR7K3M5Q8N4VWA00000001",
            kind=TrackKind.VIDEO_TITLE,
            index=1,
            source_ref="1",
            expected_duration_seconds=144,
            role=TrackRole.TRAILER,
            episode_name="Theatrical Trailer",
            status=TrackStatus.DONE,
        )
    ]
    db.rows["transcode_tasks"] = [
        TranscodeTask(
            id="txt_other",
            session_application_id="sap_other",
            source_track_id="trk_other",
            status=TranscodeTaskStatus.QUEUED,
            output_path="Iron Man (2008)/Trailers/Theatrical Trailer - plex-1080p-h-265.mkv",
        )
    ]
    app, token = _make_app(signing_key, db, tmp_path)
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/transcode",
            json={"session_id": "ses_x"},
            headers=_auth(token),
        )
    assert r.status_code == 409
    collision = r.json()["detail"]["collisions"][0]
    assert collision["existing_task_id"] == "txt_other"
    assert collision["reason"] == "existing_task"


def test_pre_rip_apply_parks_and_warns_of_collisions(signing_key: bytes, tmp_path: Path) -> None:
    """#864: a session applied before the rip parks as before, and the
    response lists the paths its outputs would collide with as a warning."""
    db = FakeSession()
    _seed(db, job_status=JobStatus.AWAITING_REVIEW)
    _as_review_tracks(db)
    _put_iron_man_on_disk(tmp_path)
    app, token = _make_app(signing_key, db, tmp_path)
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/transcode",
            json={"session_id": "ses_x"},
            headers=_auth(token),
        )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["session_application"]["status"] == "waiting_identify"
    assert body["session_application"]["overwrite"] is False
    assert [(c["output_path"], c["reason"]) for c in body["collisions"]] == [
        ("Iron Man (2008)/Iron Man - plex-1080p-h-265.mkv", "on_disk")
    ]


def test_pre_rip_apply_and_overwrite_parks_with_overwrite(signing_key: bytes, tmp_path: Path) -> None:
    """ "Apply and overwrite" re-posts with overwrite: the parked row keeps it
    for the rip-complete fan-out, and no second row is parked."""
    db = FakeSession()
    _seed(db, job_status=JobStatus.AWAITING_REVIEW)
    _as_review_tracks(db)
    _put_iron_man_on_disk(tmp_path)
    app, token = _make_app(signing_key, db, tmp_path)
    with TestClient(app) as client:
        first = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/transcode",
            json={"session_id": "ses_x"},
            headers=_auth(token),
        )
        second = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/transcode",
            json={"session_id": "ses_x", "overwrite": True},
            headers=_auth(token),
        )
    assert first.status_code == 200 and second.status_code == 200, second.text
    assert second.json()["session_application"]["id"] == first.json()["session_application"]["id"]
    assert second.json()["session_application"]["overwrite"] is True
    (parked,) = db.rows["session_applications"]
    assert parked.overwrite is True
