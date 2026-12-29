"""Finding and reading the per-job log files under `LOG_DIR/jobs`, capped by
line and byte limits, and packing named log slices into a zip archive for
download.
"""

from __future__ import annotations

import asyncio
import io
import os
import zipfile
from collections.abc import Callable, Iterable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import TextIO, TypeVar

from arm_backend.config import settings
from arm_common.schemas import JobLogFileView
from arm_common.ulid import is_valid_id

# Resolved at import time so tests can monkeypatch this module attribute.
# `per_job_log_path` reads `LOG_DIR` at call time so a `monkeypatch.setattr`
# in a test flows through cleanly.
LOG_DIR = Path("/logs")
# How long a polled log read may take before the request answers 503. The logs
# often sit on a network share that a running copy can saturate; a read stuck
# there must not hold the request (and the UI's next poll) open until the proxy
# gives up.
LOG_READ_TIMEOUT_SECONDS = 10.0


def per_job_log_path(job_id: str) -> Path:
    """The aggregated-log file written by `LogTailer` for `job_id`.

    `job_id` originates from a URL path param and is concatenated into a
    filesystem path, so it is validated against the `job_<ULID>` shape
    first — an unchecked `../…` would traverse out of `/logs`. Routes also
    pin the param with `pattern=`. The filename is then reduced to its
    `os.path.basename`, which strips any directory component outright — both
    a defence-in-depth barrier and the form static analysis recognises.
    """
    if not is_valid_id("job", job_id):
        raise ValueError(f"invalid job_id: {job_id!r}")
    return LOG_DIR / "jobs" / os.path.basename(f"{job_id}.log")


# Defaults / caps for the streaming grep + zip endpoints are env-tunable via
# the `ARM_LOG_*` settings (see config.py); resolved at call time so a
# `monkeypatch.setattr(settings, ...)` or env override flows through.


class LogReadTimeout(Exception):
    """A log read did not finish within `LOG_READ_TIMEOUT_SECONDS`."""


_T = TypeVar("_T")


async def _timed_read(read: Callable[[], _T]) -> _T:
    """Run `read` in a worker thread, or raise `LogReadTimeout` once it runs past the limit.

    The thread can't be interrupted inside a blocking read, so a timed-out one finishes on its own; the request
    answers without it."""
    try:
        return await asyncio.wait_for(asyncio.to_thread(read), LOG_READ_TIMEOUT_SECONDS)
    except TimeoutError as exc:
        raise LogReadTimeout(f"log storage did not answer within {LOG_READ_TIMEOUT_SECONDS:g} s; try again") from exc


async def read_job_log(job_id: str, cap: int) -> bytes:
    """The job's per-job log lines, up to `cap`, as one NDJSON body (see `job_log_lines`)."""
    return await _timed_read(lambda: b"".join(job_log_lines(job_id, cap)))


async def read_file_log(path: Path, cap: int) -> bytes | None:
    """The lines of the log file at `path`, up to `cap`, as one NDJSON body, or None when there is no such file
    (see `file_log_lines`)."""

    def read() -> bytes | None:
        if not path.is_file():
            return None
        return b"".join(file_log_lines(path, cap))

    return await _timed_read(read)


def effective_cap(limit: int | None) -> int:
    eff_limit = settings.ARM_LOG_PER_FILE_DEFAULT if limit is None else limit
    return max(0, min(eff_limit, settings.ARM_LOG_PER_FILE_HARD_CAP))


def _open_log(path: Path) -> TextIO | None:
    try:
        return path.open("r", encoding="utf-8", errors="replace")
    except OSError:
        return None


def _normalised_lines(lines: Iterable[str]) -> Iterator[str]:
    for line in lines:
        yield line if line.endswith("\n") else line + "\n"


def _iter_lines(path: Path, cap: int) -> Iterator[bytes]:
    fh = _open_log(path)
    if fh is None:
        return
    with fh:
        yielded = 0
        for normalised in _normalised_lines(fh):
            yield normalised.encode("utf-8")
            yielded += 1
            if yielded >= cap:
                break


def job_log_lines(job_id: str, cap: int) -> Iterator[bytes]:
    """The lines of the job's per-job file, up to `cap`; nothing when the file
    is absent.
    """
    per_job = per_job_log_path(job_id)
    if per_job.is_file():
        yield from file_log_lines(per_job, cap)


def file_log_lines(path: Path, cap: int) -> Iterator[bytes]:
    """Every line of the log file at `path`, newline-terminated, up to `cap`
    lines; nothing for a zero cap or a file that cannot be opened.
    """
    # `_iter_lines` checks the cap only after yielding, so a zero cap
    # would still emit one line.
    if cap == 0:
        return
    yield from _iter_lines(path, cap)


def job_log_files() -> list[JobLogFileView]:
    jobs_dir = LOG_DIR / "jobs"
    out: list[JobLogFileView] = []
    try:
        entries = list(jobs_dir.iterdir())
    except OSError:
        return out
    for path in entries:
        if path.suffix != ".log" or not is_valid_id("job", path.stem):
            continue
        try:
            if not path.is_file():
                continue
            st = path.stat()
        except OSError:
            continue
        out.append(
            JobLogFileView(
                job_id=path.stem,
                size_bytes=st.st_size,
                modified_at=datetime.fromtimestamp(st.st_mtime, tz=UTC),
            )
        )
    out.sort(key=lambda v: v.modified_at, reverse=True)
    return out


def job_log_slices(job_id: str) -> Iterator[tuple[str, list[str]]]:
    """The job's per-job file as one zip entry; nothing when the file is
    absent or empty.
    """
    per_job = per_job_log_path(job_id)
    if not per_job.is_file():
        return
    lines = file_log_slice(per_job)
    if lines:
        yield per_job.name, lines


def zip_entries(entries: Iterable[tuple[str, list[str]]]) -> bytes:
    """An in-memory deflated zip with one entry per `(name, lines)` pair, the lines joined as they are."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, lines in entries:
            zf.writestr(name, "".join(lines))
    return buf.getvalue()


def file_log_slice(path: Path) -> list[str]:
    """The lines of the log file at `path` for a zip entry, newline-terminated
    and capped by the zip line and byte limits; empty when it cannot be
    opened.
    """
    return _read_capped_lines(path)


def _read_capped_lines(path: Path) -> list[str]:
    """Read the lines of `path`, capped by line+byte limits."""
    out: list[str] = []
    byte_count = 0
    fh = _open_log(path)
    if fh is None:
        return out
    with fh:
        for normalised in _normalised_lines(fh):
            out.append(normalised)
            byte_count += len(normalised)
            if (
                len(out) >= settings.ARM_LOG_ZIP_PER_ENTRY_LINE_CAP
                or byte_count >= settings.ARM_LOG_ZIP_PER_ENTRY_BYTE_CAP
            ):
                break
    return out
