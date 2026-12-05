"""Checking, de-duplicating and appending the log lines a transcoder ships for its task.

A transcoder numbers every line it ships within one `instance` (one run of the
container). A resend after a lost ack repeats lines the backend already wrote,
so the backend remembers the next line number it expects per (task, instance)
and skips anything below it. The memory resets on a backend restart; the first
batch after that is taken at its word.
"""

from __future__ import annotations

import asyncio
import json
import threading
from pathlib import Path

MAX_LINES = 1000
MAX_BATCH_BYTES = 1024 * 1024
MAX_LINE_BYTES = 64 * 1024


class LogIngestError(Exception):
    """A batch the backend refuses: 413 when it is too big, 422 when a line is not one of the task's records."""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def validate_lines(lines: list[str], service: str) -> None:
    """Refuse the whole batch unless it fits the size limits and every line is a JSON record from `service`."""
    if len(lines) > MAX_LINES:
        raise LogIngestError(413, f"batch has {len(lines)} lines; at most {MAX_LINES}")
    sizes = [len(line.encode()) for line in lines]
    if sum(sizes) > MAX_BATCH_BYTES:
        raise LogIngestError(413, f"batch is {sum(sizes)} bytes; at most {MAX_BATCH_BYTES}")
    for index, size in enumerate(sizes):
        if size > MAX_LINE_BYTES:
            raise LogIngestError(413, f"line {index} is {size} bytes; at most {MAX_LINE_BYTES}")
    for index, line in enumerate(lines):
        if "\n" in line or "\r" in line:
            raise LogIngestError(422, f"line {index} contains a line break")
        try:
            record = json.loads(line)
        except ValueError:
            raise LogIngestError(422, f"line {index} is not JSON") from None
        if not isinstance(record, dict):
            raise LogIngestError(422, f"line {index} is not a JSON object")
        if record.get("service") != service:
            raise LogIngestError(422, f"line {index} has service={record.get('service')!r}; expected {service!r}")


class IngestCursor:
    """The next expected line number per (task_id, instance).

    `accept` only reports; `advance` moves the cursor once the lines are on
    disk, so a failed write leaves them for the transcoder to resend. Callers
    hold `batch_lock` across accept → write → advance, so a resend that
    arrives while the first send is still writing waits instead of writing
    the same lines again.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._next: dict[tuple[str, str], int] = {}
        self._batch_locks: dict[tuple[str, str], asyncio.Lock] = {}

    def batch_lock(self, task_id: str, instance: str) -> asyncio.Lock:
        with self._lock:
            return self._batch_locks.setdefault((task_id, instance), asyncio.Lock())

    def accept(self, task_id: str, instance: str, seq_start: int, count: int) -> tuple[int, int]:
        """How many leading lines of the batch were already written, and the line number after the batch."""
        with self._lock:
            expected = self._next.get((task_id, instance), seq_start)
        skip = min(max(expected - seq_start, 0), count)
        return skip, max(expected, seq_start + count)

    def advance(self, task_id: str, instance: str, accepted_through: int) -> None:
        with self._lock:
            key = (task_id, instance)
            self._next[key] = max(self._next.get(key, 0), accepted_through)


def append_lines(path: Path, lines: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        for line in lines:
            fh.write(line + "\n")
