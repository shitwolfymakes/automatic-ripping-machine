import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

import arm_backend.statvfs_client as sc

_HANG = [sys.executable, "-c", "import time; time.sleep(60)"]
_EXIT = [sys.executable, "-c", "pass"]
_GARBLED_REPLY = [sys.executable, "-c", "import sys; sys.stdin.readline(); print('not json', flush=True)"]
_ERROR_REPLY = [sys.executable, "-c", 'import sys; sys.stdin.readline(); print(\'{"error": "boom"}\', flush=True)']
_LIST_REPLY = [sys.executable, "-c", "import sys; sys.stdin.readline(); print('[1]', flush=True)"]
_TIMEOUT_REPLIES = [sys.executable, "-c", 'import sys\nfor _ in sys.stdin: print(\'{"error": "timeout"}\', flush=True)']


@pytest.fixture
def spawned(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[subprocess.Popen[bytes]]]:
    """Record every helper process the client starts, and kill them all after the test."""
    procs: list[subprocess.Popen[bytes]] = []
    real_popen = subprocess.Popen

    def _popen(*args: object, **kwargs: object) -> subprocess.Popen[bytes]:
        proc = real_popen(*args, **kwargs)  # type: ignore[call-overload]
        procs.append(proc)
        return proc

    monkeypatch.setattr(sc.subprocess, "Popen", _popen)
    yield procs
    for proc in procs:
        proc.kill()
        proc.wait(timeout=5)


def test_query_reports_usage_from_the_real_helper(tmp_path: Path, spawned: list[subprocess.Popen[bytes]]) -> None:
    helper = sc.StatvfsHelper(timeout=5)
    helper.start()
    usage = helper.query(str(tmp_path))
    assert usage is not None
    assert set(usage) == {"total", "used", "free", "percent"}
    helper.stop()


def test_queries_across_paths_reuse_one_helper_process(tmp_path: Path, spawned: list[subprocess.Popen[bytes]]) -> None:
    helper = sc.StatvfsHelper(timeout=5)
    helper.start()
    paths = [tmp_path / name for name in ("a", "b", "c")]
    for path in paths:
        path.mkdir()
    for _ in range(4):
        for path in paths:
            assert helper.query(str(path)) is not None
    assert len(spawned) == 1
    helper.stop()


def test_start_is_a_no_op_while_the_helper_runs(spawned: list[subprocess.Popen[bytes]]) -> None:
    helper = sc.StatvfsHelper(timeout=5)
    helper.start()
    helper.start()
    assert len(spawned) == 1
    helper.stop()


def test_query_returns_none_for_a_path_the_helper_cannot_stat(
    tmp_path: Path, spawned: list[subprocess.Popen[bytes]]
) -> None:
    helper = sc.StatvfsHelper(timeout=5)
    helper.start()
    assert helper.query(str(tmp_path / "missing")) is None
    helper.stop()


def test_query_returns_none_for_an_error_reply(spawned: list[subprocess.Popen[bytes]]) -> None:
    helper = sc.StatvfsHelper(timeout=5, argv=_ERROR_REPLY)
    helper.start()
    assert helper.query("/raw") is None
    helper.stop()


def test_the_helper_is_started_with_the_probe_timeout(spawned: list[subprocess.Popen[bytes]]) -> None:
    helper = sc.StatvfsHelper(timeout=0.5)
    helper.start()
    assert spawned[0].args == [*sc.HELPER_ARGV, "0.5"]
    helper.stop()


def test_a_timeout_reply_raises_and_keeps_the_helper(spawned: list[subprocess.Popen[bytes]]) -> None:
    helper = sc.StatvfsHelper(timeout=5, argv=_TIMEOUT_REPLIES)
    helper.start()
    for _ in range(2):
        with pytest.raises(TimeoutError, match="/nfs-stalled"):
            helper.query("/nfs-stalled")
    assert len(spawned) == 1
    assert helper._proc is spawned[0]
    assert spawned[0].poll() is None
    helper.stop()


def test_the_reply_deadline_is_a_safety_net_beyond_the_probe_timeout(
    monkeypatch: pytest.MonkeyPatch, spawned: list[subprocess.Popen[bytes]]
) -> None:
    deadlines: list[float] = []

    def _no_reply(fd: int, timeout: float) -> bytes:
        deadlines.append(timeout)
        raise TimeoutError

    monkeypatch.setattr(sc, "_read_line", _no_reply)
    helper = sc.StatvfsHelper(timeout=5, argv=_HANG)
    helper.start()
    with pytest.raises(TimeoutError):
        helper.query("/raw")
    assert deadlines == [10]


