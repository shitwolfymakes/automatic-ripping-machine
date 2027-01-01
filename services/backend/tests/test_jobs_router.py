"""Jobs router coverage: list (filters + ripping progress), job detail,
abandon, update, resolve, delete log-cleanup error branch, and the
apply-session exception mapping. Delete/bulk-delete and the apply happy/
collision paths are covered by test_jobs_delete.py / test_apply_session.py.
"""

from __future__ import annotations

import logging
import secrets
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


from fastapi import FastAPI
from fastapi.testclient import TestClient

import pytest
from sqlalchemy.exc import IntegrityError

from arm_backend.auto_session import ApplySessionOutcome, SessionNotFoundError
from arm_backend.db import get_session
from arm_backend.identify.resolve.apply import apply_job_winner
from arm_backend.identify.resolve.claims import (
    claims_of,
    clear_for_reidentify,
    put_source,
    record_manual_job,
    record_manual_track,
)
from arm_backend.identify.profiles import PROFILES, IdentifyProfileId
from arm_backend.identify.resolve.ids import merge_new_ids
from arm_backend.identify.resolve.precedence import ID_FILL_SOURCE
from arm_backend.identify.resolve.resolver import WinningClaim, resolve
from arm_common.schemas.identity import JobClaim, SourceClaims, TrackClaim
from arm_backend.job_failure import scan_failure_text
from arm_backend.jwt_utils import issue_access_token
from arm_backend.path_template import TemplateValidationError
from arm_backend.routers import jobs as jobs_router
from arm_common import (
    Config,
    DiscFingerprint,
    DiscType,
    Drive,
    DriveMediaStatus,
    DriveStatus,
    Job,
    JobStatus,
    MediaType,
    RipInvocation,
    RipMethod,
    Session,
    SessionApplication,
    SessionApplicationStatus,
    TrackStatus,
    User,
)
from arm_common.enums import ScanFailureReason, TrackKind, TrackRole
from arm_backend.metadata.base import ProviderRecord, ProviderRef
from arm_common.schemas import ScanFailure
from arm_common.schemas.identify import IdentifyReport
from arm_common.schemas.job_metadata import MusicMeta, awaits_confirmation, flag_is_set
from arm_common.models import Track
from arm_common import StageStatus, TrackStage
from arm_common.models.user import GUEST_ROLE

from arm_backend.identify.work.provider_calls import ProviderCalls
from tests._fakes import FakeSession
from tests._identify_app import RecordingPlacement, install
from arm_common.schemas.music_extension import MusicExtension


@pytest.fixture
def signing_key() -> bytes:
    return secrets.token_bytes(32)


class _Hub:
    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    async def emit(
        self,
        topic: str,
        event_type: str,
        payload: dict[str, Any],
        *,
        persist: bool = True,
        job_id: str | None = None,
        track_id: str | None = None,
        session: Any = None,
    ) -> None:
        self.events.append({"topic": topic, "event_type": event_type, "payload": payload})


class _PlacementRecorder:
    """Recording fake `PlacementRunner`: records every job_id `schedule` was called with, without running
    anything for real."""

    def __init__(self) -> None:
        self.scheduled: list[str] = []

    def schedule(self, job_id: str, *, reason: str) -> None:
        self.scheduled.append(job_id)

    def invalidate(self, job_id: str) -> None:
        return None

    def release(self, job_id: str, rerun: bool = True) -> None:
        return None


class _Details:
    """An online source answering `details` with `found` (None: the provider has no record), keeping each
    (kind, provider id) it was asked for."""

    def __init__(self, found: ProviderRecord | None = None) -> None:
        self.found = found
        self.asked: list[tuple[str, str]] = []

    async def details(self, _cfg: Any, kind: str, provider_id: str) -> ProviderRecord | None:
        self.asked.append((kind, provider_id))
        return self.found


def _providers_of(**sources: _Details) -> Any:
    return lambda cfg: ProviderCalls(cfg, sources)


def _make_app(
    signing_key: bytes,
    db: FakeSession,
    hub: _Hub | None = None,
    providers: Any = None,
    placement: _PlacementRecorder | None = None,
) -> tuple[FastAPI, str]:
    app = FastAPI()
    app.state.signing_key = signing_key
    app.state.ws_hub = hub or _Hub()
    app.state.test_providers = providers or _providers_of()
    install(app, placement=placement or _PlacementRecorder(), providers=app.state.test_providers)
    db.rows.setdefault("config", [Config(id=1)])
    app.include_router(jobs_router.router)

    async def _override_session() -> FakeSession:
        return db

    app.dependency_overrides[get_session] = _override_session
    db.rows.setdefault("users", []).append(
        User(id="usr_admin", username="admin", password_hash="x", password_must_change=False)
    )
    token, _ = issue_access_token("usr_admin", "admin", signing_key)
    return app, token


def _use_placement(app: FastAPI, runner: _PlacementRecorder) -> None:
    """Re-install identification so the orchestrator places through `runner`."""
    install(app, placement=runner, providers=app.state.test_providers)


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


_HELD_REPORT = {
    "decision": "accept",
    "candidates": [{"title": "Iron Man", "year": 2008, "kind": "movie", "provider": "tmdb", "score": 90.0}],
    "held": {"title": "Iron Man", "year": 2008, "kind": "movie", "provider": "tmdb", "score": 90.0},
    "hold_reasons": ["auto_apply_off"],
    "identified_at": "2026-10-15T10:00:00Z",
}


def _job(
    job_id: str = "job_01JZXR7K3M5Q8N4VWA00000001",
    *,
    status: JobStatus = JobStatus.RIPPED,
    title: str | None = "X",
    year: int | None = 2000,
    meta: dict | None = None,
    rip_method: RipMethod | None = None,
    rip_invocation: RipInvocation | None = None,
) -> Job:
    return Job(
        id=job_id,
        drive_id="drv_x",
        disc_type=DiscType.DVD,
        title=title,
        year=year,
        status=status,
        metadata_json=meta if meta is not None else {},
        resumed_from_crash=False,
        rip_method=rip_method,
        rip_invocation=rip_invocation,
    )


def _track(
    track_id: str, *, status: TrackStatus, index: int = 1, job_id: str = "job_01JZXR7K3M5Q8N4VWA00000001"
) -> Track:
    return Track(
        id=track_id,
        job_id=job_id,
        kind=TrackKind.VIDEO_TITLE,
        index=index,
        source_ref=str(index),
        status=status,
        attempts=0,
    )


# --- list_jobs ---------------------------------------------------------------


