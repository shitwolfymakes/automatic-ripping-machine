"""Per-device capacity in the GPU pick, the live-slot read and the claim release."""

from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlmodel import SQLModel

from arm_backend.gpu_claim import gpu_claimed_task_ids, pick_free_gpu, release_gpu_for_task
from arm_backend.transcode_queue import LIVE_SLOT_STATUSES, live_slots
from arm_common import Gpu, GpuVendor, TranscodePool, TranscodeTask, TranscodeTaskStatus
from tests._fakes import FakeSession


def _gpu(gpu_id: str, vendor: GpuVendor, limit: int = 1, path: str | None = None) -> Gpu:
    return Gpu(id=gpu_id, vendor=vendor, device_path=path or f"/dev/dri/{gpu_id}", max_concurrent_tasks=limit)


def test_pick_skips_a_device_at_its_limit() -> None:
    a = _gpu("a", GpuVendor.NVENC, limit=2)
    b = _gpu("b", GpuVendor.QSV, limit=1)
    assert pick_free_gpu([a, b], {"a": 2}) is b


def test_pick_keeps_vendor_rank_with_room_on_both() -> None:
    qsv = _gpu("q", GpuVendor.QSV)
    nvenc = _gpu("n", GpuVendor.NVENC)
    assert pick_free_gpu([qsv, nvenc], {}) is nvenc


def test_pick_none_when_every_device_is_full() -> None:
    assert pick_free_gpu([_gpu("a", GpuVendor.NVENC), _gpu("b", GpuVendor.QSV, limit=2)], {"a": 1, "b": 2}) is None


def test_device_below_its_lowered_limit_takes_nothing_new() -> None:
    assert pick_free_gpu([_gpu("a", GpuVendor.NVENC, limit=1)], {"a": 2}) is None


def _task(
    task_id: str, status: TranscodeTaskStatus, pool: TranscodePool | None, gpu_id: str | None = None
) -> TranscodeTask:
    return TranscodeTask(
        id=task_id,
        session_application_id="sap_x",
        source_track_id="trk_x",
        status=status,
        output_path=f"{task_id}.mkv",
        pool=pool,
        gpu_id=gpu_id,
    )


def test_live_statuses_are_queued_and_in_progress() -> None:
    assert LIVE_SLOT_STATUSES == (TranscodeTaskStatus.QUEUED, TranscodeTaskStatus.IN_PROGRESS)


async def test_live_slots_skip_terminal_and_unspawned_tasks() -> None:
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as conn:
        await conn.run_sync(lambda c: SQLModel.metadata.create_all(c, tables=[TranscodeTask.__table__]))  # type: ignore[attr-defined]
    async with AsyncSession(engine, expire_on_commit=False) as db:
        db.add_all(
            [
                _task("done", TranscodeTaskStatus.DONE, TranscodePool.CPU),
                _task("unspawned", TranscodeTaskStatus.QUEUED, None),
                _task("queued", TranscodeTaskStatus.QUEUED, TranscodePool.GPU),
                _task("running", TranscodeTaskStatus.IN_PROGRESS, TranscodePool.CPU),
            ]
        )
        await db.commit()
        slots = await live_slots(db)
    await engine.dispose()
    assert {(s.task_id, s.pool, s.gpu_id) for s in slots} == {
        ("queued", TranscodePool.GPU, None),
        ("running", TranscodePool.CPU, None),
    }


async def test_release_clears_gpu_and_pool() -> None:
    db = FakeSession()
    held = _task("t1", TranscodeTaskStatus.QUEUED, TranscodePool.GPU, "g1")
    other = _task("t2", TranscodeTaskStatus.QUEUED, TranscodePool.GPU, "g1")
    db.rows["transcode_tasks"] = [held, other]
    await release_gpu_for_task(db, "t1")  # type: ignore[arg-type]
    assert (held.gpu_id, held.pool) == (None, None)
    assert (other.gpu_id, other.pool) == ("g1", TranscodePool.GPU)


async def test_release_is_a_noop_for_an_unknown_task() -> None:
    db = FakeSession()
    await release_gpu_for_task(db, "missing")  # type: ignore[arg-type]


async def test_claimed_task_ids_reads_the_task_column() -> None:
    db = FakeSession()
    db.rows["transcode_tasks"] = [
        _task("t1", TranscodeTaskStatus.QUEUED, TranscodePool.GPU, "g1"),
        _task("t2", TranscodeTaskStatus.QUEUED, TranscodePool.CPU, None),
    ]
    got: Any = await gpu_claimed_task_ids(db, ["t1", "t2", "t3"])  # type: ignore[arg-type]
    assert got == {"t1"}
    assert await gpu_claimed_task_ids(db, []) == set()  # type: ignore[arg-type]
