"""Saving a transcode container's own output when its log never reached the backend.

A transcoder ships its log only once it has claimed its task: the upload route
answers 403 before that. One that never claims (it cannot reach the backend,
its registration or claim is refused, it crashes on start) leaves its records
only in the container's output. Task containers are therefore kept after they
exit. The unclaimed-spawn sweep copies that output into the task's log file
before removing the container; every other exited one is just removed.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from arm_backend import log_reader
from arm_backend.transcode_container_spec import task_container_name
from arm_backend.transcode_log_ingest import append_lines

# Enough for a transcoder's start-up and failure; a task that never claimed
# never got as far as an encode.
CAPTURE_TAIL_LINES = 5000


def task_log_path(task_id: str) -> Path:
    """The task's log file, named after its container. LOG_DIR is read at call
    time so tests can point it elsewhere."""
    return log_reader.LOG_DIR / f"{task_container_name(task_id)}.log"


def save_container_output(container: Any, task_id: str) -> int:
    """Append the container's output to the task's log file, after a note saying
    where it came from, and return how many lines it had. Blocking."""
    raw = container.logs(stdout=True, stderr=True, timestamps=True, tail=CAPTURE_TAIL_LINES)
    service = task_container_name(task_id)
    lines = output_records(raw, service)
    what = f"its last {len(lines)} lines of output follow" if lines else "it wrote no output"
    note = _record(
        _now(),
        service,
        f"this transcoder had not claimed its task within the time allowed, so its log was not shipped; {what}",
        level="warning",
        logger="arm_backend.transcode_dispatcher",
    )
    append_lines(task_log_path(task_id), [note, *lines])
    return len(lines)


def output_records(raw: bytes, service: str) -> list[str]:
    """One JSON record per line of `docker logs --timestamps` output. A line the
    transcoder logged is already a record and is kept as written; anything else
    (the entrypoint, a crash before logging started) is wrapped in one."""
    records: list[str] = []
    # Docker frames each line with "\n"; a "\r" inside one stays part of it.
    for entry in raw.decode("utf-8", errors="replace").split("\n"):
        ts, text = _split_timestamp(entry)
        text = text.rstrip()
        if text:
            records.append(text if _is_record(text) else _record(ts, service, text))
    return records


def _split_timestamp(entry: str) -> tuple[str, str]:
    """Docker's RFC 3339 timestamp (nanoseconds, `Z`) as an ISO time, and the
    rest of the line. A line with no timestamp is stamped now and kept whole."""
    stamp, _, text = entry.partition(" ")
    head, _, fraction = stamp.removesuffix("Z").partition(".")
    try:
        when = datetime.fromisoformat(f"{head}.{(fraction + '000000')[:6]}").replace(tzinfo=UTC)
    except ValueError:
        return _now(), entry
    return when.isoformat(), text


def _is_record(text: str) -> bool:
    try:
        return isinstance(json.loads(text), dict)
    except ValueError:
        return False


def _record(ts: str, service: str, msg: str, *, level: str = "info", logger: str = "container-output") -> str:
    return json.dumps(
        {
            "ts": ts,
            "level": level,
            "service": service,
            "logger": logger,
            "job_id": None,
            "track_id": None,
            "session_application_id": None,
            "event": None,
            "msg": msg,
            "fields": {},
            "exc": None,
        }
    )


def _now() -> str:
    return datetime.now(UTC).isoformat()
