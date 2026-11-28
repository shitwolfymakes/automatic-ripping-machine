"""The shared loader of a job's session applications, transcode tasks and the
GPU claims of its queued tasks."""

from __future__ import annotations

from arm_backend.job_transcode_tasks import apps_and_tasks_for, gpu_claimed_queued_tasks
from arm_common import (
    Gpu,
    GpuStatus,
    GpuVendor,
    SessionApplication,
    SessionApplicationStatus,
    TranscodeTask,
    TranscodeTaskStatus,
)
from tests._fakes import FakeSession


def _sa(sa_id: str, job_id: str) -> SessionApplication:
    return SessionApplication(id=sa_id, session_id="ses_x", job_id=job_id, status=SessionApplicationStatus.RUNNING)


def _task(task_id: str, sa_id: str, status: TranscodeTaskStatus = TranscodeTaskStatus.QUEUED) -> TranscodeTask:
    return TranscodeTask(
        id=task_id,
        session_application_id=sa_id,
        source_track_id="trk_x",
        status=status,
        output_path="X/x.mkv",
        attempts=0,
        progress_pct=0,
    )


async def test_no_jobs_loads_nothing() -> None:
    db = FakeSession()

    assert await apps_and_tasks_for(db, []) == ({}, {})
    assert db.call_log == []


async def test_jobs_without_applications_skip_the_task_lookup() -> None:
    db = FakeSession()
    db.rows["transcode_tasks"] = [_task("txt_1", "sap_other")]

    assert await apps_and_tasks_for(db, ["job_a"]) == ({}, {})
    assert db.call_log.count("execute") == 1


async def test_tasks_of_every_application_are_grouped_by_job() -> None:
    db = FakeSession()
    db.rows["session_applications"] = [_sa("sap_1", "job_a"), _sa("sap_2", "job_a"), _sa("sap_3", "job_b")]
    db.rows["transcode_tasks"] = [
        _task("txt_1", "sap_1"),
        _task("txt_2", "sap_2"),
        _task("txt_3", "sap_3"),
        _task("txt_9", "sap_other"),
    ]

    sas_by_job, tasks_by_job = await apps_and_tasks_for(db, ["job_a", "job_b"])

    assert {job: [sa.id for sa in sas] for job, sas in sas_by_job.items()} == {
        "job_a": ["sap_1", "sap_2"],
        "job_b": ["sap_3"],
    }
    assert {job: [t.id for t in tasks] for job, tasks in tasks_by_job.items()} == {
        "job_a": ["txt_1", "txt_2"],
        "job_b": ["txt_3"],
    }


async def test_only_queued_tasks_are_checked_for_a_gpu_claim() -> None:
    db = FakeSession()
    db.rows["gpus"] = [
        Gpu(
            id=f"gpu_{n}",
            vendor=GpuVendor.QSV,
            device_path=f"/dev/dri/renderD12{n}",
            encoder_kinds=["h264"],
            status=GpuStatus.BUSY,
            enabled=True,
            claimed_by_task_id=task_id,
        )
        for n, task_id in enumerate(["txt_queued", "txt_running"])
    ]
    tasks = [
        _task("txt_queued", "sap_1"),
        _task("txt_held", "sap_1"),
        _task("txt_running", "sap_1", TranscodeTaskStatus.IN_PROGRESS),
    ]

    assert await gpu_claimed_queued_tasks(db, tasks) == {"txt_queued"}
