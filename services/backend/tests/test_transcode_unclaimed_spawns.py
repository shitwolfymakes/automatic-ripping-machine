"""Spawned transcoders that have not claimed their task yet (#251, #642).

A task stays QUEUED from its spawn until its container calls /claim. The
dispatcher remembers those spawns: a later pass neither spawns the task again
nor gives its encode slot away, and a spawn still unclaimed after the stale
threshold is stopped, its GPU released and the attempt counted, so one
container that cannot call home no longer holds the only GPU forever.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from arm_backend import log_reader
from arm_backend.transcode_container_spec import stop_task_containers
from arm_backend.transcode_dispatcher import TranscodeDispatcher, _load_queued_task
from arm_backend.ws import WSHub
from arm_backend.constants import CONFIG_SINGLETON_ID
from arm_common import Config, GpuVendor, TranscodePool, TranscodeTask, TranscodeTaskStatus
from tests._fakes import FakeSession
from tests._staged_sources import staged_by_default
from tests.test_transcode_dispatcher import _app_with_one_task, _db_factory, _settings
from tests.test_transcode_dispatcher_gpu import _build_db

_STALE = 90  # ARM_TRANSCODE_STALE_THRESHOLD_SECONDS in `_settings`


@pytest.fixture(autouse=True)
def _staged_sources(monkeypatch: pytest.MonkeyPatch) -> None:
    staged_by_default(monkeypatch)


@pytest.fixture(autouse=True)
def _log_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    # A swept spawn's output is saved to the task's log file.
    monkeypatch.setattr(log_reader, "LOG_DIR", tmp_path)


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def _dispatcher(db: Any, docker: MagicMock, **settings: Any) -> tuple[TranscodeDispatcher, _Clock]:
    disp = TranscodeDispatcher(_settings(**settings), _db_factory(db), docker, WSHub())
    clock = _Clock()
    disp._clock = clock
    return disp, clock


def _cpu_db(*task_ids: str) -> Any:
    db = _app_with_one_task(TranscodeTaskStatus.QUEUED)
    db.rows["transcode_tasks"][0].created_at = datetime.now(UTC)
    for n, task_id in enumerate(task_ids):
        db.rows["transcode_tasks"].append(
            TranscodeTask(
                id=task_id,
                session_application_id="sap_x",
                source_track_id=f"trk_{n + 2}",
                status=TranscodeTaskStatus.QUEUED,
                attempts=0,
                progress_pct=0,
                output_path=f"Iron Man (2008)/extra {n}.mkv",
                created_at=datetime.now(UTC),
            )
        )
    return db


def _nvenc_db() -> Any:
    return _build_db(encoder="any_h265", gpus=[(GpuVendor.NVENC, ["h265"], None)])


def _restart_db() -> Any:
    """txt_1 spawned on the device before a restart, not yet claimed."""
    db = _nvenc_db()
    task = db.rows["transcode_tasks"][0]
    task.gpu_id, task.pool = "gpu_0", TranscodePool.GPU
    return db


def _limits(db: Any, *, total: int, cpu: int) -> None:
    db.rows["config"] = [Config(id=CONFIG_SINGLETON_ID, max_parallel_transcodes=total, max_parallel_cpu_transcodes=cpu)]


def _held(db: Any) -> tuple[str | None, TranscodePool | None]:
    """The device and pool txt_1 holds."""
    task = db.rows["transcode_tasks"][0]
    return task.gpu_id, task.pool


_ON_GPU = ("gpu_0", TranscodePool.GPU)
_NOTHING = (None, None)


def _spawned_ids(docker: MagicMock) -> list[str]:
    return [c.kwargs["labels"]["arm.task_id"] for c in docker.containers.run.call_args_list]


# --- #642: a spawned, unclaimed task is not spawned again ----------------------------


async def test_unclaimed_cpu_task_is_not_spawned_again_on_the_next_pass() -> None:
    db = _cpu_db()
    docker = MagicMock()
    disp, _ = _dispatcher(db, docker)

    assert await disp.spawn_pending(db) == 1
    assert await disp.spawn_pending(db) == 0

    assert _spawned_ids(docker) == ["txt_1"]


async def test_unclaimed_spawn_takes_an_encode_slot() -> None:
    db = _cpu_db("txt_2")
    _limits(db, total=1, cpu=8)
    docker = MagicMock()
    disp, _ = _dispatcher(db, docker)

    await disp.spawn_pending(db)
    await disp.spawn_pending(db)

    # txt_1 is still starting: the one slot is taken, txt_2 waits.
    assert _spawned_ids(docker) == ["txt_1"]


async def test_claimed_task_leaves_the_watch_and_frees_no_extra_slot() -> None:
    db = _cpu_db("txt_2")
    _limits(db, total=2, cpu=8)
    docker = MagicMock()
    disp, _ = _dispatcher(db, docker)

    await disp.spawn_pending(db)  # txt_1 and txt_2 both spawn
    assert _spawned_ids(docker) == ["txt_1", "txt_2"]
    db.rows["transcode_tasks"][0].status = TranscodeTaskStatus.IN_PROGRESS  # txt_1 claims
    db.rows["transcode_tasks"].append(
        TranscodeTask(
            id="txt_3",
            session_application_id="sap_x",
            source_track_id="trk_9",
            status=TranscodeTaskStatus.QUEUED,
            attempts=0,
            progress_pct=0,
            output_path="Iron Man (2008)/extra 9.mkv",
            created_at=datetime.now(UTC),
        )
    )

    await disp.spawn_pending(db)

    # txt_1 counts once (in progress), txt_2 still holds its slot: no room for txt_3.
    assert _spawned_ids(docker) == ["txt_1", "txt_2"]
    db.rows["transcode_tasks"][1].status = TranscodeTaskStatus.IN_PROGRESS  # txt_2 claims
    db.rows["transcode_tasks"][0].status = TranscodeTaskStatus.DONE  # txt_1 finishes
    await disp.spawn_pending(db)
    assert _spawned_ids(docker) == ["txt_1", "txt_2", "txt_3"]


# --- #251: a spawn that never claims is recovered --------------------------------


async def test_spawn_unclaimed_past_the_threshold_is_stopped_released_and_respawned() -> None:
    db = _nvenc_db()
    docker = MagicMock()
    survivor = MagicMock()
    docker.containers.list.return_value = [survivor]
    survivor.logs.return_value = b""
    disp, clock = _dispatcher(db, docker)

    await disp.spawn_pending(db)
    assert _held(db) == _ON_GPU

    clock.now += _STALE + 1
    assert await disp.sweep_unclaimed_spawns(db) == 1

    assert _held(db) == _NOTHING
    docker.containers.list.assert_called_once_with(
        all=True, ignore_removed=True, filters={"label": "arm.task_id=txt_1"}
    )
    survivor.stop.assert_called_once()
    survivor.remove.assert_called_once()
    task = db.rows["transcode_tasks"][0]
    assert (task.status, task.attempts) == (TranscodeTaskStatus.QUEUED, 1)
    assert disp.last_spawn_error is not None and "never claimed" in disp.last_spawn_error

    # The freed GPU goes to a fresh spawn of the same task.
    await disp.spawn_pending(db)
    assert _spawned_ids(docker) == ["txt_1", "txt_1"]
    assert _held(db) == _ON_GPU


async def test_spawn_within_the_threshold_is_left_alone() -> None:
    db = _nvenc_db()
    docker = MagicMock()
    disp, clock = _dispatcher(db, docker)

    await disp.spawn_pending(db)
    clock.now += _STALE - 1

    assert await disp.sweep_unclaimed_spawns(db) == 0
    assert _held(db) == _ON_GPU
    docker.containers.list.assert_not_called()


async def test_claimed_spawn_is_never_swept() -> None:
    db = _nvenc_db()
    docker = MagicMock()
    disp, clock = _dispatcher(db, docker)

    await disp.spawn_pending(db)
    db.rows["transcode_tasks"][0].status = TranscodeTaskStatus.IN_PROGRESS
    clock.now += _STALE + 1

    assert await disp.sweep_unclaimed_spawns(db) == 0
    assert _held(db) == _ON_GPU
    docker.containers.list.assert_not_called()


async def test_unclaimed_spawn_on_its_last_attempt_fails_the_task() -> None:
    db = _nvenc_db()
    db.rows["transcode_tasks"][0].attempts = 2  # ARM_TRANSCODE_MAX_ATTEMPTS = 3
    docker = MagicMock()
    docker.containers.list.return_value = []
    disp, clock = _dispatcher(db, docker)

    await disp.spawn_pending(db)
    clock.now += _STALE + 1
    await disp.sweep_unclaimed_spawns(db)

    task = db.rows["transcode_tasks"][0]
    assert task.status == TranscodeTaskStatus.FAILED
    assert task.last_error is not None and "never claimed" in task.last_error
    assert _held(db) == _NOTHING


async def test_a_failed_container_stop_still_releases_the_gpu() -> None:
    db = _nvenc_db()
    docker = MagicMock()
    docker.containers.list.side_effect = RuntimeError("docker host unreachable")
    disp, clock = _dispatcher(db, docker)

    await disp.spawn_pending(db)
    clock.now += _STALE + 1
    await disp.sweep_unclaimed_spawns(db)

    assert _held(db) == _NOTHING


# --- backend restart -----------------------------------------------------------


async def test_queued_gpu_claim_left_by_a_restart_is_recovered() -> None:
    """The dispatcher's memory starts empty after a restart; a queued task
    still holding a GPU is picked up at startup and swept after the threshold
    like any other unclaimed spawn, instead of holding the GPU for good."""
    db = _restart_db()
    docker = MagicMock()
    docker.containers.list.return_value = []
    disp, clock = _dispatcher(db, docker)

    await disp.watch_restart_claims(db)
    assert await disp.spawn_pending(db) == 0  # still awaiting its claim: not spawned twice
    assert await disp.sweep_unclaimed_spawns(db) == 0
    clock.now += _STALE + 1
    assert await disp.sweep_unclaimed_spawns(db) == 1

    assert _held(db) == _NOTHING
    assert db.rows["transcode_tasks"][0].attempts == 1


async def test_restart_ignores_a_gpu_claimed_by_a_task_already_running() -> None:
    """An in-progress claimant has a live heartbeat; the stale-claim sweep owns it."""
    db = _restart_db()
    db.rows["transcode_tasks"][0].status = TranscodeTaskStatus.IN_PROGRESS
    disp, clock = _dispatcher(db, MagicMock())

    await disp.watch_restart_claims(db)
    clock.now += _STALE + 1

    assert await disp.sweep_unclaimed_spawns(db) == 0
    assert _held(db) == _ON_GPU


async def test_run_picks_up_restart_claims_before_its_first_tick() -> None:
    db = _restart_db()
    disp, _ = _dispatcher(db, MagicMock())
    ticks: list[set[str]] = []

    async def _first_tick() -> None:
        ticks.append(set(disp._awaiting_claim))
        disp.stop()

    disp._tick = _first_tick  # type: ignore[method-assign]
    await asyncio.wait_for(disp.run(), timeout=2.0)

    assert ticks == [{"txt_1"}]


async def test_run_starts_even_when_the_restart_check_fails(monkeypatch: Any) -> None:
    disp, _ = _dispatcher(FakeSession(), MagicMock())
    ticked: list[bool] = []

    async def _boom(_db: Any) -> None:
        raise RuntimeError("db down")

    async def _tick() -> None:
        ticked.append(True)
        disp.stop()

    monkeypatch.setattr(disp, "watch_restart_claims", _boom)
    disp._tick = _tick  # type: ignore[method-assign]
    await asyncio.wait_for(disp.run(), timeout=2.0)

    assert ticked == [True]


async def test_a_failing_recovery_is_logged_and_does_not_abort_the_tick(monkeypatch: Any) -> None:
    import arm_backend.transcode_dispatcher as dispatcher_mod

    db = _nvenc_db()
    docker = MagicMock()
    docker.containers.list.return_value = []
    disp, clock = _dispatcher(db, docker)
    await disp.spawn_pending(db)
    clock.now += _STALE + 1

    async def _boom(_db: Any, _task_id: str) -> None:
        raise RuntimeError("release failed")

    monkeypatch.setattr(dispatcher_mod, "release_gpu_for_task", _boom)

    assert await disp.sweep_unclaimed_spawns(db) == 1
    # Still tracked: the next tick's sweep retries the recovery.
    assert set(disp._awaiting_claim) == {"txt_1"}


async def test_a_recovery_that_failed_once_is_retried_until_the_gpu_is_freed(monkeypatch: Any) -> None:
    """A failed recovery rolls back its GPU release; the spawn pass cannot
    respawn a task still holding its slot, so only the sweep can free it."""
    import arm_backend.transcode_dispatcher as dispatcher_mod

    db = _nvenc_db()
    docker = MagicMock()
    docker.containers.list.return_value = []
    disp, clock = _dispatcher(db, docker)
    await disp.spawn_pending(db)
    real_release = dispatcher_mod.release_gpu_for_task
    releases: list[str] = []

    async def _fails_once(session: Any, task_id: str) -> None:
        releases.append(task_id)
        if len(releases) == 1:
            raise RuntimeError("release failed")
        await real_release(session, task_id)

    monkeypatch.setattr(dispatcher_mod, "release_gpu_for_task", _fails_once)
    clock.now += _STALE + 1
    await disp.sweep_unclaimed_spawns(db)
    for _ in range(20):
        clock.now += _STALE + 1
        await disp.sweep_unclaimed_spawns(db)
        await disp.spawn_pending(db)

    assert _held(db) == _NOTHING
    task = db.rows["transcode_tasks"][0]
    assert (task.status, task.attempts) == (TranscodeTaskStatus.FAILED, 3)  # ARM_TRANSCODE_MAX_ATTEMPTS
    assert _spawned_ids(docker) == ["txt_1"] * 3
    assert disp._awaiting_claim == {}


async def test_recovery_skips_a_task_claimed_since_the_check() -> None:
    db = _nvenc_db()
    docker = MagicMock()
    disp, _ = _dispatcher(db, docker)
    await disp.spawn_pending(db)
    db.rows["transcode_tasks"][0].status = TranscodeTaskStatus.IN_PROGRESS

    await disp._recover_unclaimed_spawn(db, "txt_1", _STALE)

    assert _held(db) == _ON_GPU
    assert db.rows["transcode_tasks"][0].attempts == 0
    docker.containers.list.assert_not_called()


@pytest.mark.parametrize("attempts_before", [0, 2])  # a middle attempt, and the last one
async def test_a_claim_landing_while_the_container_stops_is_kept(attempts_before: int) -> None:
    """The stop can take seconds; a /claim that commits meanwhile owns the task.
    Recovery neither requeues nor fails it, keeps the claim's attempt count and
    leaves its GPU claimed."""
    db = _nvenc_db()
    task = db.rows["transcode_tasks"][0]
    task.attempts = attempts_before
    docker = MagicMock()

    def _claim_commits_during_the_stop(**_: Any) -> list[MagicMock]:
        task.status = TranscodeTaskStatus.IN_PROGRESS
        task.claimed_by = "arm-transcode-x"
        task.attempts = attempts_before + 1
        return [MagicMock()]

    docker.containers.list.side_effect = _claim_commits_during_the_stop
    disp, clock = _dispatcher(db, docker)
    await disp.spawn_pending(db)
    clock.now += _STALE + 1
    locks_before = db.locked.count("transcode_tasks")

    await disp.sweep_unclaimed_spawns(db)

    # Re-read under its row lock, then the lock is dropped right away.
    assert db.locked.count("transcode_tasks") == locks_before + 1
    assert db.call_log[-1] == "rollback"
    assert (task.status, task.attempts, task.last_error) == (
        TranscodeTaskStatus.IN_PROGRESS,
        attempts_before + 1,
        None,
    )
    assert _held(db) == _ON_GPU


async def test_each_tick_recovers_unclaimed_spawns() -> None:
    db = _nvenc_db()
    docker = MagicMock()
    docker.containers.list.return_value = []
    disp, clock = _dispatcher(db, docker)
    await disp.spawn_pending(db)
    clock.now += _STALE + 1

    await disp._tick()

    docker.containers.list.assert_any_call(all=True, ignore_removed=True, filters={"label": "arm.task_id=txt_1"})
    assert db.rows["transcode_tasks"][0].attempts == 1


def test_stopping_containers_without_a_docker_client_is_a_no_op() -> None:
    disp = TranscodeDispatcher(_settings(), _db_factory(FakeSession()), None, WSHub())

    disp._stop_and_save_task_containers("txt_1")


def test_stopping_labelled_containers_stops_each_and_returns_their_ids() -> None:
    docker = MagicMock()
    first, second = MagicMock(id="c1"), MagicMock(id="c2")
    docker.containers.list.return_value = [first, second]

    assert stop_task_containers(docker, "txt_1") == ["c1", "c2"]

    docker.containers.list.assert_called_once_with(filters={"label": "arm.task_id=txt_1"})
    first.stop.assert_called_once_with(timeout=5)
    second.stop.assert_called_once_with(timeout=5)


def test_stopping_labelled_containers_raises_what_docker_raises() -> None:
    docker = MagicMock()
    docker.containers.list.side_effect = RuntimeError("docker host unreachable")

    with pytest.raises(RuntimeError, match="unreachable"):
        stop_task_containers(docker, "txt_1")


# --- _load_queued_task -----------------------------------------------------------


@pytest.mark.parametrize(("lock", "locks"), [(False, 0), (True, 1)])
async def test_loading_a_queued_task_returns_it_locked_only_when_asked(lock: bool, locks: int) -> None:
    db = _cpu_db()

    task = await _load_queued_task(db, "txt_1", lock=lock)

    assert task is db.rows["transcode_tasks"][0]
    assert db.locked.count("transcode_tasks") == locks


@pytest.mark.parametrize("status", [TranscodeTaskStatus.IN_PROGRESS, TranscodeTaskStatus.DONE])
async def test_loading_a_task_that_left_queued_returns_none(status: TranscodeTaskStatus) -> None:
    db = _cpu_db()
    db.rows["transcode_tasks"][0].status = status

    assert await _load_queued_task(db, "txt_1", lock=True) is None


async def test_loading_a_missing_task_returns_none() -> None:
    assert await _load_queued_task(_cpu_db(), "txt_missing", lock=False) is None