def test_a_wedged_helper_is_dropped_and_not_replaced_until_the_next_cycle(
    spawned: list[subprocess.Popen[bytes]],
) -> None:
    helper = sc.StatvfsHelper(timeout=0.1, argv=_HANG)
    helper.start()
    with pytest.raises(TimeoutError):
        helper.query("/nfs-stalled")
    assert spawned[0].wait(timeout=5) is not None  # the wedged helper was killed
    assert helper._proc is None
    with pytest.raises(ConnectionError, match="not running"):
        helper.query("/raw")
    assert len(spawned) == 1
    helper.ensure_running()
    assert len(spawned) == 2
    helper.stop()


def test_a_helper_that_exits_is_restarted_on_the_next_cycle(spawned: list[subprocess.Popen[bytes]]) -> None:
    helper = sc.StatvfsHelper(timeout=5, argv=_EXIT)
    helper.start()
    with pytest.raises(ConnectionError):
        helper.query("/raw")
    with pytest.raises(ConnectionError, match="not running"):
        helper.query("/raw")
    assert len(spawned) == 1
    helper.ensure_running()
    assert len(spawned) == 2
    helper.stop()


def test_ensure_running_is_a_no_op_while_the_helper_runs(spawned: list[subprocess.Popen[bytes]]) -> None:
    helper = sc.StatvfsHelper(timeout=5)
    helper.start()
    helper.ensure_running()
    assert len(spawned) == 1
    helper.stop()


def test_ensure_running_starts_nothing_after_stop(spawned: list[subprocess.Popen[bytes]]) -> None:
    helper = sc.StatvfsHelper(timeout=5)
    helper.start()
    helper.stop()
    helper.ensure_running()
    assert len(spawned) == 1


def test_stop_kills_the_helper_and_later_queries_spawn_nothing(
    tmp_path: Path, spawned: list[subprocess.Popen[bytes]]
) -> None:
    helper = sc.StatvfsHelper(timeout=5)
    helper.start()
    helper.stop()
    assert spawned[0].wait(timeout=5) is not None
    assert helper.query(str(tmp_path)) is None
    assert len(spawned) == 1


def test_stop_before_start_is_harmless(spawned: list[subprocess.Popen[bytes]]) -> None:
    sc.StatvfsHelper(timeout=5).stop()
    assert spawned == []


def test_start_after_stop_runs_a_new_helper(tmp_path: Path, spawned: list[subprocess.Popen[bytes]]) -> None:
    helper = sc.StatvfsHelper(timeout=5)
    helper.start()
    helper.stop()
    helper.start()
    assert helper.query(str(tmp_path)) is not None
    assert len(spawned) == 2
    helper.stop()


def test_stop_during_a_query_kills_the_helper_and_leaves_its_pipes_to_the_query(
    spawned: list[subprocess.Popen[bytes]],
) -> None:
    helper = sc.StatvfsHelper(timeout=5, argv=_HANG)
    helper.start()
    with helper._lock:  # a query is in flight
        helper.stop()
        assert spawned[0].wait(timeout=5) is not None
        assert helper._proc is spawned[0]
    with pytest.raises(ConnectionError):
        helper._ask(spawned[0], "/raw")  # the in-flight query's read ends with EOF
    helper.stop()  # the lock is free again, so this releases the pipes
    assert helper._proc is None


def test_a_malformed_reply_drops_the_helper(spawned: list[subprocess.Popen[bytes]]) -> None:
    helper = sc.StatvfsHelper(timeout=5, argv=_GARBLED_REPLY)
    helper.start()
    with pytest.raises(ConnectionError, match="malformed reply"):
        helper.query("/raw")
    assert helper._proc is None
    assert spawned[0].wait(timeout=5) is not None


def test_a_reply_that_is_not_an_object_drops_the_helper(spawned: list[subprocess.Popen[bytes]]) -> None:
    helper = sc.StatvfsHelper(timeout=5, argv=_LIST_REPLY)
    helper.start()
    with pytest.raises(ConnectionError, match="malformed reply"):
        helper.query("/raw")
    assert helper._proc is None
