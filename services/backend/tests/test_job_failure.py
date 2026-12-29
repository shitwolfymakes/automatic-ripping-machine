"""fail_job, the scan-failure text and the identify branch that fails a job for a scan failure."""

from __future__ import annotations

import re
from typing import Any

import pytest

from arm_backend import identify_flow
from arm_backend.job_failure import fail_job, mark_job_failed, scan_failure_text
from arm_common import Drive, DriveStatus, Job, JobStatus, SessionApplication, Track
from arm_common.enums import DiscType, ScanFailureReason, SessionApplicationStatus, TrackKind, TrackStatus
from arm_common.schemas import IdentifyRequest, ScanFailure, ScanResult

from tests._fakes import FakeSession

_JOB_ID = "job_01JZXR7K3M5Q8N4VWA00000001"


class _Hub:
    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    async def emit(self, topic: str, event_type: str, payload: dict[str, Any], **kw: Any) -> None:
        self.events.append({"topic": topic, "event_type": event_type, "payload": payload, **kw})


def _job(status: JobStatus = JobStatus.IDENTIFIED) -> Job:
    return Job(id=_JOB_ID, drive_id="drv_x", disc_type=DiscType.BLURAY, status=status)


async def test_fail_job_fails_the_job_with_the_reason() -> None:
    db, hub, job = FakeSession(), _Hub(), _job()
    db.rows["session_applications"] = [
        SessionApplication(
            id="sap_1", session_id="ses_x", job_id=_JOB_ID, status=SessionApplicationStatus.WAITING_IDENTIFY
        )
    ]

    await fail_job(db, hub, job, "why it failed")  # type: ignore[arg-type]

    assert job.status == JobStatus.FAILED
    assert job.failure_reason == "why it failed"
    assert job.ripped_at is not None
    assert db.rows["session_applications"][0].status == SessionApplicationStatus.CANCELLED
    assert db.committed == 1
    [event] = hub.events
    assert (event["event_type"], event["topic"], event["job_id"]) == ("rip.failed", "ripper.events", _JOB_ID)
    assert event["payload"] == {
        "job_id": _JOB_ID,
        "drive_id": "drv_x",
        "status": "failed",
        "tracks_done": 0,
        "tracks_failed": 0,
        "tracks_total": 0,
        "reason": "why it failed",
    }


async def test_mark_job_failed_counts_the_kept_tracks_and_leaves_the_commit_to_the_caller() -> None:
    db, hub, job = FakeSession(), _Hub(), _job(JobStatus.RIPPING)
    db.rows["tracks"] = [
        Track(job_id=_JOB_ID, kind=TrackKind.VIDEO_TITLE, index=0, source_ref="0", status=TrackStatus.DONE),
        Track(job_id=_JOB_ID, kind=TrackKind.VIDEO_TITLE, index=1, source_ref="1", status=TrackStatus.FAILED),
        Track(job_id=_JOB_ID, kind=TrackKind.VIDEO_TITLE, index=2, source_ref="2", status=TrackStatus.QUEUED),
    ]

    await mark_job_failed(db, hub, job, "stopped")  # type: ignore[arg-type]

    assert (job.status, job.failure_reason) == (JobStatus.FAILED, "stopped")
    assert db.committed == 0
    [event] = hub.events
    assert (event["payload"]["tracks_done"], event["payload"]["tracks_failed"], event["payload"]["tracks_total"]) == (
        1,
        1,
        3,
    )


@pytest.mark.parametrize("reason", list(ScanFailureReason))
def test_failure_text_is_a_sentence_for_every_reason(reason: ScanFailureReason) -> None:
    text = scan_failure_text(ScanFailure(reason=reason, detail="the detail"))
    assert text.endswith(".")
    assert len(text) > 40


def test_failure_texts_differ_per_reason() -> None:
    texts = {scan_failure_text(ScanFailure(reason=r, detail="d")) for r in ScanFailureReason}
    assert len(texts) == len(ScanFailureReason)


