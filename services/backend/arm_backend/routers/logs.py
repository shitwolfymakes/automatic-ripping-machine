"""Per-job log query + bug-report zip endpoints.

Two read-only endpoints scoped to a single `job_id`:

- `GET /api/logs/{job_id}` — NDJSON body of every line tagged with
  the requested `job_id`. Sourced only from `/logs/jobs/{job_id}.log`
  (written by `LogTailer`); empty when that file is absent. `?limit=N`
  caps the line count. 503 when the read runs past
  `LOG_READ_TIMEOUT_SECONDS`.

- `GET /api/logs/{job_id}.zip` — in-memory zip. Single entry sourced
  from the per-job file; no entry when it is absent. Per-entry caps:
  `ARM_LOG_ZIP_PER_ENTRY_LINE_CAP` lines or `ARM_LOG_ZIP_PER_ENTRY_BYTE_CAP`
  bytes (env-tunable; defaults: 5000 lines / 5 MB), whichever hits first.

Both endpoints require a UI JWT — service-token callers are rejected.
The download URL the UI hardcodes is `/api/logs/{jobId}.zip`; there's
no global "give me the bug-report URL" diagnostics field, because the
URL is per-job and we don't want to thread `?job_id=` through the
diagnostics surface.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status

from arm_backend.auth import require_jwt
from arm_backend.log_reader import (
    LogReadTimeout,
    effective_cap,
    job_log_files,
    job_log_slices,
    read_job_log,
    zip_entries,
)
from arm_backend.routers._params import JobIdParam
from arm_common import User
from arm_common.schemas import JobLogFileView

router = APIRouter(prefix="/api/logs", tags=["logs"])


# Plain `def`: the directory scan and per-file stat are blocking I/O, so
# FastAPI runs this in its threadpool instead of on the event loop.
@router.get("", response_model=list[JobLogFileView])
def list_job_logs(_: User = Depends(require_jwt)) -> list[JobLogFileView]:
    """Every per-job log file under `LOG_DIR/jobs`, newest first.

    Only `<job_id>.log` regular files whose stem is a valid job id are listed;
    anything else in the directory is ignored. A missing directory is `[]`.
    """
    return job_log_files()


# Declared before `/{job_id}` so FastAPI matches the `.zip` suffix first;
# otherwise `/{job_id}` would consume `job_x.zip` as a job_id with `.zip`
# in it and the zip route would be unreachable.
# Plain `def`, like `list_job_logs`: reading the job's log is blocking I/O on
# what is often a network share, so FastAPI runs this in its threadpool
# instead of stalling the event loop.
@router.get("/{job_id}.zip")
def download_job_logs_zip(
    job_id: JobIdParam,
    _: User = Depends(require_jwt),
) -> Response:
    """In-memory zip of every line tagged with `job_id`.

    Sourced from `/logs/jobs/{job_id}.log`, the per-job file written by
    `LogTailer`, as a single entry named `<job_id>.log` and capped by the
    per-entry line and byte limits. The zip has no entries when that file
    is absent or empty.
    """
    body = zip_entries(job_log_slices(job_id))
    return Response(
        content=body,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="arm-logs-{job_id}.zip"',
            "Content-Length": str(len(body)),
        },
    )


@router.get("/{job_id}")
async def stream_job_logs(
    job_id: JobIdParam,
    limit: int | None = Query(default=None, ge=0),
    _: User = Depends(require_jwt),
) -> Response:
    """NDJSON body of every line tagged with `job_id`.

    Reads `/logs/jobs/{job_id}.log`, the per-job file written by
    `LogTailer`, in append order; the body is empty when that file is
    absent. `limit` caps the line count (server default when omitted,
    clamped to the hard cap). The read runs in a worker thread and answers
    503 when it runs past `LOG_READ_TIMEOUT_SECONDS`.
    """
    try:
        body = await read_job_log(job_id, effective_cap(limit))
    except LogReadTimeout as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    return Response(content=body, media_type="application/x-ndjson")
