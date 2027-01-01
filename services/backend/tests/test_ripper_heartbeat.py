"""POST /api/ripper/heartbeat — service-token-gated, writes
media_status / media_status_at / last_seen_at on the drive row."""

from __future__ import annotations

import secrets


import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from arm_backend.db import get_session
from arm_backend.routers import ripper as ripper_router
from arm_common import Drive, DriveMediaStatus, DriveStatus

from tests._fakes import FakeSession


@pytest.fixture
def signing_key() -> bytes:
    return secrets.token_bytes(32)


def _make_app(db: FakeSession) -> FastAPI:
    app = FastAPI()
    app.include_router(ripper_router.router)

    async def _override_session() -> FakeSession:
        return db

    app.dependency_overrides[get_session] = _override_session
    return app


def _service_auth() -> dict[str, str]:
    return {"Authorization": "Bearer tok-service"}


def _seed(db: FakeSession) -> Drive:
    drive = Drive(
        id="drv_x",
        hostname="ripper-host",
        device_path="/dev/sr0",
        display_name=None,
        status=DriveStatus.ONLINE,
        default_session_id=None,
        media_status=None,
        media_status_at=None,
        # explicit None: a hand-built Drive only serialises fields that were set
        # (a real SELECT sets every column); get_drive's body must carry this key
        last_seen_at=None,
    )
    db.rows["drives"] = [drive]
    return drive


def test_heartbeat_persists_media_status() -> None:
    db = FakeSession()
    drive = _seed(db)
    app = _make_app(db)
    with TestClient(app) as client:
        r = client.post(
            "/api/ripper/heartbeat",
            json={"drive_id": "drv_x", "media_status": "loaded", "scanning": False},
            headers=_service_auth(),
        )
    assert r.status_code == 204, r.text
    assert drive.media_status == DriveMediaStatus.LOADED
    assert drive.media_status_at is not None
    # last_seen_at also bumped (no separate liveness ping needed).
    assert drive.last_seen_at == drive.media_status_at


@pytest.mark.parametrize("scanning", [True, False])
def test_heartbeat_persists_the_scanning_flag(scanning: bool) -> None:
    db = FakeSession()
    drive = _seed(db)
    drive.scanning = not scanning
    with TestClient(_make_app(db)) as client:
        r = client.post(
            "/api/ripper/heartbeat",
            json={"drive_id": "drv_x", "media_status": "loaded", "scanning": scanning},
            headers=_service_auth(),
        )
    assert r.status_code == 204, r.text
    assert drive.scanning is scanning


def test_a_heartbeat_from_before_the_scanning_field_is_accepted_as_not_scanning() -> None:
    """A ripper container kept on an older image mid-rip beats without `scanning`; a 422 would age its row out."""
    db = FakeSession()
    drive = _seed(db)
    drive.scanning = True
    with TestClient(_make_app(db)) as client:
        r = client.post(
            "/api/ripper/heartbeat", json={"drive_id": "drv_x", "media_status": "loaded"}, headers=_service_auth()
        )
    assert r.status_code == 204, r.text
    assert drive.scanning is False


def test_heartbeat_unknown_drive_returns_404() -> None:
    db = FakeSession()
    db.rows["drives"] = []
    app = _make_app(db)
    with TestClient(app) as client:
        r = client.post(
            "/api/ripper/heartbeat",
            json={"drive_id": "drv_missing", "media_status": "loaded", "scanning": False},
            headers=_service_auth(),
        )
    assert r.status_code == 404


def test_heartbeat_requires_service_token() -> None:
    db = FakeSession()
    _seed(db)
    app = _make_app(db)
    with TestClient(app) as client:
        r = client.post(
            "/api/ripper/heartbeat",
            json={"drive_id": "drv_x", "media_status": "loaded", "scanning": False},
        )
    assert r.status_code in (401, 403)


def test_detached_heartbeat_marks_the_drive_offline_and_absent() -> None:
    db = FakeSession()
    drive = _seed(db)
    with TestClient(_make_app(db)) as client:
        r = client.post(
            "/api/ripper/heartbeat",
            json={"drive_id": "drv_x", "media_status": "detached", "scanning": False},
            headers=_service_auth(),
        )
    assert r.status_code == 204
    assert drive.status is DriveStatus.OFFLINE and drive.present is False
    assert drive.media_status is DriveMediaStatus.DETACHED


def test_heartbeat_after_detached_brings_the_drive_back_online() -> None:
    db = FakeSession()
    drive = _seed(db)
    drive.status = DriveStatus.OFFLINE
    drive.present = False
    with TestClient(_make_app(db)) as client:
        client.post(
            "/api/ripper/heartbeat",
            json={"drive_id": "drv_x", "media_status": "no_disc", "scanning": False},
            headers=_service_auth(),
        )
    assert drive.status is DriveStatus.ONLINE and drive.present is True


def test_heartbeat_never_clears_error() -> None:
    db = FakeSession()
    drive = _seed(db)
    drive.status = DriveStatus.ERROR
    with TestClient(_make_app(db)) as client:
        client.post(
            "/api/ripper/heartbeat",
            json={"drive_id": "drv_x", "media_status": "loaded", "scanning": False},
            headers=_service_auth(),
        )
    assert drive.status is DriveStatus.ERROR


def test_detached_heartbeat_on_an_error_drive_stays_error() -> None:
    """DETACHED still marks the drive absent, but a pre-existing ERROR
    (operator problem) must not be downgraded to OFFLINE by the heartbeat."""
    db = FakeSession()
    drive = _seed(db)
    drive.status = DriveStatus.ERROR
    with TestClient(_make_app(db)) as client:
        client.post(
            "/api/ripper/heartbeat",
            json={"drive_id": "drv_x", "media_status": "detached", "scanning": False},
            headers=_service_auth(),
        )
    assert drive.status is DriveStatus.ERROR
    assert drive.present is False
