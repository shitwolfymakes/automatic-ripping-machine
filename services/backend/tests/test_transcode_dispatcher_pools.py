"""Per-pool admission in the spawn pass, against a real (SQLite) session.

Each spawned task holds a slot in its pool (GPU, CPU or audio) from the
spawn until it finishes, and every pool sits under the overall ceiling
(`max_parallel_transcodes`). A GPU task also holds one of its device's
`max_concurrent_tasks` claims.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import MagicMock

import pytest
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.types import JSON
from sqlmodel import SQLModel, select

import arm_common.models  # noqa: F401  (populate SQLModel.metadata)
from arm_backend.config import Settings
from arm_backend.constants import CONFIG_SINGLETON_ID
from arm_backend.transcode_dispatcher import _QUEUE_SCAN_LIMIT, TranscodeDispatcher, _SpawnPass
from arm_backend.gpu_claim import GpuAssignment
from arm_backend.live_slots import LiveSlot
from arm_backend.transcode_queue import PoolLimits, live_slots
from arm_backend.transcode_slots import SlotBudget
from arm_backend.ws import WSHub
from arm_common import (
    Config,
    Gpu,
    GpuVendor,
    Session,
    SessionApplication,
    SessionApplicationStatus,
    TranscodePool,
    TranscodePreset,
    TranscodeTask,
    TranscodeTaskStatus,
)
from arm_common.enums import ContainerFormat, MediaType, TranscodeTool
from tests._logs import LineCapture
from tests._staged_sources import staged_by_default

GPU, CPU, AUDIO = TranscodePool.GPU, TranscodePool.CPU, TranscodePool.AUDIO
_T0 = datetime(2026, 11, 30, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _staged_sources(monkeypatch: pytest.MonkeyPatch) -> None:
    staged_by_default(monkeypatch)


def _settings() -> Settings:
    return Settings.model_construct(
        DATABASE_URL="postgresql://x:x@localhost/x",
        ARM_SERVICE_TOKEN="tok-service",
        MAX_PARALLEL_TRANSCODES=1,
        ARM_TRANSCODE_STALE_THRESHOLD_SECONDS=90,
        ARM_TRANSCODE_MAX_ATTEMPTS=3,
        ARM_TRANSCODE_IMAGE="arm-transcode:latest",
        ARM_HOST_RAW_PATH="/host/raw",
        ARM_HOST_MEDIA_PATH="/host/media",
        ARM_HOST_LOGS_PATH="/host/logs",
        ARM_HOST_CERTS_PATH="/host/certs",
        ARM_DOCKER_NETWORK="armv3_default",
        ARM_TRANSCODE_DISPATCH_INTERVAL_SECONDS=5,
    )


@pytest.fixture
async def db() -> AsyncIterator[AsyncSession]:
    # SQLite has no ARRAY/JSONB: swap them for JSON for this test and put the
    # originals back after (the metadata is shared with the fake-session tests).
    saved = []
    for table in SQLModel.metadata.tables.values():
        for column in table.columns:
            if isinstance(column.type, (JSONB, ARRAY)):
                saved.append((column, column.type))
                column.type = JSON()
    engine = create_async_engine("sqlite+aiosqlite://")
    try:
        async with engine.begin() as conn:
            await conn.run_sync(SQLModel.metadata.create_all)
        async with async_sessionmaker(engine, expire_on_commit=False)() as session:
            yield session
    finally:
        await engine.dispose()
        for column, original in saved:
            column.type = original


class _Stage:
    """Seeds the config row, devices and queued tasks, one preset per encoder."""

    def __init__(self, db: AsyncSession) -> None:
        self.db = db
        self.n = 0

    async def limits(self, *, total: int, cpu: int = 1, audio: int = 8) -> None:
        self.db.add(
            Config(
                id=CONFIG_SINGLETON_ID,
                transcode_enabled=True,
                max_parallel_transcodes=total,
                max_parallel_cpu_transcodes=cpu,
                max_parallel_audio_transcodes=audio,
            )
        )
        await self.db.commit()

    async def gpu(self, gpu_id: str, *, limit: int = 1, vendor: GpuVendor = GpuVendor.NVENC) -> None:
        self.db.add(
            Gpu(
                id=gpu_id,
                vendor=vendor,
                device_path=f"nvidia://{gpu_id}",
                encoder_kinds=["h264", "h265"],
                probed_at=_T0,
                max_concurrent_tasks=limit,
            )
        )
        await self.db.commit()

    async def tasks(
        self,
        encoder: str,
        count: int = 1,
        *,
        tool: TranscodeTool = TranscodeTool.HANDBRAKE,
        pool: TranscodePool | None = None,
    ) -> list[str]:
        tag = f"{tool.value}_{encoder}"
        if await self.db.get(TranscodePreset, f"tpr_{tag}") is None:
            self.db.add_all(
                [
                    TranscodePreset(
                        id=f"tpr_{tag}",
                        name=tag,
                        media_type=MediaType.MOVIE,
                        is_builtin=False,
                        tool=tool,
                        preset_ref="H.265 MKV 1080p30",
                        container=ContainerFormat.MKV,
                        encoder=encoder,
                    ),
                    Session(
                        id=f"ses_{tag}",
                        name=tag,
                        media_type=MediaType.MOVIE,
                        is_builtin=False,
                        rip_preset_id="rpr_x",
                        transcode_preset_id=f"tpr_{tag}",
                        output_path_template="{title}/{title}.mkv",
                    ),
                    SessionApplication(
                        id=f"sap_{tag}",
                        session_id=f"ses_{tag}",
                        job_id="job_01JZXR7K3M5Q8N4VWA00000001",
                        status=SessionApplicationStatus.QUEUED,
                        overwrite=False,
                    ),
                ]
            )
        ids = []
        for _ in range(count):
            self.n += 1
            task_id = f"txt_{self.n:02d}"
            self.db.add(
                TranscodeTask(
                    id=task_id,
                    session_application_id=f"sap_{tag}",
                    source_track_id=f"trk_{self.n}",
                    status=TranscodeTaskStatus.QUEUED,
                    attempts=0,
                    progress_pct=0,
                    output_path=f"{task_id}.mkv",
                    created_at=_T0 + timedelta(seconds=self.n),
                    pool=pool,
                )
            )
            ids.append(task_id)
        await self.db.commit()
        return ids


async def _rows(db: AsyncSession) -> dict[str, tuple[TranscodeTaskStatus, str | None, TranscodePool | None]]:
    rows = (
        await db.execute(select(TranscodeTask.id, TranscodeTask.status, TranscodeTask.gpu_id, TranscodeTask.pool))
    ).all()
    return {r.id: (r.status, r.gpu_id, r.pool) for r in rows}


def _dispatcher(db: AsyncSession, docker: Any | None = None) -> TranscodeDispatcher:
    hub = WSHub()
    sent: list[dict[str, Any]] = []

    async def _record(**kwargs: Any) -> None:
        sent.append(kwargs)

    hub.emit = _record  # type: ignore[method-assign, assignment]
    return TranscodeDispatcher(_settings(), MagicMock(), docker if docker is not None else MagicMock(), hub)


def _spawned_ids(docker: MagicMock) -> list[str]:
    return [c.kwargs["labels"]["arm.task_id"] for c in docker.containers.run.call_args_list]


QUEUED = TranscodeTaskStatus.QUEUED


async def test_two_tasks_share_a_device_at_two_and_a_third_waits(db: AsyncSession) -> None:
    stage = _Stage(db)
    await stage.limits(total=3)
    await stage.gpu("gpu_a", limit=2)
    a, b, c = await stage.tasks("any_h265", 3)
    disp = _dispatcher(db)
    assert await disp.spawn_pending(db) == 2
    assert await _rows(db) == {a: (QUEUED, "gpu_a", GPU), b: (QUEUED, "gpu_a", GPU), c: (QUEUED, None, None)}
    assert not disp.pending_gpu_claims


async def test_global_ceiling_wins_over_device_limit(db: AsyncSession) -> None:
    stage = _Stage(db)
    await stage.limits(total=1)
    await stage.gpu("gpu_a", limit=2)
    a, b = await stage.tasks("any_h265", 2)
    assert await _dispatcher(db).spawn_pending(db) == 1
    assert await _rows(db) == {a: (QUEUED, "gpu_a", GPU), b: (QUEUED, None, None)}


async def test_committed_claim_blocks_a_second_claim_at_limit_one(db: AsyncSession) -> None:
    stage = _Stage(db)
    await stage.limits(total=4)
    await stage.gpu("gpu_a")
    (a,) = await stage.tasks("any_h265")
    disp = _dispatcher(db)
    assert await disp.spawn_pending(db) == 1
    (b,) = await stage.tasks("any_h265")
    assert await disp.spawn_pending(db) == 0
    assert await _rows(db) == {a: (QUEUED, "gpu_a", GPU), b: (QUEUED, None, None)}


async def test_cpu_limit_holds_second_cpu_encode_while_gpu_tasks_start(db: AsyncSession) -> None:
    stage = _Stage(db)
    await stage.limits(total=4, cpu=1)
    await stage.gpu("gpu_a")
    cpu1, cpu2 = await stage.tasks("cpu_h265", 2)
    (gpu_task,) = await stage.tasks("any_h265")
    docker = MagicMock()
    assert await _dispatcher(db, docker).spawn_pending(db) == 2
    assert _spawned_ids(docker) == [cpu1, gpu_task]
    assert await _rows(db) == {
        cpu1: (QUEUED, None, CPU),
        cpu2: (QUEUED, None, None),
        gpu_task: (QUEUED, "gpu_a", GPU),
    }


async def test_cd_tracks_use_the_audio_pool_beside_a_video_encode(db: AsyncSession) -> None:
    stage = _Stage(db)
    await stage.limits(total=5, cpu=1, audio=3)
    (video,) = await stage.tasks("cpu_h265")
    tracks = await stage.tasks("preset", 5, tool=TranscodeTool.ABCDE)
    assert await _dispatcher(db).spawn_pending(db) == 4
    rows = await _rows(db)
    assert rows[video] == (QUEUED, None, CPU)
    assert [rows[t][2] for t in tracks] == [AUDIO, AUDIO, AUDIO, None, None]


async def test_spawned_cpu_task_is_not_respawned_after_restart(db: AsyncSession) -> None:
    stage = _Stage(db)
    await stage.limits(total=4, cpu=1)
    (spawned,) = await stage.tasks("cpu_h265", pool=CPU)
    (waiting,) = await stage.tasks("cpu_h265")
    docker = MagicMock()
    disp = _dispatcher(db, docker)
    await disp.watch_restart_claims(db)
    assert set(disp._awaiting_claim) == {spawned}
    assert await disp.spawn_pending(db) == 0
    docker.containers.run.assert_not_called()
    assert (await _rows(db))[waiting] == (QUEUED, None, None)  # the restart's task still fills the CPU pool


async def test_restart_tracks_only_queued_spawned_tasks(db: AsyncSession) -> None:
    stage = _Stage(db)
    await stage.limits(total=4)
    (unspawned,) = await stage.tasks("cpu_h265")
    (running,) = await stage.tasks("cpu_h265", pool=CPU)
    (gpu_task,) = await stage.tasks("any_h265", pool=GPU)
    task = await db.get(TranscodeTask, running)
    assert task is not None
    task.status = TranscodeTaskStatus.IN_PROGRESS
    await db.commit()
    disp = _dispatcher(db)
    await disp.watch_restart_claims(db)
    assert set(disp._awaiting_claim) == {gpu_task}
    assert unspawned not in disp._awaiting_claim


async def test_failed_spawn_frees_gpu_and_pool(db: AsyncSession) -> None:
    stage = _Stage(db)
    await stage.limits(total=4)
    await stage.gpu("gpu_a")
    (gpu_task,) = await stage.tasks("any_h265")
    (cpu_task,) = await stage.tasks("cpu_h265")
    docker = MagicMock()
    docker.containers.run.side_effect = RuntimeError("docker daemon unhappy")
    disp = _dispatcher(db, docker)
    assert await disp.spawn_pending(db) == 0
    assert await _rows(db) == {gpu_task: (QUEUED, None, None), cpu_task: (QUEUED, None, None)}
    assert not disp.pending_gpu_claims


async def test_a_container_that_never_started_gives_its_slot_back(db: AsyncSession) -> None:
    stage = _Stage(db)
    await stage.limits(total=4, cpu=1)
    first, second = await stage.tasks("cpu_h265", 2)
    docker = MagicMock()
    docker.containers.run.side_effect = [RuntimeError("docker daemon unhappy"), MagicMock()]
    assert await _dispatcher(db, docker).spawn_pending(db) == 1
    assert _spawned_ids(docker) == [first, second]
    assert await _rows(db) == {first: (QUEUED, None, None), second: (QUEUED, None, CPU)}


async def test_every_limit_at_one_behaves_as_before(db: AsyncSession, job_log: LineCapture) -> None:
    stage = _Stage(db)
    await stage.limits(total=2, cpu=1)
    await stage.gpu("gpu_a")
    await stage.gpu("gpu_b")
    a, b, c = await stage.tasks("any_h265", 3)
    docker = MagicMock()
    assert await _dispatcher(db, docker).spawn_pending(db) == 2
    assert await _rows(db) == {a: (QUEUED, "gpu_a", GPU), b: (QUEUED, "gpu_b", GPU), c: (QUEUED, None, None)}
    # Neither spawned on the CPU as a fallback nor reported as failing.
    assert all("ARM_GPU_VENDOR" in call.kwargs["environment"] for call in docker.containers.run.call_args_list)
    assert not job_log.lines(event="transcode.failed")


async def test_full_devices_under_a_free_ceiling_log_a_gpu_wait(db: AsyncSession, job_log: LineCapture) -> None:
    stage = _Stage(db)
    await stage.limits(total=3)
    await stage.gpu("gpu_a")
    await stage.gpu("gpu_b")
    *_, c = await stage.tasks("any_h265", 3)
    assert await _dispatcher(db).spawn_pending(db) == 2
    (waiting,) = job_log.lines(event="transcode.waiting")
    assert (waiting["fields"]["task_id"], waiting["fields"]["state"]) == (c, "waiting")


async def test_held_pool_tasks_are_logged(db: AsyncSession, caplog: pytest.LogCaptureFixture) -> None:
    stage = _Stage(db)
    await stage.limits(total=4, cpu=1)
    await stage.tasks("cpu_h265", 2)
    caplog.set_level("DEBUG", logger="arm_backend.transcode_dispatcher")
    assert await _dispatcher(db).spawn_pending(db) == 1
    assert "1 encode task(s) held for a full pool" in caplog.text


async def test_a_full_cpu_pool_does_not_starve_cd_tracks_behind_the_scan_cap(db: AsyncSession) -> None:
    stage = _Stage(db)
    await stage.limits(total=100, cpu=1)
    cpu = await stage.tasks("cpu_h265", _QUEUE_SCAN_LIMIT + 1)
    (track,) = await stage.tasks("preset", tool=TranscodeTool.ABCDE)
    docker = MagicMock()
    assert await _dispatcher(db, docker).spawn_pending(db) == 2
    assert _spawned_ids(docker) == [cpu[0], track]


async def test_a_full_cpu_pool_does_not_starve_a_free_gpu_behind_the_scan_cap(db: AsyncSession) -> None:
    stage = _Stage(db)
    await stage.limits(total=100, cpu=1)
    await stage.gpu("gpu_a")
    cpu = await stage.tasks("cpu_h265", _QUEUE_SCAN_LIMIT + 2)
    (gpu_task,) = await stage.tasks("any_h265")
    docker = MagicMock()
    assert await _dispatcher(db, docker).spawn_pending(db) == 2
    assert _spawned_ids(docker) == [cpu[0], gpu_task]
    assert (await _rows(db))[gpu_task] == (QUEUED, "gpu_a", GPU)


async def test_device_waits_are_looked_up_at_most_fifty_times_and_leave_cd_tracks_their_turn(
    db: AsyncSession,
) -> None:
    stage = _Stage(db)
    await stage.limits(total=100)
    await stage.gpu("gpu_a")
    gpu_tasks = await stage.tasks("any_h265", _QUEUE_SCAN_LIMIT + 2)
    (track,) = await stage.tasks("preset", tool=TranscodeTool.ABCDE)
    docker = MagicMock()
    disp = _dispatcher(db, docker)
    looked_up: list[str] = []
    real_claim = disp._claim_gpu_for_task

    async def _claim(db: AsyncSession, task: TranscodeTask, *args: Any, **kwargs: Any) -> Any:
        looked_up.append(task.id)
        return await real_claim(db, task, *args, **kwargs)

    disp._claim_gpu_for_task = _claim  # type: ignore[method-assign]
    assert await disp.spawn_pending(db) == 2
    assert _spawned_ids(docker) == [gpu_tasks[0], track]
    # The first spawns; the next fifty wait for the busy device; the last is not looked up this pass.
    assert looked_up == [*gpu_tasks[: _QUEUE_SCAN_LIMIT + 1], track]


async def test_an_any_task_falling_back_to_a_full_cpu_pool_waits(
    db: AsyncSession, caplog: pytest.LogCaptureFixture
) -> None:
    stage = _Stage(db)
    await stage.limits(total=4, cpu=1)
    (cpu_task,) = await stage.tasks("cpu_h265")
    (fallback,) = await stage.tasks("any_h265")  # no device: falls back to the CPU encoder
    caplog.set_level("DEBUG", logger="arm_backend.transcode_dispatcher")
    docker = MagicMock()
    assert await _dispatcher(db, docker).spawn_pending(db) == 1
    assert _spawned_ids(docker) == [cpu_task]
    assert (await _rows(db))[fallback] == (QUEUED, None, None)
    assert "1 encode task(s) held for a full pool" in caplog.text


async def test_a_task_held_for_a_full_pool_gives_its_device_back(db: AsyncSession) -> None:
    """Defence for a held task holding a device, which no preset reaches today: the claim is undone."""
    disp = _dispatcher(db)
    spawn_pass = _SpawnPass(disp, db)
    spawn_pass.budget = SlotBudget(PoolLimits(total=1, cpu=1, audio=1), {GPU: 1})
    gpu = Gpu(id="gpu_a", vendor=GpuVendor.NVENC, device_path="nvidia://gpu_a")
    task = TranscodeTask(
        id="txt_x", session_application_id="sap_x", source_track_id="trk_x", output_path="x.mkv", gpu_id="gpu_a"
    )
    disp.pending_gpu_claims["gpu_a"] += 1
    assert spawn_pass._admit_to_pool(task, None, GpuAssignment(gpu=gpu, encoder=None, action="spawn")) is None
    assert task.gpu_id is None
    assert task.pool is None
    assert not disp.pending_gpu_claims
    assert spawn_pass.held_pool == 1


async def test_queued_scan_skips_spawned_tasks(db: AsyncSession) -> None:
    stage = _Stage(db)
    await stage.limits(total=4)
    (spawned,) = await stage.tasks("cpu_h265", pool=CPU)
    (fresh,) = await stage.tasks("preset", tool=TranscodeTool.ABCDE)
    spawn_pass = _SpawnPass(_dispatcher(db), db)
    assert await spawn_pass._queued_task_ids() == [fresh]
    assert spawned not in await spawn_pass._queued_task_ids()


def _fail_the_commit_after_each_spawn(
    db: AsyncSession, monkeypatch: pytest.MonkeyPatch, docker: MagicMock, *, failures: int = 1
) -> None:
    """Each container starts, then the next `failures` commits raise."""
    real_commit = db.commit
    to_fail = {"commits": 0}

    async def _commit() -> None:
        if to_fail["commits"]:
            to_fail["commits"] -= 1
            raise RuntimeError("db gone")
        await real_commit()

    monkeypatch.setattr(db, "commit", _commit)
    docker.containers.run.side_effect = lambda **_kw: to_fail.update(commits=failures)


async def test_a_started_container_keeps_its_slot_when_its_commit_fails(
    db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The container runs, so the task keeps its device and pool and the next task waits for that device."""
    stage = _Stage(db)
    await stage.limits(total=4)
    await stage.gpu("gpu_a")
    first, second = await stage.tasks("any_h265", 2)
    docker = MagicMock()
    _fail_the_commit_after_each_spawn(db, monkeypatch, docker)
    disp = _dispatcher(db, docker)
    assert await disp.spawn_pending(db) == 1
    assert await live_slots(db) == [LiveSlot(task_id=first, pool=GPU, gpu_id="gpu_a")]
    assert (await _rows(db))[second] == (QUEUED, None, None)
    assert not disp.pending_gpu_claims


