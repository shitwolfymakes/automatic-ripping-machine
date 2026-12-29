import subprocess
from collections.abc import Iterator
from pathlib import Path

import pytest

import arm_backend.disk_usage_cache as duc
import arm_backend.statvfs_client as sc


def test_get_disk_usage_cache_hit(monkeypatch):
    duc._cache.clear()
    with duc._cache_lock:
        duc._cache["/raw"] = {"total": 100, "used": 40, "free": 60, "percent": 40.0, "dev": 7, "ts": 0.0}

    # A cache hit must NOT query the statvfs helper.
    def boom(*a, **k):
        raise AssertionError("should not refresh on a cache hit")

    monkeypatch.setattr(duc, "refresh_path", boom)
    out = duc.get_disk_usage("/raw")
    assert out == {"total": 100, "used": 40, "free": 60, "percent": 40.0, "dev": 7}


def test_get_disk_usage_miss_returns_none(monkeypatch):
    """On a cache miss, get_disk_usage must return None without calling refresh_path.

    The DiskRefresher background task is the only thing that should populate
    the cache; calling refresh_path from inside the async route handler would
    block the event loop for up to SUBPROCESS_TIMEOUT seconds on NFS mounts.
    """
    duc._cache.clear()

    def boom(path):
        raise AssertionError("get_disk_usage must not call refresh_path on a miss")

    monkeypatch.setattr(duc, "refresh_path", boom)
    out = duc.get_disk_usage("/raw")
    assert out is None


def test_refresh_path_timeout_leaves_no_entry(monkeypatch):
    duc._cache.clear()

    def timed_out(path):
        raise TimeoutError

    monkeypatch.setattr(duc._helper, "query", timed_out)
    duc.refresh_path("/nfs-stalled")  # must not raise
    assert duc.get_disk_usage("/nfs-stalled") is None


def test_refresh_path_timeout_keeps_the_last_reading(monkeypatch):
    duc._cache.clear()
    with duc._cache_lock:
        duc._cache["/raw"] = {"total": 100, "used": 40, "free": 60, "percent": 40.0, "dev": 7, "ts": 0.0}

    def timed_out(path):
        raise TimeoutError

    monkeypatch.setattr(duc._helper, "query", timed_out)
    duc.refresh_path("/raw")
    assert duc.get_disk_usage("/raw") == {"total": 100, "used": 40, "free": 60, "percent": 40.0, "dev": 7}
    assert duc._cache["/raw"]["ts"] == 0.0


def test_refresh_path_caches_the_helper_reading(monkeypatch):
    duc._cache.clear()
    monkeypatch.setattr(
        duc._helper, "query", lambda path: {"total": 200, "used": 50, "free": 150, "percent": 25.0, "dev": 7}
    )
    duc.refresh_path("/raw")
    assert duc.get_disk_usage("/raw") == {"total": 200, "used": 50, "free": 150, "percent": 25.0, "dev": 7}
    assert duc._cache["/raw"]["ts"] > 0


def test_refresh_path_ignores_a_path_the_helper_cannot_stat(monkeypatch: pytest.MonkeyPatch) -> None:
    duc._cache.clear()
    monkeypatch.setattr(duc._helper, "query", lambda path: None)
    duc.refresh_path("/raw")  # must not raise
    assert duc.get_disk_usage("/raw") is None


@pytest.fixture
def real_helper(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[subprocess.Popen[bytes]]]:
    """Give the module a fresh real helper and record every process it starts."""
    procs: list[subprocess.Popen[bytes]] = []
    real_popen = subprocess.Popen

    def _popen(*args: object, **kwargs: object) -> subprocess.Popen[bytes]:
        proc = real_popen(*args, **kwargs)  # type: ignore[call-overload]
        procs.append(proc)
        return proc

    monkeypatch.setattr(sc.subprocess, "Popen", _popen)
    monkeypatch.setattr(duc, "_helper", sc.StatvfsHelper(timeout=duc.SUBPROCESS_TIMEOUT))
    yield procs
    duc.stop_helper()
    for proc in procs:
        proc.wait(timeout=5)


def test_refreshes_across_paths_start_the_helper_exactly_once(
    tmp_path: Path, real_helper: list[subprocess.Popen[bytes]]
) -> None:
    duc._cache.clear()
    paths = [str(tmp_path / name) for name in ("raw", "media", "logs")]
    for path in paths:
        Path(path).mkdir()
    duc.start_helper()
    for _ in range(5):
        for path in paths:
            duc.refresh_path(path)
    assert len(real_helper) == 1
    assert all(duc.get_disk_usage(path) is not None for path in paths)


def test_stop_helper_stops_the_running_helper(real_helper: list[subprocess.Popen[bytes]]) -> None:
    duc.start_helper()
    duc.stop_helper()
    assert real_helper[0].wait(timeout=5) is not None


def test_a_dead_helper_is_restarted_by_the_next_cycle_not_by_the_refresh(
    tmp_path: Path, real_helper: list[subprocess.Popen[bytes]]
) -> None:
    duc._cache.clear()
    duc.start_helper()
    real_helper[0].kill()
    real_helper[0].wait(timeout=5)
    duc.refresh_path(str(tmp_path))  # logs and keeps no reading
    duc.refresh_path(str(tmp_path))
    assert len(real_helper) == 1
    duc.ensure_helper()
    duc.refresh_path(str(tmp_path))
    assert len(real_helper) == 2
    assert duc.get_disk_usage(str(tmp_path)) is not None


@pytest.mark.parametrize("spawn", ["start_helper", "ensure_helper"])
def test_a_helper_that_cannot_be_spawned_is_logged_and_retried_next_cycle(
    spawn: str, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def _no_spawn(*args: object, **kwargs: object) -> None:
        raise BlockingIOError("Resource temporarily unavailable")

    monkeypatch.setattr(sc.subprocess, "Popen", _no_spawn)
    monkeypatch.setattr(duc, "_helper", sc.StatvfsHelper(timeout=duc.SUBPROCESS_TIMEOUT))
    with caplog.at_level("WARNING", logger="arm_backend"):
        getattr(duc, spawn)()  # must not raise
    assert "could not start the statvfs helper" in caplog.text
