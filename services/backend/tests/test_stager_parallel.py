"""The stager running several copies at once, up to `config.max_parallel_stages`.

Each copy is a fake `place_staged` that blocks until its track is released (or its cancel reads set),
so a test decides when each copy ends."""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path
from typing import Any

import pytest
from sqlmodel import select
from arm_backend import early_staging, stager
from arm_backend.early_staging import stage_selection_change
from arm_backend.stager import TrackStager, _Plan, _StageProgress
from arm_common import StageStatus, Track, TrackStage, TranscodeTask, TranscodeTaskStatus
from arm_common.fileops import CancelFlag, CopyCancelled, PlaceResult, inprogress_path
from tests._stage_env import JOB, Env, add_job, add_stage, add_track, load_stage

JOB_B = "job_01JZXR7K3M5Q8N4VWA00000003"


class Copies:
    """Fake copies keyed by track id: which started, which may finish, and what cancel each was given."""

    def __init__(self) -> None:
        self.started: dict[str, threading.Event] = {}
        self.release: dict[str, threading.Event] = {}
        self.cancels: dict[str, CancelFlag] = {}
        self.feed: set[str] = set()  # tracks whose copy keeps moving bytes while it waits
        self.calls: list[str] = []

    def _event(self, events: dict[str, threading.Event], track_id: str) -> threading.Event:
        return events.setdefault(track_id, threading.Event())

    def place(self, plan: _Plan, cancel: CancelFlag, progress: _StageProgress, on_checkpoint: Any) -> PlaceResult:
        self.calls.append(plan.track_id)
        self.cancels[plan.track_id] = cancel
        self._event(self.started, plan.track_id).set()
        release = self._event(self.release, plan.track_id)
        deadline = time.monotonic() + 10
        while not release.is_set():
            if time.monotonic() > deadline:
                raise TimeoutError(f"fake copy of {plan.track_id} was never released")
            if cancel.is_set():
                raise CopyCancelled(plan.track_id)
            if plan.track_id in self.feed:
                progress.add(1)
            time.sleep(0.005)
        return PlaceResult(size=plan.stamp.size, linked=False)

    def is_started(self, track_id: str) -> bool:
        return self._event(self.started, track_id).is_set()

    def finish(self, track_id: str) -> None:
        self._event(self.release, track_id).set()


@pytest.fixture
def copies(monkeypatch: pytest.MonkeyPatch) -> Copies:
    fake = Copies()
    monkeypatch.setattr(stager, "place_staged", fake.place)
    monkeypatch.setattr(stager, "IDLE_POLL_SECONDS", 0.02)
    return fake


