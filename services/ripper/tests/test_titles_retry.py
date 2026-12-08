"""The operator's Retry of a failed MakeMKV title read: the `titles.retry` command reads the disc again."""

import asyncio

import pytest

import arm_ripper.disc_scan as disc_scan_module
import arm_ripper.job_controller as jc_module
import arm_ripper.resolution_wait as resolution_wait_module
from arm_common import JobStatus, ScanFailureReason
from arm_common.schemas import ScanFailure, TitlesReport
from arm_ripper.drive_poll import DriveState
from arm_ripper.job_controller import JobController
from arm_ripper.scan.makemkv import ScanError
from tests.test_job_controller import (
    _MKV_TITLES,
    FakeClient,
    _command,
    _job,
    _read_titles,
    _readopted,
    _structure_scan,
)

_RETRY = _command("titles.retry", {"job_id": "job_test", "drive_id": "drv_test"})


@pytest.fixture
def stub_structure_scan(monkeypatch):
    async def _scan(_device_path: str, _min_title_length_seconds: int, **_options: object):
        return _structure_scan()

    monkeypatch.setattr(disc_scan_module, "scan_disc", _scan)


@pytest.fixture
def parked(monkeypatch):
    """Park a held job on its review gate for the test's length: the waiter listens for WS first."""
    monkeypatch.setattr(resolution_wait_module, "RESOLUTION_WS_FIRST_WAIT_SECONDS", 5.0)
    monkeypatch.setattr(resolution_wait_module, "RESOLUTION_WAIT_TIMEOUT_SECONDS", 30.0)


def _seated(monkeypatch, state: DriveState = DriveState.DISC_OK) -> None:
    monkeypatch.setattr(jc_module, "read_drive_status", lambda _d: state)


async def _settle() -> None:
    for _ in range(5):
        await asyncio.sleep(0.01)


async def _park_after_a_failed_read(client: FakeClient, controller: JobController) -> asyncio.Task[None]:
    client.identify_responses.append(_job(JobStatus.AWAITING_REVIEW, title="Feature"))
    pipeline = asyncio.create_task(controller.handle_disc_inserted("/dev/sr0"))
    await _settle()
    return pipeline


async def _stop(pipeline: asyncio.Task[None]) -> None:
    pipeline.cancel()
    with pytest.raises(asyncio.CancelledError):
        await pipeline


async def test_retry_reads_the_titles_of_the_parked_job_again(stub_structure_scan, parked, monkeypatch):
    _seated(monkeypatch)
    runs = _read_titles(monkeypatch, ScanError("makemkvcon timed out after 300.0s"))
    client = FakeClient()
    controller = JobController(client, "drv_test", device_path="/dev/sr0")
    pipeline = await _park_after_a_failed_read(client, controller)
    assert [run[0] for run in runs] == ["/dev/sr0"]

    _read_titles(monkeypatch, _MKV_TITLES)
    client.get_job_responses.append(_readopted(JobStatus.AWAITING_REVIEW, _structure_scan()))
    await controller.on_ws_command(_RETRY)
    await _settle()

    assert client.titles_reports[-1] == ("job_test", TitlesReport(titles=_MKV_TITLES))
    await _stop(pipeline)


async def test_a_second_retry_while_the_read_runs_starts_no_second_read(stub_structure_scan, parked, monkeypatch):
    _seated(monkeypatch)
    _read_titles(monkeypatch, ScanError("makemkvcon timed out after 300.0s"))
    client = FakeClient()
    controller = JobController(client, "drv_test", device_path="/dev/sr0")
    pipeline = await _park_after_a_failed_read(client, controller)

    gate = asyncio.Event()
    runs = _read_titles(monkeypatch, _MKV_TITLES, gate=gate)
    client.get_job_responses.extend([_readopted(JobStatus.AWAITING_REVIEW, _structure_scan())] * 2)
    await controller.on_ws_command(_RETRY)
    await _settle()
    await controller.on_ws_command(_RETRY)
    await _settle()
    gate.set()
    await _settle()

    assert [run[0] for run in runs] == ["/dev/sr0"]
    assert client.titles_reports[1:] == [("job_test", TitlesReport(titles=_MKV_TITLES))]
    await _stop(pipeline)


@pytest.mark.parametrize("state", [DriveState.NO_DISC, DriveState.TRAY_OPEN])
async def test_retry_with_the_disc_gone_reports_it_and_reads_nothing(stub_structure_scan, parked, monkeypatch, state):
    _seated(monkeypatch)
    _read_titles(monkeypatch, ScanError("makemkvcon timed out after 300.0s"))
    client = FakeClient()
    controller = JobController(client, "drv_test", device_path="/dev/sr0")
    pipeline = await _park_after_a_failed_read(client, controller)

    _seated(monkeypatch, state)
    runs = _read_titles(monkeypatch, _MKV_TITLES)
    await controller.on_ws_command(_RETRY)
    await _settle()

    no_disc = ScanFailure(reason=ScanFailureReason.NO_DISC, detail="the disc is no longer in the drive")
    assert runs == []
    assert client.titles_reports[-1] == ("job_test", TitlesReport(failure=no_disc))
    assert client.get_job_calls == []
    await _stop(pipeline)


async def test_retry_of_a_job_no_pipeline_holds_re_adopts_it_for_start(parked, monkeypatch):
    """The review countdown ran out on the failed read and the pipeline ended: Retry parks the job again."""
    _seated(monkeypatch)
    runs = _read_titles(monkeypatch, _MKV_TITLES)
    client = FakeClient()
    client.get_job_responses.append(_readopted(JobStatus.AWAITING_REVIEW, _structure_scan()))
    controller = JobController(client, "drv_test", device_path="/dev/sr0")

    await controller.retry_titles_read("job_test")
    await _settle()

    assert [run[0] for run in runs] == ["/dev/sr0"]
    assert client.titles_reports == [("job_test", TitlesReport(titles=_MKV_TITLES))]
    assert controller._active_job_id == "job_test"  # parked for an explicit Start
    assert client.rip_start_calls == []
    task = controller._active_task
    assert task is not None
    await _stop(task)


async def test_retry_while_another_job_holds_the_drive_reports_it_busy(parked, monkeypatch):
    """Another job's pipeline holds the drive: the read does not run, and the backend is told why."""
    _seated(monkeypatch)
    runs = _read_titles(monkeypatch, _MKV_TITLES)
    client = FakeClient()
    client.get_job_responses.append(_readopted(JobStatus.AWAITING_REVIEW, _structure_scan()))
    controller = JobController(client, "drv_test", device_path="/dev/sr0")
    other = asyncio.create_task(asyncio.sleep(3600))
    controller._active_task, controller._active_job_id = other, "job_other"

    await controller.retry_titles_read("job_test")

    busy = ScanFailure(
        reason=ScanFailureReason.DRIVE_BUSY, detail="the drive is busy with another job; the title read did not run"
    )
    assert runs == []
    assert client.titles_reports == [("job_test", TitlesReport(failure=busy))]
    other.cancel()


async def test_retry_without_a_job_id_is_ignored(caplog):
    controller = JobController(FakeClient(), "drv_test")

    await controller.on_ws_command(_command("titles.retry", {}))

    assert "titles.retry without job_id payload" in caplog.text
