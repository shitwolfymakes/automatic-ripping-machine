"""The scan identify stored on a job, read back as a `ScanResult`."""

from __future__ import annotations

import logging

from pydantic import ValidationError

from arm_common import Job
from arm_common.schemas import ScanResult

logger = logging.getLogger("arm_backend.stored_scan")


def stored_scan(job: Job) -> ScanResult | None:
    """The scan identify stored on `job`, or None when it has none or it no longer validates.

    Stored rows outlive the code that wrote them: a scan that predates a schema change is logged and treated as
    absent, so one bad row never fails a read of the job (dedupe, rip start, a track edit).
    """
    raw = (job.metadata_json or {}).get("scan_result")
    if not raw:
        return None
    try:
        return ScanResult.model_validate(raw)
    except ValidationError:
        logger.warning("job %s: stored scan no longer validates; treated as none", job.id)
        return None
