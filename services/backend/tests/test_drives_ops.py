"""POST /api/drives/rescan + GET /api/drives/diagnostic (backend-side, no HW)."""

from __future__ import annotations

import secrets
from datetime import datetime, timedelta, timezone


import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from arm_backend.db import get_session
from arm_backend.jwt_utils import issue_access_token
from arm_backend.routers import drives as drives_router
from arm_common import Drive, DriveStatus, User
from arm_common.enums import DriveKind, DriveMediaStatus
from arm_common.models.user import GUEST_ROLE

from tests._fakes import FakeSession


@pytest.fixture
def signing_key() -> bytes:
    return secrets.token_bytes(32)


def _seed(db: FakeSession) -> None:
    now = datetime.now(timezone.utc)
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
            id="drv_frsh000000000000000000001",
            hostname="h1",
            device_path="/dev/sr0",
            status=DriveStatus.ONLINE,
            media_status=DriveMediaStatus.LOADED,
            media_status_at=now,
        ),
        Drive(
            id="drv_stal000000000000000000002",
            hostname="h2",
            device_path="/dev/sr1",
            status=DriveStatus.ONLINE,
            media_status=DriveMediaStatus.NO_DISC,
            media_status_at=now - timedelta(hours=2),
        ),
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


class _StubScanner:
    """Scanner stub for the pre-existing rescan tests below:
    they predate the real scanner and only assert the heartbeat-derived
    online/stale counts, so the scan itself is a no-op summary."""

    def __init__(self, summary) -> None:
        self.summary = summary
        self.calls = 0

    async def scan_once(self, session, *, prune_now: bool = False):
        self.calls += 1
        return self.summary


def test_diagnostic_reports_drives(signing_key: bytes) -> None:
    """No `drive_scanner`/`ripper_manager` on app.state -> both surface as
    system notes; drive rows (default lifecycle ENROLLED, no container info
    without a manager) are still judged on their own heartbeat freshness."""
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.get("/api/drives/diagnostic", headers=_auth(token))
    assert r.status_code == 200, r.text
    body = r.json()
    by_id = {d["id"]: d for d in body["drives"]}
    assert by_id["drv_frsh000000000000000000001"]["healthy"] is True
    assert by_id["drv_stal000000000000000000002"]["healthy"] is False
    assert by_id["drv_stal000000000000000000002"]["notes"]
    assert "drive scanner is not running" in body["system"]
    assert "ripper manager is not running: enroll is unavailable" in body["system"]


def test_rescan_counts_online_and_stale(signing_key: bytes) -> None:
    from arm_backend.drive_scanner import ScanSummary

    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    app.state.drive_scanner = _StubScanner(ScanSummary(detected=0, ignored=0, enrolled=0, absent=0, pruned=0))
    with TestClient(app) as client:
        r = client.post("/api/drives/rescan", headers=_auth(token))
    assert r.status_code == 200, r.text
    # Seed has exactly one fresh+ONLINE drive and one stale drive.
    assert r.json()["online"] == 1
    assert r.json()["stale"] == 1


def test_diagnostic_unauthenticated_reads_as_guest(signing_key: bytes) -> None:
    """No Authorization header falls back to the guest account (read-only route)."""
    db = FakeSession()
    _seed(db)
    app, _ = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.get("/api/drives/diagnostic")
    assert r.status_code == 200


def test_diagnostic_drive_no_heartbeat(signing_key: bytes) -> None:
    """Drive with media_status_at=None → healthy=False, 'no media-status heartbeat' note."""
    db = FakeSession()
    db.rows["users"] = [User(id="usr_admin", username="admin", password_hash="x", password_must_change=False)]
    db.rows["drives"] = [
        Drive(
            id="drv_nohb000000000000000000003",
            hostname="h3",
            device_path="/dev/sr2",
            status=DriveStatus.ONLINE,
            media_status=None,
            media_status_at=None,
        ),
    ]
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.get("/api/drives/diagnostic", headers=_auth(token))
    assert r.status_code == 200, r.text
    item = r.json()["drives"][0]
    assert item["healthy"] is False
    assert "no media-status heartbeat recorded" in item["notes"]


def test_diagnostic_drive_offline_status(signing_key: bytes) -> None:
    """Enrolled drive with status OFFLINE and present=True -> stale-heartbeat wording."""
    now = datetime.now(timezone.utc)
    db = FakeSession()
    db.rows["users"] = [User(id="usr_admin", username="admin", password_hash="x", password_must_change=False)]
    db.rows["drives"] = [
        Drive(
            id="drv_offl000000000000000000004",
            hostname="h4",
            device_path="/dev/sr3",
            status=DriveStatus.OFFLINE,
            present=True,
            media_status=DriveMediaStatus.UNAVAILABLE,
            media_status_at=now,
        ),
    ]
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.get("/api/drives/diagnostic", headers=_auth(token))
    assert r.status_code == 200, r.text
    item = r.json()["drives"][0]
    assert item["healthy"] is False
    assert "ripper heartbeat is stale" in item["notes"]


