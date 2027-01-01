"""Cancelling one title's rip: the operator's endpoint, the ripper's CANCELLED/SKIPPED marks, the job's end
when every title is cancelled, and an untick mid per-title rip."""

from __future__ import annotations

import secrets
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from arm_backend.db import get_session
from arm_backend.jwt_utils import issue_access_token
from arm_backend.routers import jobs as jobs_router
from arm_common import DiscType, JobStatus, RipInvocation, Track, TrackKind, TrackStatus, User
from arm_common.models.user import GUEST_ROLE
from tests._fakes import FakeSession
from tests.test_ripper_router import (
    _OWNER_HEADERS,
    _Hub,
    _drive,
    _job,
    _rip_complete,
    _track_app,
)
from tests._identify_app import install
from arm_common import Config

_JOB = "job_01JZXR7K3M5Q8N4VWA00000001"
_T1, _T2, _T3 = (f"trk_01JZXR7K3M5Q8N4VWA0000000{i}" for i in (1, 2, 3))


class _CommandHub:
    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    async def emit(self, topic: str, event_type: str, payload: dict[str, Any], **_kw: Any) -> None:
        self.events.append({"topic": topic, "event_type": event_type, "payload": payload})


def _track(track_id: str, status: TrackStatus, index: int = 1, *, excluded: bool = False) -> Track:
    return Track(
        id=track_id,
        job_id=_JOB,
        kind=TrackKind.VIDEO_TITLE,
        index=index,
        source_ref=str(index),
        status=status,
        attempts=0,
        excluded=excluded,
    )


def _jobs_app(job_status: JobStatus, tracks: list[Track]) -> tuple[FakeSession, FastAPI, _CommandHub, str, str]:
    db = FakeSession()
    db.rows["users"] = [
        User(id="usr_admin", username="admin", password_hash="x", password_must_change=False),
        User(id="usr_guest", username="guest", password_hash="x", password_must_change=False, role=GUEST_ROLE),
    ]
    db.rows["jobs"] = [_job(status=job_status, disc_type=DiscType.BLURAY)]
    db.rows["drives"] = [_drive()]
    db.rows["tracks"] = tracks
    key = secrets.token_bytes(32)
    app = FastAPI()
    app.state.signing_key = key
    hub = _CommandHub()
    app.state.ws_hub = hub
    install(app)
    db.rows.setdefault("config", [Config(id=1)])
    app.include_router(jobs_router.router)

    async def _override() -> FakeSession:
        return db

    app.dependency_overrides[get_session] = _override
    admin, _ = issue_access_token("usr_admin", "admin", key)
    guest, _ = issue_access_token("usr_guest", "guest", key)
    return db, app, hub, admin, guest


def _cancel(app: FastAPI, token: str, track_id: str = _T1) -> Any:
    with TestClient(app) as client:
        return client.post(
            f"/api/jobs/{_JOB}/tracks/{track_id}/cancel-rip", headers={"Authorization": f"Bearer {token}"}
        )


@pytest.mark.parametrize("status", [TrackStatus.QUEUED, TrackStatus.IN_PROGRESS])
def test_cancel_rip_sends_the_drop_to_the_drives_ripper(status: TrackStatus, job_log: Any) -> None:
    _, app, hub, admin, _ = _jobs_app(JobStatus.RIPPING, [_track(_T1, status)])
    r = _cancel(app, admin)
    assert r.status_code == 202, r.text
    assert hub.events == [
        {
            "topic": "ripper.commands.drv_x",
            "event_type": "track.cancel_rip",
            "payload": {"job_id": _JOB, "track_id": _T1, "outcome": "cancelled"},
        }
    ]
    (line,) = job_log.lines(event="track.rip_cancelled")
    assert line["fields"]["track_status"] == status.value


def test_cancel_rip_is_409_when_the_job_is_not_ripping() -> None:
    _, app, hub, admin, _ = _jobs_app(JobStatus.RIPPED, [_track(_T1, TrackStatus.QUEUED)])
    r = _cancel(app, admin)
    assert r.status_code == 409
    assert hub.events == []


@pytest.mark.parametrize("status", [TrackStatus.DONE, TrackStatus.FAILED, TrackStatus.SKIPPED, TrackStatus.CANCELLED])
def test_cancel_rip_is_409_when_the_title_has_settled(status: TrackStatus) -> None:
    _, app, hub, admin, _ = _jobs_app(JobStatus.RIPPING, [_track(_T1, status)])
    r = _cancel(app, admin)
    assert r.status_code == 409
    assert hub.events == []


