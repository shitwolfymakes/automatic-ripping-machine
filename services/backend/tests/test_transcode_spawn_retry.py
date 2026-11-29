"""A transcoder spawn must not strand a container or misreport its failure.

A leftover container of the same task (a crashed backend, a start error) used
to make the next spawn collide with its own container name (409) and burn the
task's attempts with a misleading "failed before spawn".
"""

from __future__ import annotations

from unittest.mock import MagicMock

import docker.errors
import pytest

from arm_backend import transcode_dispatcher as tdmod
from arm_common import TranscodeTaskStatus
from tests._staged_sources import staged_by_default
from tests.test_transcode_dispatcher_full import _disp
from tests.test_transcode_dispatcher_probe import _one_encode_task_db

_NAME = "arm-transcode-" + "txt_1"[-12:]
_TLS_LOG = (
    b"starting\n"
    b"ws connection error: [SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: "
    b"unable to get local issuer certificate\n"
) * 2


@pytest.fixture(autouse=True)
def _staged_sources(monkeypatch: pytest.MonkeyPatch) -> None:
    staged_by_default(monkeypatch)


def _api_error(status: int, message: str) -> docker.errors.APIError:
    response = MagicMock()
    response.status_code = status
    return docker.errors.APIError(message, response=response, explanation=message)


def _leftover(task_id: str = "txt_1", logs: bytes = b"") -> MagicMock:
    container = MagicMock()
    container.labels = {tdmod._DOCKER_LABEL_KEY: task_id}
    container.logs.return_value = logs
    return container


def _in_use() -> docker.errors.APIError:
    return _api_error(409, f'Conflict. The container name "/{_NAME}" is already in use by container "abc"')


async def test_an_unclaimed_spawn_on_its_last_attempt_fails_with_its_container_errors(caplog) -> None:
    db = _one_encode_task_db(attempts=2)
    d = _disp(db, MAX_PARALLEL_TRANSCODES=2, ARM_TRANSCODE_MAX_ATTEMPTS=3)
    now = 1000.0
    d._clock = lambda: now
    d._docker.containers.run.return_value = MagicMock()
    await d.spawn_pending(db)
    d._docker.containers.list.return_value = [_leftover(logs=_TLS_LOG)]
    now += d._settings.ARM_TRANSCODE_STALE_THRESHOLD_SECONDS + 1

    with caplog.at_level("DEBUG", logger="arm_backend.transcode_dispatcher"):
        await d.sweep_unclaimed_spawns(db)

    task = db.rows["transcode_tasks"][0]
    assert task.status == TranscodeTaskStatus.FAILED
    assert task.last_error is not None
    assert task.last_error.startswith("transcoder never claimed the task within")
    assert "CERTIFICATE_VERIFY_FAILED" in task.last_error
    assert task.last_error.endswith("(attempts=3)")
    assert d.last_spawn_error is not None and "CERTIFICATE_VERIFY_FAILED" in d.last_spawn_error
    assert "before spawn" not in caplog.text


async def test_an_unreadable_log_still_stops_the_unclaimed_container() -> None:
    db = _one_encode_task_db()
    d = _disp(db, MAX_PARALLEL_TRANSCODES=2)
    now = 1000.0
    d._clock = lambda: now
    d._docker.containers.run.return_value = MagicMock()
    await d.spawn_pending(db)
    container = _leftover()
    container.logs.side_effect = RuntimeError("log driver gone")
    d._docker.containers.list.return_value = [container]
    now += d._settings.ARM_TRANSCODE_STALE_THRESHOLD_SECONDS + 1

    assert await d.sweep_unclaimed_spawns(db) == 1

    container.stop.assert_called_once()
    assert d.last_spawn_error is not None and "last errors" not in d.last_spawn_error
    assert db.rows["transcode_tasks"][0].attempts == 1


async def test_a_name_conflict_with_our_own_leftover_is_removed_and_recreated() -> None:
    db = _one_encode_task_db()
    d = _disp(db, MAX_PARALLEL_TRANSCODES=2)
    fresh = MagicMock()
    d._docker.containers.run.side_effect = [_in_use(), fresh]
    leftover = _leftover()
    d._docker.containers.get.return_value = leftover

    assert await d.spawn_pending(db) == 1

    leftover.remove.assert_called_once_with(force=True)
    assert d._docker.containers.run.call_count == 2
    assert db.rows["transcode_tasks"][0].attempts == 0


async def test_a_name_conflict_with_someone_elses_container_is_not_removed() -> None:
    db = _one_encode_task_db()
    d = _disp(db, MAX_PARALLEL_TRANSCODES=2)
    d._docker.containers.run.side_effect = _in_use()
    stranger = _leftover(task_id="txt_other")
    d._docker.containers.get.return_value = stranger

    assert await d.spawn_pending(db) == 0

    stranger.remove.assert_not_called()
    assert db.rows["transcode_tasks"][0].attempts == 1


async def test_a_start_error_removes_the_created_container() -> None:
    db = _one_encode_task_db()
    d = _disp(db, MAX_PARALLEL_TRANSCODES=2)
    d._docker.containers.run.side_effect = _api_error(500, "OCI runtime create failed")
    created = _leftover()
    d._docker.containers.get.return_value = created

    assert await d.spawn_pending(db) == 0

    created.remove.assert_called_once_with(force=True)
    assert db.rows["transcode_tasks"][0].attempts == 1
