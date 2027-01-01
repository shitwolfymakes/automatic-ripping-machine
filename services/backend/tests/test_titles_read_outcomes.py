"""The review card's outcomes for a disc MakeMKV could not read: retry the title read, rip the whole disc as a data
disc or an ISO image, or eject it (abandon)."""

from __future__ import annotations

import logging
import secrets
from typing import Any
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from arm_backend.seeders import RIP_PRESETS, SESSIONS
from arm_backend.title_map_service import makemkv_failure
from arm_common import Drive, DriveMediaStatus, DriveStatus, JobStatus, RipPreset, ScanFailureReason, Session
from arm_common.enums import TrackKind, TrackStatus
from arm_common.schemas import JobView, ScanFailure
from arm_common.models import Track
from tests import test_ripper_router as ripper_tests
from tests._fakes import FakeSession
from tests.test_jobs_router import _DRV_ID_A, _JOB_ID_A, _auth, _Hub, _make_app, _structure_review_job


@pytest.fixture
def signing_key() -> bytes:
    return secrets.token_bytes(32)


def _drive(*, present: bool = True, media: DriveMediaStatus = DriveMediaStatus.LOADED, age_s: int = 0) -> Drive:
    return Drive(
        id=_DRV_ID_A,
        hostname="h",
        device_path="/dev/sr0",
        status=DriveStatus.ONLINE,
        present=present,
        media_status=media,
        media_status_at=datetime.now(timezone.utc) - timedelta(seconds=age_s),
    )


def _failed_job(db: FakeSession, *, drive: Drive | None = None, failure: dict[str, Any] | str | None = None) -> None:
    _structure_review_job(
        db, failure=failure or {"reason": ScanFailureReason.TIMED_OUT.value, "detail": "makemkvcon timed out"}
    )
    db.rows["drives"] = [drive or _drive()]
    db.rows["rip_presets"] = [RipPreset(**p) for p in RIP_PRESETS]
    db.rows["sessions"] = [Session(**s) for s in SESSIONS]