def test_cancel_rip_unknown_track_is_404() -> None:
    _, app, hub, admin, _ = _jobs_app(JobStatus.RIPPING, [_track(_T1, TrackStatus.QUEUED)])
    r = _cancel(app, admin, _T2)
    assert r.status_code == 404
    assert hub.events == []


def test_cancel_rip_unknown_job_is_404() -> None:
    db, app, hub, admin, _ = _jobs_app(JobStatus.RIPPING, [_track(_T1, TrackStatus.QUEUED)])
    db.rows["jobs"] = []
    r = _cancel(app, admin, _T1)
    assert r.status_code == 404
    assert hub.events == []


def test_cancel_rip_needs_write_access() -> None:
    _, app, hub, _, guest = _jobs_app(JobStatus.RIPPING, [_track(_T1, TrackStatus.QUEUED)])
    r = _cancel(app, guest)
    assert r.status_code == 403
    assert hub.events == []


def test_track_view_offers_cancel_rip_only_for_a_title_still_to_rip() -> None:
    tracks = [_track(_T1, TrackStatus.DONE, 1), _track(_T2, TrackStatus.IN_PROGRESS, 2)]
    tracks.append(_track(_T3, TrackStatus.QUEUED, 3))
    _, app, _, admin, _ = _jobs_app(JobStatus.RIPPING, tracks)
    with TestClient(app) as client:
        r = client.get(f"/api/jobs/{_JOB}", headers={"Authorization": f"Bearer {admin}"})
    assert {t["id"]: t["can_cancel_rip"] for t in r.json()["tracks"]} == {
        _T1: False,
        _T2: True,
        _T3: True,
    }

    _, app, _, admin, _ = _jobs_app(JobStatus.RIPPED, [_track(_T1, TrackStatus.QUEUED)])
    with TestClient(app) as client:
        r = client.get(f"/api/jobs/{_JOB}", headers={"Authorization": f"Bearer {admin}"})
    assert [t["can_cancel_rip"] for t in r.json()["tracks"]] == [False]


# --- the ripper's marks -------------------------------------------------------


@pytest.mark.parametrize("status", [TrackStatus.QUEUED, TrackStatus.IN_PROGRESS])
def test_the_ripper_marks_a_dropped_title_cancelled_and_out_of_the_output(status: TrackStatus) -> None:
    db = FakeSession()
    hub = _Hub()
    app = _track_app(db, _track(_T1, status), hub=hub)
    with TestClient(app) as client:
        r = client.patch(f"/api/ripper/tracks/{_T1}", json={"status": "cancelled"}, headers=_OWNER_HEADERS)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "cancelled"
    assert r.json()["excluded"] is True
    assert [e["event_type"] for e in hub.events] == ["track.dropped"]


def test_the_ripper_skips_an_unticked_queued_title() -> None:
    db = FakeSession()
    app = _track_app(db, _track(_T1, TrackStatus.QUEUED, excluded=True))
    with TestClient(app) as client:
        r = client.patch(f"/api/ripper/tracks/{_T1}", json={"status": "skipped"}, headers=_OWNER_HEADERS)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "skipped"


@pytest.mark.parametrize(
    ("current", "target"),
    [
        (TrackStatus.DONE, "cancelled"),
        (TrackStatus.FAILED, "cancelled"),
        (TrackStatus.IN_PROGRESS, "skipped"),
        (TrackStatus.CANCELLED, "done"),
        (TrackStatus.CANCELLED, "in_progress"),
    ],
)
def test_a_drop_never_crosses_a_settled_title(current: TrackStatus, target: str) -> None:
    db = FakeSession()
    app = _track_app(db, _track(_T1, current))
    with TestClient(app) as client:
        r = client.patch(f"/api/ripper/tracks/{_T1}", json={"status": target}, headers=_OWNER_HEADERS)
    assert r.status_code == 409


def test_a_title_is_dropped_only_from_a_rip_under_way() -> None:
    db = FakeSession()
    app = _track_app(db, _track(_T1, TrackStatus.QUEUED))
    db.rows["jobs"] = [_job(status=JobStatus.RIPPED)]
    with TestClient(app) as client:
        r = client.patch(f"/api/ripper/tracks/{_T1}", json={"status": "cancelled"}, headers=_OWNER_HEADERS)
    assert r.status_code == 409