def test_list_jobs_filters_and_rip_progress(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    db.rows["jobs"] = [
        _job("job_01JZXR7K3M5Q8N4VWA0000000B", status=JobStatus.RIPPING),
        _job("job_01JZXR7K3M5Q8N4VWA00000007", status=JobStatus.RIPPED),
    ]
    db.rows["tracks"] = [
        _track("t1", status=TrackStatus.DONE, index=1, job_id="job_01JZXR7K3M5Q8N4VWA0000000B"),
        _track("t2", status=TrackStatus.IN_PROGRESS, index=2, job_id="job_01JZXR7K3M5Q8N4VWA0000000B"),
        _track("t3", status=TrackStatus.QUEUED, index=3, job_id="job_01JZXR7K3M5Q8N4VWA0000000B"),
    ]
    with TestClient(app) as client:
        all_jobs = client.get("/api/jobs", headers=_auth(token))
        by_status = client.get("/api/jobs?status=ripping", headers=_auth(token))
        by_drive = client.get("/api/jobs?drive_id=drv_x", headers=_auth(token))
    assert all_jobs.status_code == 200
    assert len(all_jobs.json()) == 2
    ripping = next(j for j in all_jobs.json() if j["id"] == "job_01JZXR7K3M5Q8N4VWA0000000B")
    assert ripping["rip_progress"]["tracks_total"] == 3
    assert ripping["rip_progress"]["tracks_done"] == 1
    assert ripping["rip_progress"]["current_track_id"] == "t2"
    assert ripping["rip_progress"]["current_track_index"] == 2
    assert [j["id"] for j in by_status.json()] == ["job_01JZXR7K3M5Q8N4VWA0000000B"]
    assert len(by_drive.json()) == 2


def _dated_job(job_id: str, *, day: int, status: JobStatus = JobStatus.RIPPED) -> Job:
    j = _job(job_id, status=status)
    j.created_at = datetime(2026, 1, day, tzinfo=timezone.utc)
    return j


def test_list_jobs_total_count_header_reflects_filter_not_page(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    db.rows["jobs"] = [
        _dated_job("job_01JZXR7K3M5Q8N4VWA00000001", day=1),
        _dated_job("job_01JZXR7K3M5Q8N4VWA00000002", day=2),
        _dated_job("job_01JZXR7K3M5Q8N4VWA00000003", day=3, status=JobStatus.FAILED),
    ]
    with TestClient(app) as client:
        page = client.get("/api/jobs?limit=1", headers=_auth(token))
        failed = client.get("/api/jobs?status=failed", headers=_auth(token))
    assert page.status_code == 200
    assert len(page.json()) == 1
    assert page.headers["X-Total-Count"] == "3"
    assert failed.headers["X-Total-Count"] == "1"


def test_list_jobs_pages_newest_first_with_id_tiebreak(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    db.rows["jobs"] = [
        _dated_job("job_01JZXR7K3M5Q8N4VWA00000001", day=1),
        _dated_job("job_01JZXR7K3M5Q8N4VWA00000002", day=3),
        _dated_job("job_01JZXR7K3M5Q8N4VWA00000003", day=3),
        _dated_job("job_01JZXR7K3M5Q8N4VWA00000004", day=2),
    ]
    with TestClient(app) as client:
        first = client.get("/api/jobs?limit=2&offset=0", headers=_auth(token))
        second = client.get("/api/jobs?limit=2&offset=2", headers=_auth(token))
    assert [j["id"] for j in first.json()] == ["job_01JZXR7K3M5Q8N4VWA00000003", "job_01JZXR7K3M5Q8N4VWA00000002"]
    assert [j["id"] for j in second.json()] == ["job_01JZXR7K3M5Q8N4VWA00000004", "job_01JZXR7K3M5Q8N4VWA00000001"]


def test_list_jobs_limit_defaults_to_50_and_caps_at_500(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    db.rows["jobs"] = [_dated_job(f"job_01JZXR7K3M5Q8N4VWA{i:08d}", day=1 + i % 28) for i in range(60)]
    with TestClient(app) as client:
        default = client.get("/api/jobs", headers=_auth(token))
        too_big = client.get("/api/jobs?limit=501", headers=_auth(token))
        max_ok = client.get("/api/jobs?limit=500", headers=_auth(token))
    assert len(default.json()) == 50
    assert default.headers["X-Total-Count"] == "60"
    assert too_big.status_code == 422
    assert max_ok.status_code == 200
    assert max_ok.headers["X-Total-Count"] == "60"


def test_list_jobs_total_count_is_exact_on_short_and_past_end_pages(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    db.rows["jobs"] = [_dated_job(f"job_01JZXR7K3M5Q8N4VWA{i:08d}", day=1 + i) for i in range(5)]
    with TestClient(app) as client:
        short = client.get("/api/jobs?limit=10&offset=2", headers=_auth(token))
        past_end = client.get("/api/jobs?limit=10&offset=20", headers=_auth(token))
        full = client.get("/api/jobs?limit=5", headers=_auth(token))
    assert len(short.json()) == 3
    assert short.headers["X-Total-Count"] == "5"
    assert past_end.json() == []
    assert past_end.headers["X-Total-Count"] == "5"
    assert full.headers["X-Total-Count"] == "5"


# --- get_job_detail ----------------------------------------------------------


def test_get_job_detail_serialises_the_failure_reason(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    job = _job("job_01JZXR7K3M5Q8N4VWA00000001", status=JobStatus.FAILED)
    job.failure_reason = "MakeMKV could not open this disc."
    db.rows["jobs"] = [job]
    with TestClient(app) as client:
        r = client.get("/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001", headers=_auth(token))
    assert r.status_code == 200
    assert r.json()["job"]["failure_reason"] == "MakeMKV could not open this disc."


def test_get_job_detail_found(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    db.rows["jobs"] = [_job("job_01JZXR7K3M5Q8N4VWA00000001", status=JobStatus.RIPPED)]
    db.rows["tracks"] = [_track("t1", status=TrackStatus.DONE)]
    db.rows["disc_fingerprints"] = [
        DiscFingerprint(id="dfp_1", job_id="job_01JZXR7K3M5Q8N4VWA00000001", algo="crc64", value="abc")
    ]
    with TestClient(app) as client:
        r = client.get("/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001", headers=_auth(token))
    assert r.status_code == 200
    body = r.json()
    assert body["job"]["id"] == "job_01JZXR7K3M5Q8N4VWA00000001"
    assert [t["id"] for t in body["tracks"]] == ["t1"]
    assert [f["algo"] for f in body["fingerprints"]] == ["crc64"]


def test_get_job_detail_carries_each_tracks_stage(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    db.rows["jobs"] = [_job("job_01JZXR7K3M5Q8N4VWA00000001", status=JobStatus.RIPPED)]
    db.rows["tracks"] = [_track("t1", status=TrackStatus.DONE), _track("t2", status=TrackStatus.DONE, index=2)]
    db.rows["track_stages"] = [
        TrackStage(
            id="stg_1",
            track_id="t1",
            job_id="job_01JZXR7K3M5Q8N4VWA00000001",
            status=StageStatus.FAILED,
            source_path="/raw/a.mkv",
            dest_path="/staging/a.mkv",
            source_size=100,
            bytes_durable=40,
            attempts=3,
            last_error="No space left on device",
        )
    ]
    with TestClient(app) as client:
        r = client.get("/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001", headers=_auth(token))
    stages = {t["id"]: t["stage"] for t in r.json()["tracks"]}
    assert stages["t2"] is None
    assert stages["t1"] == {
        "status": "failed",
        "bytes_durable": 40,
        "source_size": 100,
        "linked": None,
        "attempts": 3,
        "last_error": "No space left on device",
        "staged_at": None,
    }


def test_get_job_detail_gives_every_track_its_category(signing_key: bytes) -> None:
    """A set role is the category; with none, a film's short title is an extra and a long one the feature."""
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    job = _job("job_01JZXR7K3M5Q8N4VWA00000001", status=JobStatus.RIPPED)
    job.media_type = MediaType.MOVIE
    feature = _track("t1", status=TrackStatus.DONE, index=1)
    feature.duration_seconds = 7200
    short = _track("t2", status=TrackStatus.DONE, index=2)
    short.duration_seconds = 120
    trailer = _track("t3", status=TrackStatus.DONE, index=3)
    trailer.role = TrackRole.TRAILER
    db.rows["jobs"] = [job]
    db.rows["tracks"] = [feature, short, trailer]
    with TestClient(app) as client:
        r = client.get("/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001", headers=_auth(token))
    assert r.status_code == 200
    assert [t["category"] for t in r.json()["tracks"]] == ["main", "extra", "trailer"]


def test_get_job_detail_keeps_the_longest_title_the_feature_when_none_is_feature_length(signing_key: bytes) -> None:
    """The main-feature picker takes the longest title when none reaches 45 minutes; the category agrees."""
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    job = _job("job_01JZXR7K3M5Q8N4VWA00000001", status=JobStatus.RIPPED)
    job.media_type = MediaType.MOVIE
    feature = _track("t1", status=TrackStatus.DONE, index=1)
    feature.duration_seconds = 2400
    short = _track("t2", status=TrackStatus.DONE, index=2)
    short.duration_seconds = 1200
    db.rows["jobs"] = [job]
    db.rows["tracks"] = [feature, short]
    with TestClient(app) as client:
        r = client.get("/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001", headers=_auth(token))
    assert r.status_code == 200
    assert [t["category"] for t in r.json()["tracks"]] == ["main", "extra"]


def test_get_job_detail_categories_a_tv_jobs_role_less_titles_as_episodes(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    job = _job("job_01JZXR7K3M5Q8N4VWA00000001", status=JobStatus.RIPPED)
    job.media_type = MediaType.TV
    short = _track("t1", status=TrackStatus.DONE, index=1)
    short.duration_seconds = 120
    db.rows["jobs"] = [job]
    db.rows["tracks"] = [short]
    with TestClient(app) as client:
        r = client.get("/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001", headers=_auth(token))
    assert r.status_code == 200
    assert [t["category"] for t in r.json()["tracks"]] == ["episode"]


def test_get_job_detail_404(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.get("/api/jobs/job_01JZXR7K3M5Q8N4VWA0000000M", headers=_auth(token))
    assert r.status_code == 404


# --- abandon_job -------------------------------------------------------------


def test_abandon_404(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.post("/api/jobs/job_01JZXR7K3M5Q8N4VWA0000000M/abandon", headers=_auth(token))
    assert r.status_code == 404


def test_abandon_terminal_409(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    db.rows["jobs"] = [_job(status=JobStatus.RIPPED)]
    with TestClient(app) as client:
        r = client.post("/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/abandon", headers=_auth(token))
    assert r.status_code == 409
    assert "terminal status" in r.json()["detail"]


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("POST", "/abandon", None),
        ("DELETE", "", None),
        ("POST", "/resolve", {"title": "T"}),
    ],
)
def test_status_409_survives_raw_string_status(
    signing_key: bytes, method: str, path: str, body: dict[str, str] | None
) -> None:
    """A forward-incompatible status (raw str from _StrEnumString) must
    yield the intended 409 on abandon / delete / resolve, not an
    AttributeError 500 from f-string `.value`."""
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    job = _job(status=JobStatus.IDENTIFIED)
    object.__setattr__(job, "status", "some_future_status")
    db.rows["jobs"] = [job]
    with TestClient(app) as client:
        r = client.request(method, f"/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001{path}", json=body, headers=_auth(token))
    assert r.status_code == 409
    assert "some_future_status" in r.json()["detail"]


def test_abandon_success_emits_with_delete_raw(signing_key: bytes) -> None:
    db = FakeSession()
    hub = _Hub()
    app, token = _make_app(signing_key, db, hub)
    db.rows["jobs"] = [_job(status=JobStatus.RIPPING)]
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/abandon", json={"delete_raw": True}, headers=_auth(token)
        )
    assert r.status_code == 200
    assert r.json()["status"] == "abandoned"
    types = {e["event_type"] for e in hub.events}
    assert {"job.abandoned", "rip.abandoned"} <= types
    assert all(e["payload"]["delete_raw"] is True for e in hub.events)


def _abandon_command(hub: _Hub) -> dict[str, Any]:
    """The payload of the one `job.abandoned` command the hub recorded."""
    (payload,) = [e["payload"] for e in hub.events if e["event_type"] == "job.abandoned"]
    return payload


def _other_job(job_id: str, *, drive_id: str | None = "drv_x", status: JobStatus = JobStatus.AWAITING_REVIEW) -> Job:
    other = _job(job_id, status=status)
    other.drive_id = drive_id
    return other


@pytest.mark.parametrize(
    ("others", "eject"),
    [
        ([], True),
        # An older job on the same drive does not own the drive.
        ([_other_job("job_01JZXR7K3M5Q8N4VWA00000000")], True),
        # A newer job on another drive is irrelevant.
        ([_other_job("job_01JZXR7K3M5Q8N4VWA00000009", drive_id="drv_y")], True),
        # A newer job on the same drive owns the seated disc, whatever its status.
        ([_other_job("job_01JZXR7K3M5Q8N4VWA00000009")], False),
        ([_other_job("job_01JZXR7K3M5Q8N4VWA00000009", status=JobStatus.RIPPED)], False),
    ],
)
def test_abandon_ejects_only_the_drives_current_job(signing_key: bytes, others: list[Job], eject: bool) -> None:
    """`job.abandoned` tells the ripper to eject only when the abandoned job is
    the newest on its drive: cancelling a stale job must never pop the disc
    a later job put in the drive."""
    db = FakeSession()
    hub = _Hub()
    app, token = _make_app(signing_key, db, hub)
    db.rows["jobs"] = [_job(status=JobStatus.AWAITING_REVIEW), *others]
    with TestClient(app) as client:
        r = client.post("/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/abandon", headers=_auth(token))
    assert r.status_code == 200
    assert _abandon_command(hub)["eject"] is eject


def test_abandon_of_a_job_without_a_drive_does_not_eject(signing_key: bytes) -> None:
    """A job whose drive was deleted has no disc to give back."""
    db = FakeSession()
    hub = _Hub()
    app, token = _make_app(signing_key, db, hub)
    db.rows["jobs"] = [_other_job("job_01JZXR7K3M5Q8N4VWA00000001", drive_id=None)]
    with TestClient(app) as client:
        r = client.post("/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/abandon", headers=_auth(token))
    assert r.status_code == 200
    assert _abandon_command(hub)["eject"] is False


@pytest.mark.parametrize(
    ("config_rows", "body", "expected"),
    [
        ([], None, True),
        ([Config(id=1, remove_raw_on_abandon=True)], None, True),
        ([Config(id=1, remove_raw_on_abandon=False)], None, False),
        ([Config(id=1, remove_raw_on_abandon=True)], {"delete_raw": False}, False),
        ([Config(id=1, remove_raw_on_abandon=False)], {"delete_raw": True}, True),
    ],
    ids=["no-config-row", "setting-on", "setting-off", "body-false-overrides", "body-true-overrides"],
)
def test_abandon_delete_raw_follows_setting_unless_sent(
    signing_key: bytes, config_rows: list[Config], body: dict[str, bool] | None, expected: bool
) -> None:
    db = FakeSession()
    hub = _Hub()
    app, token = _make_app(signing_key, db, hub)
    db.rows["config"] = config_rows
    db.rows["jobs"] = [_job(status=JobStatus.RIPPING)]
    with TestClient(app) as client:
        r = client.post("/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/abandon", json=body, headers=_auth(token))
    assert r.status_code == 200
    assert hub.events
    assert all(e["payload"]["delete_raw"] is expected for e in hub.events)


def test_abandon_cancels_parked_applications(signing_key: bytes) -> None:
    """An abandoned job never finishes its rip, so its parked
    applications are cancelled; other applications are untouched."""
    db = FakeSession()
    hub = _Hub()
    app, token = _make_app(signing_key, db, hub)
    job_id = "job_01JZXR7K3M5Q8N4VWA00000001"
    db.rows["jobs"] = [_job(status=JobStatus.AWAITING_REVIEW)]
    db.rows["session_applications"] = [
        SessionApplication(
            id="sap_parked",
            session_id="ses_a",
            job_id=job_id,
            status=SessionApplicationStatus.WAITING_IDENTIFY,
            overwrite=False,
        ),
        SessionApplication(
            id="sap_other", session_id="ses_b", job_id="job_other", status=SessionApplicationStatus.WAITING_IDENTIFY
        ),
    ]
    with TestClient(app) as client:
        r = client.post(f"/api/jobs/{job_id}/abandon", headers=_auth(token))
    assert r.status_code == 200
    by_id = {a.id: a.status for a in db.rows["session_applications"]}
    assert by_id == {
        "sap_parked": SessionApplicationStatus.CANCELLED,
        "sap_other": SessionApplicationStatus.WAITING_IDENTIFY,
    }


# --- rip-start-review (timed review gate Start) -------------------------------


def test_rip_start_review_transitions_to_ripping_and_emits(signing_key: bytes) -> None:
    db = FakeSession()
    hub = _Hub()
    app, token = _make_app(signing_key, db, hub)
    db.rows["jobs"] = [_job(status=JobStatus.AWAITING_REVIEW)]
    db.rows["tracks"] = [_track("trk_01JZXR7K3M5Q8N4VWA0000T01", status=TrackStatus.QUEUED)]
    with TestClient(app) as client:
        r = client.post("/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/rip-start-review", headers=_auth(token))
    assert r.status_code == 200
    assert r.json()["status"] == "ripping"
    types = {e["event_type"] for e in hub.events}
    assert "rip.start" in types and "rip.started" in types


def test_rip_start_review_clears_the_unidentified_flag(signing_key: bytes) -> None:
    """Start on a parked miss counts the disc as matched and releases it: the
    `unidentified` flag (both spellings) and the blocked-miss marker go, the
    other flags stay."""
    db = FakeSession()
    app, token = _make_app(signing_key, db, _Hub())
    meta = {"unidentified": True, "flags": {"unidentified": True, "blocked_miss": True, "dispatch_timeout": True}}
    db.rows["jobs"] = [_job(status=JobStatus.AWAITING_REVIEW, meta=meta)]
    db.rows["tracks"] = [_track("trk_01JZXR7K3M5Q8N4VWA0000T01", status=TrackStatus.QUEUED)]
    with TestClient(app) as client:
        r = client.post("/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/rip-start-review", headers=_auth(token))
    assert r.status_code == 200, r.text
    stored = db.rows["jobs"][0].metadata_json
    assert stored == {"flags": {"dispatch_timeout": True}}


_PRIOR_RIP = "job_01JZXR7K3M5Q8N4VWA0000PR10"


def _held_job(disc_type: DiscType, meta: dict[str, Any]) -> Job:
    job = _job(status=JobStatus.AWAITING_REVIEW, meta=meta)
    job.disc_type = disc_type
    return job


def _start_then_rip_complete(
    signing_key: bytes, db: FakeSession, monkeypatch: pytest.MonkeyPatch, start_path: str
) -> tuple[Any, list[str]]:
    """Start a held job through `start_path`, rip its track, and post the
    ripper's rip-complete. Auto-apply is on and a session is routed, so the
    returned list names every job auto-apply reached the apply step for."""
    from arm_backend import auto_session
    from arm_backend.routers import ripper as ripper_router

    applied: list[str] = []

    async def _routed(_db: Any, _job: Any) -> str:
        return "ses_routed"

    async def _apply(_db: Any, *, job: Job, **_kw: Any) -> ApplySessionOutcome:
        applied.append(job.id)
        raise SessionNotFoundError

    monkeypatch.setattr(auto_session, "resolve_routed_session_id", _routed)
    monkeypatch.setattr(auto_session, "apply_session_internal", _apply)
    db.rows["config"] = [Config(id=1, auto_transcode_on_idle=True)]
    db.rows["drives"] = [Drive(id="drv_x", hostname="ripper-host", device_path="/dev/sr0", status=DriveStatus.ONLINE)]
    db.rows["tracks"] = [_track("trk_01JZXR7K3M5Q8N4VWA0000T01", status=TrackStatus.QUEUED)]
    app, token = _make_app(signing_key, db)
    app.include_router(ripper_router.router)
    with TestClient(app) as client:
        started = client.post(start_path, headers=_auth(token))
        assert started.status_code == 200, started.text
        db.rows["tracks"][0].status = TrackStatus.DONE
        done = client.post(
            "/api/ripper/jobs/job_01JZXR7K3M5Q8N4VWA00000001/rip-complete",
            json={},
            headers={"Authorization": "Bearer tok-service", "X-ARM-Hostname": "ripper-host"},
        )
    assert done.status_code == 200, done.text
    return done.json(), applied


@pytest.mark.parametrize(
    "start_path",
    [
        "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/rip-start-review",
        f"/api/jobs/{_PRIOR_RIP}/rip-again",
    ],
)
def test_starting_a_cd_miss_held_as_previously_ripped_applies_it_at_once(
    signing_key: bytes, monkeypatch: pytest.MonkeyPatch, start_path: str
) -> None:
    """A CD that missed and was then held as ripped before rips unidentified
    and is applied at once, named with what is known, whether started from
    review or by Rip again on the earlier rip."""
    db = FakeSession()
    meta = {"flags": {"unidentified": True}, "previously_ripped": {"job_id": _PRIOR_RIP}}
    db.rows["jobs"] = [_held_job(DiscType.CD, meta), _job(_PRIOR_RIP, status=JobStatus.RIPPED)]
    out, applied = _start_then_rip_complete(signing_key, db, monkeypatch, start_path)
    assert out["status"] == JobStatus.RIPPED.value
    assert out["metadata_json"]["flags"]["unidentified"] is True
    assert applied == ["job_01JZXR7K3M5Q8N4VWA00000001"]


def test_starting_a_video_miss_releases_it_to_auto_apply(signing_key: bytes, monkeypatch: pytest.MonkeyPatch) -> None:
    """A missed DVD with no held suggestion: Start counts it as matched, so the
    finished rip reaches auto-apply."""
    db = FakeSession()
    db.rows["jobs"] = [_held_job(DiscType.DVD, {"flags": {"unidentified": True, "blocked_miss": True}})]
    out, applied = _start_then_rip_complete(
        signing_key, db, monkeypatch, "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/rip-start-review"
    )
    assert out["status"] == JobStatus.RIPPED.value
    assert applied == ["job_01JZXR7K3M5Q8N4VWA00000001"]


def test_rip_start_review_wrong_status_409(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    db.rows["jobs"] = [_job(status=JobStatus.IDENTIFIED)]
    with TestClient(app) as client:
        r = client.post("/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/rip-start-review", headers=_auth(token))
    assert r.status_code == 409
    assert "awaiting_review" in r.json()["detail"]


def test_rip_start_review_unknown_status_409_not_500(signing_key: bytes) -> None:
    """A forward-incompatible status (loaded as a raw str by _StrEnumString) must
    return the intended 409, not an AttributeError 500 from f-string `.value`."""
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    job = _job(status=JobStatus.IDENTIFIED)
    object.__setattr__(job, "status", "some_future_status")
    db.rows["jobs"] = [job]
    with TestClient(app) as client:
        r = client.post("/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/rip-start-review", headers=_auth(token))
    assert r.status_code == 409
    assert "some_future_status" in r.json()["detail"]


def test_rip_start_review_all_excluded_422(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    db.rows["jobs"] = [_job(status=JobStatus.AWAITING_REVIEW)]
    excluded = _track("trk_01JZXR7K3M5Q8N4VWA0000T02", status=TrackStatus.QUEUED)
    excluded.excluded = True
    db.rows["tracks"] = [excluded]
    with TestClient(app) as client:
        r = client.post("/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/rip-start-review", headers=_auth(token))
    assert r.status_code == 422
    assert "at least one track" in r.json()["detail"]


def test_rip_start_review_404(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.post("/api/jobs/job_01JZXR7K3M5Q8N4VWA0000404X/rip-start-review", headers=_auth(token))
    assert r.status_code == 404


def test_rip_start_review_succeeds_while_globally_paused(signing_key: bytes) -> None:
    """Explicit Start must rip even when the machine is globally paused — Start =
    'I've reviewed it, go now', so the global pause does not block it."""
    from arm_common import Config

    db = FakeSession()
    db.rows["config"] = [
        Config(
            id=1,
            ripping_paused=True,
            hold_for_review=True,
        )
    ]
    db.rows["jobs"] = [_job(status=JobStatus.AWAITING_REVIEW)]
    db.rows["tracks"] = [_track("trk_01JZXR7K3M5Q8N4VWA0000T03", status=TrackStatus.QUEUED)]
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.post("/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/rip-start-review", headers=_auth(token))
    assert r.status_code == 200
    assert r.json()["status"] == "ripping"


# --- review-pause (per-job pause) ---------------------------------------------


def test_review_pause_sets_manual_pause(signing_key: bytes) -> None:
    db = FakeSession()
    hub = _Hub()
    app, token = _make_app(signing_key, db, hub)
    db.rows["jobs"] = [_job(status=JobStatus.AWAITING_REVIEW)]
    with TestClient(app) as client:
        r = client.post("/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/review-pause?paused=true", headers=_auth(token))
    assert r.status_code == 200
    assert db.rows["jobs"][0].manual_pause is True
    assert any(e["event_type"] == "review.pause" for e in hub.events)


def test_review_pause_409_on_a_work_held_for_confirmation(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    job = _job(status=JobStatus.AWAITING_REVIEW, meta={"identify_report": _HELD_REPORT})
    db.rows["jobs"] = [job]
    with TestClient(app) as client:
        r = client.post(f"/api/jobs/{job.id}/review-pause?paused=true", headers=_auth(token))
    assert r.status_code == 409
    assert "confirm its identity" in r.json()["detail"]
    assert job.manual_pause is False


def test_review_resume_clears_pause_and_resets_countdown(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    job = _job(status=JobStatus.AWAITING_REVIEW)
    job.manual_pause = True
    job.wait_start_time = datetime(2020, 1, 1, tzinfo=timezone.utc)  # long-expired
    db.rows["jobs"] = [job]
    with TestClient(app) as client:
        r = client.post("/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/review-pause?paused=false", headers=_auth(token))
    assert r.status_code == 200
    assert db.rows["jobs"][0].manual_pause is False
    # resume restarts a FRESH countdown rather than honoring the expired one
    assert db.rows["jobs"][0].wait_start_time > datetime(2025, 1, 1, tzinfo=timezone.utc)


def test_review_pause_wrong_status_409(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    db.rows["jobs"] = [_job(status=JobStatus.RIPPING)]
    with TestClient(app) as client:
        r = client.post("/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/review-pause", headers=_auth(token))
    assert r.status_code == 409
    assert "awaiting_review" in r.json()["detail"]


def test_review_pause_unknown_status_409_not_500(signing_key: bytes) -> None:
    """A forward-incompatible status (raw str from _StrEnumString) must yield the
    intended 409 here, not an AttributeError 500 from f-string `.value`."""
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    job = _job(status=JobStatus.IDENTIFIED)
    object.__setattr__(job, "status", "some_future_status")
    db.rows["jobs"] = [job]
    with TestClient(app) as client:
        r = client.post("/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/review-pause", headers=_auth(token))
    assert r.status_code == 409
    assert "some_future_status" in r.json()["detail"]


def test_review_pause_404(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.post("/api/jobs/job_01JZXR7K3M5Q8N4VWA0000404X/review-pause", headers=_auth(token))
    assert r.status_code == 404


# --- delete_job log-cleanup error branch -------------------------------------


def test_delete_job_swallows_log_unlink_error(
    signing_key: bytes, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    db.rows["jobs"] = [_job(status=JobStatus.RIPPED)]

    class _BadPath:
        def unlink(self, missing_ok: bool = False) -> None:
            raise OSError("disk gone")

    monkeypatch.setattr(jobs_router, "per_job_log_path", lambda _jid: _BadPath())
    with TestClient(app) as client:
        with caplog.at_level("WARNING", logger="arm_backend.routers.jobs"):
            r = client.delete("/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001", headers=_auth(token))
    assert r.status_code == 204
    assert any("per-job log delete failed" in rec.message for rec in caplog.records)


# --- manual_trigger ----------------------------------------------------------


def _drive(*, media: DriveMediaStatus | None = None, fresh: bool = True) -> Drive:
    d = Drive(id="drv_x", hostname="h", device_path="/dev/sr0", status=DriveStatus.ONLINE)
    if media is not None:
        d.media_status = media
        d.media_status_at = datetime.now(timezone.utc)
    return d


def test_manual_trigger_unknown_drive_404(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.post("/api/jobs/manual", json={"drive_id": "nope"}, headers=_auth(token))
    assert r.status_code == 404


def test_manual_trigger_in_flight_409(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    db.rows["drives"] = [_drive()]
    db.rows["jobs"] = [_job(status=JobStatus.RIPPING)]
    with TestClient(app) as client:
        r = client.post("/api/jobs/manual", json={"drive_id": "drv_x"}, headers=_auth(token))
    assert r.status_code == 409
    assert "job in progress (ripping)" in r.json()["detail"]


def test_manual_trigger_media_not_ready_400(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    db.rows["drives"] = [_drive(media=DriveMediaStatus.TRAY_OPEN)]
    db.rows["jobs"] = []
    with TestClient(app) as client:
        r = client.post("/api/jobs/manual", json={"drive_id": "drv_x"}, headers=_auth(token))
    assert r.status_code == 400
    assert "tray is open" in r.json()["detail"]


def test_manual_trigger_unknown_session_400(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    db.rows["drives"] = [_drive(media=DriveMediaStatus.LOADED)]
    db.rows["jobs"] = []
    db.rows["sessions"] = []
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/manual",
            json={"drive_id": "drv_x", "session_id": "ses_missing"},
            headers=_auth(token),
        )
    assert r.status_code == 400
    assert "unknown session_id" in r.json()["detail"]


def test_manual_trigger_success_202(signing_key: bytes) -> None:
    db = FakeSession()
    hub = _Hub()
    app, token = _make_app(signing_key, db, hub)
    db.rows["drives"] = [_drive(media=DriveMediaStatus.LOADED)]
    db.rows["jobs"] = []
    db.rows["sessions"] = [
        Session(
            id="ses_1",
            name="S",
            media_type=MediaType.MOVIE,
            is_builtin=False,
            rip_preset_id="rpr_1",
            output_path_template="{title}.{ext}",
        )
    ]
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/manual",
            json={"drive_id": "drv_x", "session_id": "ses_1"},
            headers=_auth(token),
        )
    assert r.status_code == 202
    assert r.json() == {"drive_id": "drv_x", "session_id": "ses_1"}
    assert any(e["event_type"] == "manual.trigger" for e in hub.events)


# --- update_job --------------------------------------------------------------


def test_update_job_404(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.patch(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA0000000M",
            json={"poster_url_manual": "http://x/y.jpg"},
            headers=_auth(token),
        )
    assert r.status_code == 404


def test_update_job_sets_poster(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    db.rows["jobs"] = [_job(status=JobStatus.RIPPED)]
    with TestClient(app) as client:
        r = client.patch(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001",
            json={"poster_url_manual": "http://x/y.jpg"},
            headers=_auth(token),
        )
    assert r.status_code == 200
    assert r.json()["poster_url_manual"] == "http://x/y.jpg"


# --- resolve -----------------------------------------------------------------


def test_resolve_404(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.post("/api/jobs/job_01JZXR7K3M5Q8N4VWA0000000M/resolve", json={"title": "T"}, headers=_auth(token))
    assert r.status_code == 404


@pytest.mark.parametrize(
    "bad_status",
    [
        JobStatus.CREATED,
        JobStatus.RIPPING,
        JobStatus.ABANDONED,
        JobStatus.FAILED,
    ],
)
def test_resolve_not_in_resolvable_status_409(signing_key: bytes, bad_status: JobStatus) -> None:
    """Statuses where a metadata correction would either be incoherent (CREATED — no scan
    yet) or risk clobbering live state (RIPPING — makemkvcon already in flight) are still
    refused. ABANDONED/FAILED are terminal-with-no-path-forward so a correction there is
    pointless. The IDENTIFIED/RIPPED/RIPPED_PARTIAL post-rip-correction case has its own
    happy-path test below."""
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    db.rows["jobs"] = [_job(status=bad_status)]
    with TestClient(app) as client:
        r = client.post("/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/resolve", json={"title": "T"}, headers=_auth(token))
    assert r.status_code == 409
    assert "not in an identify-resolvable status" in r.json()["detail"]


def test_resolve_success_preserves_scan_and_emits(signing_key: bytes) -> None:
    db = FakeSession()
    hub = _Hub()
    app, token = _make_app(signing_key, db, hub)
    db.rows["jobs"] = [_job(status=JobStatus.AWAITING_USER_ID, meta={"scan_result": {"disc_type": "dvd"}})]
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/resolve",
            json={
                "title": "Blade Runner",
                "year": 1982,
                "external_ids": {"tmdb": "78"},
            },
            headers=_auth(token),
        )
    assert r.status_code == 200
    body = r.json()
    assert body["job"]["status"] == "identified"
    assert body["job"]["title"] == "Blade Runner"
    assert body["job"]["metadata_json"]["scan_result"]["disc_type"] == "dvd"
    assert body["job"]["metadata_json"]["identity"]["external_ids"]["tmdb"] == "78"
    assert body["fan_out"] == []
    types = {e["event_type"] for e in hub.events}
    assert {"identify.resolved", "rip.identify_resolved"} <= types


def test_resolve_new_season_schedules_placement(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    db.rows["jobs"] = [_job(status=JobStatus.AWAITING_USER_ID)]
    placement = _PlacementRecorder()
    _use_placement(app, placement)
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/resolve",
            json={"title": "Some Show", "season": 2},
            headers=_auth(token),
        )
    assert r.status_code == 200
    assert placement.scheduled == ["job_01JZXR7K3M5Q8N4VWA00000001"]


@pytest.mark.parametrize(
    ("body", "placed"), [({"title": "X", "year": 2000}, False), ({"title": "X", "year": 2001}, True)]
)
def test_resolve_places_the_job_again_only_when_its_identity_changed(
    signing_key: bytes, body: dict, placed: bool
) -> None:
    """The identity placement works from (title, year, kind, ids, season, disc): a resolve restating it places
    nothing; one changing it places the job again."""
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    db.rows["jobs"] = [_job(status=JobStatus.RIPPED, title="X", year=2000)]
    placement = _PlacementRecorder()
    _use_placement(app, placement)
    with TestClient(app) as client:
        r = client.post("/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/resolve", json=body, headers=_auth(token))
    assert r.status_code == 200
    assert placement.scheduled == (["job_01JZXR7K3M5Q8N4VWA00000001"] if placed else [])


def _ids_job() -> Any:
    return _job(
        status=JobStatus.IDENTIFIED,
        title="X",
        year=2000,
        meta={
            "identity": {
                "provider": "tmdb",
                "external_ids": {"imdb": "tt0000001", "tmdb": "7", "tvdb": "8", "tvmaze": "9"},
            }
        },
    )


def test_resolve_changed_imdb_clears_derived_ids_and_reschedules(signing_key: bytes) -> None:
    """A different imdb means a different show, so the show ids derived
    from the old one (tvmaze, and tmdb / tvdb unless sent too) are cleared,
    and the ids change reschedules the episode stage."""
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    db.rows["jobs"] = [_ids_job()]
    placement = _PlacementRecorder()
    _use_placement(app, placement)
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/resolve",
            json={"title": "X", "year": 2000, "external_ids": {"imdb": "tt0000002", "tvdb": "80"}},
            headers=_auth(token),
        )
    assert r.status_code == 200
    ids = {k: v for k, v in r.json()["job"]["metadata_json"]["identity"]["external_ids"].items() if v is not None}
    assert ids == {"imdb": "tt0000002", "tvdb": "80"}
    assert placement.scheduled == ["job_01JZXR7K3M5Q8N4VWA00000001"]


def test_resolve_changed_tmdb_alone_clears_the_old_imdb(signing_key: bytes) -> None:
    """Re-sending only a different tmdb names a different show: the old imdb
    (and tvdb / tvmaze) belong to the previous show and are cleared, so no
    provider can re-resolve the old show from them."""
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    db.rows["jobs"] = [_ids_job()]
    placement = _PlacementRecorder()
    _use_placement(app, placement)
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/resolve",
            json={"title": "X", "year": 2000, "external_ids": {"tmdb": "70"}},
            headers=_auth(token),
        )
    assert r.status_code == 200
    ids = {k: v for k, v in r.json()["job"]["metadata_json"]["identity"]["external_ids"].items() if v is not None}
    assert ids == {"tmdb": "70"}
    assert placement.scheduled == ["job_01JZXR7K3M5Q8N4VWA00000001"]


def test_resolve_changed_imdb_forgets_stored_episode_show_ids(signing_key: bytes) -> None:
    job = _ids_job()
    job.metadata_json = {
        **job.metadata_json,
        "identity_claims": {
            "sources": {
                "placement:episode_runtime:tmdb": {"status": "ok", "inputs": {"show_id": "7", "season": 1}},
                "placement:episode_runtime:tvmaze": {"status": "miss", "inputs": {}},
                "hint:volume_label": {"status": "ok", "inputs": {"show_id": "keep"}},
            }
        },
    }
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    db.rows["jobs"] = [job]
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/resolve",
            json={"title": "X", "year": 2000, "external_ids": {"imdb": "tt0000002"}},
            headers=_auth(token),
        )
    assert r.status_code == 200
    sources = db.rows["jobs"][0].metadata_json["identity_claims"]["sources"]
    assert sources["placement:episode_runtime:tmdb"]["inputs"] == {"show_id": None, "season": 1}
    assert sources["placement:episode_runtime:tvmaze"]["inputs"] == {}
    assert sources["hint:volume_label"]["inputs"] == {"show_id": "keep"}  # not a placement


def test_resolve_filling_a_blank_imdb_keeps_tmdb_and_tvdb(signing_key: bytes) -> None:
    """A TMDb-identified job with no imdb gets one; filling a blank id
    names no different show, so tmdb and tvdb are kept."""
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    db.rows["jobs"] = [
        _job(
            status=JobStatus.IDENTIFIED,
            title="X",
            year=2000,
            meta={"identity": {"provider": "tmdb", "external_ids": {"tmdb": "7", "tvdb": "8", "tvmaze": "9"}}},
        )
    ]
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/resolve",
            json={"title": "X", "year": 2000, "external_ids": {"imdb": "tt0000001"}},
            headers=_auth(token),
        )
    assert r.status_code == 200
    ids = {k: v for k, v in r.json()["job"]["metadata_json"]["identity"]["external_ids"].items() if v is not None}
    assert ids == {"imdb": "tt0000001", "tmdb": "7", "tvdb": "8", "tvmaze": "9"}


def test_resolve_restating_the_same_ids_keeps_derived_ids(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    db.rows["jobs"] = [_ids_job()]
    placement = _PlacementRecorder()
    _use_placement(app, placement)
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/resolve",
            json={"title": "X", "year": 2000, "external_ids": {"imdb": "tt0000001", "tmdb": "7"}},
            headers=_auth(token),
        )
    assert r.status_code == 200
    ids = {k: v for k, v in r.json()["job"]["metadata_json"]["identity"]["external_ids"].items() if v is not None}
    assert ids == {"imdb": "tt0000001", "tmdb": "7", "tvdb": "8", "tvmaze": "9"}
    assert placement.scheduled == []


def test_resolve_musicbrainz_id_leaves_show_ids_alone(signing_key: bytes) -> None:
    """A musicbrainz_release id names no show: it is stored, and no derived
    show id is cleared."""
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    db.rows["jobs"] = [_ids_job()]
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/resolve",
            json={
                "title": "X",
                "year": 2000,
                "external_ids": {"musicbrainz_release": "f5093c06-23e3-404f-aeaa-40f72885ee3a"},
            },
            headers=_auth(token),
        )
    assert r.status_code == 200
    ids = {k: v for k, v in r.json()["job"]["metadata_json"]["identity"]["external_ids"].items() if v is not None}
    assert ids == {
        "imdb": "tt0000001",
        "tmdb": "7",
        "tvdb": "8",
        "tvmaze": "9",
        "musicbrainz_release": "f5093c06-23e3-404f-aeaa-40f72885ee3a",
    }


def test_resolve_without_a_placement_runner_configured_skips_scheduling(signing_key: bytes) -> None:
    """No `app.state.placement` (every other resolve test in this
    module): the dependency returns None and resolve proceeds exactly as
    when no stage runner is configured."""
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    db.rows["jobs"] = [_job(status=JobStatus.AWAITING_USER_ID)]
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/resolve",
            json={"title": "Some Show", "season": 2},
            headers=_auth(token),
        )
    assert r.status_code == 200


def test_resolve_cd_writes_structured_metadata(signing_key: bytes) -> None:
    """Resolve for a CD whose MusicBrainz lookup missed: the UI's
    IdentifyDiscDialog posts artist + album + per-track tracks[]; the
    resolve endpoint stores them under metadata_json's typed `music`
    section so the music path template
    (`{artist}/{album}/{track} - {track_title} - ...`) can expand against
    them when transcode fans out."""
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    db.rows["jobs"] = [
        _job(
            status=JobStatus.AWAITING_USER_ID,
            meta={
                "scan_result": {
                    "disc_type": "cd",
                    "titles": [
                        {"index": 1, "duration_seconds": 180},
                        {"index": 2, "duration_seconds": 220},
                    ],
                }
            },
        )
    ]
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/resolve",
            json={
                "title": "Animals",
                "year": 1977,
                "music": {
                    "artist": "Pink Floyd",
                    "album": "Animals",
                    "tracks": [{"title": "Dogs"}, {"title": "Pigs"}],
                },
            },
            headers=_auth(token),
        )
    assert r.status_code == 200
    body = r.json()
    assert body["job"]["status"] == "identified"
    assert body["job"]["title"] == "Animals"
    assert body["job"]["year"] == 1977
    md = body["job"]["metadata_json"]
    assert md["music"]["artist"] == "Pink Floyd"
    assert md["music"]["album"] == "Animals"
    assert md["music"]["tracks"] == [
        {"title": "Dogs", "position": None, "length_ms": None, "disc_number": None, "genres": []},
        {"title": "Pigs", "position": None, "length_ms": None, "disc_number": None, "genres": []},
    ]
    assert "artist" not in md  # nothing lands top-level
    # scan_result is still preserved alongside the user-supplied metadata.
    assert md["scan_result"]["disc_type"] == "cd"


def test_resolve_rejects_unknown_keys(signing_key: bytes) -> None:
    """The free-form metadata bag is gone: an unrecognized top-
    level key is a caller bug, not silently-dropped data."""
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    db.rows["jobs"] = [_job(status=JobStatus.AWAITING_USER_ID, meta={})]
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/resolve",
            json={"title": "Fixed Title", "metadata": {"season": 3}},
            headers=_auth(token),
        )
    assert r.status_code == 422


def test_resolve_music_lands_in_typed_section(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    db.rows["jobs"] = [_job(status=JobStatus.AWAITING_USER_ID, meta={})]
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/resolve",
            json={
                "title": "Abbey Road",
                "music": {
                    "artist": "The Beatles",
                    "album": "Abbey Road",
                    "tracks": [{"title": "Come Together"}],
                },
            },
            headers=_auth(token),
        )
    assert r.status_code == 200
    md = r.json()["job"]["metadata_json"]
    assert md["music"]["artist"] == "The Beatles"
    assert "artist" not in md  # nothing lands top-level


def test_resolve_title_only_keeps_existing_music_section(signing_key: bytes) -> None:
    """A partial edit (title only) must not wipe a previously-resolved
    music section."""
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    db.rows["jobs"] = [
        _job(
            status=JobStatus.IDENTIFIED,
            meta={"music": {"artist": "The Beatles", "album": "Abbey Road", "tracks": []}},
        )
    ]
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/resolve",
            json={"title": "Renamed"},
            headers=_auth(token),
        )
    assert r.status_code == 200
    md = r.json()["job"]["metadata_json"]
    assert md["music"]["artist"] == "The Beatles"


def test_resolve_accepts_ripped_awaiting_identify(signing_key: bytes) -> None:
    """Resolving a ripped placeholder promotes it to RIPPED — the rip is
    already done, so IDENTIFIED (a pre-rip status) would be wrong."""
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    db.rows["jobs"] = [_job(status=JobStatus.RIPPED_AWAITING_IDENTIFY, meta={})]
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/resolve",
            json={"title": "Home Movie", "year": 2020},
            headers=_auth(token),
        )
    assert r.status_code == 200
    body = r.json()
    assert body["job"]["status"] == "ripped"
    assert body["job"]["title"] == "Home Movie"
    assert body["fan_out"] == []


def test_resolve_success_without_preserved_scan(signing_key: bytes) -> None:
    """job.metadata_json starts empty and the caller sends no typed sections —
    the round-tripped bag stays free of scan_result / music / identity."""
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    db.rows["jobs"] = [_job(status=JobStatus.AWAITING_USER_ID, meta={})]
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/resolve",
            json={"title": "Solaris"},
            headers=_auth(token),
        )
    assert r.status_code == 200
    body = r.json()
    md = body["job"]["metadata_json"]
    assert md.get("scan_result") is None
    assert md.get("music") is None
    assert md.get("identity") is None


@pytest.mark.parametrize("status_in", [JobStatus.IDENTIFIED, JobStatus.RIPPED, JobStatus.RIPPED_PARTIAL])
def test_resolve_post_rip_correction_preserves_status(signing_key: bytes, status_in: JobStatus) -> None:
    """A post-rip title correction: a MakeMKV volume-label fallback (or stale TMDB hit) lands
    a wrong title on a job that auto-identify considers successful. The user fixes title +
    year via the same /resolve endpoint. Status must NOT flip back to IDENTIFIED — a RIPPED
    job stays RIPPED. Fan-out is a no-op because there are no WAITING_IDENTIFY apps."""
    db = FakeSession()
    hub = _Hub()
    app, token = _make_app(signing_key, db, hub)
    db.rows["jobs"] = [
        _job(
            status=status_in,
            title="Sintel_NTSC",
            year=None,
            meta={"tmdb_id": 99, "scan_result": {"disc_type": "dvd"}},
        )
    ]
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/resolve",
            json={"title": "Sintel", "year": 2010},
            headers=_auth(token),
        )
    assert r.status_code == 200
    body = r.json()
    assert body["job"]["status"] == status_in.value
    assert body["job"]["title"] == "Sintel"
    assert body["job"]["year"] == 2010
    # Merge semantics: a typed ResolveRequest with no metadata sections did
    # NOT wipe existing keys (including the pre-typed-section extra key
    # tmdb_id, kept alive by JobMetadata's extra="allow").
    md = body["job"]["metadata_json"]
    assert md["tmdb_id"] == 99
    assert md["scan_result"]["disc_type"] == "dvd"
    assert body["fan_out"] == []
    # identify.resolved still fires so any WS subscriber learns about the correction.
    types = {e["event_type"] for e in hub.events}
    assert {"identify.resolved", "rip.identify_resolved"} <= types


def test_resolve_ripped_partial_placeholder_clears_unidentified_flag(signing_key: bytes) -> None:
    """Resolving a RIPPED_PARTIAL placeholder must clear
    the spent `unidentified` flag too. RIPPED_PARTIAL stays in the PRESERVE
    bucket (partiality wins over the placeholder status -- see rip-complete),
    so the pop must run on both the PROMOTE and PRESERVE branches, or a resolved
    partial placeholder keeps flags.unidentified=true forever."""
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    db.rows["jobs"] = [
        _job(
            status=JobStatus.RIPPED_PARTIAL,
            title="MY_DISC",
            year=None,
            meta={"flags": {"unidentified": True}},
        )
    ]
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/resolve",
            json={"title": "Iron Man", "year": 2008},
            headers=_auth(token),
        )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["job"]["status"] == "ripped_partial"  # status unchanged (PRESERVE)
    # Cleared per flag_is_set's semantics: the key may still be present as
    # False (JobMetadata's Flags model default) or absent entirely -- either
    # way it must no longer read as "set".
    assert not (body["job"]["metadata_json"].get("flags") or {}).get("unidentified")
    assert not (db.rows["jobs"][0].metadata_json.get("flags") or {}).get("unidentified")


def test_resolve_external_ids_overlay_existing_identity(signing_key: bytes) -> None:
    """req.external_ids overlays the existing identity.external_ids section
    field-by-field, not a wholesale replace. Sending only a DIFFERENT tmdb
    names a different title, so the old imdb is stale and cleared;
    same-show partial updates keep the other ids (see the blank-id and restate
    tests). Non-overlapping sections (scan_result) are preserved."""
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    db.rows["jobs"] = [
        _job(
            status=JobStatus.IDENTIFIED,
            meta={
                "identity": {"provider": "tmdb", "external_ids": {"tmdb": "99", "imdb": "tt0111161"}},
                "scan_result": {"disc_type": "dvd"},
            },
        )
    ]
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/resolve",
            json={"title": "T", "external_ids": {"tmdb": "42"}},
            headers=_auth(token),
        )
    assert r.status_code == 200
    md = r.json()["job"]["metadata_json"]
    assert md["identity"]["external_ids"]["tmdb"] == "42"  # overwritten
    assert "imdb" not in md["identity"]["external_ids"]  # belonged to the old title
    assert md["identity"]["provider"] == "tmdb"  # preserved
    assert md["scan_result"]["disc_type"] == "dvd"  # preserved


_WORK_IDS = {"imdb": "tt0071003", "tvdb": "77170"}


def _job_with_work_ids() -> Job:
    """An identified job whose ids come from the work claim, which also states a tvdb id."""
    claims = {"sources": {"work:weighted_search": {"status": "ok", "job": {"title": "K", "external_ids": _WORK_IDS}}}}
    job = _job(
        status=JobStatus.IDENTIFIED,
        meta={"identity": {"provider": "tmdb", "external_ids": dict(_WORK_IDS)}, "identity_claims": claims},
    )
    job.identity_provenance = {"external_ids": "work:weighted_search"}
    return job


def _resolve_ids(client: TestClient, token: str, ids: dict[str, str | None]) -> dict[str, Any]:
    r = client.post(
        "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/resolve",
        json={"title": "K", "external_ids": ids},
        headers=_auth(token),
    )
    assert r.status_code == 200, r.text
    return r.json()["job"]["metadata_json"]


def test_a_cleared_id_stays_cleared_over_a_lower_claim_and_comes_back_when_set(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    job = _job_with_work_ids()
    db.rows["jobs"] = [job]
    with TestClient(app) as client:
        md = _resolve_ids(client, token, {"tvdb": None})
        # The work claim still states tvdb; the operator's clear keeps it off the job.
        assert md["identity"]["external_ids"] == {"imdb": "tt0071003"}
        assert md["identity_claims"]["sources"]["manual"]["job"]["cleared_ids"] == ["tvdb"]
        md = _resolve_ids(client, token, {"tvdb": "999"})
    assert md["identity"]["external_ids"] == {"imdb": "tt0071003", "tvdb": "999"}
    assert md["identity_claims"]["sources"]["manual"]["job"].get("cleared_ids") is None


def test_a_clear_survives_a_reidentify(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    job = _job_with_work_ids()
    db.rows["jobs"] = [job]
    with TestClient(app) as client:
        _resolve_ids(client, token, {"tvdb": None})
    # A re-identify keeps the operator's claim and replaces the work's; the new work still states tvdb.
    claims = clear_for_reidentify(claims_of(job), discard_manual=False)
    new_work = {"imdb": "tt0071003", "tvdb": "1", "tmdb": "5"}
    claims.sources["work:weighted_search"] = SourceClaims(job=JobClaim(external_ids=new_work))
    ids = resolve(claims, profile=PROFILES[IdentifyProfileId.TV]).job["external_ids"].value
    assert ids == {"imdb": "tt0071003", "tmdb": "5"}


def _pick(client: TestClient, token: str, ids: dict[str, str]) -> dict[str, Any]:
    r = client.post(
        "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/resolve",
        json={"title": "K", "media_type": "tv", "external_ids": ids, "match": {"provider": "tmdb"}},
        headers=_auth(token),
    )
    assert r.status_code == 200, r.text
    return r.json()["job"]["metadata_json"]


def test_picking_another_show_drops_the_old_shows_ids_and_a_later_fill_shows(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    job = _job_with_work_ids()
    job.metadata_json["identity_claims"]["sources"][ID_FILL_SOURCE] = {"job": {"external_ids": {"tvmaze": "7"}}}
    db.rows["jobs"] = [job]
    with TestClient(app) as client:
        md = _pick(client, token, {"imdb": "tt9999999", "tmdb": "5", "tmdb_kind": "tv"})
    # The old show's tvdb and tvmaze are gone, with no clear recorded: the work and fill claims lost their ids.
    assert md["identity"]["external_ids"] == {"imdb": "tt9999999", "tmdb": "5", "tmdb_kind": "tv"}
    sources = md["identity_claims"]["sources"]
    assert sources["work:weighted_search"]["job"].get("external_ids") is None and ID_FILL_SOURCE not in sources
    assert "external_ids" not in claims_of(job).sources["work:weighted_search"].job.model_fields_set
    assert sources["manual"]["job"].get("cleared_ids") is None
    # A later lookup's tvdb for the new show shows through.
    found = {"imdb": "tt9999999", "tmdb": "5", "tmdb_kind": "tv", "tvdb": "1"}
    assert merge_new_ids(job, found, now=datetime.now(timezone.utc))
    ids = resolve(claims_of(job), profile=PROFILES[IdentifyProfileId.TV]).job["external_ids"].value
    assert ids == {"imdb": "tt9999999", "tmdb": "5", "tmdb_kind": "tv", "tvdb": "1"}


def test_picking_the_same_show_drops_nothing(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    job = _job_with_work_ids()
    db.rows["jobs"] = [job]
    with TestClient(app) as client:
        md = _pick(client, token, {"imdb": "tt0071003", "tmdb": "5", "tmdb_kind": "tv"})
    assert md["identity"]["external_ids"] == {"imdb": "tt0071003", "tvdb": "77170", "tmdb": "5", "tmdb_kind": "tv"}
    assert md["identity_claims"]["sources"]["work:weighted_search"]["job"]["external_ids"] == _WORK_IDS


def test_resolve_explicit_null_external_id_clears_it(signing_key: bytes) -> None:
    """Sending an external_ids key as explicit null CLEARS the stored id -- distinct from omitting the key entirely
    (which keeps it, covered by test_resolve_external_ids_overlay_existing_identity)."""
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    db.rows["jobs"] = [
        _job(
            status=JobStatus.IDENTIFIED,
            meta={
                "identity": {"provider": "tmdb", "external_ids": {"tmdb": "99", "imdb": "tt0111161"}},
            },
        )
    ]
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/resolve",
            json={"title": "T", "external_ids": {"imdb": None}},
            headers=_auth(token),
        )
    assert r.status_code == 200, r.text
    md = r.json()["job"]["metadata_json"]
    assert "imdb" not in md["identity"]["external_ids"]  # explicit null clears
    assert md["identity"]["external_ids"]["tmdb"] == "99"  # untouched field survives


# --- apply_session exception mapping (happy/collision in test_apply_session) --


def _apply_app(signing_key: bytes, db: FakeSession, monkeypatch: pytest.MonkeyPatch, fn: Any) -> tuple[FastAPI, str]:
    app, token = _make_app(signing_key, db)
    db.rows["jobs"] = [_job(status=JobStatus.RIPPED)]
    monkeypatch.setattr(jobs_router, "apply_session_internal", fn)
    return app, token


def test_apply_session_job_404(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA0000000M/transcode", json={"session_id": "s"}, headers=_auth(token)
        )
    assert r.status_code == 404


def test_apply_session_unknown_session_400(signing_key: bytes, monkeypatch: pytest.MonkeyPatch) -> None:
    db = FakeSession()

    async def _raise(*_a: Any, **_k: Any) -> None:
        raise SessionNotFoundError("s")

    app, token = _apply_app(signing_key, db, monkeypatch, _raise)
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/transcode", json={"session_id": "s"}, headers=_auth(token)
        )
    assert r.status_code == 400
    assert "unknown session_id" in r.json()["detail"]


def test_apply_session_template_error_422(signing_key: bytes, monkeypatch: pytest.MonkeyPatch) -> None:
    db = FakeSession()

    async def _raise(*_a: Any, **_k: Any) -> None:
        raise TemplateValidationError("bad template")

    app, token = _apply_app(signing_key, db, monkeypatch, _raise)
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/transcode", json={"session_id": "s"}, headers=_auth(token)
        )
    assert r.status_code == 422
    assert "bad template" in r.json()["detail"]


def test_apply_session_integrity_error_409(signing_key: bytes, monkeypatch: pytest.MonkeyPatch) -> None:
    db = FakeSession()

    async def _raise(*_a: Any, **_k: Any) -> None:
        raise IntegrityError("stmt", {}, Exception("dup"))

    app, token = _apply_app(signing_key, db, monkeypatch, _raise)
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/transcode", json={"session_id": "s"}, headers=_auth(token)
        )
    assert r.status_code == 409
    assert "concurrent application" in r.json()["detail"]


def test_apply_session_collisions_409(signing_key: bytes, monkeypatch: pytest.MonkeyPatch) -> None:
    db = FakeSession()
    from arm_common.schemas import CollisionInfo

    async def _outcome(*_a: Any, **_k: Any) -> ApplySessionOutcome:
        return ApplySessionOutcome(
            application=None,
            tasks=[],
            collisions=[
                CollisionInfo(
                    output_path="a.mkv",
                    existing_task_id="txt_1",
                    on_filesystem=False,
                    reason="existing_task",
                )
            ],
            idempotent=False,
            skipped_reason="collisions",
        )

    app, token = _apply_app(signing_key, db, monkeypatch, _outcome)
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/transcode", json={"session_id": "s"}, headers=_auth(token)
        )
    assert r.status_code == 409
    assert r.json()["detail"]["message"] == "output_path collisions detected"
    assert r.json()["detail"]["collisions"][0]["output_path"] == "a.mkv"


def test_apply_session_success(signing_key: bytes, monkeypatch: pytest.MonkeyPatch) -> None:
    db = FakeSession()

    async def _outcome(*_a: Any, **_k: Any) -> ApplySessionOutcome:
        return ApplySessionOutcome(
            application=SessionApplication(
                id="sap_1",
                session_id="ses_1",
                job_id="job_01JZXR7K3M5Q8N4VWA00000001",
                status=SessionApplicationStatus.QUEUED,
                overwrite=False,
            ),
            tasks=[],
            collisions=[],
            idempotent=True,
            skipped_reason=None,
        )

    app, token = _apply_app(signing_key, db, monkeypatch, _outcome)
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/transcode", json={"session_id": "ses_1"}, headers=_auth(token)
        )
    assert r.status_code == 200
    body = r.json()
    assert body["session_application"]["id"] == "sap_1"
    assert body["idempotent"] is True
    assert body["collisions"] == []


# --- update_job track editing ------------------------------------------------


_JOB_ID_A = "job_00000000000000000000000001"  # 26-char Crockford body
_JOB_ID_B = "job_00000000000000000000000002"
_TRK_ID_A = "trk_00000000000000000000000001"
_DRV_ID_A = "drv_00000000000000000000000001"


def _claimed(job: Job, **fields: Any) -> None:
    """Give the job identity values as identify stores them: a disc-text claim, applied with its provenance."""
    source = "hint:volume_label"
    put_source(job, source, SourceClaims(job=JobClaim(**fields)))
    for name, value in fields.items():
        apply_job_winner(job, name, WinningClaim(value, source))


def _seed_job_with_track(db: FakeSession, *, job_id: str = _JOB_ID_A, track_id: str = _TRK_ID_A) -> None:
    db.rows.setdefault("jobs", []).append(
        Job(
            id=job_id,
            drive_id=_DRV_ID_A,
            disc_type=DiscType.DVD,
            status=JobStatus.RIPPED,
            title="Box Set",
            resumed_from_crash=False,
            metadata_json={},
        )
    )
    db.rows.setdefault("tracks", []).append(
        Track(id=track_id, job_id=job_id, kind=TrackKind.VIDEO_TITLE, index=1, source_ref="0")
    )


def test_update_job_edits_track_fields(signing_key: bytes) -> None:
    db = FakeSession()
    _seed_job_with_track(db)
    hub = _Hub()
    app, token = _make_app(signing_key, db, hub=hub)
    body = {
        "tracks": [
            {
                "track_id": _TRK_ID_A,
                "title": "Pilot",
                "episode_number": 1,
                "episode_name": "Pilot",
                "excluded": False,
                "custom_filename": "S01E01",
            }
        ]
    }
    with TestClient(app) as c:
        r = c.patch(f"/api/jobs/{_JOB_ID_A}", json=body, headers=_auth(token))
    assert r.status_code == 200, r.text
    track = db.rows["tracks"][0]
    assert track.title == "Pilot"
    assert track.episode_number == 1
    assert track.episode_name == "Pilot"
    assert track.custom_filename == "S01E01"
    assert any(e["event_type"] == "track.updated" for e in hub.events)


def test_update_job_track_partial_leaves_others(signing_key: bytes) -> None:
    db = FakeSession()
    _seed_job_with_track(db)
    record_manual_track(db.rows["jobs"][0], db.rows["tracks"][0], {"episode_name": "Old"})
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.patch(
            f"/api/jobs/{_JOB_ID_A}", json={"tracks": [{"track_id": _TRK_ID_A, "title": "New"}]}, headers=_auth(token)
        )
    assert r.status_code == 200, r.text
    assert db.rows["tracks"][0].title == "New"
    assert db.rows["tracks"][0].episode_name == "Old"


def test_update_job_track_unknown_track_404(signing_key: bytes) -> None:
    db = FakeSession()
    _seed_job_with_track(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.patch(
            f"/api/jobs/{_JOB_ID_A}", json={"tracks": [{"track_id": "trk_nope", "title": "X"}]}, headers=_auth(token)
        )
    assert r.status_code == 404
    assert db.rows["tracks"][0].title is None


def test_update_job_track_unknown_field_422(signing_key: bytes) -> None:
    db = FakeSession()
    _seed_job_with_track(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.patch(
            f"/api/jobs/{_JOB_ID_A}", json={"tracks": [{"track_id": _TRK_ID_A, "bogus": 1}]}, headers=_auth(token)
        )
    assert r.status_code == 422


def test_update_job_track_scoped_to_job_404(signing_key: bytes) -> None:
    db = FakeSession()
    _seed_job_with_track(db)
    db.rows["jobs"].append(
        Job(
            id=_JOB_ID_B,
            drive_id=_DRV_ID_A,
            disc_type=DiscType.DVD,
            status=JobStatus.RIPPED,
            resumed_from_crash=False,
            metadata_json={},
        )
    )
    db.rows["tracks"].append(
        Track(id="trk_other", job_id=_JOB_ID_B, kind=TrackKind.VIDEO_TITLE, index=1, source_ref="0")
    )
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.patch(
            f"/api/jobs/{_JOB_ID_A}", json={"tracks": [{"track_id": "trk_other", "title": "X"}]}, headers=_auth(token)
        )
    assert r.status_code == 404


def test_update_job_edits_multiple_tracks(signing_key: bytes) -> None:
    db = FakeSession()
    _seed_job_with_track(db)  # job + _TRK_ID_A (index 1)
    _TRK_ID_B = "trk_00000000000000000000000002"
    db.rows["tracks"].append(Track(id=_TRK_ID_B, job_id=_JOB_ID_A, kind=TrackKind.VIDEO_TITLE, index=2, source_ref="1"))
    hub = _Hub()
    app, token = _make_app(signing_key, db, hub=hub)
    body = {
        "tracks": [
            {"track_id": _TRK_ID_A, "episode_number": 1, "episode_name": "Pilot"},
            {"track_id": _TRK_ID_B, "episode_number": 2, "episode_name": "Part Two"},
        ]
    }
    with TestClient(app) as c:
        r = c.patch(f"/api/jobs/{_JOB_ID_A}", json=body, headers=_auth(token))
    assert r.status_code == 200, r.text
    by_id = {t.id: t for t in db.rows["tracks"]}
    assert by_id[_TRK_ID_A].episode_number == 1
    assert by_id[_TRK_ID_A].episode_name == "Pilot"
    assert by_id[_TRK_ID_B].episode_number == 2
    assert by_id[_TRK_ID_B].episode_name == "Part Two"
    updated = [e for e in hub.events if e["event_type"] == "track.updated"]
    assert len(updated) == 2


# --- update_job identity edits become manual proposals (identity core) ------


def test_patch_track_identity_edit_is_manual_claim_with_provenance(signing_key: bytes) -> None:
    db = FakeSession()
    _seed_job_with_track(db)
    db.rows["tracks"][0].source_ref = "1"
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.patch(
            f"/api/jobs/{_JOB_ID_A}",
            json={"tracks": [{"track_id": _TRK_ID_A, "episode_number": 5}]},
            headers=_auth(token),
        )
    assert r.status_code == 200, r.text
    track = db.rows["tracks"][0]
    assert track.episode_number == 5
    assert track.identity_provenance == {"episode_number": "manual"}
    claims = db.rows["jobs"][0].metadata_json["identity_claims"]["sources"]["manual"]
    assert claims["tracks"]["1"] == {"episode": 5}


def test_patch_manual_clear_beats_disc_map(signing_key: bytes) -> None:
    db = FakeSession()
    _seed_job_with_track(db)
    job = db.rows["jobs"][0]
    job.metadata_json = {
        "identity_claims": {"sources": {"placement:disc_map": {"tracks": {"1": {"episode_name": "Pilot"}}}}}
    }
    track = db.rows["tracks"][0]
    track.source_ref = "1"
    track.episode_name = "Pilot"
    track.identity_provenance = {"episode_name": "placement:disc_map"}
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.patch(
            f"/api/jobs/{_JOB_ID_A}",
            json={"tracks": [{"track_id": _TRK_ID_A, "episode_name": None}]},
            headers=_auth(token),
        )
    assert r.status_code == 200, r.text
    track = db.rows["tracks"][0]
    assert track.episode_name is None
    assert track.identity_provenance == {"episode_name": "manual"}


def test_patch_revert_hands_field_back_to_disc_map(signing_key: bytes) -> None:
    db = FakeSession()
    _seed_job_with_track(db)
    job = db.rows["jobs"][0]
    job.metadata_json = {
        "identity_claims": {
            "sources": {
                "placement:disc_map": {"tracks": {"1": {"episode_name": "Pilot"}}},
                "manual": {"tracks": {"1": {"episode_name": None}}},
            }
        }
    }
    track = db.rows["tracks"][0]
    track.source_ref = "1"
    track.episode_name = None
    track.identity_provenance = {"episode_name": "manual"}
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.patch(
            f"/api/jobs/{_JOB_ID_A}",
            json={"tracks": [{"track_id": _TRK_ID_A, "revert_fields": ["episode_name"]}]},
            headers=_auth(token),
        )
    assert r.status_code == 200, r.text
    track = db.rows["tracks"][0]
    assert track.episode_name == "Pilot"
    assert track.identity_provenance == {"episode_name": "placement:disc_map"}


def test_patch_track_edition_is_stored_as_a_manual_proposal(signing_key: bytes) -> None:
    db = FakeSession()
    _seed_job_with_track(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.patch(
            f"/api/jobs/{_JOB_ID_A}",
            json={"tracks": [{"track_id": _TRK_ID_A, "edition": "Director's Cut"}]},
            headers=_auth(token),
        )
    assert r.status_code == 200, r.text
    track = db.rows["tracks"][0]
    assert track.edition == "Director's Cut"
    assert track.identity_provenance == {"edition": "manual"}


def test_patch_revert_role_hands_the_category_back_to_the_automatic_sources(signing_key: bytes) -> None:
    """Auto on a row's Category select: a manual role is set, then reverted, and the track is back to no role."""
    db = FakeSession()
    _seed_job_with_track(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.patch(
            f"/api/jobs/{_JOB_ID_A}",
            json={"tracks": [{"track_id": _TRK_ID_A, "role": "trailer"}]},
            headers=_auth(token),
        )
        assert r.status_code == 200, r.text
        assert db.rows["tracks"][0].role == TrackRole.TRAILER
        assert db.rows["tracks"][0].identity_provenance == {"role": "manual"}
        r = c.patch(
            f"/api/jobs/{_JOB_ID_A}",
            json={"tracks": [{"track_id": _TRK_ID_A, "revert_fields": ["role"]}]},
            headers=_auth(token),
        )
    assert r.status_code == 200, r.text
    assert db.rows["tracks"][0].role is None


def test_patch_revert_drops_the_manual_edition(signing_key: bytes) -> None:
    db = FakeSession()
    _seed_job_with_track(db)
    db.rows["jobs"][0].metadata_json = {
        "identity_claims": {"sources": {"manual": {"tracks": {"0": {"edition": "Extended"}}}}}
    }
    track = db.rows["tracks"][0]
    track.edition = "Extended"
    track.identity_provenance = {"edition": "manual"}
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.patch(
            f"/api/jobs/{_JOB_ID_A}",
            json={"tracks": [{"track_id": _TRK_ID_A, "revert_fields": ["edition"]}]},
            headers=_auth(token),
        )
    assert r.status_code == 200, r.text
    assert db.rows["tracks"][0].edition is None


def test_patch_null_edition_clears_a_manual_edition(signing_key: bytes) -> None:
    """A blanked Edition field sends null: the operator's earlier edition is
    gone from the track (and so from the output names)."""
    db = FakeSession()
    _seed_job_with_track(db)
    db.rows["jobs"][0].metadata_json = {
        "identity_claims": {"sources": {"manual": {"tracks": {"0": {"edition": "Directors Cut"}}}}}
    }
    track = db.rows["tracks"][0]
    track.edition = "Directors Cut"
    track.identity_provenance = {"edition": "manual"}
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.patch(
            f"/api/jobs/{_JOB_ID_A}",
            json={"tracks": [{"track_id": _TRK_ID_A, "edition": None}]},
            headers=_auth(token),
        )
    assert r.status_code == 200, r.text
    assert db.rows["tracks"][0].edition is None


def test_patch_revert_with_no_other_proposer_resets_to_default(signing_key: bytes) -> None:
    db = FakeSession()
    _seed_job_with_track(db)
    job = db.rows["jobs"][0]
    job.metadata_json = {"identity_claims": {"sources": {"manual": {"tracks": {"1": {"episode": 5}}}}}}
    track = db.rows["tracks"][0]
    track.source_ref = "1"
    track.episode_number = 5
    track.identity_provenance = {"episode_number": "manual"}
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.patch(
            f"/api/jobs/{_JOB_ID_A}",
            json={"tracks": [{"track_id": _TRK_ID_A, "revert_fields": ["episode_number"]}]},
            headers=_auth(token),
        )
    assert r.status_code == 200, r.text
    assert db.rows["tracks"][0].episode_number is None


def test_patch_sibling_edit_keeps_migrated_legacy_exclusion(signing_key: bytes) -> None:
    """Post-0039 shape of a legacy job: the disc map selects track 1, but the
    operator excluded it before the upgrade, so 0039 seeded a manual
    `selected=false`. Editing a sibling runs the resolver over every track;
    track 1 must stay excluded."""
    db = FakeSession()
    _seed_job_with_track(db)
    job = db.rows["jobs"][0]
    job.metadata_json = {
        "identity_claims": {
            "sources": {
                "placement:disc_map": {"tracks": {"1": {"selected": True, "role": "main"}}},
                "manual": {"tracks": {"1": {"selected": False}}},
            }
        }
    }
    legacy = db.rows["tracks"][0]
    legacy.source_ref = "1"
    legacy.excluded = True
    legacy.role = TrackRole.MAIN
    sibling_id = "trk_00000000000000000000000002"
    db.rows["tracks"].append(
        Track(id=sibling_id, job_id=_JOB_ID_A, kind=TrackKind.VIDEO_TITLE, index=2, source_ref="2")
    )
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.patch(
            f"/api/jobs/{_JOB_ID_A}",
            json={"tracks": [{"track_id": sibling_id, "custom_filename": "Bonus"}]},
            headers=_auth(token),
        )
    assert r.status_code == 200, r.text
    legacy = db.rows["tracks"][0]
    assert legacy.excluded is True
    assert legacy.identity_provenance == {"role": "placement:disc_map", "excluded": "manual"}
    assert db.rows["tracks"][1].custom_filename == "Bonus"


def test_patch_emits_track_updated_for_resolver_changed_sibling(signing_key: bytes) -> None:
    """PATCHing track "1" (a plain identity edit) runs the
    resolver over every track on the job; track "2" carries a thediscdb
    episode claim that was never applied and picks one up here. Both track
    ids must get exactly one track.updated event."""
    db = FakeSession()
    _seed_job_with_track(db)
    job = db.rows["jobs"][0]
    job.metadata_json = {"identity_claims": {"sources": {"placement:disc_map": {"tracks": {"2": {"episode": 7}}}}}}
    track1 = db.rows["tracks"][0]
    track1.source_ref = "1"
    sibling_id = "trk_00000000000000000000000002"
    db.rows["tracks"].append(
        Track(id=sibling_id, job_id=_JOB_ID_A, kind=TrackKind.VIDEO_TITLE, index=2, source_ref="2")
    )
    hub = _Hub()
    app, token = _make_app(signing_key, db, hub=hub)
    with TestClient(app) as c:
        r = c.patch(
            f"/api/jobs/{_JOB_ID_A}",
            json={"tracks": [{"track_id": _TRK_ID_A, "custom_filename": "Bonus"}]},
            headers=_auth(token),
        )
    assert r.status_code == 200, r.text
    sibling = db.rows["tracks"][1]
    assert sibling.episode_number == 7
    updated_ids = [e["payload"]["track_id"] for e in hub.events if e["event_type"] == "track.updated"]
    assert updated_ids.count(_TRK_ID_A) == 1
    assert updated_ids.count(sibling_id) == 1
    assert len(updated_ids) == 2


def test_patch_plain_fields_still_set_directly(signing_key: bytes) -> None:
    db = FakeSession()
    _seed_job_with_track(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.patch(
            f"/api/jobs/{_JOB_ID_A}",
            json={"tracks": [{"track_id": _TRK_ID_A, "year": 1999}]},
            headers=_auth(token),
        )
    assert r.status_code == 200, r.text
    assert db.rows["tracks"][0].year == 1999
    assert "identity_claims" not in db.rows["jobs"][0].metadata_json


def test_patch_job_disc_fields_are_manual_claims(signing_key: bytes) -> None:
    db = FakeSession()
    _seed_job_with_track(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.patch(f"/api/jobs/{_JOB_ID_A}", json={"disc_number": 2, "disc_total": 4}, headers=_auth(token))
    assert r.status_code == 200, r.text
    job = db.rows["jobs"][0]
    assert (job.disc_number, job.disc_total) == (2, 4)
    assert job.identity_provenance == {"disc_number": "manual", "disc_total": "manual"}


def test_patch_disc_number_change_places_the_job_again_as_an_operator_disc_edit(signing_key: bytes) -> None:
    """A manual disc edit is new facts about the disc: the job is settled and placed again (`replace` with the
    operator_disc trigger), never identified again."""
    db = FakeSession()
    _seed_job_with_track(db)
    app, token = _make_app(signing_key, db)
    placement = RecordingPlacement()
    install(app, placement=placement, providers=app.state.test_providers)
    with TestClient(app) as c:
        r = c.patch(f"/api/jobs/{_JOB_ID_A}", json={"disc_number": 2}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert placement.scheduled == [(_JOB_ID_A, "operator_disc")]


def test_patch_of_a_track_alone_settles_without_placing_again(signing_key: bytes) -> None:
    db = FakeSession()
    _seed_job_with_track(db)
    app, token = _make_app(signing_key, db)
    placement = RecordingPlacement()
    install(app, placement=placement, providers=app.state.test_providers)
    with TestClient(app) as c:
        r = c.patch(
            f"/api/jobs/{_JOB_ID_A}",
            json={"tracks": [{"track_id": _TRK_ID_A, "episode_name": "Mine"}]},
            headers=_auth(token),
        )
    assert r.status_code == 200, r.text
    assert db.rows["tracks"][0].identity_provenance == {"episode_name": "manual"}
    assert placement.scheduled == []


def test_resolve_manual_season_beats_the_label_hint_season(signing_key: bytes) -> None:
    """The label read season 1 (a hint claim); the operator's season 2 is a manual claim and wins, and keeps winning
    when the job is settled again."""
    db = FakeSession()
    job = _job(
        status=JobStatus.AWAITING_REVIEW,
        title="Show",
        meta={"identity_claims": {"sources": {"hint:volume_label": {"job": {"title": "Show", "season": 1}}}}},
    )
    job.season = 1
    job.identity_provenance = {"title": "hint:volume_label", "season": "hint:volume_label"}
    db.rows["jobs"] = [job]
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.post(f"/api/jobs/{job.id}/resolve", json={"title": "Show", "season": 2}, headers=_auth(token))
        assert r.status_code == 200, r.text
        assert (job.season, job.identity_provenance["season"]) == (2, "manual")
        client.portal.call(app.state.identify.settle, db, job, "placement")
    assert (job.season, job.identity_provenance["season"]) == (2, "manual")
    assert job.metadata_json["identity_claims"]["sources"]["hint:volume_label"]["job"]["season"] == 1


def test_patch_locks_the_job_row_before_its_tracks(signing_key: bytes) -> None:
    """PATCH selects the job `FOR UPDATE` (lock order: job, then tracks)."""
    db = FakeSession()
    _seed_job_with_track(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.patch(
            f"/api/jobs/{_JOB_ID_A}",
            json={"tracks": [{"track_id": _TRK_ID_A, "custom_filename": "a.mkv"}]},
            headers=_auth(token),
        )
    assert r.status_code == 200, r.text
    assert db.locked[0] == "jobs"


def test_resolve_locks_the_job_row(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    db.rows["jobs"] = [_job(status=JobStatus.AWAITING_USER_ID)]
    with TestClient(app) as client:
        r = client.post("/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/resolve", json={"title": "T"}, headers=_auth(token))
    assert r.status_code == 200
    assert db.locked[0] == "jobs"


def test_patch_filename_only_does_not_schedule_placement(signing_key: bytes) -> None:
    """A PATCH that only touches a track's filename never changes
    season/disc_number/media_type/title, so it must not schedule the
    background episode stage."""
    db = FakeSession()
    _seed_job_with_track(db)
    app, token = _make_app(signing_key, db)
    placement = _PlacementRecorder()
    _use_placement(app, placement)
    with TestClient(app) as c:
        r = c.patch(
            f"/api/jobs/{_JOB_ID_A}",
            json={"tracks": [{"track_id": _TRK_ID_A, "custom_filename": "renamed"}]},
            headers=_auth(token),
        )
    assert r.status_code == 200, r.text
    assert placement.scheduled == []


def test_patch_without_a_placement_runner_configured_skips_scheduling(signing_key: bytes) -> None:
    """No `app.state.placement` (every other PATCH test in this module):
    the dependency returns None and the request proceeds exactly as when no
    stage runner is configured."""
    db = FakeSession()
    _seed_job_with_track(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.patch(f"/api/jobs/{_JOB_ID_A}", json={"disc_number": 2}, headers=_auth(token))
    assert r.status_code == 200, r.text


def test_patch_rejects_unknown_revert_field(signing_key: bytes) -> None:
    db = FakeSession()
    _seed_job_with_track(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.patch(
            f"/api/jobs/{_JOB_ID_A}",
            json={"tracks": [{"track_id": _TRK_ID_A, "revert_fields": ["year"]}]},
            headers=_auth(token),
        )
    assert r.status_code == 422


def test_patch_rejects_video_type(signing_key: bytes) -> None:
    db = FakeSession()
    _seed_job_with_track(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.patch(
            f"/api/jobs/{_JOB_ID_A}",
            json={"tracks": [{"track_id": _TRK_ID_A, "video_type": "series"}]},
            headers=_auth(token),
        )
    assert r.status_code == 422


# --- resolve fills the identity columns ----------------


def test_resolve_sets_media_type_and_season_columns(signing_key: bytes) -> None:
    """Resolve is where a human corrects what identify guessed: media_type
    (a TV box set mis-searched as a movie) and season are first-class."""
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    db.rows["jobs"] = [_job(status=JobStatus.AWAITING_USER_ID, meta={})]
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/resolve",
            json={"title": "The West Wing", "year": 1999, "media_type": "tv", "season": 3, "disc_number": 2},
            headers=_auth(token),
        )
    assert r.status_code == 200, r.text
    job = db.rows["jobs"][0]
    assert job.media_type == MediaType.TV
    assert job.season == 3
    assert job.disc_number == 2
    body = r.json()
    assert body["job"]["media_type"] == "tv"
    assert body["job"]["season"] == 3


def test_resolve_disc_and_season_become_manual_claims(signing_key: bytes) -> None:
    """Disc position and season are identity fields: resolve records them as
    manual claims with provenance, not plain column writes -- so a later
    disc-map or preset proposal can never silently override them."""
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    db.rows["jobs"] = [_job(status=JobStatus.AWAITING_USER_ID, meta={})]
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/resolve",
            json={"title": "Show", "disc_number": 2, "disc_total": 3, "season": 1},
            headers=_auth(token),
        )
    assert r.status_code == 200, r.text
    job = db.rows["jobs"][0]
    assert (job.season, job.disc_number, job.disc_total) == (1, 2, 3)
    # The resolve's title and year are the operator's too.
    assert job.identity_provenance == dict.fromkeys(("title", "year", "season", "disc_number", "disc_total"), "manual")


def _job_with_label_disc_hint() -> Job:
    """A job whose disc_number/disc_total were filled by the label disc-hint
    source (tier 4), as identify would leave it before the operator opens the
    identify dialog to pick a title."""
    job = _job(
        status=JobStatus.AWAITING_USER_ID,
        meta={"identity_claims": {"sources": {"hint:volume_label": {"job": {"disc_number": 3, "disc_total": 6}}}}},
    )
    job.disc_number = 3
    job.disc_total = 6
    job.identity_provenance = {"disc_number": "hint:volume_label", "disc_total": "hint:volume_label"}
    return job


def test_resolve_without_disc_fields_keeps_hinted_disc(signing_key: bytes) -> None:
    """Picking a title in the identify dialog after hints
    filled the disc number must not wipe it -- /resolve must not treat
    OMITTED disc_number/disc_total as an explicit manual null."""
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    db.rows["jobs"] = [_job_with_label_disc_hint()]
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/resolve",
            json={"title": "Lost"},
            headers=_auth(token),
        )
    assert r.status_code == 200, r.text
    job = db.rows["jobs"][0]
    assert (job.disc_number, job.disc_total) == (3, 6)
    assert {k: job.identity_provenance[k] for k in ("disc_number", "disc_total")} == dict.fromkeys(
        ("disc_number", "disc_total"), "hint:volume_label"
    )


def test_resolve_explicit_null_disc_forgets_the_operator_value_only(signing_key: bytes) -> None:
    """An EXPLICIT null for disc_number removes the operator's own value (it
    is no longer recorded as a manual "unknown" claim), so the label hint, an
    automatic proposer, still stands -- nothing manual is left to pin."""
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    db.rows["jobs"] = [_job_with_label_disc_hint()]
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/resolve",
            json={"title": "Lost", "disc_number": None},
            headers=_auth(token),
        )
    assert r.status_code == 200, r.text
    job = db.rows["jobs"][0]
    assert job.disc_number == 3
    assert {k: job.identity_provenance[k] for k in ("disc_number", "disc_total")} == dict.fromkeys(
        ("disc_number", "disc_total"), "hint:volume_label"
    )
    assert "disc_number" not in job.metadata_json["identity_claims"]["sources"]["manual"]["job"]


def test_resolve_legacy_metadata_season_and_disc_now_rejected(signing_key: bytes) -> None:
    """Season/disc inside a free-form `metadata` bag are not lifted;
    season/disc are first-class request fields, so that wire shape 422s."""
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    db.rows["jobs"] = [_job(status=JobStatus.AWAITING_USER_ID, meta={})]
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/resolve",
            json={"title": "The West Wing", "metadata": {"season": "03", "disc": "2"}},
            headers=_auth(token),
        )
    assert r.status_code == 422


def test_resolve_omitting_media_type_and_season_keeps_them(signing_key: bytes) -> None:
    """Unlike title/year (a full identity statement), media_type and season
    are classifications: a title-only correction must not wipe them."""
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    job = _job(status=JobStatus.AWAITING_USER_ID, meta={})
    _claimed(job, media_type=MediaType.TV, season=3)
    db.rows["jobs"] = [job]
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/resolve",
            json={"title": "The West Wing (fixed)"},
            headers=_auth(token),
        )
    assert r.status_code == 200, r.text
    assert db.rows["jobs"][0].media_type == MediaType.TV
    assert db.rows["jobs"][0].season == 3


def test_resolve_explicit_null_media_type_and_season_clears_them(signing_key: bytes) -> None:
    """EXPLICIT null for media_type/season clears the
    stored value -- distinct from omitting the field, which keeps it
    (test_resolve_omitting_media_type_and_season_keeps_them above). Before
    the fix, `req.media_type is not None` couldn't distinguish "sent null"
    from "not sent", so an explicit null silently no-opped instead of
    clearing."""
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    job = _job(status=JobStatus.AWAITING_USER_ID, meta={})
    job.media_type = MediaType.TV
    job.season = 3
    job.identity_provenance = {"season": "manual"}
    record_manual_job(job, {"season": 3}, keep_restated=True)
    db.rows["jobs"] = [job]
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/resolve",
            json={"title": "The West Wing (fixed)", "media_type": None, "season": None},
            headers=_auth(token),
        )
    assert r.status_code == 200, r.text
    assert db.rows["jobs"][0].media_type is None
    assert db.rows["jobs"][0].season is None


def test_resolve_season_first_class_field_used_directly(signing_key: bytes) -> None:
    """season is a first-class request field now (no legacy metadata bag to
    fall back to); an unparseable value is a 422 from field validation, not
    a silently-discarded loose key."""
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    db.rows["jobs"] = [_job(status=JobStatus.AWAITING_USER_ID, meta={})]
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/resolve",
            json={"title": "The West Wing", "season": "three"},
            headers=_auth(token),
        )
    assert r.status_code == 422


# --- corrupt / future-version identity_claims never 500s a read or write ----

_CORRUPT_CLAIMS = {"sources": "garbage", "future_key": 1}


def test_list_and_detail_tolerate_corrupt_identity_claims(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    db.rows["jobs"] = [_job(meta={"identity_claims": _CORRUPT_CLAIMS})]
    db.rows["tracks"] = [_track("t1", status=TrackStatus.DONE)]
    with TestClient(app) as client:
        listed = client.get("/api/jobs", headers=_auth(token))
        detail = client.get("/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001", headers=_auth(token))
    assert listed.status_code == 200, listed.text
    assert listed.json()[0]["metadata_json"]["identity_claims"] == _CORRUPT_CLAIMS
    assert detail.status_code == 200, detail.text
    assert detail.json()["job"]["metadata_json"]["identity_claims"] == _CORRUPT_CLAIMS


def test_patch_plain_field_tolerates_corrupt_identity_claims(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    db.rows["jobs"] = [_job(meta={"identity_claims": _CORRUPT_CLAIMS})]
    with TestClient(app) as client:
        r = client.patch(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001",
            json={"poster_url_manual": "https://x/p.jpg"},
            headers=_auth(token),
        )
    assert r.status_code == 200, r.text
    assert r.json()["metadata_json"]["identity_claims"] == _CORRUPT_CLAIMS


def test_resolve_tolerates_and_replaces_corrupt_identity_claims(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    db.rows["jobs"] = [_job(status=JobStatus.AWAITING_USER_ID, meta={"identity_claims": _CORRUPT_CLAIMS})]
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/resolve",
            json={"title": "Fixed"},
            headers=_auth(token),
        )
    assert r.status_code == 200, r.text
    # The unreadable claims count as none; the operator's choice is stored in their place.
    claims = db.rows["jobs"][0].metadata_json["identity_claims"]
    assert claims == {"sources": {"manual": {"job": {"title": "Fixed", "year": None}}}}


# --- restated values are not recorded as manual claims ----------------------


def test_patch_resending_unchanged_auto_values_records_no_manual_claim(signing_key: bytes) -> None:
    """ui-neu re-sends every field on save (incl. null for blanks); restating
    what TheDiscDB set, or an empty field, must not pin it as manual."""
    db = FakeSession()
    _seed_job_with_track(db)
    job = db.rows["jobs"][0]
    job.metadata_json = {
        "identity_claims": {"sources": {"placement:disc_map": {"tracks": {"1": {"episode_name": "Pilot"}}}}}
    }
    track = db.rows["tracks"][0]
    track.source_ref = "1"
    track.episode_name = "Pilot"
    track.identity_provenance = {"episode_name": "placement:disc_map"}
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.patch(
            f"/api/jobs/{_JOB_ID_A}",
            json={"tracks": [{"track_id": _TRK_ID_A, "episode_name": "Pilot", "custom_filename": None}]},
            headers=_auth(token),
        )
    assert r.status_code == 200, r.text
    assert "manual" not in db.rows["jobs"][0].metadata_json["identity_claims"]["sources"]
    assert db.rows["tracks"][0].identity_provenance == {"episode_name": "placement:disc_map"}


def test_patch_resending_manual_value_records_normally(signing_key: bytes) -> None:
    db = FakeSession()
    _seed_job_with_track(db)
    track = db.rows["tracks"][0]
    track.source_ref = "1"
    track.episode_name = "Mine"
    track.identity_provenance = {"episode_name": "manual"}
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.patch(
            f"/api/jobs/{_JOB_ID_A}",
            json={"tracks": [{"track_id": _TRK_ID_A, "episode_name": "Mine"}]},
            headers=_auth(token),
        )
    assert r.status_code == 200, r.text
    manual = db.rows["jobs"][0].metadata_json["identity_claims"]["sources"]["manual"]
    assert manual["tracks"]["1"] == {"episode_name": "Mine"}
    assert db.rows["tracks"][0].identity_provenance == {"episode_name": "manual"}


def test_patch_clearing_a_set_value_records_manual_null(signing_key: bytes) -> None:
    db = FakeSession()
    _seed_job_with_track(db)
    track = db.rows["tracks"][0]
    track.source_ref = "1"
    track.custom_filename = "typed.mkv"
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.patch(
            f"/api/jobs/{_JOB_ID_A}",
            json={"tracks": [{"track_id": _TRK_ID_A, "custom_filename": None}]},
            headers=_auth(token),
        )
    assert r.status_code == 200, r.text
    manual = db.rows["jobs"][0].metadata_json["identity_claims"]["sources"]["manual"]
    assert manual["tracks"]["1"] == {"filename": None}
    assert db.rows["tracks"][0].custom_filename is None
    assert db.rows["tracks"][0].identity_provenance == {"custom_filename": "manual"}


def test_resolve_null_disc_fields_on_empty_job_record_nothing(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    db.rows["jobs"] = [_job(status=JobStatus.AWAITING_USER_ID, meta={})]
    with TestClient(app) as client:
        r = client.post(
            "/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/resolve",
            json={"title": "Show", "disc_number": None, "disc_total": None, "season": None},
            headers=_auth(token),
        )
    assert r.status_code == 200, r.text
    job = db.rows["jobs"][0]
    # Only the title and year are claimed: a null disc field on a job with none records nothing.
    assert job.metadata_json["identity_claims"]["sources"] == {"manual": {"job": {"title": "Show", "year": None}}}
    assert job.identity_provenance == {"title": "manual", "year": "manual"}


def _kind_job() -> Job:
    return _job(
        status=JobStatus.IDENTIFIED,
        meta={"identity": {"provider": "tmdb", "external_ids": {"tmdb": "1749913", "tmdb_kind": "movie"}}},
    )


def test_resolve_stores_the_picked_series_ids_and_kind(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    job = _kind_job()
    db.rows["jobs"] = [job]
    _use_placement(app, _PlacementRecorder())
    body = {
        "title": "Kolchak: The Night Stalker",
        "year": 1974,
        "media_type": "tv",
        "external_ids": {"tmdb": "5084", "imdb": "tt0071003", "tvdb": "77170", "tmdb_kind": "tv"},
    }
    with TestClient(app) as client:
        r = client.post(f"/api/jobs/{job.id}/resolve", json=body, headers=_auth(token))
    assert r.status_code == 200, r.text
    ids = {k: v for k, v in r.json()["job"]["metadata_json"]["identity"]["external_ids"].items() if v is not None}
    assert ids == {"tmdb": "5084", "imdb": "tt0071003", "tvdb": "77170", "tmdb_kind": "tv"}


def test_resolve_with_a_new_tmdb_and_no_kind_drops_the_old_kind(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    job = _kind_job()
    db.rows["jobs"] = [job]
    with TestClient(app) as client:
        r = client.post(
            f"/api/jobs/{job.id}/resolve",
            json={"title": "X", "external_ids": {"tmdb": "5084"}},
            headers=_auth(token),
        )
    assert r.status_code == 200, r.text
    ids = r.json()["job"]["metadata_json"]["identity"]["external_ids"]
    assert ids.get("tmdb") == "5084" and ids.get("tmdb_kind") is None


def test_resolve_show_change_clears_the_old_kind(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    job = _kind_job()
    job.metadata_json["identity"]["external_ids"]["imdb"] = "tt0000001"
    db.rows["jobs"] = [job]
    with TestClient(app) as client:
        r = client.post(
            f"/api/jobs/{job.id}/resolve",
            json={"title": "X", "external_ids": {"imdb": "tt0000009"}},
            headers=_auth(token),
        )
    assert r.status_code == 200, r.text
    ids = r.json()["job"]["metadata_json"]["identity"]["external_ids"]
    assert ids.get("imdb") == "tt0000009" and ids.get("tmdb") is None and ids.get("tmdb_kind") is None


def test_patch_switches_media_type_and_reschedules_matching(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    job = _kind_job()
    _claimed(job, media_type=MediaType.MOVIE, external_ids={"tmdb": "1749913", "tmdb_kind": "movie"})
    db.rows["jobs"] = [job]
    runner = _PlacementRecorder()
    _use_placement(app, runner)
    with TestClient(app) as client:
        r = client.patch(f"/api/jobs/{job.id}", json={"media_type": "tv"}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["media_type"] == "tv"
    assert r.json()["metadata_json"]["identity"]["external_ids"]["tmdb"] == "1749913"  # ids kept
    assert runner.scheduled == [job.id]


_EPISODES = "placement:episode_runtime:tmdb"
_FEATURES = "placement:feature_classes"


def _placed_job(db: FakeSession, media_type: MediaType) -> tuple[Job, Track]:
    """A job of `media_type` whose one track carries what both kinds' placement methods claimed for it: the
    episode matcher's episode and the feature classes' role."""
    job = _kind_job()
    _claimed(job, media_type=media_type)
    put_source(job, _EPISODES, SourceClaims(status="ok", tracks={"1": TrackClaim(season=1, episode=3)}))
    put_source(job, _FEATURES, SourceClaims(status="ok", tracks={"1": TrackClaim(role=TrackRole.EXTRA)}))
    track = _track("trk_1", status=TrackStatus.QUEUED)
    track.role, track.season, track.episode_number = TrackRole.EXTRA, 1, 3
    track.identity_provenance = {"role": _FEATURES, "season": _EPISODES, "episode_number": _EPISODES}
    db.rows["jobs"], db.rows["tracks"] = [job], [track]
    return job, track


def test_patch_to_a_film_takes_the_shows_episodes_off_the_tracks(signing_key: bytes) -> None:
    """The film's placers never replace what the episode matcher placed, so the kind change forgets it."""
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    job, track = _placed_job(db, MediaType.TV)
    with TestClient(app) as client:
        r = client.patch(f"/api/jobs/{job.id}", json={"media_type": "movie"}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert set(claims_of(job).sources) & {_EPISODES, _FEATURES} == {_FEATURES}
    assert (track.role, track.season, track.episode_number) == (TrackRole.EXTRA, None, None)


def test_patch_to_a_show_takes_the_films_roles_off_the_tracks(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    job, track = _placed_job(db, MediaType.MOVIE)
    with TestClient(app) as client:
        r = client.patch(f"/api/jobs/{job.id}", json={"media_type": "tv"}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert set(claims_of(job).sources) & {_EPISODES, _FEATURES} == {_EPISODES}
    assert (track.role, track.season, track.episode_number) == (None, 1, 3)


def test_resolve_as_a_film_takes_the_shows_episodes_off_the_tracks(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    job, track = _placed_job(db, MediaType.TV)
    body = {"title": "Some Film", "year": 2001, "media_type": "movie", "external_ids": {"imdb": "tt0000001"}}
    with TestClient(app) as client:
        r = client.post(f"/api/jobs/{job.id}/resolve", json=body, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert _EPISODES not in claims_of(job).sources
    assert (job.media_type, track.season, track.episode_number) == (MediaType.MOVIE, None, None)


def test_resolve_that_leaves_the_kind_alone_keeps_the_episodes(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    job, track = _placed_job(db, MediaType.TV)
    with TestClient(app) as client:
        r = client.post(f"/api/jobs/{job.id}/resolve", json={"title": "A Show", "year": 2001}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert {_EPISODES, _FEATURES} <= set(claims_of(job).sources)
    assert (track.season, track.episode_number) == (1, 3)


_IRON_MAN = ProviderRecord(
    title="Iron Man",
    year=2008,
    kind="movie",
    ids={"imdb": "tt0371746", "tmdb": "1726", "tmdb_kind": "movie"},
    poster_url="https://image.tmdb.org/t/p/w500/abc.jpg",
    overview="Tony Stark.",
    ref=ProviderRef(raw={"id": 1726, "poster_path": "/abc.jpg"}),
)


def _row(title: str, year: int | None, ref: str, *, provider: str = "tmdb", kind: str = "movie", **ids: str) -> dict:
    return {
        "title": title,
        "year": year,
        "kind": kind,
        "provider": provider,
        "provider_ref": ref,
        "ids": ids,
        "score": 70.0,
    }


def _held_report(
    rows: list[dict],
    *,
    reasons: tuple[str, ...] = ("auto_apply_off",),
    decision: str = "accept",
    shortlist: int = 0,
    profile: str = "movie",
    strategy: str = "weighted_search",
) -> dict:
    """The identify report of a job holding `rows[0]` (or a shortlist of `rows`) for the operator."""
    report = IdentifyReport(
        decision=decision,
        strategy=strategy,
        profile=profile,
        candidates=rows,
        shortlist=shortlist,
        held=rows[0],
        hold_reasons=list(reasons),
        outcome="close_miss" if "close" in reasons else "held",
        identified_at=datetime(2026, 10, 15, 10, tzinfo=timezone.utc),
    )
    return report.model_dump(mode="json")


def _suggested_job(status: JobStatus = JobStatus.AWAITING_REVIEW, report: dict | None = None) -> Job:
    """A disc whose identify held the Iron Man hit (auto-apply off): the held work claim and the report."""
    job = _job(status=status)
    job.title = "MY_DISC"
    job.year = None
    job.media_type = None
    job.wait_start_time = None
    job.metadata_json = {
        "identify_report": report or _held_report([_row("Iron Man", 2008, "1726", tmdb="1726", imdb="tt0371746")]),
        "identity_claims": {
            "sources": {
                "work:weighted_search": {
                    "status": "ok",
                    "suggestion": True,
                    "job": {"title": "Iron Man", "year": 2008, "media_type": "movie"},
                }
            }
        },
        "flags": {"unidentified": True},
    }
    return job


def _shortlisted_job(status: JobStatus = JobStatus.AWAITING_REVIEW) -> Job:
    """A Total-Recall-shaped shortlist: two close titles, nothing applied, both offered."""
    rows = [
        _row("Total Recall", 1990, "861", tmdb="861", imdb="tt0100802"),
        _row("Total Recall", 2012, "64635", tmdb="64635"),
    ]
    job = _suggested_job(status, _held_report(rows, reasons=("close",), decision="shortlist", shortlist=2))
    job.metadata_json["identity_claims"] = {}
    return job


def _recall_2012() -> ProviderRecord:
    return ProviderRecord(
        title="Total Recall",
        year=2012,
        kind="movie",
        ids={"tmdb": "64635", "tmdb_kind": "movie", "imdb": "tt1386703"},
        poster_url="https://image.tmdb.org/t/p/w500/r.jpg",
    )


def _accept(
    signing_key: bytes,
    job: Job,
    cfg: Config,
    body: dict | None = None,
    *,
    source: _Details | None = None,
    provider: str = "tmdb",
    hub: _Hub | None = None,
    placement: _PlacementRecorder | None = None,
) -> Any:
    db = FakeSession()
    db.rows["jobs"] = [job]
    db.rows["config"] = [cfg]
    details = source if source is not None else _Details(_IRON_MAN)
    app, token = _make_app(
        signing_key, db, hub=hub, providers=_providers_of(**{provider: details}), placement=placement
    )
    with TestClient(app) as client:
        return client.post(f"/api/jobs/{job.id}/identity/accept", json=body, headers=_auth(token))


def test_accept_applies_the_refetched_record_once_as_the_operators_choice(signing_key: bytes) -> None:
    source = _Details(_IRON_MAN)
    hub = _Hub()
    job = _suggested_job()
    r = _accept(signing_key, job, Config(id=1, hold_for_review=False, ripping_paused=False), source=source, hub=hub)
    assert r.status_code == 200, r.text
    # The held row's record is asked of its provider once, by its own id.
    assert source.asked == [("movie", "1726")]
    body = r.json()["job"]
    assert body["status"] == "identified"
    assert (body["title"], body["year"], body["media_type"]) == ("Iron Man", 2008, "movie")
    assert body["poster_url"] == "https://image.tmdb.org/t/p/w500/abc.jpg"
    md = body["metadata_json"]
    assert md["identity"]["provider"] == "tmdb"
    assert md["identity"]["external_ids"]["imdb"] == "tt0371746"
    assert md["identity"]["external_ids"]["tmdb_kind"] == "movie"
    assert md["provider_raw"]["tmdb"]["id"] == 1726
    assert md["flags"].get("unidentified", False) is False
    assert md["identify_report"]["held"] is None
    # One write, as the operator's: the manual claim owns title, year and kind.
    assert {k: job.identity_provenance[k] for k in ("title", "year", "media_type")} == dict.fromkeys(
        ("title", "year", "media_type"), "manual"
    )
    assert md["identity_claims"]["sources"]["manual"]["job"]["title"] == "Iron Man"
    assert [e["event_type"] for e in hub.events].count("job.identity_updated") == 1
    assert any(e["event_type"] == "identify.resolved" for e in hub.events)


def test_an_accept_releases_the_confirmation_hold(signing_key: bytes) -> None:
    job = _suggested_job()
    assert awaits_confirmation(job.metadata_json)
    r = _accept(signing_key, job, Config(id=1, hold_for_review=False, ripping_paused=False))
    assert r.status_code == 200, r.text
    report = r.json()["job"]["metadata_json"]["identify_report"]
    assert (report["hold_reasons"], report["outcome"]) == ([], "applied")
    assert not awaits_confirmation(r.json()["job"]["metadata_json"])


def test_accepting_a_shortlist_row_applies_its_refetched_record(signing_key: bytes) -> None:
    source = _Details(_recall_2012())
    r = _accept(
        signing_key,
        _shortlisted_job(),
        Config(id=1, hold_for_review=False, ripping_paused=False),
        {"alternative": 1},
        source=source,
    )
    assert r.status_code == 200, r.text
    assert source.asked == [("movie", "64635")]
    body = r.json()["job"]
    assert (body["status"], body["title"], body["year"]) == ("identified", "Total Recall", 2012)
    assert body["metadata_json"]["identity"]["external_ids"]["tmdb"] == "64635"
    assert body["metadata_json"]["flags"].get("unidentified", False) is False


def test_a_shortlist_pick_follows_the_review_hold(signing_key: bytes) -> None:
    r = _accept(
        signing_key,
        _shortlisted_job(),
        Config(id=1, hold_for_review=True, ripping_paused=False),
        {"alternative": 0},
        source=_Details(_recall_2012()),
    )
    body = r.json()["job"]
    assert body["status"] == "awaiting_review" and body["wait_start_time"] is not None


def test_a_shortlist_pick_after_an_unattended_rip_promotes_the_placeholder(signing_key: bytes) -> None:
    job = _shortlisted_job(JobStatus.RIPPED_AWAITING_IDENTIFY)
    r = _accept(signing_key, job, Config(id=1), {"alternative": 0}, source=_Details(_recall_2012()))
    assert r.status_code == 200, r.text
    assert r.json()["job"]["status"] == "ripped"


@pytest.mark.parametrize("body", [None, {}, {"alternative": 2}])
def test_a_shortlist_accept_without_a_valid_row_is_refused(signing_key: bytes, body: dict | None) -> None:
    source = _Details(_recall_2012())
    job = _shortlisted_job()
    r = _accept(signing_key, job, Config(id=1), body, source=source)
    assert r.status_code == 422
    assert source.asked == [] and job.title == "MY_DISC"


def test_a_row_the_provider_cannot_return_applies_its_stored_fields(
    signing_key: bytes, caplog: pytest.LogCaptureFixture
) -> None:
    """The provider is down: the accept still applies, from the fields the report stored for the row, and says so."""
    job = _shortlisted_job()
    with caplog.at_level(logging.WARNING, logger="arm_backend.identify.resolve.operator"):
        r = _accept(signing_key, job, Config(id=1), {"alternative": 1}, source=_Details(None))
    assert r.status_code == 200, r.text
    body = r.json()["job"]
    assert (body["title"], body["year"], body["media_type"]) == ("Total Recall", 2012, "movie")
    assert body["metadata_json"]["identity"]["external_ids"]["tmdb"] == "64635"
    assert body["metadata_json"]["identify_report"]["picked"] == 1
    assert "no provider record for 'Total Recall'; applying the stored candidate" in caplog.text


def test_a_row_naming_no_provider_record_is_applied_without_asking(signing_key: bytes) -> None:
    rows = [_row("Iron Man", 2008, "1726", tmdb="1726")]
    rows[0]["provider_ref"] = None
    source = _Details(_IRON_MAN)
    r = _accept(signing_key, _suggested_job(report=_held_report(rows)), Config(id=1), source=source)
    assert r.status_code == 200, r.text
    assert source.asked == []
    assert r.json()["job"]["title"] == "Iron Man"


def test_accept_marks_the_picked_row_and_a_later_resolve_clears_it(signing_key: bytes) -> None:
    db = FakeSession()
    job = _shortlisted_job()
    db.rows["jobs"] = [job]
    app, token = _make_app(signing_key, db, providers=_providers_of(tmdb=_Details(_recall_2012())))
    with TestClient(app) as client:
        r = client.post(f"/api/jobs/{job.id}/identity/accept", json={"alternative": 1}, headers=_auth(token))
        report = r.json()["job"]["metadata_json"]["identify_report"]
        # The accept releases the hold but keeps the rows and which one was picked.
        assert (report["picked"], report["held"], len(report["candidates"])) == (1, None, 2)
        r = client.post(f"/api/jobs/{job.id}/resolve", json={"title": "Other"}, headers=_auth(token))
    assert r.json()["job"]["metadata_json"]["identify_report"]["picked"] is None


def test_accept_keeps_the_stored_ids_and_fills_the_blanks(signing_key: bytes) -> None:
    """The same show re-accepted: ids already on the job stay, the record fills only what is missing."""
    job = _suggested_job()
    job.metadata_json["identity"] = {"provider": "tmdb", "external_ids": {"imdb": "tt0371746", "tvdb": "77"}}
    record = ProviderRecord(title="Iron Man", year=2008, kind="movie", ids={"imdb": "tt0371746", "tmdb": "1726"})
    r = _accept(signing_key, job, Config(id=1), source=_Details(record))
    ids = r.json()["job"]["metadata_json"]["identity"]["external_ids"]
    assert (ids["imdb"], ids["tmdb"], ids["tvdb"]) == ("tt0371746", "1726", "77")


def test_accept_of_another_show_replaces_its_ids(signing_key: bytes) -> None:
    job = _suggested_job()
    job.metadata_json["identity"] = {"provider": "tmdb", "external_ids": {"imdb": "tt9999999", "tvmaze": "5"}}
    r = _accept(signing_key, job, Config(id=1))
    ids = r.json()["job"]["metadata_json"]["identity"]["external_ids"]
    assert ids["imdb"] == "tt0371746" and ids.get("tvmaze") is None


@pytest.mark.parametrize(("stored", "expected"), [(None, 2), (1, 1)])
def test_a_music_accept_takes_the_release_medium_as_the_disc_number(
    signing_key: bytes, stored: int | None, expected: int
) -> None:
    rows = [_row("Album", 1999, "f5093c06-23e3-404f-aeaa-40f72885ee31", provider="musicbrainz", kind="music")]
    job = _suggested_job(report=_held_report(rows, reasons=("auto_apply_off",), profile="music"))
    if stored is not None:
        _claimed(job, disc_number=stored)
    record = ProviderRecord(
        title="Album", year=1999, kind="music", extension=MusicExtension(kind="music", disc_number=2)
    )
    r = _accept(signing_key, job, Config(id=1), source=_Details(record), provider="musicbrainz")
    assert r.status_code == 200, r.text
    assert r.json()["job"]["disc_number"] == expected


def test_an_alternative_on_a_single_held_match_is_refused(signing_key: bytes) -> None:
    r = _accept(signing_key, _suggested_job(), Config(id=1), {"alternative": 0})
    assert r.status_code == 422


def test_accepting_an_ambiguous_cd_layout_release_asks_for_it_by_release_id(signing_key: bytes) -> None:
    rows = [
        _row(
            "Album",
            1999,
            "f5093c06-23e3-404f-aeaa-40f72885ee31",
            provider="musicbrainz",
            kind="music",
            musicbrainz_release="f5093c06-23e3-404f-aeaa-40f72885ee31",
        ),
        _row(
            "Album (Deluxe)",
            2001,
            "f5093c06-23e3-404f-aeaa-40f72885ee32",
            provider="musicbrainz",
            kind="music",
            musicbrainz_release="f5093c06-23e3-404f-aeaa-40f72885ee32",
        ),
    ]
    report = _held_report(
        rows, reasons=("ambiguous_toc",), decision="shortlist", profile="music", strategy="music_track_layout"
    )
    job = _suggested_job(report=report)
    job.disc_type = DiscType.CD
    full = ProviderRecord(
        title="Album (Deluxe)",
        year=2001,
        kind="music",
        ids={"musicbrainz_release": "f5093c06-23e3-404f-aeaa-40f72885ee32"},
        extension=MusicExtension(kind="music", music=MusicMeta(artist="Band")),
    )
    source = _Details(full)
    r = _accept(signing_key, job, Config(id=1), {"alternative": 1}, source=source, provider="musicbrainz")
    assert r.status_code == 200, r.text
    assert source.asked == [("music", "f5093c06-23e3-404f-aeaa-40f72885ee32")]
    body = r.json()["job"]
    assert (body["title"], body["year"], body["media_type"]) == ("Album (Deluxe)", 2001, "music")
    assert body["metadata_json"]["music"]["artist"] == "Band"
    assert (
        body["metadata_json"]["identity"]["external_ids"]["musicbrainz_release"]
        == "f5093c06-23e3-404f-aeaa-40f72885ee32"
    )


def test_an_ambiguous_cd_layout_accepts_the_held_release_by_default(signing_key: bytes) -> None:
    rows = [
        _row(
            "Album",
            1999,
            "f5093c06-23e3-404f-aeaa-40f72885ee31",
            provider="musicbrainz",
            kind="music",
            musicbrainz_release="f5093c06-23e3-404f-aeaa-40f72885ee31",
        )
    ] * 2
    report = _held_report(rows, reasons=("ambiguous_toc",), decision="shortlist", profile="music")
    source = _Details(ProviderRecord(title="Album", year=1999, kind="music"))
    r = _accept(signing_key, _suggested_job(report=report), Config(id=1), source=source, provider="musicbrainz")
    assert r.status_code == 200, r.text
    assert source.asked == [("music", "f5093c06-23e3-404f-aeaa-40f72885ee31")]


def test_accept_drops_a_malformed_provider_id_where_the_record_enters(signing_key: bytes) -> None:
    record = ProviderRecord(
        title="Iron Man",
        year=2008,
        kind="movie",
        ids={"imdb": "imdb-0371746", "tmdb": "1726", "tmdb_kind": "movie", "nope": "1"},
    )
    job = _suggested_job()
    r = _accept(signing_key, job, Config(id=1, hold_for_review=False, ripping_paused=False), source=_Details(record))
    assert r.status_code == 200, r.text
    body = r.json()["job"]
    assert (body["title"], body["status"]) == ("Iron Man", "identified")
    # The provider's odd imdb id and unknown key never enter; the report's own imdb id stands.
    assert body["metadata_json"]["identity"]["external_ids"] == {
        "imdb": "tt0371746",
        "tmdb": "1726",
        "tmdb_kind": "movie",
    }


def test_accept_leaves_out_a_malformed_stored_id_and_still_applies(
    signing_key: bytes, caplog: pytest.LogCaptureFixture
) -> None:
    report = _held_report([_row("Iron Man", 2008, "1726", tmdb="1726", imdb="imdb-0371746")])
    job = _suggested_job(report=report)
    with caplog.at_level(logging.WARNING, logger="arm_backend.identify.resolve.operator"):
        r = _accept(signing_key, job, Config(id=1, hold_for_review=False, ripping_paused=False), source=_Details(None))
    assert r.status_code == 200, r.text
    body = r.json()["job"]
    assert (body["title"], body["status"]) == ("Iron Man", "identified")
    assert body["metadata_json"]["identity"]["external_ids"] == {"tmdb": "1726"}
    assert f"accept job_id={job.id}: malformed ids left out: imdb" in caplog.text


def test_accept_with_the_review_gate_on_keeps_the_hold_and_starts_the_countdown(signing_key: bytes) -> None:
    r = _accept(signing_key, _suggested_job(), Config(id=1, hold_for_review=True, ripping_paused=False))
    body = r.json()["job"]
    assert body["status"] == "awaiting_review"
    assert body["wait_start_time"] is not None
    assert body["title"] == "Iron Man"


@pytest.mark.parametrize("hold_for_review", [False, True])
def test_accept_while_ripping_is_paused_stays_held_with_no_countdown(signing_key: bytes, hold_for_review: bool) -> None:
    r = _accept(signing_key, _suggested_job(), Config(id=1, hold_for_review=hold_for_review, ripping_paused=True))
    assert r.status_code == 200, r.text
    body = r.json()["job"]
    assert (body["status"], body["title"]) == ("awaiting_review", "Iron Man")
    assert body["wait_start_time"] is None
    assert body["metadata_json"]["identify_report"]["held"] is None


def test_accept_on_a_ripped_placeholder_promotes_to_ripped(signing_key: bytes) -> None:
    r = _accept(signing_key, _suggested_job(JobStatus.RIPPED_AWAITING_IDENTIFY), Config(id=1))
    assert r.status_code == 200, r.text
    assert r.json()["job"]["status"] == "ripped"
    assert r.json()["job"]["title"] == "Iron Man"


def test_accept_409_without_a_held_candidate(signing_key: bytes) -> None:
    held_nothing = _suggested_job()
    held_nothing.metadata_json["identify_report"]["held"] = None
    for job in (_job(status=JobStatus.AWAITING_REVIEW), held_nothing):
        r = _accept(signing_key, job, Config(id=1))
        assert r.status_code == 409
        assert "no identity suggestion" in r.json()["detail"]


def test_accept_409_in_a_non_resolvable_status(signing_key: bytes) -> None:
    job = _suggested_job(JobStatus.RIPPING)
    r = _accept(signing_key, job, Config(id=1))
    assert r.status_code == 409
    assert job.title == "MY_DISC"


def test_accept_404(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.post("/api/jobs/job_01JZXR7K3M5Q8N4VWA0000000M/identity/accept", headers=_auth(token))
    assert r.status_code == 404


def test_accept_requires_a_writer(signing_key: bytes) -> None:
    db = FakeSession()
    job = _suggested_job()
    db.rows["jobs"] = [job]
    app, _ = _make_app(signing_key, db)
    db.rows["users"].append(
        User(id="usr_guest", username="guest", password_hash="x", password_must_change=False, role=GUEST_ROLE)
    )
    guest_token, _ = issue_access_token("usr_guest", "guest", signing_key)
    with TestClient(app) as client:
        r = client.post(f"/api/jobs/{job.id}/identity/accept", headers=_auth(guest_token))
    assert r.status_code == 403
    # Nothing was applied: the job keeps its miss title and hold.
    assert (job.title, job.status) == ("MY_DISC", JobStatus.AWAITING_REVIEW)
    assert job.metadata_json["identify_report"]["held"] is not None


def test_accept_places_a_tv_pick_again(signing_key: bytes) -> None:
    rows = [_row("Some Show", 2010, "123", provider="tvmaze", kind="tv", tvmaze="123")]
    record = ProviderRecord(title="Some Show", year=2010, kind="tv", ids={"tvmaze": "123"})
    runner = _PlacementRecorder()
    job = _suggested_job(report=_held_report(rows, profile="tv"))
    r = _accept(
        signing_key,
        job,
        Config(id=1, hold_for_review=False, ripping_paused=False),
        source=_Details(record),
        provider="tvmaze",
        placement=runner,
    )
    assert r.status_code == 200, r.text
    body = r.json()["job"]
    assert (body["title"], body["media_type"]) == ("Some Show", "tv")
    assert body["metadata_json"]["identity"]["external_ids"]["tvmaze"] == "123"
    assert runner.scheduled == [job.id]


def test_a_resolve_releases_the_held_candidate(signing_key: bytes) -> None:
    db = FakeSession()
    job = _suggested_job()
    db.rows["jobs"] = [job]
    app, token = _make_app(signing_key, db, providers=_providers_of(tmdb=_Details(_IRON_MAN)))
    with TestClient(app) as client:
        r = client.post(
            f"/api/jobs/{job.id}/resolve", json={"title": "Something Else", "year": 2001}, headers=_auth(token)
        )
        assert r.status_code == 200, r.text
        assert r.json()["job"]["metadata_json"]["identify_report"]["held"] is None
        assert r.json()["job"]["metadata_json"]["flags"].get("unidentified", False) is False
        again = client.post(f"/api/jobs/{job.id}/identity/accept", headers=_auth(token))
    assert again.status_code == 409


_PRIOR_JOB_ID = "job_01JZXR7K3M5Q8N4VWA0000PR10"


@pytest.mark.parametrize("hold_for_review", [False, True])
def test_accept_keeps_a_previously_ripped_hold_in_place(signing_key: bytes, hold_for_review: bool) -> None:
    """A held hit on a disc ARM already ripped: accepting identifies it but
    neither releases it to rip nor starts a countdown; the operator still
    leaves the previously-ripped hold via Rip again or Discard."""
    job = _suggested_job()
    job.metadata_json["previously_ripped"] = {"job_id": _PRIOR_JOB_ID}
    r = _accept(signing_key, job, Config(id=1, hold_for_review=hold_for_review, ripping_paused=False))
    assert r.status_code == 200, r.text
    body = r.json()["job"]
    assert body["status"] == "awaiting_review"
    assert body["wait_start_time"] is None
    assert body["title"] == "Iron Man"
    assert body["metadata_json"]["previously_ripped"] == {"job_id": _PRIOR_JOB_ID}


def _start_review_tracks(db: FakeSession, method: RipMethod, *, tick_second: bool = False) -> tuple[Track, Track, Job]:
    """A held disc of two eligible titles, the first ticked; `tick_second` ticks both."""
    scan = {"disc_type": "dvd", "titles": [{"index": i, "duration_seconds": 7200} for i in (1, 2)]}
    job = _job(status=JobStatus.AWAITING_REVIEW, meta={"scan_result": scan}, rip_method=method)
    db.rows["jobs"] = [job]
    db.rows["config"] = [Config(id=1, rip_method=method, rip_auto_full_disc_percent=100)]
    ticked = _track("trk_01JZXR7K3M5Q8N4VWA0000T01", status=TrackStatus.QUEUED)
    second = _track("trk_01JZXR7K3M5Q8N4VWA0000T02", status=TrackStatus.QUEUED, index=2)
    second.excluded = not tick_second
    db.rows["tracks"] = [ticked, second]
    return ticked, second, job


def _start_review(signing_key: bytes, db: FakeSession) -> Any:
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        return client.post("/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/rip-start-review", headers=_auth(token))


def test_rip_start_review_auto_with_an_unticked_eligible_title_rips_per_title(signing_key: bytes) -> None:
    db = FakeSession()
    ticked, unticked, job = _start_review_tracks(db, RipMethod.AUTO)
    r = _start_review(signing_key, db)
    assert r.status_code == 200
    assert (ticked.status, unticked.status) == (TrackStatus.QUEUED, TrackStatus.SKIPPED)
    assert job.rip_invocation is RipInvocation.PER_TITLE
    assert r.json()["rip_invocation"] == "per_title"


def test_rip_start_review_auto_with_every_eligible_title_ticked_rips_the_whole_disc(signing_key: bytes) -> None:
    db = FakeSession()
    _, second, job = _start_review_tracks(db, RipMethod.AUTO, tick_second=True)
    r = _start_review(signing_key, db)
    assert r.status_code == 200
    assert second.status == TrackStatus.QUEUED
    assert job.rip_invocation is RipInvocation.MKV_ALL


def test_rip_start_review_always_per_title_skips_the_unticked_titles(signing_key: bytes) -> None:
    db = FakeSession()
    ticked, unticked, job = _start_review_tracks(db, RipMethod.PER_TITLE)
    r = _start_review(signing_key, db)
    assert r.status_code == 200
    assert (ticked.status, unticked.status) == (TrackStatus.QUEUED, TrackStatus.SKIPPED)
    assert job.rip_invocation is RipInvocation.PER_TITLE


def test_rip_start_review_always_full_disc_keeps_the_unticked_titles_queued(signing_key: bytes) -> None:
    db = FakeSession()
    _, unticked, job = _start_review_tracks(db, RipMethod.MKV_ALL)
    r = _start_review(signing_key, db)
    assert r.status_code == 200
    assert unticked.status == TrackStatus.QUEUED
    assert job.rip_invocation is RipInvocation.MKV_ALL


def test_rip_start_review_records_the_routed_sessions_minimum_title_length(signing_key: bytes) -> None:
    db = FakeSession()
    _, _, job = _start_review_tracks(db, RipMethod.AUTO)
    job.metadata_json["scan_result"]["min_title_length_seconds"] = 120
    job.pending_session_id = "ses_min"
    db.rows["sessions"] = [
        Session(
            id="ses_min",
            name="Long titles",
            media_type=MediaType.TV,
            is_builtin=False,
            rip_preset_id="rpr_x",
            transcode_preset_id=None,
            output_path_template="{title}.{ext}",
            overrides_json={"min_length_seconds": 1200},
        )
    ]
    r = _start_review(signing_key, db)
    assert r.status_code == 200
    assert r.json()["metadata_json"]["rip_min_length_seconds"] == 1200


def test_rip_start_review_records_the_scan_minimum_without_a_session_override(signing_key: bytes) -> None:
    db = FakeSession()
    _, _, job = _start_review_tracks(db, RipMethod.AUTO)
    job.metadata_json["scan_result"]["min_title_length_seconds"] = 120
    r = _start_review(signing_key, db)
    assert r.status_code == 200
    assert r.json()["metadata_json"]["rip_min_length_seconds"] == 120


def test_rip_start_review_uses_the_current_setting_and_records_it(signing_key: bytes) -> None:
    """A change to the settings reaches a disc that waits for Start."""
    db = FakeSession()
    _, unticked, job = _start_review_tracks(db, RipMethod.MKV_ALL)
    db.rows["config"] = [Config(id=1, rip_method=RipMethod.PER_TITLE)]
    r = _start_review(signing_key, db)
    assert r.status_code == 200
    assert unticked.status == TrackStatus.SKIPPED
    assert job.rip_method is RipMethod.PER_TITLE


def _patch_tick(signing_key: bytes, status: TrackStatus, excluded: bool) -> Any:
    db = FakeSession()
    _seed_job_with_track(db)
    track = db.rows["tracks"][0]
    track.status = status
    track.excluded = not excluded
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.patch(
            f"/api/jobs/{_JOB_ID_A}",
            json={"tracks": [{"track_id": _TRK_ID_A, "excluded": excluded}]},
            headers=_auth(token),
        )
    return r, track


def test_ticking_a_skipped_track_is_refused_422(signing_key: bytes) -> None:
    r, track = _patch_tick(signing_key, TrackStatus.SKIPPED, excluded=False)
    assert r.status_code == 422
    assert "was not ripped" in r.json()["detail"]
    assert track.excluded is True


def test_unticking_a_skipped_track_is_allowed(signing_key: bytes) -> None:
    r, track = _patch_tick(signing_key, TrackStatus.SKIPPED, excluded=True)
    assert r.status_code == 200, r.text
    assert track.excluded is True


@pytest.mark.parametrize("status", [TrackStatus.QUEUED, TrackStatus.IN_PROGRESS, TrackStatus.DONE, TrackStatus.FAILED])
def test_ticking_a_track_that_was_read_is_allowed(signing_key: bytes, status: TrackStatus) -> None:
    r, track = _patch_tick(signing_key, status, excluded=False)
    assert r.status_code == 200, r.text
    assert track.excluded is False


def test_job_detail_reports_the_jobs_rip_method_and_invocation(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    db.rows["jobs"] = [
        _job(
            "job_01JZXR7K3M5Q8N4VWA00000001",
            status=JobStatus.RIPPED,
            rip_method=RipMethod.AUTO,
            rip_invocation=RipInvocation.PER_TITLE,
        )
    ]
    with TestClient(app) as client:
        r = client.get("/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001", headers=_auth(token))
    assert r.json()["job"]["rip_method"] == "auto"
    assert r.json()["job"]["rip_invocation"] == "per_title"


def test_job_detail_of_a_job_that_never_chose_reports_none(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    db.rows["jobs"] = [_job("job_01JZXR7K3M5Q8N4VWA00000001", status=JobStatus.RIPPED)]
    with TestClient(app) as client:
        r = client.get("/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001", headers=_auth(token))
    assert r.json()["job"]["rip_method"] is None
    assert r.json()["job"]["rip_invocation"] is None


@pytest.mark.parametrize("body", [{"delete_raw": True}, None])
def test_abandon_removes_the_jobs_staging_dir_with_or_without_delete_raw(
    signing_key: bytes, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, body: dict | None
) -> None:
    """The ripper wipes /raw/<id> only on request; the staged copies are never needed again, so they always go."""
    from arm_backend import job_abandon

    monkeypatch.setattr(job_abandon.settings, "RAW_ROOT", str(tmp_path))
    staged = tmp_path / ".staging" / "job_01JZXR7K3M5Q8N4VWA00000001" / "t.mkv"
    staged.parent.mkdir(parents=True)
    staged.write_bytes(b"staged")
    db = FakeSession()
    app, token = _make_app(signing_key, db, _Hub())
    db.rows["jobs"] = [_job(status=JobStatus.RIPPING)]
    with TestClient(app) as client:
        r = client.post("/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/abandon", json=body, headers=_auth(token))
    assert r.status_code == 200
    assert not staged.parent.exists()


# --- retry_track_stage -------------------------------------------------------

_JOB_ID = "job_01JZXR7K3M5Q8N4VWA00000001"
_TRK_ID = "trk_01JZXR7K3M5Q8N4VWA00000001"
_RETRY_URL = f"/api/jobs/{_JOB_ID}/tracks/{_TRK_ID}/stage/retry"


def _stage_row(status: StageStatus, job_id: str = _JOB_ID) -> TrackStage:
    return TrackStage(
        id="stg_1",
        track_id=_TRK_ID,
        job_id=job_id,
        status=status,
        source_path="/raw/a.mkv",
        dest_path="/staging/a.mkv",
        attempts=3,
        last_error="boom",
    )


def test_retry_requeues_a_failed_stage_and_wakes_the_stager(
    signing_key: bytes, monkeypatch: pytest.MonkeyPatch
) -> None:
    woken: list[int] = []
    monkeypatch.setattr(jobs_router, "wake_active_stager", lambda: woken.append(1))
    db = FakeSession()
    hub = _Hub()
    app, token = _make_app(signing_key, db, hub)
    stage = _stage_row(StageStatus.FAILED)
    db.rows["track_stages"] = [stage]
    with TestClient(app) as client:
        r = client.post(_RETRY_URL, headers=_auth(token))
    assert r.status_code == 200
    assert r.json()["status"] == "pending"
    assert (stage.status, stage.attempts) == (StageStatus.PENDING, 0)
    # require_jwt's empty commit, then the retry's own.
    assert db.committed == 2 and woken == [1]
    assert [e["event_type"] for e in hub.events] == ["stage.retried"]


def test_retry_404_without_a_stage(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.post(_RETRY_URL, headers=_auth(token))
    assert r.status_code == 404


def test_retry_404_for_another_jobs_stage(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    db.rows["track_stages"] = [_stage_row(StageStatus.FAILED, job_id="job_01JZXR7K3M5Q8N4VWA00000002")]
    with TestClient(app) as client:
        r = client.post(_RETRY_URL, headers=_auth(token))
    assert r.status_code == 404


def test_retry_409_unless_the_stage_failed(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    stage = _stage_row(StageStatus.COPYING)
    db.rows["track_stages"] = [stage]
    with TestClient(app) as client:
        r = client.post(_RETRY_URL, headers=_auth(token))
    assert r.status_code == 409
    assert "got copying" in r.json()["detail"]
    # Only require_jwt's empty commit; the stage is left alone.
    assert stage.status == StageStatus.COPYING and db.committed == 1


class _SpyStager:
    """Stands in for the active stager: records the job and whether the staging dir still existed."""

    def __init__(self, staged_dir: Path) -> None:
        self.staged_dir = staged_dir
        self.calls: list[tuple[str, bool]] = []

    async def cancel_job(self, job_id: str) -> None:
        self.calls.append((job_id, self.staged_dir.exists()))


def _abandon_with_spy(signing_key: bytes, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, body: dict | None) -> Any:
    from arm_backend import job_abandon, stager

    monkeypatch.setattr(job_abandon.settings, "RAW_ROOT", str(tmp_path))
    staged = tmp_path / ".staging" / "job_01JZXR7K3M5Q8N4VWA00000001" / "t.mkv"
    staged.parent.mkdir(parents=True)
    staged.write_bytes(b"staged")
    spy = _SpyStager(staged.parent)
    monkeypatch.setattr(stager, "_active_stager", spy)
    db = FakeSession()
    app, token = _make_app(signing_key, db, _Hub())
    db.rows["jobs"] = [_job(status=JobStatus.RIPPING)]
    with TestClient(app) as client:
        r = client.post("/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/abandon", json=body, headers=_auth(token))
    assert r.status_code == 200
    return spy


@pytest.mark.parametrize("body", [{"delete_raw": True}, None])
def test_abandon_stops_the_stage_copy_before_removing_the_staging_dir(
    signing_key: bytes, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, body: dict | None
) -> None:
    spy = _abandon_with_spy(signing_key, tmp_path, monkeypatch, body)
    assert spy.calls == [("job_01JZXR7K3M5Q8N4VWA00000001", True)]
    assert not spy.staged_dir.exists()


# --- structure-scan jobs: MakeMKV failure and unrippable playlists ---------------


def _structure_review_job(
    db: FakeSession, *, titles_without: str | None = None, failure: dict[str, Any] | None = None
) -> None:
    """A Blu-ray held in review with tracks keyed by title ref; MakeMKV's titles present unless `failure`."""
    from tests.bd_structure_scans import PICK, br3d_makemkv_titles, br3d_structure_scan

    scan = br3d_structure_scan()
    if failure is None:
        scan = scan.model_copy(update={"titles": [t for t in br3d_makemkv_titles() if t.source_file != titles_without]})
    meta: dict[str, Any] = {"scan_result": scan.model_dump(mode="json")}
    if failure is not None:
        meta["makemkv_failure"] = failure
    db.rows["jobs"] = [
        Job(
            id=_JOB_ID_A,
            drive_id=_DRV_ID_A,
            disc_type=DiscType.BLURAY,
            status=JobStatus.AWAITING_REVIEW,
            title="Feature",
            resumed_from_crash=False,
            metadata_json=meta,
        )
    ]
    db.rows["tracks"] = [
        Track(id=f"trk_{n:026d}", job_id=_JOB_ID_A, kind=TrackKind.VIDEO_TITLE, index=n, source_ref=ref, excluded=True)
        for n, ref in enumerate(["00102.mpls", PICK, "00334.mpls:2", "00342.mpls"])
    ]


def test_rip_start_review_is_refused_after_makemkv_failed(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    _structure_review_job(db, failure={"reason": "timed_out", "detail": "makemkvcon timed out"})
    with TestClient(app) as client:
        r = client.post(f"/api/jobs/{_JOB_ID_A}/rip-start-review", headers=_auth(token))
    assert r.status_code == 409
    assert r.json()["detail"] == scan_failure_text(
        ScanFailure(reason=ScanFailureReason.TIMED_OUT, detail="makemkvcon timed out")
    )
    assert db.rows["jobs"][0].status == JobStatus.AWAITING_REVIEW


def test_an_operator_tick_on_a_playlist_makemkv_does_not_list_is_refused(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    _structure_review_job(db, titles_without="00102.mpls")
    body = {"tracks": [{"track_id": db.rows["tracks"][0].id, "excluded": False}]}
    with TestClient(app) as client:
        r = client.patch(f"/api/jobs/{_JOB_ID_A}", json=body, headers=_auth(token))
    assert r.status_code == 422
    assert "00102.mpls" in r.json()["detail"]


def test_an_operator_tick_on_a_listed_playlist_and_an_untick_of_an_unlisted_one_are_allowed(
    signing_key: bytes,
) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    _structure_review_job(db, titles_without="00102.mpls")
    tracks = db.rows["tracks"]
    body = {
        "tracks": [
            {"track_id": tracks[1].id, "excluded": False},
            {"track_id": tracks[0].id, "excluded": True},
        ]
    }
    with TestClient(app) as client:
        r = client.patch(f"/api/jobs/{_JOB_ID_A}", json=body, headers=_auth(token))
    assert r.status_code == 200, r.text


@pytest.mark.parametrize(
    ("body", "reason"),
    [({"title": "Show", "season": 2}, "operator_disc"), ({"title": "Show"}, "resolve")],
)
def test_a_resolve_places_the_job_again_for_its_season_or_its_work(signing_key: bytes, body: dict, reason: str) -> None:
    """A manual season (or disc) is new facts about the disc: the job is placed again as an operator disc edit,
    never identified again. A title alone places it again for the new work."""
    db = FakeSession()
    db.rows["jobs"] = [_job(status=JobStatus.AWAITING_USER_ID)]
    app, token = _make_app(signing_key, db)
    placement = RecordingPlacement()
    install(app, placement=placement, providers=app.state.test_providers)
    with TestClient(app) as client:
        r = client.post("/api/jobs/job_01JZXR7K3M5Q8N4VWA00000001/resolve", json=body, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert placement.scheduled == [("job_01JZXR7K3M5Q8N4VWA00000001", reason)]


def test_an_accept_takes_its_status_from_the_decision(signing_key: bytes, monkeypatch: pytest.MonkeyPatch) -> None:
    """The route decides no status: a decision that still holds the job (here for an earlier rip) keeps it held
    although the review gate is off."""
    from arm_backend.identify import orchestrator
    from arm_backend.identify.decide import IdentifyDecision, IdentifyDecisionKind
    from arm_common.schemas.identify import HoldReason

    monkeypatch.setattr(
        orchestrator, "decide", lambda *_a: IdentifyDecision(IdentifyDecisionKind.HOLD, (HoldReason.PREVIOUSLY_RIPPED,))
    )
    r = _accept(signing_key, _suggested_job(), Config(id=1, hold_for_review=False, ripping_paused=False))
    assert r.status_code == 200, r.text
    body = r.json()["job"]
    assert (body["status"], body["title"], body["wait_start_time"]) == ("awaiting_review", "Iron Man", None)


_ANCHOR = datetime(2026, 12, 1, 9, tzinfo=timezone.utc)


@pytest.mark.parametrize(
    ("status", "wait", "flags", "gate", "expected"),
    [
        # A disc waiting for identification is released to rip, review gate or not.
        (JobStatus.AWAITING_USER_ID, None, {}, True, ("identified", False)),
        (JobStatus.AWAITING_USER_ID, None, {}, False, ("identified", False)),
        # A review hold stays exactly as it was: no release, no new countdown, an old one kept.
        (JobStatus.AWAITING_REVIEW, None, {}, False, ("awaiting_review", False)),
        (JobStatus.AWAITING_REVIEW, None, {}, True, ("awaiting_review", False)),
        (JobStatus.AWAITING_REVIEW, _ANCHOR, {}, True, ("awaiting_review", True)),
        # A blocked miss stays on its card for Start, with the gate's countdown when the gate is on.
        (
            JobStatus.AWAITING_REVIEW,
            None,
            {"blocked_miss": True, "unidentified": True},
            False,
            ("awaiting_review", False),
        ),
        (
            JobStatus.AWAITING_REVIEW,
            None,
            {"blocked_miss": True, "unidentified": True},
            True,
            ("awaiting_review", True),
        ),
        # A finished placeholder becomes a finished rip; an identified job stays.
        (JobStatus.RIPPED_AWAITING_IDENTIFY, None, {}, True, ("ripped", False)),
        (JobStatus.IDENTIFIED, None, {}, True, ("identified", False)),
    ],
)
def test_resolve_status_matches_the_old_promote_and_keep_on_card_rules(
    signing_key: bytes, status: JobStatus, wait: datetime | None, flags: dict, gate: bool, expected: tuple
) -> None:
    db = FakeSession()
    job = _job(status=status, meta={"flags": dict(flags)})
    job.wait_start_time = wait
    db.rows["jobs"] = [job]
    db.rows["config"] = [Config(id=1, hold_for_review=gate, ripping_paused=False)]
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.post(f"/api/jobs/{job.id}/resolve", json={"title": "Named"}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert (job.status.value, job.wait_start_time is not None) == expected
    if wait is not None:
        assert job.wait_start_time == wait  # the countdown anchor is kept, not restarted
    assert flag_is_set(job.metadata_json, "unidentified") is False


def test_accept_releases_a_disc_waiting_for_identification_whatever_the_gate(signing_key: bytes) -> None:
    r = _accept(signing_key, _suggested_job(JobStatus.AWAITING_USER_ID), Config(id=1, hold_for_review=True))
    assert r.status_code == 200, r.text
    assert (r.json()["job"]["status"], r.json()["job"]["wait_start_time"]) == ("identified", None)


@pytest.mark.parametrize(("gate", "expected"), [(False, ("identified", False)), (True, ("awaiting_review", True))])
def test_accepting_a_row_of_a_blocked_shortlist_releases_it_like_any_hold(
    signing_key: bytes, gate: bool, expected: tuple
) -> None:
    """A close shortlist routed as a blocked miss waits on its card; accepting one of its rows releases it (gate
    off) or starts the review countdown (gate on), and the blocked marker goes."""
    job = _shortlisted_job()
    job.metadata_json["flags"] = {"unidentified": True, "blocked_miss": True}
    r = _accept(
        signing_key,
        job,
        Config(id=1, hold_for_review=gate, ripping_paused=False),
        {"alternative": 1},
        source=_Details(_recall_2012()),
    )
    assert r.status_code == 200, r.text
    assert (job.status.value, job.wait_start_time is not None) == expected
    assert flag_is_set(job.metadata_json, "blocked_miss") is False


def _job_with_tmdb_show(row: dict) -> Job:
    """A job holding `row` whose ids so far came from TMDb, and an episode placement made for that show."""
    job = _suggested_job(report=_held_report([row], profile="tv"))
    job.metadata_json["identity"] = {"provider": "tmdb", "external_ids": {"tmdb": "1399", "tmdb_kind": "tv"}}
    job.metadata_json["identity_claims"]["sources"]["placement:episode_runtime:tmdb"] = {
        "status": "ok",
        "inputs": {"show_id": "1399", "season": 1},
    }
    return job


def test_an_accept_from_another_provider_keeps_the_stored_ids_and_placements(signing_key: bytes) -> None:
    """A TVDB record carrying no TMDb id is no evidence of another show: both ids stay and the placements keep
    their show id."""
    job = _job_with_tmdb_show(_row("Game of Thrones", 2011, "121361", provider="tvdb", kind="tv", tvdb="121361"))
    record = ProviderRecord(title="Game of Thrones", year=2011, kind="tv", ids={"tvdb": "121361"})
    r = _accept(signing_key, job, Config(id=1), source=_Details(record), provider="tvdb")
    assert r.status_code == 200, r.text
    ids = job.metadata_json["identity"]["external_ids"]
    assert (ids["tmdb"], ids["tvdb"]) == ("1399", "121361")
    inputs = job.metadata_json["identity_claims"]["sources"]["placement:episode_runtime:tmdb"]["inputs"]
    assert inputs["show_id"] == "1399"


def test_an_accept_contradicting_a_stored_id_of_the_same_provider_replaces_it_and_forgets(signing_key: bytes) -> None:
    job = _job_with_tmdb_show(_row("Other", 2001, "999", kind="tv", tmdb="999"))
    record = ProviderRecord(title="Other", year=2001, kind="tv", ids={"tmdb": "999", "tmdb_kind": "tv"})
    r = _accept(signing_key, job, Config(id=1), source=_Details(record))
    assert r.status_code == 200, r.text
    assert job.metadata_json["identity"]["external_ids"]["tmdb"] == "999"
    inputs = job.metadata_json["identity_claims"]["sources"]["placement:episode_runtime:tmdb"]["inputs"]
    assert inputs["show_id"] is None


def test_a_fallback_accept_with_no_poster_states_none(signing_key: bytes) -> None:
    job = _suggested_job()
    job.poster_url = "https://x/old.jpg"
    r = _accept(signing_key, job, Config(id=1), source=_Details(None))
    assert r.status_code == 200, r.text
    assert "poster_url" not in job.metadata_json["identity_claims"]["sources"]["manual"]["job"]


@pytest.mark.parametrize(("body", "placed"), [({"disc_total": 4}, False), ({"disc_number": 2}, True)])
def test_a_patch_job_edit_places_the_job_again_only_when_its_identity_changed(
    signing_key: bytes, body: dict, placed: bool
) -> None:
    """disc_total is no part of the identity placement works from: it settles without placing again."""
    db = FakeSession()
    _seed_job_with_track(db)
    _claimed(db.rows["jobs"][0], title="Box Set")
    app, token = _make_app(signing_key, db)
    placement = RecordingPlacement()
    install(app, placement=placement, providers=app.state.test_providers)
    with TestClient(app) as c:
        r = c.patch(f"/api/jobs/{_JOB_ID_A}", json=body, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert placement.scheduled == ([(_JOB_ID_A, "operator_disc")] if placed else [])
    assert db.rows["jobs"][0].identity_provenance[next(iter(body))] == "manual"


@pytest.mark.parametrize(
    ("body", "readopted"), [({"media_type": "tv"}, True), ({"media_type": "tv", "tick_one_version": True}, False)]
)
def test_a_patch_setting_the_version_policy_does_not_readopt_it_for_a_new_kind(
    signing_key: bytes, monkeypatch: pytest.MonkeyPatch, body: dict, readopted: bool
) -> None:
    from arm_backend.identify.resolve import manual_edits

    calls: list[str] = []

    async def _readopt(db: Any, job: Job, orchestrator: Any) -> None:
        calls.append(job.id)

    async def _toggle(db: Any, job: Job, previous: Any) -> bool:
        return False

    monkeypatch.setattr(manual_edits, "_readopt_versions", _readopt)
    monkeypatch.setattr(manual_edits, "_apply_version_toggle", _toggle)
    db = FakeSession()
    job = _kind_job()
    job.media_type = MediaType.MOVIE
    db.rows["jobs"] = [job]
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.patch(f"/api/jobs/{job.id}", json=body, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert calls == ([job.id] if readopted else [])
