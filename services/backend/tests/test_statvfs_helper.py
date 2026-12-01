import io
import json
import runpy
import sys
from pathlib import Path

import pytest

import arm_backend.statvfs_helper as sh


def test_probe_reports_usage_of_an_existing_directory(tmp_path: Path) -> None:
    usage = sh.probe(str(tmp_path))
    assert set(usage) == {"total", "used", "free", "percent"}
    assert usage["total"] > 0
    assert 0.0 <= usage["percent"] <= 100.0


def test_probe_reports_zero_percent_for_a_zero_sized_filesystem(monkeypatch: pytest.MonkeyPatch) -> None:
    class _Empty:
        f_frsize = 4096
        f_blocks = 0
        f_bavail = 0
        f_bfree = 0

    monkeypatch.setattr(sh.os, "statvfs", lambda _p: _Empty())
    assert sh.probe("/empty") == {"total": 0, "free": 0, "used": 0, "percent": 0.0}


def test_answer_returns_the_probe_for_a_json_encoded_path(tmp_path: Path) -> None:
    assert "total" in sh.answer(json.dumps(str(tmp_path)))


def test_answer_reports_an_error_for_a_missing_path(tmp_path: Path) -> None:
    assert "error" in sh.answer(json.dumps(str(tmp_path / "missing")))


def test_answer_reports_an_error_for_a_line_that_is_not_json() -> None:
    assert "error" in sh.answer("not json")


def test_answer_reports_an_error_for_a_non_string_path() -> None:
    assert "error" in sh.answer("42")


def test_serve_writes_one_reply_line_per_request(tmp_path: Path) -> None:
    requests = io.StringIO(json.dumps(str(tmp_path)) + "\n" + json.dumps(str(tmp_path / "missing")) + "\n")
    replies = io.StringIO()
    sh.serve(requests, replies)
    lines = replies.getvalue().splitlines()
    assert len(lines) == 2
    assert "total" in json.loads(lines[0])
    assert "error" in json.loads(lines[1])


def test_running_the_module_serves_stdin_to_stdout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    replies = io.StringIO()
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(str(tmp_path)) + "\n"))
    monkeypatch.setattr(sys, "stdout", replies)
    monkeypatch.delitem(sys.modules, "arm_backend.statvfs_helper")
    runpy.run_module("arm_backend.statvfs_helper", run_name="__main__")
    assert "total" in json.loads(replies.getvalue())