def test_a_drive_read_error_tells_the_operator_to_clean_the_disc_and_insert_it_again() -> None:
    text = scan_failure_text(ScanFailure(reason=ScanFailureReason.DRIVE_READ_ERROR, detail="d"))
    assert text == ("The drive couldn't read this disc (medium errors). Clean or check the disc and insert it again.")


def test_a_probe_timeout_names_the_limit_in_minutes() -> None:
    failure = ScanFailure(reason=ScanFailureReason.PROBE_TIMEOUT, detail="disc probe exceeded 1500s")
    assert scan_failure_text(failure) == (
        "Reading the disc took longer than 25 minutes; ARM stopped. Eject, check the disc and insert it again."
    )


@pytest.mark.parametrize(
    ("detail", "limit"),
    [
        ("disc probe exceeded 20s", "20 seconds"),
        ("disc probe exceeded 1s", "1 second"),
        ("disc probe exceeded 60s", "1 minute"),
        ("disc probe exceeded 90s", "1 minute 30 seconds"),
        ("disc probe exceeded 61s", "1 minute 1 second"),
        ("disc probe exceeded 1500.0s", "25 minutes"),
        ("disc probe exceeded 20.4s", "20 seconds"),
    ],
)
def test_a_probe_timeout_names_a_short_limit_as_read(detail: str, limit: str) -> None:
    failure = ScanFailure(reason=ScanFailureReason.PROBE_TIMEOUT, detail=detail)
    assert scan_failure_text(failure).startswith(f"Reading the disc took longer than {limit}; ARM stopped.")


def test_a_probe_timeout_without_a_readable_limit_still_tells_the_operator_what_to_do() -> None:
    failure = ScanFailure(reason=ScanFailureReason.PROBE_TIMEOUT, detail="the detail")
    assert scan_failure_text(failure).startswith("Reading the disc took too long; ARM stopped.")


def test_failure_text_for_a_disc_makemkv_lists_nothing_on() -> None:
    text = scan_failure_text(ScanFailure(reason=ScanFailureReason.NO_TITLES, detail="d"))
    assert text.startswith("MakeMKV listed no titles on this disc")


def test_failure_text_names_no_ip_address_for_an_unknown_key() -> None:
    text = scan_failure_text(ScanFailure(reason=ScanFailureReason.VOLUME_KEY_UNKNOWN, detail="d"))
    assert "volume key is unknown" in text
    assert "HTTPS (TCP 443)" in text
    assert not re.search(r"\d+\.\d+\.\d+\.\d+", text)


class _NoCalls:
    """Fails the test if the flow touches it."""

    def __getattr__(self, name: str) -> Any:
        raise AssertionError(f"unexpected call: {name}")


async def test_run_with_a_scan_failure_fails_the_job_and_does_nothing_else() -> None:
    from arm_backend.constants import CONFIG_SINGLETON_ID
    from arm_common import Config

    db, hub = FakeSession(), _Hub()
    db.rows["drives"] = [Drive(id="drv_x", hostname="h", device_path="/dev/sr0", status=DriveStatus.ONLINE)]
    db.rows["config"] = [Config(id=CONFIG_SINGLETON_ID)]
    scan = ScanResult(
        disc_type=DiscType.BLURAY,
        failure=ScanFailure(reason=ScanFailureReason.DISC_OPEN_FAILED, detail="d", output_tail=["x"]),
    )
    flow = identify_flow.IdentifyFlow(
        req=IdentifyRequest(drive_id="drv_x", scan_result=scan),
        thediscdb_store=None,
        session=db,  # type: ignore[arg-type]
        dispatcher=_NoCalls(),  # type: ignore[arg-type]
        hub=hub,  # type: ignore[arg-type]
        stage_runner=None,
    )

    job = await flow.run()

    assert job.status == JobStatus.FAILED
    assert job.disc_type == DiscType.BLURAY
    assert job.failure_reason == scan_failure_text(scan.failure)  # type: ignore[arg-type]
    assert job.title is None
    assert [r for r in db.added if type(r).__name__ == "DiscFingerprint"] == []
    assert [e["event_type"] for e in hub.events] == ["rip.failed"]
