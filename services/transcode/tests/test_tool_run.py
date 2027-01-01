"""Tests for arm_transcode.tool_run: how a finished, failed or unlaunchable tool is reported."""

from __future__ import annotations

import subprocess
import sys

import pytest

from arm_transcode import tool_run
from arm_transcode.tool_run import ToolResult, run_tool


def test_run_tool_captures_both_streams_and_the_exit_code():
    code = "import sys; print('out'); print('err', file=sys.stderr); sys.exit(3)"
    assert run_tool([sys.executable, "-c", code], 30.0) == ToolResult(3, "out\n", "err\n")


def test_run_tool_reports_a_timeout_as_124():
    result = run_tool([sys.executable, "-c", "import time; time.sleep(30)"], 0.2)
    assert result.returncode == 124
    assert "timed out" in result.stderr


def test_run_tool_reports_a_missing_binary_as_127():
    result = run_tool(["arm-no-such-binary"], 5.0)
    assert result.returncode == 127
    assert "arm-no-such-binary" in result.stderr


def test_run_tool_reports_a_binary_it_may_not_execute_as_126(tmp_path):
    script = tmp_path / "not-executable"
    script.write_text("#!/bin/sh\n")
    script.chmod(0o644)
    result = run_tool([str(script)], 5.0)
    assert result.returncode == 126
    assert "Permission denied" in result.stderr


def test_run_tool_passes_the_timeout_through(monkeypatch):
    seen = {}

    def fake_run(argv, **kwargs):
        seen.update(kwargs)
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(tool_run.subprocess, "run", fake_run)
    run_tool(["ffmpeg"], 7.5)
    assert seen["timeout"] == 7.5


@pytest.mark.parametrize(
    ("stdout", "stderr", "expected"),
    [
        ("", "encoder init failed\n", "encoder init failed"),
        ("progress\n\n", "", "progress"),
        ("a\n  \n\nb\n", "\n\nc\n", "a | b | c"),
        ("", "", ""),
        ("", "\n".join(f"l{n}" for n in range(1, 11)), "l1 | l2 | l3 | l4 | l5 | l6 | l7 | l8 | l9 | l10"),
        ("", "\n".join(f"l{n}" for n in range(1, 13)), "l1 | l2 | l3 | l4 | l5 | … | l8 | l9 | l10 | l11 | l12"),
    ],
)
def test_summary_keeps_the_first_and_last_lines(stdout, stderr, expected):
    """ffmpeg prints the cause first and HandBrake prints it last, so both ends stay."""
    assert ToolResult(1, stdout, stderr).summary() == expected
