"""A stale claim whose transcoder container is still running (#282, #831).

A missed heartbeat only means the backend did not hear from the transcoder: a
backend stall or a network blip outlasting the stale threshold leaves the
container encoding. The stale sweep keeps such a task's claim for one more
threshold, counted from when this backend first saw the container alive and
silent, and stops the container only if it stays silent that long. A respawn
that still meets a leftover container of the same task (docker's 409 on the
container name) removes it and retries on a later pass without spending an
attempt.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import MagicMock

import pytest
from docker.errors import APIError  # type: ignore[import-untyped]

from arm_backend.transcode_dispatcher import TranscodeDispatcher
from arm_backend.ws import WSHub
from arm_common import TranscodePool, TranscodeTask, TranscodeTaskStatus
from tests.test_transcode_dispatcher import _db_factory, _settings
from tests.test_transcode_unclaimed_spawns import _NOTHING, _ON_GPU, _STALE, _dispatcher, _held, _nvenc_db
from tests._staged_sources import staged_by_default

_LABEL_FILTER = {"filters": {"label": "arm.task_id=txt_1"}}
_STOPPED = "its transcoder stayed silent and was stopped"
_GONE = "its transcoder stopped responding and its container was gone"


@pytest.fixture(autouse=True)
def _staged_sources(monkeypatch: pytest.MonkeyPatch) -> None:
    # An encode waits for its source's staged copy; these spawns are about the container name.
    staged_by_default(monkeypatch)


def _running_db() -> Any:
    """txt_1 running on gpu_0, its last heartbeat older than the stale threshold."""
    db = _nvenc_db()
    task = db.rows["transcode_tasks"][0]
    task.status = TranscodeTaskStatus.IN_PROGRESS
    task.attempts = 1
    task.claimed_by = "arm-transcode-000000txt_1"
    task.claim_heartbeat_at = datetime.now(UTC) - timedelta(seconds=_STALE + 10)
    task.gpu_id, task.pool = "gpu_0", TranscodePool.GPU
    return db


def _task(db: Any) -> TranscodeTask:
    task: TranscodeTask = db.rows["transcode_tasks"][0]
    return task


def _docker_with(*containers: MagicMock) -> MagicMock:
    docker = MagicMock()
    docker.containers.list.return_value = list(containers)
    return docker


# --- the stale sweep ---------------------------------------------------------------


async def test_a_stale_task_whose_container_runs_keeps_its_claim() -> None:
    db = _running_db()
    survivor = MagicMock()
    docker = _docker_with(survivor)
    disp, _ = _dispatcher(db, docker)

    assert await disp.sweeps.sweep_stale_claims(db) == 0

    task = _task(db)
    assert (task.status, task.claimed_by, task.attempts, task.last_error) == (
        TranscodeTaskStatus.IN_PROGRESS,
        "arm-transcode-000000txt_1",
        1,
        None,
    )
    assert _held(db) == _ON_GPU
    docker.containers.list.assert_called_once_with(**_LABEL_FILTER)
    survivor.stop.assert_not_called()


async def test_a_container_silent_for_another_threshold_is_stopped_and_its_task_requeued() -> None:
    db = _running_db()
    survivor = MagicMock()
    docker = _docker_with(survivor)
    disp, clock = _dispatcher(db, docker)
    await disp.sweeps.sweep_stale_claims(db)
    clock.now += _STALE / 2
    assert await disp.sweeps.sweep_stale_claims(db) == 0
    survivor.stop.assert_not_called()

    clock.now += _STALE
    assert await disp.sweeps.sweep_stale_claims(db) == 1

    survivor.stop.assert_called_once_with(timeout=5)
    task = _task(db)
    assert (task.status, task.claimed_by, task.attempts, task.last_error) == (
        TranscodeTaskStatus.QUEUED,
        None,
        1,
        _STOPPED,
    )
    assert _held(db) == _NOTHING


async def test_a_heartbeat_starts_the_grace_over() -> None:
    db = _running_db()
    survivor = MagicMock()
    disp, clock = _dispatcher(db, _docker_with(survivor))
    await disp.sweeps.sweep_stale_claims(db)
    clock.now += _STALE / 2
    _task(db).claim_heartbeat_at = datetime.now(UTC)
    assert await disp.sweeps.sweep_stale_claims(db) == 0

    # Silent again: the grace counts from now, not from the first sighting.
    _task(db).claim_heartbeat_at = datetime.now(UTC) - timedelta(seconds=_STALE + 10)
    clock.now += _STALE / 2 + 1
    assert await disp.sweeps.sweep_stale_claims(db) == 0

    survivor.stop.assert_not_called()
    assert _task(db).status == TranscodeTaskStatus.IN_PROGRESS


async def test_a_stale_task_with_no_container_is_requeued_at_once() -> None:
    db = _running_db()
    docker = _docker_with()
    disp, _ = _dispatcher(db, docker)

    assert await disp.sweeps.sweep_stale_claims(db) == 1

    docker.containers.list.assert_called_once_with(**_LABEL_FILTER)
    assert (_task(db).status, _held(db), _task(db).last_error) == (TranscodeTaskStatus.QUEUED, _NOTHING, _GONE)


async def test_a_stale_task_is_requeued_without_a_docker_client() -> None:
    db = _running_db()
    disp = TranscodeDispatcher(_settings(), _db_factory(db), None, WSHub())

    assert await disp.sweeps.sweep_stale_claims(db) == 1

    assert (_task(db).status, _task(db).last_error) == (
        TranscodeTaskStatus.QUEUED,
        "its transcoder stopped responding",
    )


async def test_an_unanswered_container_check_keeps_the_claim_until_the_grace_ends() -> None:
    """A docker host that cannot be asked might still be running the encode: wait out the grace, then
    requeue (the stop is best effort and fails the same way)."""
    db = _running_db()
    docker = MagicMock()
    docker.containers.list.side_effect = RuntimeError("docker host unreachable")
    disp, clock = _dispatcher(db, docker)

    assert await disp.sweeps.sweep_stale_claims(db) == 0
    assert _task(db).status == TranscodeTaskStatus.IN_PROGRESS

    clock.now += _STALE + 1
    assert await disp.sweeps.sweep_stale_claims(db) == 1
    assert (_task(db).status, _held(db), _task(db).last_error) == (TranscodeTaskStatus.QUEUED, _NOTHING, _STOPPED)


async def test_a_later_stale_reset_replaces_the_earlier_reason() -> None:
    db = _running_db()
    docker = _docker_with()
    disp, _ = _dispatcher(db, docker)
    _task(db).last_error = _STOPPED

    assert await disp.sweeps.sweep_stale_claims(db) == 1

    assert _task(db).last_error == _GONE


async def test_a_stale_task_out_of_attempts_fails_with_the_retry_limit_error() -> None:
    db = _running_db()
    _task(db).attempts = 3
    disp, _ = _dispatcher(db, _docker_with())

    assert await disp.sweeps.sweep_stale_claims(db) == 1

    task = _task(db)
    assert (task.status, task.last_error) == (
        TranscodeTaskStatus.FAILED,
        "exceeded retry limit after stale claim (attempts=3)",
    )


async def test_a_silent_container_that_speaks_up_before_the_row_lock_is_not_stopped() -> None:
    # The grace ended, but a heartbeat lands while the container is checked: the locked re-read no longer finds a
    # stale claim, so the container keeps running and the task keeps its claim.
    db = _running_db()
    survivor = MagicMock()
    docker = MagicMock()
    passes = {"n": 0}

    def _list(**_: Any) -> list[MagicMock]:
        passes["n"] += 1
        if passes["n"] == 2:
            _task(db).claim_heartbeat_at = datetime.now(UTC)
        return [survivor]

    docker.containers.list.side_effect = _list
    disp, clock = _dispatcher(db, docker)
    await disp.sweeps.sweep_stale_claims(db)
    clock.now += _STALE + 1

    assert await disp.sweeps.sweep_stale_claims(db) == 0

    survivor.stop.assert_not_called()
    assert (_task(db).status, _task(db).claimed_by) == (TranscodeTaskStatus.IN_PROGRESS, "arm-transcode-000000txt_1")


async def test_a_task_that_heartbeats_while_its_container_is_checked_is_left_alone() -> None:
    db = _running_db()
    docker = MagicMock()

    def _heartbeat_during_the_check(**_: Any) -> list[MagicMock]:
        _task(db).claim_heartbeat_at = datetime.now(UTC)
        return []

    docker.containers.list.side_effect = _heartbeat_during_the_check
    disp, _ = _dispatcher(db, docker)

    assert await disp.sweeps.sweep_stale_claims(db) == 0

    assert (_task(db).status, _held(db)) == (TranscodeTaskStatus.IN_PROGRESS, _ON_GPU)


# --- a respawn meeting a leftover container ------------------------------------------


def _name_conflict() -> APIError:
    return APIError(
        'Conflict ("The container name "/arm-transcode-000000txt_1" is already in use")',
        response=MagicMock(status_code=409),
    )


async def test_a_name_conflict_on_spawn_removes_the_leftover_and_spends_no_attempt() -> None:
    db = _nvenc_db()
    docker = MagicMock()
    docker.containers.run.side_effect = _name_conflict()
    leftover = MagicMock()
    docker.containers.get.return_value = leftover
    disp, _ = _dispatcher(db, docker)

    for _ in range(5):
        assert await disp.spawn_pending(db) == 0

    task = _task(db)
    assert (task.status, task.attempts, task.last_error) == (TranscodeTaskStatus.QUEUED, 0, None)
    assert _held(db) == _NOTHING
    name = docker.containers.run.call_args.kwargs["name"]
    docker.containers.get.assert_called_with(name)
    leftover.remove.assert_called_with(force=True)

    docker.containers.run.side_effect = None
    assert await disp.spawn_pending(db) == 1
    assert _held(db) == _ON_GPU


async def test_a_leftover_that_cannot_be_removed_leaves_the_task_queued() -> None:
    db = _nvenc_db()
    docker = MagicMock()
    docker.containers.run.side_effect = _name_conflict()
    docker.containers.get.side_effect = RuntimeError("docker host unreachable")
    disp, _ = _dispatcher(db, docker)

    assert await disp.spawn_pending(db) == 0

    task = _task(db)
    assert (task.status, task.attempts) == (TranscodeTaskStatus.QUEUED, 0)
    assert _held(db) == _NOTHING


async def test_another_docker_error_on_spawn_still_spends_an_attempt() -> None:
    db = _nvenc_db()
    docker = MagicMock()
    docker.containers.run.side_effect = APIError("bad mount", response=MagicMock(status_code=400))
    disp, _ = _dispatcher(db, docker)

    await disp.spawn_pending(db)

    assert _task(db).attempts == 1
    docker.containers.get.assert_not_called()
