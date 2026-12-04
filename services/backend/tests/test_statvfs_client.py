import os
import resource
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

import arm_backend.statvfs_client as sc

_REAL_POPEN = subprocess.Popen  # the spawned fixture replaces subprocess.Popen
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
    assert set(usage) == {"total", "used", "free", "percent", "dev"}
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


def test_spawns_never_take_the_posix_spawn_path_that_holds_the_gil(
    monkeypatch: pytest.MonkeyPatch, spawned: list[subprocess.Popen[bytes]]
) -> None:
    """os.posix_spawn keeps the GIL until the child has exec'd, so a spawn stalled behind an NFS flush would freeze
    the event loop from its executor thread. Popen takes that path on glibc builds with POSIX_SPAWN_CLOSEFROM (the
    backend image); force the same choice here and check neither the first spawn nor a respawn takes it."""
    posix_spawns: list[object] = []

    def _posix_spawn(self: subprocess.Popen[bytes], args: object, *rest: object) -> None:
        posix_spawns.append(args)
        raise AssertionError("helper spawned through os.posix_spawn")

    monkeypatch.setattr(sc.subprocess, "_USE_POSIX_SPAWN", True)
    monkeypatch.setattr(sc.subprocess, "_HAVE_POSIX_SPAWN_CLOSEFROM", True)
    monkeypatch.setattr(_REAL_POPEN, "_posix_spawn", _posix_spawn)
    helper = sc.StatvfsHelper(timeout=5, argv=_EXIT)
    helper.start()
    spawned[0].wait(timeout=5)
    helper.ensure_running()
    assert posix_spawns == []
    assert len(spawned) == 2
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


def test_stop_during_a_query_ends_it_without_waiting_for_the_deadline(
    spawned: list[subprocess.Popen[bytes]],
) -> None:
    helper = sc.StatvfsHelper(timeout=5, argv=_HANG)  # reply deadline 10 s
    helper.start()
    errors: list[BaseException] = []

    def _query() -> None:
        try:
            helper.query("/raw")
        except ConnectionError as exc:
            errors.append(exc)

    thread = threading.Thread(target=_query)
    started = time.monotonic()
    thread.start()
    while not helper._lock.locked():
        time.sleep(0.001)
    helper.stop()  # cannot take the lock, so the query releases the helper itself
    thread.join(timeout=10)
    assert time.monotonic() - started < 5
    assert len(errors) == 1
    assert helper._proc is None


def test_a_stop_during_ensure_running_kills_the_helper_it_spawns(
    monkeypatch: pytest.MonkeyPatch, spawned: list[subprocess.Popen[bytes]]
) -> None:
    helper = sc.StatvfsHelper(timeout=5)
    helper.start()
    helper._discard()
    spawn = sc.subprocess.Popen

    def _stopped_mid_spawn(*args: object, **kwargs: object) -> subprocess.Popen[bytes]:
        helper.stop()
        return spawn(*args, **kwargs)  # type: ignore[no-any-return]

    monkeypatch.setattr(sc.subprocess, "Popen", _stopped_mid_spawn)
    helper.ensure_running()
    assert len(spawned) == 2
    assert spawned[1].wait(timeout=5) is not None
    assert helper._proc is None


def test_the_next_query_reaps_killed_helpers(tmp_path: Path, spawned: list[subprocess.Popen[bytes]]) -> None:
    helper = sc.StatvfsHelper(timeout=0.1, argv=_HANG)
    helper.start()
    with pytest.raises(TimeoutError):
        helper.query("/raw")
    os.waitid(os.P_PID, spawned[0].pid, os.WEXITED | os.WNOWAIT)  # dead, not yet reaped
    assert spawned[0].returncode is None
    with pytest.raises(ConnectionError):
        helper.query("/raw")
    assert spawned[0].returncode is not None
    assert helper._killed == []


def test_read_line_reads_a_descriptor_above_1024() -> None:
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    if hard != resource.RLIM_INFINITY and hard < 2048:
        pytest.skip("cannot open a descriptor above 1024 here")
    resource.setrlimit(resource.RLIMIT_NOFILE, (2048, hard))
    read_end, write_end = os.pipe()
    try:
        os.dup2(read_end, 1500)
        os.write(write_end, b'{"total": 1}\n')
        assert sc._read_line(1500, 1) == b'{"total": 1}\n'
    finally:
        for fd in (read_end, write_end, 1500):
            os.close(fd)
        resource.setrlimit(resource.RLIMIT_NOFILE, (soft, hard))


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
