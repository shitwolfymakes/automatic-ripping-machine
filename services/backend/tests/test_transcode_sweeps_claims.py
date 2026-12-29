"""A task's slot lives on its own row (`gpu_id` and `pool`), so every path
that takes the slot back clears both columns on that task alone: a requeued
task holds nothing, and releasing one of a device's claims leaves the others.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from arm_backend.live_slots import claims_per_gpu
from arm_backend.transcode_dispatcher import TranscodeDispatcher
from arm_backend.transcode_queue import live_slots
from arm_backend.ws import WSHub
from arm_common import GpuVendor, TranscodePool, TranscodeTask, TranscodeTaskStatus
from arm_backend.config import staging_root
from arm_backend.routers.transcoder import request_settings
from arm_common import StageStatus, TrackStage
from tests._fakes import FakeSession
from tests._staged_sources import staged_by_default
from tests.test_transcode_dispatcher_gpu import _build_db, _db_factory, _settings
from tests.test_transcode_unclaimed_spawns import _STALE, _dispatcher
from tests.test_transcoder_router_gpu import _HOSTNAME, _SERVICE_AUTH, _make_app, _seed_running_task_with_claimed_gpu


@pytest.fixture(autouse=True)
def _staged_sources(monkeypatch: pytest.MonkeyPatch) -> None:
    staged_by_default(monkeypatch)


async def test_stale_sweep_requeue_clears_gpu_and_pool() -> None:
    db = _build_db(gpus=[(GpuVendor.VAAPI, ["h265"], None)])
    task = db.rows["transcode_tasks"][0]
    task.status = TranscodeTaskStatus.IN_PROGRESS
    task.attempts = 1
    task.claimed_by = "dead-host"
    task.claim_heartbeat_at = datetime.now(UTC) - timedelta(seconds=300)
    task.gpu_id, task.pool = "gpu_0", TranscodePool.GPU
    disp = TranscodeDispatcher(_settings(), _db_factory(db), MagicMock(), WSHub())

    assert await disp.sweeps.sweep_stale_claims(db) == 1  # type: ignore[arg-type]

    assert (task.status, task.gpu_id, task.pool) == (TranscodeTaskStatus.QUEUED, None, None)
    assert await live_slots(db) == []  # type: ignore[arg-type]


async def test_a_stale_reset_reason_stays_through_the_next_claim_and_clears_on_success() -> None:
    db = FakeSession()
    _seed_running_task_with_claimed_gpu(db)
    task = db.rows["transcode_tasks"][0]
    task.claim_heartbeat_at = datetime.now(UTC) - timedelta(seconds=300)
    # The claim needs the source's staged copy on this branch.
    db.rows["track_stages"] = [
        TrackStage(
            id="stg_1",
            track_id="trk_1",
            job_id="job_01JZXR7K3M5Q8N4VWA00000001",
            status=StageStatus.STAGED,
            source_path="/raw/job_01JZXR7K3M5Q8N4VWA00000001/title_t01.mkv",
            dest_path=str(staging_root(request_settings()) / "job_01JZXR7K3M5Q8N4VWA00000001" / "title_t01.mkv"),
        )
    ]
    docker = MagicMock()
    docker.containers.list.return_value = []
    disp = TranscodeDispatcher(_settings(), _db_factory(db), docker, WSHub())

    assert await disp.sweeps.sweep_stale_claims(db) == 1  # type: ignore[arg-type]
    reason = "its transcoder stopped responding and its container was gone"
    assert (task.status, task.last_error) == (TranscodeTaskStatus.QUEUED, reason)

    with TestClient(_make_app(db)) as client:
        claimed = client.post("/api/transcoder/tasks/txt_1/claim", headers=_SERVICE_AUTH)
        assert claimed.status_code == 200, claimed.text
        assert (task.status, task.last_error) == (TranscodeTaskStatus.IN_PROGRESS, reason)

        done = client.patch(
            "/api/transcoder/tasks/txt_1/complete",
            json={"output_path": "X (2020)/X.mkv", "size_bytes": 1024000},
            headers=_SERVICE_AUTH,
        )

    assert done.status_code == 200, done.text
    assert (task.status, task.last_error) == (TranscodeTaskStatus.DONE, None)


async def test_unclaimed_spawn_recovery_clears_gpu_and_pool() -> None:
    db = _build_db(gpus=[(GpuVendor.NVENC, ["h265"], None)])
    docker = MagicMock()
    docker.containers.list.return_value = []
    disp, clock = _dispatcher(db, docker)
    await disp.spawn_pending(db)
    task = db.rows["transcode_tasks"][0]
    assert (task.gpu_id, task.pool) == ("gpu_0", TranscodePool.GPU)

    clock.now += _STALE + 1
    assert await disp.sweep_unclaimed_spawns(db) == 1

    assert (task.status, task.gpu_id, task.pool) == (TranscodeTaskStatus.QUEUED, None, None)
    assert await live_slots(db) == []  # type: ignore[arg-type]


async def test_releasing_one_of_two_claims_leaves_the_other() -> None:
    db = FakeSession()
    _seed_running_task_with_claimed_gpu(db)
    db.rows["transcode_tasks"].append(
        TranscodeTask(
            id="txt_2",
            session_application_id="sap_x",
            source_track_id="trk_2",
            status=TranscodeTaskStatus.IN_PROGRESS,
            output_path="X (2020)/X extra.mkv",
            attempts=1,
            progress_pct=10,
            claimed_by=_HOSTNAME,
            claim_heartbeat_at=datetime.now(UTC),
            gpu_id="gpu_1",
            pool=TranscodePool.GPU,
        )
    )
    db.rows["gpus"][0].max_concurrent_tasks = 2

    with TestClient(_make_app(db)) as client:
        r = client.patch(
            "/api/transcoder/tasks/txt_1/complete",
            json={"output_path": "X (2020)/X.mkv", "size_bytes": 1024000},
            headers=_SERVICE_AUTH,
        )

    assert r.status_code == 200, r.text
    first, second = db.rows["transcode_tasks"]
    assert (first.gpu_id, first.pool) == (None, None)
    assert (second.gpu_id, second.pool) == ("gpu_1", TranscodePool.GPU)
    assert claims_per_gpu(await live_slots(db)) == {"gpu_1": 1}  # type: ignore[arg-type]