@pytest.fixture
def limit(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """The configured `max_parallel_stages`, read by the stager each pass; tests change `limit[0]`."""
    value = [1]

    async def read(_db: Any) -> int:
        return value[0]

    monkeypatch.setattr(stager, "max_parallel_stages", read)
    return value


async def _seed(env: Env, job_id: str, tracks: list[str], **fields: Any) -> dict[str, str]:
    """A job with one DONE track and PENDING stage per name, in disc order; track id -> stage id."""
    ids: dict[str, str] = {}
    async with env.factory() as db:
        await add_job(db, job_id)
        for index, track_id in enumerate(tracks):
            track = await add_track(env, db, track_id, job_id=job_id, index=index)
            stage = await add_stage(env, db, track, **fields.get(track_id, {}))
            ids[track_id] = stage.id
        await db.commit()
    return ids


async def _until(check: Callable[[], bool | Awaitable[bool]], timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while True:
        result = check()
        if isinstance(result, Awaitable):
            result = await result
        if result:
            return
        assert time.monotonic() < deadline, "timed out waiting"
        await asyncio.sleep(0.01)


async def _status(env: Env, stage_id: str) -> StageStatus:
    return (await load_stage(env, stage_id)).status


def _staged(env: Env, stage_id: str) -> Callable[[], Awaitable[bool]]:
    async def check() -> bool:
        return await _status(env, stage_id) == StageStatus.STAGED

    return check


@pytest.fixture
async def worker(env: Env) -> AsyncIterator[TrackStager]:
    """A running stager, stopped at the end of the test."""
    stager_ = TrackStager(env.settings, env.hub, env.factory)  # type: ignore[arg-type]
    task = asyncio.ensure_future(stager_.run())
    try:
        yield stager_
    finally:
        await asyncio.wait_for(stager_.stop(), 10)
        await asyncio.wait_for(task, 10)


async def _settle_briefly() -> None:
    """Long enough for a stager pass that should not claim anything to have tried."""
    await asyncio.sleep(0.15)


async def test_two_copies_run_at_once_at_limit_two(
    env: Env, copies: Copies, limit: list[int], worker: TrackStager
) -> None:
    limit[0] = 2
    ids = await _seed(env, JOB, ["t0", "t1", "t2"])
    worker.wake()
    await _until(lambda: copies.is_started("t0") and copies.is_started("t1"))
    await _settle_briefly()
    assert set(worker._runs) == {ids["t0"], ids["t1"]}
    assert not copies.is_started("t2")
    assert await _status(env, ids["t2"]) == StageStatus.PENDING

    copies.finish("t0")
    await _until(lambda: copies.is_started("t2"))
    assert await _status(env, ids["t0"]) == StageStatus.STAGED
    copies.finish("t1")
    copies.finish("t2")
    for stage_id in ids.values():
        await _until(_staged(env, stage_id))


async def test_limit_one_keeps_one_copy_at_a_time(
    env: Env, copies: Copies, limit: list[int], worker: TrackStager
) -> None:
    ids = await _seed(env, JOB, ["t0", "t1"])
    worker.wake()
    await _until(lambda: copies.is_started("t0"))
    await _settle_briefly()
    assert list(worker._runs) == [ids["t0"]]
    assert not copies.is_started("t1")
    copies.finish("t0")
    await _until(lambda: copies.is_started("t1"))
    copies.finish("t1")
    await _until(_staged(env, ids["t1"]))
    assert copies.calls == ["t0", "t1"]


async def test_a_stall_cancels_only_its_own_copy(
    env: Env, copies: Copies, limit: list[int], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(stager, "PROGRESS_INTERVAL_SECONDS", 0.01)
    env.settings.ARM_STAGE_STALL_SECONDS = 0.3  # type: ignore[assignment]
    env.settings.ARM_STAGE_MAX_ATTEMPTS = 1
    limit[0] = 2
    ids = await _seed(env, JOB, ["stuck", "moving"])
    copies.feed.add("moving")
    worker = TrackStager(env.settings, env.hub, env.factory)  # type: ignore[arg-type]
    task = asyncio.ensure_future(worker.run())
    try:
        await _until(lambda: copies.is_started("stuck") and copies.is_started("moving"))
        await _until(lambda: copies.cancels["stuck"].is_set())
        await _until(lambda: ids["stuck"] not in worker._runs)
        assert await _status(env, ids["stuck"]) == StageStatus.FAILED
        assert not copies.cancels["moving"].is_set()
        assert ids["moving"] in worker._runs
        copies.finish("moving")
        await _until(_staged(env, ids["moving"]))
    finally:
        await asyncio.wait_for(worker.stop(), 10)
        await asyncio.wait_for(task, 10)
    stalled = [c["payload"]["track_id"] for c in env.hub.calls if c["event_type"] == "stage.stalled"]
    assert stalled == ["stuck"]


async def test_a_stage_is_not_claimed_again_while_its_given_up_thread_runs(
    env: Env, limit: list[int], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A copy given up on after a stall may still write to (or rename) the temp file a new claim would
    resume, so its stage waits until that thread returns."""
    monkeypatch.setattr(stager, "PROGRESS_INTERVAL_SECONDS", 0.01)
    monkeypatch.setattr(stager, "IDLE_POLL_SECONDS", 0.02)
    env.settings.ARM_STAGE_STALL_SECONDS = 0.2  # type: ignore[assignment]
    env.settings.ARM_STAGE_MAX_ATTEMPTS = 3
    limit[0] = 2
    unblock = threading.Event()
    calls: list[int] = []

    def place(plan: _Plan, cancel: CancelFlag, progress: _StageProgress, on_checkpoint: Any) -> PlaceResult:
        calls.append(plan.attempts)
        if len(calls) == 1:
            unblock.wait(10)  # stuck in a syscall on a dead mount: the cancel flag is never read
        return PlaceResult(size=plan.stamp.size, linked=False)

    monkeypatch.setattr(stager, "place_staged", place)
    ids = await _seed(env, JOB, ["stuck"])
    worker = TrackStager(env.settings, env.hub, env.factory)  # type: ignore[arg-type]
    task = asyncio.ensure_future(worker.run())
    try:
        await _until(lambda: calls == [1] and ids["stuck"] not in worker._runs)
        worker.wake()
        await _settle_briefly()
        assert calls == [1]
        assert await _status(env, ids["stuck"]) == StageStatus.PENDING

        unblock.set()
        await _until(_staged(env, ids["stuck"]))
        assert calls == [1, 2]
    finally:
        unblock.set()
        await asyncio.wait_for(worker.stop(), 10)
        await asyncio.wait_for(task, 10)


async def test_lowering_the_limit_lets_running_copies_finish(
    env: Env, copies: Copies, limit: list[int], worker: TrackStager
) -> None:
    limit[0] = 2
    ids = await _seed(env, JOB, ["t0", "t1", "t2"])
    worker.wake()
    await _until(lambda: copies.is_started("t0") and copies.is_started("t1"))
    limit[0] = 1

    copies.finish("t0")
    await _until(_staged(env, ids["t0"]))
    worker.wake()
    await _settle_briefly()
    assert not copies.is_started("t2")
    assert list(worker._runs) == [ids["t1"]]
    assert not copies.cancels["t1"].is_set()

    copies.finish("t1")
    await _until(lambda: copies.is_started("t2"))
    assert list(worker._runs) == [ids["t2"]]
    copies.finish("t2")
    await _until(_staged(env, ids["t2"]))


async def test_cancel_job_stops_every_copy_of_that_job_only(
    env: Env, copies: Copies, limit: list[int], worker: TrackStager
) -> None:
    limit[0] = 3
    a = await _seed(env, JOB, ["a0", "a1"])
    b = await _seed(env, JOB_B, ["b0"])
    worker.wake()
    await _until(lambda: all(copies.is_started(t) for t in ("a0", "a1", "b0")))

    await asyncio.wait_for(worker.cancel_job(JOB), 5)

    assert copies.cancels["a0"].is_set() and copies.cancels["a1"].is_set()
    assert not copies.cancels["b0"].is_set()
    assert set(worker._runs) == {b["b0"]}
    async with env.factory() as db:
        assert all([await db.get(TrackStage, stage_id) is None for stage_id in a.values()])
    copies.finish("b0")
    await _until(_staged(env, b["b0"]))


async def test_cancel_track_stops_only_that_tracks_copy(
    env: Env, copies: Copies, limit: list[int], worker: TrackStager
) -> None:
    limit[0] = 2
    ids = await _seed(env, JOB, ["a0", "a1"])
    worker.wake()
    await _until(lambda: copies.is_started("a0") and copies.is_started("a1"))

    worker.cancel_track("a0")

    await _until(lambda: ids["a0"] not in worker._runs)
    assert copies.cancels["a0"].is_set()
    assert not copies.cancels["a1"].is_set()
    copies.finish("a1")
    await _until(_staged(env, ids["a1"]))


async def _exclude(env: Env, track_id: str, *, excluded: bool = True) -> None:
    """Disable (or enable) a track through the shared exclude hook, as every resolver run does, and commit."""
    async with env.factory() as db:
        track = await db.get(Track, track_id)
        assert track is not None
        track.excluded = excluded
        await stage_selection_change(db, [track])
        await db.commit()


@pytest.fixture
def published(worker: TrackStager, env: Env, monkeypatch: pytest.MonkeyPatch) -> TrackStager:
    """`worker`, published as the backend's running stager."""
    monkeypatch.setattr(early_staging, "settings", env.settings)
    monkeypatch.setattr(stager, "_active_stager", worker)
    return worker


async def test_excluding_a_track_mid_copy_cancels_only_its_copy(
    env: Env, copies: Copies, limit: list[int], published: TrackStager
) -> None:
    limit[0] = 2
    ids = await _seed(env, JOB, ["a0", "a1"])
    published.wake()
    await _until(lambda: copies.is_started("a0") and copies.is_started("a1"))
    dest = env.raw / ".staging" / JOB / "a0.mkv"
    dest.parent.mkdir(parents=True, exist_ok=True)
    inprogress_path(dest).write_bytes(b"part")

    await _exclude(env, "a0")

    await _until(lambda: ids["a0"] not in published._runs)
    assert copies.cancels["a0"].is_set()
    assert not copies.cancels["a1"].is_set()
    async with env.factory() as db:
        assert await db.get(TrackStage, ids["a0"]) is None
    assert not inprogress_path(dest).exists()
    assert not dest.exists()
    copies.finish("a1")
    await _until(_staged(env, ids["a1"]))


async def test_excluding_a_track_mid_copy_cancels_its_queued_task_and_its_copy(
    env: Env, copies: Copies, limit: list[int], published: TrackStager
) -> None:
    """Disabling a track cancels its work: the queued task that would read the copy is deleted, so nothing
    keeps the stage and its copy stops."""
    await _seed(env, JOB, ["a0"])
    async with env.factory() as db:
        db.add(
            TranscodeTask(
                id="txt_a0",
                session_application_id="sap_x",
                source_track_id="a0",
                status=TranscodeTaskStatus.QUEUED,
                output_path="out.mkv",
            )
        )
        await db.commit()
    published.wake()
    await _until(lambda: copies.is_started("a0"))

    await _exclude(env, "a0")

    assert copies.cancels["a0"].is_set()
    async with env.factory() as db:
        assert await db.get(TranscodeTask, "txt_a0") is None
        assert (await db.execute(select(TrackStage))).scalars().all() == []


async def _stage_of(env: Env, track_id: str) -> TrackStage:
    async with env.factory() as db:
        return (await db.execute(select(TrackStage).where(TrackStage.track_id == track_id))).scalar_one()


class _SlowFirstCopy:
    """`place_staged` whose first copy is stuck in one chunk until `release`; every copy then writes its file,
    unless it was cancelled."""

    def __init__(self) -> None:
        self.release = threading.Event()
        self.dests: list[Path] = []

    def place(self, plan: _Plan, cancel: CancelFlag, progress: _StageProgress, on_checkpoint: Any) -> PlaceResult:
        self.dests.append(plan.dest)
        if len(self.dests) == 1:
            self.release.wait(10)
        if cancel.is_set():
            raise CopyCancelled(plan.track_id)
        plan.dest.parent.mkdir(parents=True, exist_ok=True)
        plan.dest.write_bytes(plan.source.read_bytes())
        return PlaceResult(size=plan.stamp.size, linked=False)


@pytest.mark.parametrize("stall_seconds", [300, 0.2], ids=["cancelled copy", "copy given up on after a stall"])
async def test_a_track_enabled_again_waits_for_its_old_copy_to_end(
    env: Env,
    limit: list[int],
    published: TrackStager,
    monkeypatch: pytest.MonkeyPatch,
    stall_seconds: float,
) -> None:
    """Disabling and enabling a track gives it a new stage row with the same destination. The old copy still
    owns that path, and removes it when it ends, so the new row is not claimed before then."""
    monkeypatch.setattr(stager, "PROGRESS_INTERVAL_SECONDS", 0.01)
    monkeypatch.setattr(stager, "IDLE_POLL_SECONDS", 0.02)
    env.settings.ARM_STAGE_STALL_SECONDS = stall_seconds  # type: ignore[assignment]
    limit[0] = 2
    slow = _SlowFirstCopy()
    monkeypatch.setattr(stager, "place_staged", slow.place)
    ids = await _seed(env, JOB, ["a0"])
    try:
        published.wake()
        await _until(lambda: len(slow.dests) == 1)
        if stall_seconds < 1:
            await _until(lambda: not published._runs)

        await _exclude(env, "a0")
        await _exclude(env, "a0", excluded=False)
        again = await _stage_of(env, "a0")
        assert again.id != ids["a0"]
        published.wake()
        await _settle_briefly()
        assert len(slow.dests) == 1
        assert await _status(env, again.id) == StageStatus.PENDING
    finally:
        slow.release.set()

    await _until(_staged(env, again.id))
    assert slow.dests == [Path(again.dest_path)] * 2
    assert Path(again.dest_path).exists()


async def test_stop_cancels_all_running_copies(env: Env, copies: Copies, limit: list[int]) -> None:
    limit[0] = 2
    ids = await _seed(env, JOB, ["t0", "t1"])
    worker = TrackStager(env.settings, env.hub, env.factory)  # type: ignore[arg-type]
    task = asyncio.ensure_future(worker.run())
    await _until(lambda: copies.is_started("t0") and copies.is_started("t1"))

    await asyncio.wait_for(worker.stop(), 5)
    await asyncio.wait_for(task, 5)

    assert worker._runs == {}
    for stage_id in ids.values():
        stage = await load_stage(env, stage_id)
        assert (stage.status, stage.attempts) == (StageStatus.PENDING, 0)


async def test_a_failed_outcome_write_requeues_only_settled_runs(
    env: Env, copies: Copies, limit: list[int], monkeypatch: pytest.MonkeyPatch, worker: TrackStager
) -> None:
    limit[0] = 2
    ids = await _seed(env, JOB, ["t0", "t1"])
    real_commit = stager._StageRun._commit_staged
    failures = iter([True])

    async def flaky(self: stager._StageRun, result: PlaceResult) -> None:
        if self.stage_id == ids["t0"] and next(failures, False):
            raise RuntimeError("database went away")
        await real_commit(self, result)

    monkeypatch.setattr(stager._StageRun, "_commit_staged", flaky)
    worker.wake()
    await _until(lambda: copies.is_started("t0") and copies.is_started("t1"))

    copies.finish("t0")
    await _until(_staged(env, ids["t0"]))
    assert copies.calls.count("t0") == 2  # requeued and claimed again
    assert (await load_stage(env, ids["t0"])).attempts == 2
    t1 = await load_stage(env, ids["t1"])
    assert (t1.status, t1.attempts) == (StageStatus.COPYING, 1)
    assert not copies.cancels["t1"].is_set()
    assert worker._unsettled == set()

    copies.finish("t1")
    await _until(_staged(env, ids["t1"]))


async def test_each_copy_publishes_its_own_attempt(
    env: Env, copies: Copies, limit: list[int], monkeypatch: pytest.MonkeyPatch, worker: TrackStager
) -> None:
    monkeypatch.setattr(stager, "PROGRESS_INTERVAL_SECONDS", 0.01)
    limit[0] = 2
    ids = await _seed(env, JOB, ["t0", "t1"], t0={"attempts": 2})
    copies.feed.update({"t0", "t1"})
    worker.wake()

    def progress_attempts() -> dict[str, set[int]]:
        seen: dict[str, set[int]] = {}
        for call in env.hub.calls:
            if call["event_type"] == "stage.progress":
                seen.setdefault(call["payload"]["track_id"], set()).add(call["payload"]["attempts"])
        return seen

    await _until(lambda: set(progress_attempts()) == {"t0", "t1"})
    assert progress_attempts() == {"t0": {3}, "t1": {1}}
    copies.finish("t0")
    copies.finish("t1")
    for stage_id in ids.values():
        await _until(_staged(env, stage_id))


async def test_raising_the_limit_mid_copy_starts_a_copy_without_a_wake(
    env: Env, copies: Copies, limit: list[int], worker: TrackStager
) -> None:
    """Nothing wakes the stager when the setting is saved: a running copy's wait is bounded by
    `IDLE_POLL_SECONDS`, so the next pass reads the raised limit while the first copy still runs."""
    ids = await _seed(env, JOB, ["t0", "t1"])
    worker.wake()
    await _until(lambda: copies.is_started("t0"))
    limit[0] = 2
    await _until(lambda: copies.is_started("t1"))
    assert set(worker._runs) == {ids["t0"], ids["t1"]}
    copies.finish("t0")
    copies.finish("t1")
    for stage_id in ids.values():
        await _until(_staged(env, stage_id))


async def test_cancelling_the_stager_loop_cancels_its_running_copies(
    env: Env, copies: Copies, limit: list[int]
) -> None:
    """`run` cancelled inside its loop (not through `stop`) leaves no run task behind."""
    await _seed(env, JOB, ["t0"])
    worker = TrackStager(env.settings, env.hub, env.factory)  # type: ignore[arg-type]
    loop_task = asyncio.ensure_future(worker.run())
    worker.wake()
    await _until(lambda: copies.is_started("t0"))
    runs = worker._tasks.pending()
    assert runs
    loop_task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await loop_task
    assert all(task.done() for task in runs)
    assert worker._exited.is_set()
    copies.finish("t0")  # let the abandoned copy thread end
