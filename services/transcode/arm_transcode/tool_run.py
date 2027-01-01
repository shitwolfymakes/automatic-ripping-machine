"""Run a short command-line tool to completion and report how it ended."""

from __future__ import annotations

import subprocess
from dataclasses import dataclass

# ffmpeg prints the cause first and its consequences after it; HandBrake
# prints the deciding line last. A summary keeps this many lines of each end.
SUMMARY_LINES_PER_END = 5


@dataclass(frozen=True)
class ToolResult:
    returncode: int
    stdout: str
    stderr: str

    def summary(self) -> str:
        """The non-empty output lines on one line, with the middle of a long output left out."""
        lines = [line.strip() for line in (self.stdout + "\n" + self.stderr).splitlines()]
        lines = [line for line in lines if line]
        if len(lines) > 2 * SUMMARY_LINES_PER_END:
            lines = [*lines[:SUMMARY_LINES_PER_END], "…", *lines[-SUMMARY_LINES_PER_END:]]
        return " | ".join(lines)


def run_tool(argv: list[str], timeout: float) -> ToolResult:
    """Run `argv`; a tool that never ran or never finished gets a shell-style exit code, not an exception."""
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, errors="replace", timeout=timeout, check=False)
    except subprocess.TimeoutExpired:
        return ToolResult(124, "", f"timed out after {timeout:.0f}s")
    except FileNotFoundError as exc:
        # The binary itself is missing from PATH.
        return ToolResult(127, "", str(exc))
    except OSError as exc:
        # Anything else exec() can raise (a binary the PUID-dropped user may
        # not execute, ENOMEM, etc).
        return ToolResult(126, "", str(exc))
    return ToolResult(proc.returncode, proc.stdout, proc.stderr)
