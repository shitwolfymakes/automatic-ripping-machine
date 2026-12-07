"""A transcode container's own output, kept for the transcoders that never ship a log (#895).

A transcoder ships its log only after it claims its task. One that never claims
leaves its records only in the container's output, so task containers are kept
after they exit: the unclaimed-spawn sweep saves that output to the task's log
file before removing the container, and every other exited container is
removed by the reaper.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from docker.errors import NotFound  # type: ignore[import-untyped]

from arm_backend import log_reader
from arm_backend.transcode_container_output import output_records, save_container_output, task_log_path
from tests.test_transcode_unclaimed_spawns import _STALE, _dispatcher, _nvenc_db, _spawned_ids

_SERVICE = "arm-transcode-x"


@pytest.fixture(autouse=True)
def _log_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    monkeypatch.setattr(log_reader, "LOG_DIR", tmp_path)
    return tmp_path


def _records(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def _container(output: bytes, task_id: str = "txt_1", status: str = "exited") -> MagicMock:
    c = MagicMock()
    c.status = status
    c.labels = {"arm.task_id": task_id}
    c.logs.return_value = output
    return c


# --- output_records ----------------------------------------------------------------


def test_a_json_record_is_kept_as_written() -> None:
    record = (
        '{"ts": "2026-12-06T22:27:20+00:00", "level": "error", "service": "arm-transcode-x", "msg": "claim refused"}'
    )

    assert output_records(f"2026-12-06T22:27:20.475757123Z {record}\n".encode(), _SERVICE) == [record]


def test_a_plain_line_becomes_a_record_stamped_with_docker_s_time() -> None:
    raw = b"2026-12-06T22:27:20.475757123Z [entrypoint] waiting for /staging\n"

    (line,) = output_records(raw, _SERVICE)
    record = json.loads(line)

    assert record["msg"] == "[entrypoint] waiting for /staging"
    assert record["ts"] == "2026-12-06T22:27:20.475757+00:00"
    assert (record["service"], record["level"], record["logger"]) == (_SERVICE, "info", "container-output")
    assert record["job_id"] is None


def test_a_json_value_that_is_not_an_object_is_wrapped() -> None:
    (line,) = output_records(b'2026-12-06T22:27:20Z ["not", "a", "record"]\n', _SERVICE)

    assert json.loads(line)["msg"] == '["not", "a", "record"]'


def test_a_line_without_a_timestamp_keeps_all_its_text() -> None:
    (line,) = output_records(b"Traceback (most recent call last):\n", _SERVICE)
    record = json.loads(line)

    assert record["msg"] == "Traceback (most recent call last):"
    assert record["ts"]  # stamped now


def test_a_carriage_return_does_not_split_a_line() -> None:
    (line,) = output_records(b"2026-12-06T22:27:20Z 10%\r20%\n", _SERVICE)

    assert json.loads(line)["msg"] == "10%\r20%"


def test_blank_lines_are_dropped_and_bad_utf8_is_replaced() -> None:
    raw = b"2026-12-06T22:27:20Z \n\n2026-12-06T22:27:21Z caf\xe9\n"

    (line,) = output_records(raw, _SERVICE)

    assert json.loads(line)["msg"] == "caf�"


# --- save_container_output ----------------------------------------------------------


def test_the_output_follows_a_note_in_the_task_s_log_file(_log_dir: Path) -> None:
    container = _container(b"2026-12-06T22:27:20Z could not reach https://arm:8443\n")

    assert save_container_output(container, "txt_01ABCDEFGH0000000TASK1") == 1

    path = _log_dir / "arm-transcode-0000000TASK1.log"
    assert task_log_path("txt_01ABCDEFGH0000000TASK1") == path
    note, line = _records(path)
    assert note["service"] == line["service"] == "arm-transcode-0000000TASK1"
    assert note["level"] == "warning" and "had not claimed its task" in note["msg"]
    assert line["msg"] == "could not reach https://arm:8443"
    container.logs.assert_called_once_with(stdout=True, stderr=True, timestamps=True, tail=5000)


def test_a_container_with_no_output_still_leaves_the_note(_log_dir: Path) -> None:
    save_container_output(_container(b""), "txt_1")

    (note,) = _records(_log_dir / "arm-transcode-txt_1.log")
    assert "no output" in note["msg"]


# --- the dispatcher -----------------------------------------------------------------


async def test_an_unclaimed_spawn_s_output_is_saved_before_its_container_is_removed(_log_dir: Path) -> None:
    db = _nvenc_db()
    docker = MagicMock()
    container = _container(b"2026-12-06T22:27:20Z ssl: certificate verify failed\n", status="running")
    calls: list[str] = []
    container.stop.side_effect = lambda **_: calls.append("stop")
    container.logs.side_effect = lambda **_: (
        calls.append("logs") or b"2026-12-06T22:27:20Z ssl: certificate verify failed\n"
    )
    container.remove.side_effect = lambda **_: calls.append("remove")
    docker.containers.list.return_value = [container]
    disp, clock = _dispatcher(db, docker)

    await disp.spawn_pending(db)
    clock.now += _STALE + 1
    assert await disp.sweep_unclaimed_spawns(db) == 1

    docker.containers.list.assert_called_once_with(
        all=True, ignore_removed=True, filters={"label": "arm.task_id=txt_1"}
    )
    assert calls == ["stop", "logs", "remove"]
    assert _records(_log_dir / "arm-transcode-txt_1.log")[-1]["msg"] == "ssl: certificate verify failed"
    assert "arm-transcode-txt_1.log" in (disp.last_spawn_error or "")


async def test_a_container_that_cannot_be_saved_does_not_stop_the_others(_log_dir: Path) -> None:
    db = _nvenc_db()
    docker = MagicMock()
    broken = _container(b"")
    broken.logs.side_effect = RuntimeError("container gone")
    fine = _container(b"2026-12-06T22:27:20Z second\n")
    docker.containers.list.return_value = [broken, fine]
    disp, clock = _dispatcher(db, docker)

    await disp.spawn_pending(db)
    clock.now += _STALE + 1
    await disp.sweep_unclaimed_spawns(db)

    broken.remove.assert_not_called()  # left for the reaper
    fine.remove.assert_called_once()
    assert _records(_log_dir / "arm-transcode-txt_1.log")[-1]["msg"] == "second"
    assert db.rows["gpus"][0].claimed_by_task_id is None


async def test_task_containers_are_kept_after_they_exit() -> None:
    db = _nvenc_db()
    docker = MagicMock()
    docker.containers.get.side_effect = NotFound("no such container")
    disp, _ = _dispatcher(db, docker)

    await disp.spawn_pending(db)

    assert docker.containers.run.call_args.kwargs["auto_remove"] is False


async def test_a_spawn_first_removes_the_exited_container_of_an_earlier_attempt() -> None:
    db = _nvenc_db()
    docker = MagicMock()
    leftover = _container(b"")
    docker.containers.get.return_value = leftover
    disp, _ = _dispatcher(db, docker)

    await disp.spawn_pending(db)

    docker.containers.get.assert_called_once_with("arm-transcode-txt_1")
    leftover.remove.assert_called_once()
    assert _spawned_ids(docker) == ["txt_1"]


async def test_a_spawn_with_no_earlier_container_just_runs() -> None:
    db = _nvenc_db()
    docker = MagicMock()
    docker.containers.get.side_effect = NotFound("no such container")
    disp, _ = _dispatcher(db, docker)

    await disp.spawn_pending(db)

    assert _spawned_ids(docker) == ["txt_1"]


async def test_a_running_container_of_the_same_name_is_left_alone() -> None:
    db = _nvenc_db()
    docker = MagicMock()
    alive = _container(b"", status="running")
    docker.containers.get.return_value = alive
    disp, _ = _dispatcher(db, docker)

    await disp.spawn_pending(db)

    alive.remove.assert_not_called()
    assert _spawned_ids(docker) == ["txt_1"]  # docker refuses the name, not the dispatcher


async def test_the_reaper_also_removes_a_container_whose_start_failed() -> None:
    docker = MagicMock()
    never_started = _container(b"", task_id="txt_9", status="created")
    docker.containers.list.return_value = [never_started]
    disp, _ = _dispatcher(_nvenc_db(), docker)

    assert await disp.reap_exited_containers() == 1
    never_started.remove.assert_called_once()


async def test_the_reaper_removes_exited_containers_except_those_awaiting_a_claim() -> None:
    docker = MagicMock()
    finished, waiting = _container(b"", task_id="txt_9"), _container(b"", task_id="txt_1")
    docker.containers.list.return_value = [finished, waiting]
    disp, _ = _dispatcher(_nvenc_db(), docker)
    disp._awaiting_claim["txt_1"] = 0.0

    assert await disp.reap_exited_containers() == 1

    docker.containers.list.assert_called_once_with(
        all=True, ignore_removed=True, filters={"label": "arm.task_id", "status": ["created", "exited", "dead"]}
    )
    finished.remove.assert_called_once()
    waiting.remove.assert_not_called()


async def test_the_reaper_runs_at_most_once_a_minute() -> None:
    docker = MagicMock()
    docker.containers.list.return_value = []
    disp, clock = _dispatcher(_nvenc_db(), docker)

    await disp.reap_exited_containers()
    clock.now += 59
    await disp.reap_exited_containers()
    assert docker.containers.list.call_count == 1

    clock.now += 2
    await disp.reap_exited_containers()
    assert docker.containers.list.call_count == 2


async def test_the_reaper_keeps_going_past_a_container_it_cannot_remove() -> None:
    docker = MagicMock()
    stuck, gone = _container(b"", task_id="txt_8"), _container(b"", task_id="txt_9")
    stuck.remove.side_effect = RuntimeError("removal already in progress")
    docker.containers.list.return_value = [stuck, gone]
    disp, _ = _dispatcher(_nvenc_db(), docker)

    assert await disp.reap_exited_containers() == 1
    gone.remove.assert_called_once()


async def test_the_reaper_survives_an_unreachable_docker_host() -> None:
    docker = MagicMock()
    docker.containers.list.side_effect = RuntimeError("docker host unreachable")
    disp, _ = _dispatcher(_nvenc_db(), docker)

    assert await disp.reap_exited_containers() == 0


async def test_the_reaper_does_nothing_without_a_docker_client() -> None:
    disp, _ = _dispatcher(_nvenc_db(), MagicMock())
    disp._docker_client = None

    assert await disp.reap_exited_containers() == 0


async def test_each_tick_gives_the_reaper_a_turn() -> None:
    docker = MagicMock()
    docker.containers.list.return_value = []
    disp, _ = _dispatcher(_nvenc_db(), docker)

    await disp._tick()

    docker.containers.list.assert_any_call(
        all=True, ignore_removed=True, filters={"label": "arm.task_id", "status": ["created", "exited", "dead"]}
    )
