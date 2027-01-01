"""`POST /api/ripper/jobs/{id}/resume` and
`GET /api/ripper/drives/{id}/in-flight-job` end-to-end."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient

from arm_backend.crash_recovery import _sweep
from arm_backend.db import get_session
from arm_backend import rip_preset_resolution
from arm_backend.routers import ripper as ripper_router
from arm_common import (
    Config,
    DiscType,
    Drive,
    DriveStatus,
    Job,
    JobStatus,
    RipInvocation,
    RipMethod,
    Track,
    TrackKind,
    TrackStatus,
)

from tests._fakes import FakeSession
from tests._identify_app import install


class _CapturingHub:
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


def _seed(db: FakeSession, *, job_status: JobStatus = JobStatus.RIPPING) -> None:
    db.rows["drives"] = [
        Drive(
            id="drv_x",
            hostname="ripper-host",
            device_path="/dev/sr0",
            status=DriveStatus.ONLINE,
        )
    ]
    db.rows["jobs"] = [
        Job(
            id="job_01JZXR7K3M5Q8N4VWA00000001",
            drive_id="drv_x",
            disc_type=DiscType.DVD,
            title="Iron Man",
            year=2008,
            status=job_status,
            metadata_json={},
            resumed_from_crash=False,
        )
    ]
    db.rows["tracks"] = [
        Track(
            id="trk_1",
            job_id="job_01JZXR7K3M5Q8N4VWA00000001",
            kind=TrackKind.VIDEO_TITLE,
            index=1,
            source_ref="1",
            status=TrackStatus.IN_PROGRESS,
            attempts=1,
        )
    ]


def _make_app(db: FakeSession, *, hub: _CapturingHub | None = None) -> FastAPI:
    app = FastAPI()
    app.state.ws_hub = hub
    install(app)
    app.include_router(ripper_router.router)

    async def _override_session() -> FakeSession:
        return db

    app.dependency_overrides[get_session] = _override_session
    return app


def _service_headers() -> dict[str, str]:
    return {
        "Authorization": "Bearer tok-service",
        "X-ARM-Hostname": "ripper-host",
    }


# ---------- /resume ----------


def test_resume_happy_path_resets_and_emits() -> None:
    db = FakeSession()
    _seed(db)
    hub = _CapturingHub()
    app = _make_app(db, hub=hub)
    with TestClient(app) as client:
        r = client.post("/api/ripper/jobs/job_01JZXR7K3M5Q8N4VWA00000001/resume", headers=_service_headers())
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["job_id"] == "job_01JZXR7K3M5Q8N4VWA00000001"
    assert len(body["tracks"]) == 1
    assert body["tracks"][0]["status"] == "queued"
    assert body["tracks"][0]["attempts"] == 2  # 1 → 2
    job = db.rows["jobs"][0]
    assert job.resumed_from_crash is True
    resumed = [e for e in hub.events if e["event_type"] == "rip.resumed"]
    assert len(resumed) == 1
    assert resumed[0]["payload"]["job_id"] == "job_01JZXR7K3M5Q8N4VWA00000001"
    assert resumed[0]["payload"]["resumed_from_crash"] is True


def test_resume_returns_a_finished_track_as_done_with_the_invocation_the_job_ran(tmp_path: Path) -> None:
    db = FakeSession()
    _seed(db)
    finished = tmp_path / "title_t00.mkv"
    finished.write_bytes(b"x" * 16)
    track = db.rows["tracks"][0]
    track.status = TrackStatus.DONE
    track.output_path = str(finished)
    track.size_bytes = 16
    job = db.rows["jobs"][0]
    job.rip_method, job.rip_invocation = RipMethod.AUTO, RipInvocation.PER_TITLE
    # The global setting changed since Start: a resume reports what the job ran, not the current setting.
    db.rows["config"] = [Config(id=1, rip_method=RipMethod.MKV_ALL)]
    app = _make_app(db, hub=_CapturingHub())
    with TestClient(app) as client:
        r = client.post("/api/ripper/jobs/job_01JZXR7K3M5Q8N4VWA00000001/resume", headers=_service_headers())
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["tracks"][0]["status"] == "done"
    assert body["tracks"][0]["attempts"] == 1
    assert body["rip_invocation"] == "per_title"


def test_resume_idempotent_does_not_inflate_attempts() -> None:
    db = FakeSession()
    _seed(db)
    # First resume.
    app = _make_app(db, hub=_CapturingHub())
    with TestClient(app) as client:
        first = client.post("/api/ripper/jobs/job_01JZXR7K3M5Q8N4VWA00000001/resume", headers=_service_headers())
    assert first.status_code == 200
    track_after_first = db.rows["tracks"][0]
    assert track_after_first.attempts == 2

    # Second resume — track is now QUEUED already, attempts must not increment.
    app2 = _make_app(db, hub=_CapturingHub())
    with TestClient(app2) as client:
        second = client.post("/api/ripper/jobs/job_01JZXR7K3M5Q8N4VWA00000001/resume", headers=_service_headers())
    assert second.status_code == 200
    assert db.rows["tracks"][0].attempts == 2


def test_resume_resolves_routed_session_exactly_once() -> None:
    """Resume must resolve the routed session ONE time
    per request, mirroring rip-start. Before the fix, resolve_rip_preset_id_for_job
    and resolve_min_length_override each independently called
    resolve_routed_session_id."""
    db = FakeSession()
    _seed(db)

    calls: list[str] = []
    orig = rip_preset_resolution.resolve_routed_session_id

    async def _counting(db_arg: Any, job_arg: Any) -> Any:
        calls.append(job_arg.id)
        return await orig(db_arg, job_arg)

    rip_preset_resolution.resolve_routed_session_id = _counting  # type: ignore[assignment]
    try:
        app = _make_app(db, hub=_CapturingHub())
        with TestClient(app) as client:
            r = client.post("/api/ripper/jobs/job_01JZXR7K3M5Q8N4VWA00000001/resume", headers=_service_headers())
    finally:
        rip_preset_resolution.resolve_routed_session_id = orig  # type: ignore[assignment]

    assert r.status_code == 200, r.text
    assert len(calls) == 1


def test_resume_on_non_ripping_job_returns_409() -> None:
    db = FakeSession()
    _seed(db, job_status=JobStatus.RIPPED)
    app = _make_app(db, hub=_CapturingHub())
    with TestClient(app) as client:
        r = client.post("/api/ripper/jobs/job_01JZXR7K3M5Q8N4VWA00000001/resume", headers=_service_headers())
    assert r.status_code == 409


def test_resume_unknown_job_returns_404() -> None:
    db = FakeSession()
    _seed(db)
    app = _make_app(db, hub=_CapturingHub())
    with TestClient(app) as client:
        r = client.post("/api/ripper/jobs/job_01JZXR7K3M5Q8N4VWA0000000M/resume", headers=_service_headers())
    assert r.status_code == 404


def test_resume_unauthenticated_returns_401() -> None:
    db = FakeSession()
    _seed(db)
    app = _make_app(db, hub=_CapturingHub())
    with TestClient(app) as client:
        r = client.post("/api/ripper/jobs/job_01JZXR7K3M5Q8N4VWA00000001/resume")
    assert r.status_code == 401


def test_resume_wrong_hostname_returns_403() -> None:
    db = FakeSession()
    _seed(db)
    app = _make_app(db, hub=_CapturingHub())
    with TestClient(app) as client:
        r = client.post(
            "/api/ripper/jobs/job_01JZXR7K3M5Q8N4VWA00000001/resume",
            headers={"Authorization": "Bearer tok-service", "X-ARM-Hostname": "wrong-host"},
        )
    assert r.status_code == 403


# ---------- a backend restart after a ripper restarted mid-rip ----------


def _crashed_and_restarted(db: FakeSession) -> datetime:
    """Seed a rip whose ripper crashed and was restarted: the job's rip began
    an hour ago, its new container started a minute ago. Returns that start."""
    _seed(db)
    now = datetime.now(UTC)
    db.rows["jobs"][0].started_at = now - timedelta(hours=1)
    return now - timedelta(minutes=1)


async def _restart_sweep(db: FakeSession, container_started: datetime) -> int:
    return await _sweep(db, {"drv_x": container_started})  # type: ignore[arg-type]


async def test_sweep_leaves_a_rip_resumed_via_resume_alone() -> None:
    db = FakeSession()
    container_started = _crashed_and_restarted(db)
    with TestClient(_make_app(db, hub=_CapturingHub())) as client:
        r = client.post("/api/ripper/jobs/job_01JZXR7K3M5Q8N4VWA00000001/resume", headers=_service_headers())
    assert r.status_code == 200, r.text
    db.rows["tracks"][0].status = TrackStatus.DONE

    assert await _restart_sweep(db, container_started) == 0
    assert db.rows["tracks"][0].status == TrackStatus.DONE


async def test_sweep_leaves_a_rip_reacquired_via_rip_start_alone() -> None:
    db = FakeSession()
    container_started = _crashed_and_restarted(db)
    with TestClient(_make_app(db, hub=_CapturingHub())) as client:
        r = client.post("/api/ripper/jobs/job_01JZXR7K3M5Q8N4VWA00000001/rip-start", headers=_service_headers())
    assert r.status_code == 200, r.text
    db.rows["tracks"][0].status = TrackStatus.DONE

    assert await _restart_sweep(db, container_started) == 0
    assert db.rows["tracks"][0].status == TrackStatus.DONE


# ---------- /drives/{id}/in-flight-job ----------


def test_in_flight_returns_ripping_job() -> None:
    db = FakeSession()
    _seed(db)
    app = _make_app(db)
    with TestClient(app) as client:
        r = client.get(
            "/api/ripper/drives/drv_x/in-flight-job",
            headers={"Authorization": "Bearer tok-service"},
        )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["id"] == "job_01JZXR7K3M5Q8N4VWA00000001"
    assert body["status"] == "ripping"


def test_in_flight_no_ripping_job_returns_404() -> None:
    db = FakeSession()
    _seed(db, job_status=JobStatus.RIPPED)
    app = _make_app(db)
    with TestClient(app) as client:
        r = client.get(
            "/api/ripper/drives/drv_x/in-flight-job",
            headers={"Authorization": "Bearer tok-service"},
        )
    assert r.status_code == 404


def test_in_flight_unknown_drive_returns_404() -> None:
    db = FakeSession()
    _seed(db)
    app = _make_app(db)
    with TestClient(app) as client:
        r = client.get(
            "/api/ripper/drives/drv_missing/in-flight-job",
            headers={"Authorization": "Bearer tok-service"},
        )
    assert r.status_code == 404


def test_in_flight_unauthenticated_returns_401() -> None:
    db = FakeSession()
    _seed(db)
    app = _make_app(db)
    with TestClient(app) as client:
        r = client.get("/api/ripper/drives/drv_x/in-flight-job")
    assert r.status_code == 401