@pytest.mark.parametrize(
    ("status", "kept"),
    [
        (TranscodeTaskStatus.QUEUED, ("gpu_a", GPU)),
        (TranscodeTaskStatus.IN_PROGRESS, ("gpu_a", GPU)),
        (TranscodeTaskStatus.DONE, (None, None)),
        (TranscodeTaskStatus.FAILED, (None, None)),
    ],
)
async def test_keeping_a_started_claim_never_lands_on_a_finished_task(
    db: AsyncSession, status: TranscodeTaskStatus, kept: tuple[str | None, TranscodePool | None]
) -> None:
    """The write-back after a failed claim commit can run after the transcoder already finished the task;
    a finished task gets no slot back."""
    stage = _Stage(db)
    await stage.gpu("gpu_a")
    (task_id,) = await stage.tasks("any_h265")
    task = (await db.execute(select(TranscodeTask).where(TranscodeTask.id == task_id))).scalar_one()
    task.status = status
    await db.commit()

    spawn_pass = _SpawnPass(_dispatcher(db), db)
    spawn_pass.gpu_claims = Counter()
    await spawn_pass._keep_started_claim(task_id, "gpu_a", GPU)

    assert (await _rows(db))[task_id] == (status, *kept)


async def test_a_container_whose_claim_commit_failed_is_not_spawned_again(
    db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    stage = _Stage(db)
    await stage.limits(total=4)
    (task_id,) = await stage.tasks("cpu_h265")
    docker = MagicMock()
    _fail_the_commit_after_each_spawn(db, monkeypatch, docker)
    disp = _dispatcher(db, docker)
    assert await disp.spawn_pending(db) == 1
    assert (await _rows(db))[task_id] == (QUEUED, None, CPU)
    assert await disp.spawn_pending(db) == 0
    assert _spawned_ids(docker) == [task_id]


async def test_a_container_whose_claim_could_not_be_written_back_is_not_spawned_again(
    db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The claim commit and its write-back both fail: the task holds no pool, but the in-process watch
    still keeps its running container from a second spawn."""
    stage = _Stage(db)
    await stage.limits(total=4)
    (task_id,) = await stage.tasks("cpu_h265")
    docker = MagicMock()
    _fail_the_commit_after_each_spawn(db, monkeypatch, docker, failures=2)
    disp = _dispatcher(db, docker)
    with pytest.raises(RuntimeError, match="db gone"):
        await disp.spawn_pending(db)
    await db.rollback()
    assert (await _rows(db))[task_id] == (QUEUED, None, None)
    assert await disp.spawn_pending(db) == 0
    assert _spawned_ids(docker) == [task_id]


async def test_a_gpu_wait_ends_only_once_the_task_is_admitted(db: AsyncSession, job_log: LineCapture) -> None:
    """An `any_*` task back from a GPU wait that falls back to a full CPU pool is still waiting."""
    stage = _Stage(db)
    await stage.limits(total=4, cpu=1)
    await stage.gpu("gpu_a")
    (on_cpu,) = await stage.tasks("cpu_h265", pool=CPU)
    (on_gpu,) = await stage.tasks("any_h265", pool=GPU)
    (held,) = await stage.tasks("any_h265")
    holder = await db.get(TranscodeTask, on_gpu)
    gpu = await db.get(Gpu, "gpu_a")
    running = await db.get(TranscodeTask, on_cpu)
    assert holder is not None and gpu is not None and running is not None
    holder.gpu_id = "gpu_a"
    await db.commit()
    disp = _dispatcher(db)
    assert await disp.spawn_pending(db) == 0  # gpu_a is full: the task waits
    gpu.enabled = False
    await db.commit()
    assert await disp.spawn_pending(db) == 0  # falls back to the CPU, whose pool is full
    assert [line["fields"]["state"] for line in job_log.lines(event="transcode.waiting")] == ["waiting"]
    running.status = TranscodeTaskStatus.DONE
    await db.commit()
    assert await disp.spawn_pending(db) == 1
    assert (await _rows(db))[held] == (QUEUED, None, CPU)
    assert [line["fields"]["state"] for line in job_log.lines(event="transcode.waiting")] == ["waiting", "resumed"]


def test_a_pending_claim_is_dropped_one_at_a_time(db: AsyncSession) -> None:
    disp = _dispatcher(db)
    disp.pending_gpu_claims["gpu_a"] += 2
    disp.drop_pending_claim("gpu_a")
    assert disp.pending_gpu_claims == {"gpu_a": 1}
    disp.drop_pending_claim("gpu_a")
    assert not disp.pending_gpu_claims
