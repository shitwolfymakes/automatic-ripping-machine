import io
import json
import os
import runpy
import sys
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest

import arm_backend.statvfs_helper as sh


def test_probe_reports_usage_of_an_existing_directory(tmp_path: Path) -> None:
    usage = sh.probe(str(tmp_path))
    assert set(usage) == {"total", "used", "free", "percent", "dev"}
    assert usage["total"] > 0
    assert usage["dev"] == tmp_path.stat().st_dev
    assert 0.0 <= usage["percent"] <= 100.0


@pytest.fixture
def fake_stat(monkeypatch: pytest.MonkeyPatch) -> None:
    """Give every path device 7, for tests that fake statvfs of a path that is not there."""
    monkeypatch.setattr(sh.os, "stat", lambda _p: os.stat_result((0, 0, 7, 0, 0, 0, 0, 0, 0, 0)))


@pytest.mark.usefixtures("fake_stat")
def test_probe_reports_zero_percent_for_a_zero_sized_filesystem(monkeypatch: pytest.MonkeyPatch) -> None:
    class _Empty:
        f_frsize = 4096
        f_blocks = 0
        f_bavail = 0
        f_bfree = 0

    monkeypatch.setattr(sh.os, "statvfs", lambda _p: _Empty())
    assert sh.probe("/empty") == {"total": 0, "free": 0, "used": 0, "percent": 0.0, "dev": 7}


@pytest.mark.usefixtures("fake_stat")
def test_probe_percent_matches_df_on_a_filesystem_with_reserved_blocks(monkeypatch: pytest.MonkeyPatch) -> None:
    """df's Use% leaves out the blocks reserved for root: used / (used + bavail)."""

    class _Reserved:
        f_frsize = 1
        f_blocks = 1000
        f_bfree = 100  # 50 of them reserved for root
        f_bavail = 50

    monkeypatch.setattr(sh.os, "statvfs", lambda _p: _Reserved())
    usage = sh.probe("/raw")
    assert usage["used"] == 900
    assert usage["free"] == 50
    assert usage["percent"] == round(900 / 950 * 100, 1)


@pytest.mark.usefixtures("fake_stat")
def test_probe_reports_full_when_nothing_is_left_for_arm(monkeypatch: pytest.MonkeyPatch) -> None:
    class _OnlyReservedLeft:
        f_frsize = 4096
        f_blocks = 1000
        f_bfree = 50
        f_bavail = 0

    monkeypatch.setattr(sh.os, "statvfs", lambda _p: _OnlyReservedLeft())
    assert sh.probe("/raw")["percent"] == 100.0


def _prober(timeout: float = 5) -> sh.Prober:
    return sh.Prober(timeout=timeout)


def test_answer_returns_the_probe_for_a_json_encoded_path(tmp_path: Path) -> None:
    assert "total" in sh.answer(json.dumps(str(tmp_path)), _prober())


def test_answer_reports_an_error_for_a_missing_path(tmp_path: Path) -> None:
    assert "error" in sh.answer(json.dumps(str(tmp_path / "missing")), _prober())


def test_answer_reports_an_error_for_a_line_that_is_not_json() -> None:
    assert "error" in sh.answer("not json", _prober())


def test_answer_reports_an_error_for_a_path_with_a_nul_byte() -> None:
    assert "error" in sh.answer(json.dumps("/raw\x00x"), _prober())


def test_answer_reports_an_error_for_a_non_string_path() -> None:
    assert "error" in sh.answer("42", _prober())


@pytest.fixture
def stuck_statvfs(monkeypatch: pytest.MonkeyPatch) -> Iterator[threading.Event]:
    """Make statvfs block until the returned event is set, as on a hung NFS mount."""
    release = threading.Event()
    real_statvfs = sh.os.statvfs

    def _blocking(path: str) -> object:
        release.wait()
        return real_statvfs(path)

    monkeypatch.setattr(sh.os, "statvfs", _blocking)
    yield release
    release.set()


def test_usage_replies_timeout_for_a_probe_that_blocks(tmp_path: Path, stuck_statvfs: threading.Event) -> None:
    assert _prober(timeout=0.1).usage(str(tmp_path)) == {"error": "timeout"}


def test_a_new_probe_of_a_still_stuck_path_times_out_at_once_without_another_thread(
    tmp_path: Path, stuck_statvfs: threading.Event
) -> None:
    prober = _prober(timeout=0.1)
    prober.usage(str(tmp_path))
    threads = threading.active_count()
    prober.timeout = 30  # a second wait would hang the test
    assert prober.usage(str(tmp_path)) == {"error": "timeout"}
    assert threading.active_count() == threads


def test_a_stuck_probe_does_not_hold_up_other_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    release = threading.Event()
    real_statvfs = sh.os.statvfs
    stuck = str(tmp_path / "stuck")

    def _blocking_one(path: str) -> object:
        if path == stuck:
            release.wait()
        return real_statvfs(path)

    monkeypatch.setattr(sh.os, "statvfs", _blocking_one)
    prober = _prober(timeout=0.1)
    assert prober.usage(stuck) == {"error": "timeout"}
    assert "total" in prober.usage(str(tmp_path))
    release.set()


def test_a_path_is_probed_again_once_its_stuck_probe_returns(tmp_path: Path, stuck_statvfs: threading.Event) -> None:
    prober = _prober(timeout=0.1)
    prober.usage(str(tmp_path))
    stuck_statvfs.set()
    prober.timeout = 5
    for thread in threading.enumerate():
        if thread.name.startswith("statvfs "):
            thread.join(timeout=5)
    assert "total" in prober.usage(str(tmp_path))


def test_serve_writes_one_reply_line_per_request(tmp_path: Path) -> None:
    requests = io.StringIO(json.dumps(str(tmp_path)) + "\n" + json.dumps(str(tmp_path / "missing")) + "\n")
    replies = io.StringIO()
    sh.serve(requests, replies, _prober())
    lines = replies.getvalue().splitlines()
    assert len(lines) == 2
    assert "total" in json.loads(lines[0])
    assert "error" in json.loads(lines[1])


def test_running_the_module_serves_stdin_to_stdout_with_the_timeout_from_argv(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stuck_statvfs: threading.Event
) -> None:
    replies = io.StringIO()
    monkeypatch.setattr(sys, "argv", ["statvfs_helper", "0.1"])
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(str(tmp_path)) + "\n"))
    monkeypatch.setattr(sys, "stdout", replies)
    monkeypatch.delitem(sys.modules, "arm_backend.statvfs_helper")
    runpy.run_module("arm_backend.statvfs_helper", run_name="__main__")
    assert json.loads(replies.getvalue()) == {"error": "timeout"}
