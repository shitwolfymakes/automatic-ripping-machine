"""stored_scan: the one reader of a job's stored scan."""

from __future__ import annotations

import pytest

from arm_backend.stored_scan import stored_scan
from arm_common import DiscType, Job, JobStatus
from arm_common.schemas import ScanResult, ScanTitle


def _job(meta: dict | None) -> Job:
    return Job(id="job_a", drive_id="drv_1", status=JobStatus.AWAITING_REVIEW, metadata_json=meta)


def _scan() -> ScanResult:
    return ScanResult(disc_type=DiscType.DVD, titles=[ScanTitle(index=0, duration_seconds=3600)])


@pytest.mark.parametrize("meta", [None, {}, {"scan_result": None}, {"scan_result": {}}])
def test_a_job_without_a_stored_scan_reads_none(meta: dict | None) -> None:
    assert stored_scan(_job(meta)) is None


def test_the_stored_scan_reads_back() -> None:
    assert stored_scan(_job({"scan_result": _scan().model_dump(mode="json")})) == _scan()


def test_a_scan_that_no_longer_validates_is_none_and_logged(caplog: pytest.LogCaptureFixture) -> None:
    job = _job({"scan_result": {"disc_type": "laserdisc", "titles": "not a list"}})
    with caplog.at_level("WARNING", logger="arm_backend.stored_scan"):
        assert stored_scan(job) is None
    assert "job job_a: stored scan no longer validates" in caplog.text