def _events(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [r.event for r in caplog.records if hasattr(r, "event")]


def _commands(hub: _Hub, event_type: str) -> list[dict]:
    return [e for e in hub.events if e["event_type"] == event_type]


class _CommitAwareHub(_Hub):
    """Records the session's call log, and whether the job still held its failure, as each command went out."""

    def __init__(self) -> None:
        super().__init__()
        self.at_emit: list[tuple[list[str], bool]] = []

    async def emit(self, topic: str, event_type: str, payload: dict[str, Any], **kw: Any) -> None:
        session = kw["session"]
        self.at_emit.append((list(session.call_log), "makemkv_failure" in session.rows["jobs"][0].metadata_json))
        await super().emit(topic, event_type, payload, **kw)


# --- Retry title read ---


def test_retry_clears_the_failure_and_tells_the_ripper_to_read_again(signing_key: bytes, caplog) -> None:
    """The ripper reads the job back when the command lands: the cleared failure is committed before it goes out."""
    db, hub = FakeSession(), _CommitAwareHub()
    app, token = _make_app(signing_key, db, hub)
    _failed_job(db)
    # The review countdown ran out while the failed read sat on the card: a retry must not inherit it, or the
    # ripper's re-adopted wait ends at once and stops the new read.
    db.rows["jobs"][0].wait_start_time = datetime.now(timezone.utc) - timedelta(hours=1)
    with caplog.at_level(logging.INFO, logger="arm_backend.job_events"), TestClient(app) as client:
        r = client.post(f"/api/jobs/{_JOB_ID_A}/titles/retry", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert "makemkv_failure" not in db.rows["jobs"][0].metadata_json
    assert makemkv_failure(db.rows["jobs"][0]) is None
    assert db.rows["jobs"][0].wait_start_time is None
    [command] = _commands(hub, "titles.retry")
    assert command["topic"] == f"ripper.commands.{_DRV_ID_A}"
    assert command["payload"] == {"job_id": _JOB_ID_A, "drive_id": _DRV_ID_A}
    assert _events(caplog) == ["titles.retry"]
    assert "job" in db.locked[0]
    [(log_at_emit, failed_at_emit)] = hub.at_emit
    assert not failed_at_emit and log_at_emit[-1] == "commit"  # the clear was committed before the command went out
    assert db.call_log.count("commit") == log_at_emit.count("commit") + 1  # the command's own row commits after


def test_a_failure_an_older_backend_stored_as_text_still_offers_the_retry(signing_key: bytes) -> None:
    """Before the failure was typed, the reason's text alone was stored; such a job reads, shows and retries."""
    db, hub = FakeSession(), _Hub()
    app, token = _make_app(signing_key, db, hub)
    _failed_job(db, failure="makemkvcon timed out after 300.0s")
    as_text = ScanFailure(reason=ScanFailureReason.MAKEMKV_ERROR, detail="makemkvcon timed out after 300.0s")
    assert makemkv_failure(db.rows["jobs"][0]) == as_text
    assert JobView.model_validate(db.rows["jobs"][0]).metadata_json.makemkv_failure == as_text
    with TestClient(app) as client:
        r = client.post(f"/api/jobs/{_JOB_ID_A}/titles/retry", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert len(_commands(hub, "titles.retry")) == 1


def test_a_second_retry_finds_the_read_pending_and_starts_none(signing_key: bytes) -> None:
    db, hub = FakeSession(), _Hub()
    app, token = _make_app(signing_key, db, hub)
    _failed_job(db)
    with TestClient(app) as client:
        first = client.post(f"/api/jobs/{_JOB_ID_A}/titles/retry", headers=_auth(token))
        second = client.post(f"/api/jobs/{_JOB_ID_A}/titles/retry", headers=_auth(token))
    assert first.status_code == 200
    assert second.status_code == 409
    assert "failed to read the disc" in second.json()["detail"]
    assert len(_commands(hub, "titles.retry")) == 1


@pytest.mark.parametrize(
    ("drive", "code", "detail"),
    [
        pytest.param({"media": DriveMediaStatus.NO_DISC}, 400, "no disc loaded in the drive", id="no-disc"),
        pytest.param({"media": DriveMediaStatus.TRAY_OPEN}, 400, "the drive tray is open", id="tray-open"),
        pytest.param({"present": False}, 409, "the drive is not connected", id="drive-gone"),
        pytest.param({"age_s": 600}, 409, "the drive's ripper is offline", id="ripper-offline"),
    ],
)
def test_retry_without_a_disc_to_read_is_refused_with_the_reason(
    signing_key: bytes, drive: dict[str, Any], code: int, detail: str
) -> None:
    """The drive is built at run time: a heartbeat stamped at collection could age past the freshness limit."""
    db, hub = FakeSession(), _Hub()
    app, token = _make_app(signing_key, db, hub)
    _failed_job(db, drive=_drive(**drive))
    with TestClient(app) as client:
        r = client.post(f"/api/jobs/{_JOB_ID_A}/titles/retry", headers=_auth(token))
    assert r.status_code == code
    assert detail in r.json()["detail"]
    assert db.rows["jobs"][0].metadata_json["makemkv_failure"]["reason"] == "timed_out"  # still failed
    assert _commands(hub, "titles.retry") == []


def test_retry_of_a_read_that_did_not_fail_is_refused(signing_key: bytes) -> None:
    db, hub = FakeSession(), _Hub()
    app, token = _make_app(signing_key, db, hub)
    _failed_job(db)
    db.rows["jobs"][0].metadata_json.pop("makemkv_failure")
    with TestClient(app) as client:
        r = client.post(f"/api/jobs/{_JOB_ID_A}/titles/retry", headers=_auth(token))
    assert r.status_code == 409


def test_retry_of_an_unknown_job_is_404(signing_key: bytes) -> None:
    db, hub = FakeSession(), _Hub()
    app, token = _make_app(signing_key, db, hub)
    _failed_job(db)
    db.rows["jobs"] = []
    with TestClient(app) as client:
        r = client.post(f"/api/jobs/{_JOB_ID_A}/titles/retry", headers=_auth(token))
    assert r.status_code == 404


@pytest.mark.parametrize("elsewhere", [JobStatus.RIPPING, JobStatus.AWAITING_USER_ID, JobStatus.IDENTIFIED])
def test_retry_is_offered_at_the_review_gate_only(signing_key: bytes, elsewhere: JobStatus) -> None:
    """A job the ripper's pipeline no longer holds is re-adopted as a held review disc, whose gate waits for
    awaiting_review alone: a retry from another hold would start a read the pipeline then gives up on."""
    db, hub = FakeSession(), _Hub()
    app, token = _make_app(signing_key, db, hub)
    _failed_job(db)
    db.rows["jobs"][0].status = elsewhere
    with TestClient(app) as client:
        r = client.post(f"/api/jobs/{_JOB_ID_A}/titles/retry", headers=_auth(token))
    assert r.status_code == 409
    assert "while the disc waits for review" in r.json()["detail"]
    assert _commands(hub, "titles.retry") == []


@pytest.mark.parametrize(("path", "body"), [("titles/retry", None), ("rip-whole-disc", {"copy_as": "iso"})])
def test_an_outcome_with_the_drive_row_gone_is_refused(signing_key: bytes, path: str, body: dict | None) -> None:
    db, hub = FakeSession(), _Hub()
    app, token = _make_app(signing_key, db, hub)
    _failed_job(db)
    db.rows["drives"] = []
    with TestClient(app) as client:
        r = client.post(f"/api/jobs/{_JOB_ID_A}/{path}", json=body, headers=_auth(token))
    assert r.status_code == 409
    assert r.json()["detail"] == "the job's drive no longer exists"
    assert db.rows["jobs"][0].status == JobStatus.AWAITING_REVIEW


# --- Rip as data disc / ISO dump ---


@pytest.mark.parametrize(
    ("copy_as", "session_id"), [("data", "ses_builtin_data_copy"), ("iso", "ses_builtin_iso_dump")]
)
def test_a_whole_disc_rip_routes_through_the_builtin_session_and_starts(
    signing_key: bytes, caplog, copy_as: str, session_id: str
) -> None:
    db, hub = FakeSession(), _Hub()
    app, token = _make_app(signing_key, db, hub)
    _failed_job(db)
    with caplog.at_level(logging.INFO, logger="arm_backend.job_events"), TestClient(app) as client:
        r = client.post(f"/api/jobs/{_JOB_ID_A}/rip-whole-disc", json={"copy_as": copy_as}, headers=_auth(token))
    assert r.status_code == 200, r.text
    job = db.rows["jobs"][0]
    assert job.status == JobStatus.RIPPING
    assert job.pending_session_id == session_id
    [dump] = db.rows["tracks"]
    assert (dump.kind, dump.source_ref, dump.excluded) == (TrackKind.DATA_DUMP, "full", False)
    assert len(_commands(hub, "rip.start")) == 1
    [event] = [r for r in caplog.records if getattr(r, "event", None) == "titles.whole_disc"]
    assert event.fields == {"copy_as": copy_as, "session": session_id}  # type: ignore[attr-defined]


@pytest.mark.parametrize(
    ("drive", "code", "detail"),
    [
        pytest.param({"media": DriveMediaStatus.NO_DISC}, 400, "no disc loaded in the drive", id="no-disc"),
        pytest.param({"present": False}, 409, "the drive is not connected", id="drive-gone"),
    ],
)
def test_a_whole_disc_rip_without_a_disc_to_copy_is_refused(
    signing_key: bytes, drive: dict[str, Any], code: int, detail: str
) -> None:
    """dd of an empty drive is refused before the job's titles are touched."""
    db, hub = FakeSession(), _Hub()
    app, token = _make_app(signing_key, db, hub)
    _failed_job(db, drive=_drive(**drive))
    titles = [t.id for t in db.rows["tracks"]]
    with TestClient(app) as client:
        r = client.post(f"/api/jobs/{_JOB_ID_A}/rip-whole-disc", json={"copy_as": "iso"}, headers=_auth(token))
    assert r.status_code == code
    assert detail in r.json()["detail"]
    job = db.rows["jobs"][0]
    assert (job.status, job.pending_session_id) == (JobStatus.AWAITING_REVIEW, None)
    assert [t.id for t in db.rows["tracks"]] == titles
    assert _commands(hub, "rip.start") == []


def test_a_whole_disc_rip_needs_a_failed_title_read(signing_key: bytes) -> None:
    db, hub = FakeSession(), _Hub()
    app, token = _make_app(signing_key, db, hub)
    _failed_job(db)
    db.rows["jobs"][0].metadata_json.pop("makemkv_failure")
    with TestClient(app) as client:
        r = client.post(f"/api/jobs/{_JOB_ID_A}/rip-whole-disc", json={"copy_as": "iso"}, headers=_auth(token))
    assert r.status_code == 409
    assert db.rows["jobs"][0].status == JobStatus.AWAITING_REVIEW
    assert _commands(hub, "rip.start") == []


def test_a_whole_disc_rip_is_only_offered_at_the_review_gate(signing_key: bytes) -> None:
    db, hub = FakeSession(), _Hub()
    app, token = _make_app(signing_key, db, hub)
    _failed_job(db)
    db.rows["jobs"][0].status = JobStatus.AWAITING_USER_ID
    with TestClient(app) as client:
        r = client.post(f"/api/jobs/{_JOB_ID_A}/rip-whole-disc", json={"copy_as": "data"}, headers=_auth(token))
    assert r.status_code == 409
    assert "only valid for awaiting_review" in r.json()["detail"]


def test_a_whole_disc_rip_without_its_builtin_session_is_refused(signing_key: bytes) -> None:
    db, hub = FakeSession(), _Hub()
    app, token = _make_app(signing_key, db, hub)
    _failed_job(db)
    db.rows["sessions"] = []
    with TestClient(app) as client:
        r = client.post(f"/api/jobs/{_JOB_ID_A}/rip-whole-disc", json={"copy_as": "iso"}, headers=_auth(token))
    assert r.status_code == 409
    assert r.json()["detail"] == "built-in session ses_builtin_iso_dump is not seeded"
    assert db.rows["jobs"][0].status == JobStatus.AWAITING_REVIEW
    assert _commands(hub, "rip.start") == []


def test_the_ripper_rip_start_answers_a_whole_disc_dump_of_a_disc_makemkv_could_not_read() -> None:
    """MakeMKV's missing title list holds a rip of titles, not the dd dump the operator chose instead."""
    db = FakeSession()
    job = ripper_tests._job(
        status=JobStatus.RIPPING,
        meta={"scan_result": _structure_scan_dict(), "makemkv_failure": {"reason": "timed_out", "detail": "d"}},
    )
    job.pending_session_id = "ses_builtin_iso_dump"
    db.rows["drives"] = [ripper_tests._drive()]
    db.rows["jobs"] = [job]
    db.rows["rip_presets"] = [RipPreset(**p) for p in RIP_PRESETS]
    db.rows["sessions"] = [Session(**s) for s in SESSIONS]
    db.rows["tracks"] = [
        Track(
            id="trk_0",
            job_id=job.id,
            kind=TrackKind.DATA_DUMP,
            index=0,
            source_ref="full",
            status=TrackStatus.QUEUED,
            attempts=0,
        )
    ]
    with TestClient(ripper_tests._make_app(db)) as client:
        r = client.post(f"/api/ripper/jobs/{job.id}/rip-start", headers=ripper_tests._OWNER_HEADERS)
    assert r.status_code == 200, r.text
    assert [t["kind"] for t in r.json()["tracks"]] == ["data_dump"]
    assert r.json()["rip_preset_id"] == "rpr_builtin_iso_dump"


def _structure_scan_dict() -> dict:
    from tests.bd_structure_scans import br3d_structure_scan

    return br3d_structure_scan().model_dump(mode="json")


# --- Eject: the existing abandon ---


def test_eject_abandons_the_job_and_tells_the_ripper_to_give_the_disc_back(signing_key: bytes, caplog) -> None:
    db, hub = FakeSession(), _Hub()
    app, token = _make_app(signing_key, db, hub)
    _failed_job(db)
    with caplog.at_level(logging.INFO, logger="arm_backend.job_events"), TestClient(app) as client:
        r = client.post(f"/api/jobs/{_JOB_ID_A}/abandon", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert db.rows["jobs"][0].status == JobStatus.ABANDONED
    [command] = _commands(hub, "job.abandoned")
    assert command["topic"] == f"ripper.commands.{_DRV_ID_A}"
    assert _events(caplog) == ["job.abandoned"]