# --- the job's end --------------------------------------------------------------


def test_a_rip_with_a_title_cancelled_ends_ripped_with_the_rest(monkeypatch: pytest.MonkeyPatch) -> None:
    db = FakeSession()
    db.rows["jobs"] = [_job(status=JobStatus.RIPPING)]
    db.rows["drives"] = [_drive()]
    db.rows["tracks"] = [_track("t1", TrackStatus.DONE, 1), _track("t2", TrackStatus.CANCELLED, 2, excluded=True)]
    r = _rip_complete(db, _Hub(), monkeypatch)
    assert r.status_code == 200
    assert r.json()["status"] == "ripped"


def test_a_rip_with_every_title_cancelled_ends_abandoned(monkeypatch: pytest.MonkeyPatch, job_log: Any) -> None:
    db = FakeSession()
    db.rows["jobs"] = [_job(status=JobStatus.RIPPING)]
    db.rows["drives"] = [_drive()]
    db.rows["tracks"] = [
        _track("t1", TrackStatus.CANCELLED, 1, excluded=True),
        _track("t2", TrackStatus.CANCELLED, 2, excluded=True),
    ]
    hub = _Hub()
    r = _rip_complete(db, hub, monkeypatch)
    assert r.status_code == 200
    assert r.json()["status"] == "abandoned"
    assert [e["event_type"] for e in hub.events] == ["rip.abandoned"]
    assert job_log.lines(event="rip.all_cancelled")


def test_a_rip_with_a_failure_and_the_rest_cancelled_ends_failed(monkeypatch: pytest.MonkeyPatch) -> None:
    db = FakeSession()
    db.rows["jobs"] = [_job(status=JobStatus.RIPPING)]
    db.rows["drives"] = [_drive()]
    db.rows["tracks"] = [_track("t1", TrackStatus.FAILED, 1), _track("t2", TrackStatus.CANCELLED, 2, excluded=True)]
    r = _rip_complete(db, _Hub(), monkeypatch)
    assert r.status_code == 200
    assert r.json()["status"] == "failed"


# --- an untick mid per-title rip ------------------------------------------------


def _untick(invocation: RipInvocation, track: Track) -> _CommandHub:
    db, app, hub, admin, _ = _jobs_app(JobStatus.RIPPING, [track])
    db.rows["jobs"][0].rip_invocation = invocation
    with TestClient(app) as client:
        r = client.patch(
            f"/api/jobs/{_JOB}",
            json={"tracks": [{"track_id": track.id, "excluded": True}]},
            headers={"Authorization": f"Bearer {admin}"},
        )
    assert r.status_code == 200, r.text
    return hub


def _drops(hub: _CommandHub) -> list[dict[str, Any]]:
    return [e["payload"] for e in hub.events if e["event_type"] == "track.cancel_rip"]


def test_an_untick_mid_per_title_rip_skips_a_queued_title() -> None:
    hub = _untick(RipInvocation.PER_TITLE, _track(_T1, TrackStatus.QUEUED))
    assert _drops(hub) == [{"job_id": _JOB, "track_id": _T1, "outcome": "skipped"}]


def test_an_untick_mid_per_title_rip_leaves_the_title_being_read() -> None:
    hub = _untick(RipInvocation.PER_TITLE, _track(_T1, TrackStatus.IN_PROGRESS))
    assert _drops(hub) == []


def test_an_untick_mid_mkv_all_rip_only_leaves_the_output_out() -> None:
    hub = _untick(RipInvocation.MKV_ALL, _track(_T1, TrackStatus.QUEUED))
    assert _drops(hub) == []


def test_a_cancelled_title_cannot_be_ticked_again(monkeypatch: pytest.MonkeyPatch) -> None:
    _, app, _, admin, _ = _jobs_app(JobStatus.RIPPED, [_track(_T1, TrackStatus.CANCELLED, excluded=True)])
    with TestClient(app) as client:
        r = client.patch(
            f"/api/jobs/{_JOB}",
            json={"tracks": [{"track_id": _T1, "excluded": False}]},
            headers={"Authorization": f"Bearer {admin}"},
        )
    assert r.status_code == 422