def test_rescan_unauthenticated_reads_as_guest(signing_key: bytes) -> None:
    """No Authorization header falls back to the guest account (read-only route)."""
    from arm_backend.drive_scanner import ScanSummary

    db = FakeSession()
    _seed(db)
    app, _ = _make_app(signing_key, db)
    app.state.drive_scanner = _StubScanner(ScanSummary(detected=0, ignored=0, enrolled=0, absent=0, pruned=0))
    with TestClient(app) as client:
        r = client.post("/api/drives/rescan")
    assert r.status_code == 200


def test_list_drives_returns_all(signing_key: bytes) -> None:
    """GET /api/drives returns the full drive list."""
    db = FakeSession()
    _seed(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.get("/api/drives", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert len(r.json()) == 2


class _Hub:
    def __init__(self) -> None:
        self.events: list[dict] = []
        self.commits_at_emit = 0

    async def emit(self, topic, event_type, payload, *, session=None, **_kw) -> None:
        self.events.append({"topic": topic, "event_type": event_type, "payload": payload})
        self.commits_at_emit = session.committed


def _cancel_scan_client(signing_key: bytes, db: FakeSession) -> tuple[TestClient, str, _Hub]:
    app, token = _make_app(signing_key, db)
    hub = _Hub()
    app.state.ws_hub = hub
    return TestClient(app), token, hub


def test_cancel_scan_emits_the_command_to_the_drives_ripper(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    db.rows["jobs"] = []
    client, token, hub = _cancel_scan_client(signing_key, db)
    with client:
        r = client.post("/api/drives/drv_frsh000000000000000000001/cancel-scan", headers=_auth(token))
    assert r.status_code == 204, r.text
    assert hub.events == [
        {"topic": "ripper.commands.drv_frsh000000000000000000001", "event_type": "scan.cancel", "payload": {}}
    ]
    assert db.committed == hub.commits_at_emit + 1  # the audit Event row the hub wrote is committed


@pytest.mark.parametrize(
    ("update", "detail"),
    [
        ({"present": False}, "not connected"),
        ({"media_status_at": None}, "no heartbeat yet"),
        ({"media_status_at": datetime.now(timezone.utc) - timedelta(minutes=10)}, "offline (last heartbeat"),
        ({"kind": DriveKind.VIRTUAL}, "cannot cancel a scan on an ISO rip drive"),
    ],
)
def test_cancel_scan_refuses_a_drive_nobody_would_act_for(signing_key: bytes, update: dict, detail: str) -> None:
    """An offline ripper never sees the command, and an ISO rip drive's cancel would end its one-shot pipeline."""
    db = FakeSession()
    _seed(db)
    db.rows["jobs"] = []
    for key, value in update.items():
        setattr(db.rows["drives"][0], key, value)
    client, token, hub = _cancel_scan_client(signing_key, db)
    with client:
        r = client.post("/api/drives/drv_frsh000000000000000000001/cancel-scan", headers=_auth(token))
    assert r.status_code == 409, r.text
    assert detail in r.json()["detail"]
    assert hub.events == []


def test_cancel_scan_unknown_drive_is_404(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    client, token, hub = _cancel_scan_client(signing_key, db)
    with client:
        r = client.post("/api/drives/drv_nope/cancel-scan", headers=_auth(token))
    assert r.status_code == 404
    assert hub.events == []


def test_cancel_scan_with_a_live_job_is_409(signing_key: bytes) -> None:
    from arm_common import DiscType, Job, JobStatus

    db = FakeSession()
    _seed(db)
    db.rows["jobs"] = [
        Job(
            id="job_01JZXR7K3M5Q8N4VWA00000001",
            drive_id="drv_frsh000000000000000000001",
            disc_type=DiscType.DVD,
            status=JobStatus.RIPPING,
            metadata_json={},
            resumed_from_crash=False,
        )
    ]
    client, token, hub = _cancel_scan_client(signing_key, db)
    with client:
        r = client.post("/api/drives/drv_frsh000000000000000000001/cancel-scan", headers=_auth(token))
    assert r.status_code == 409
    assert hub.events == []


def test_cancel_scan_needs_write_access(signing_key: bytes) -> None:
    db = FakeSession()
    _seed(db)
    client, _, hub = _cancel_scan_client(signing_key, db)
    guest, _ = issue_access_token("usr_guest", "guest", signing_key)
    with client:
        r = client.post("/api/drives/drv_frsh000000000000000000001/cancel-scan", headers=_auth(guest))
    assert r.status_code == 403
    assert hub.events == []
