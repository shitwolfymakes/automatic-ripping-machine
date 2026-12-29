"""Failing a job with a reason the operator can read."""

import logging
import re
from datetime import datetime, timezone

from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from arm_backend.rip_outcome import rip_outcome_counts
from arm_backend.session_drain import cancel_parked_applications
from arm_backend.ws import WSHub
from arm_common import Job, JobStatus, Track
from arm_common.enums import ScanFailureReason
from arm_common.schemas import ScanFailure

logger = logging.getLogger("arm_backend.job_failure")


_VOLUME_KEY_UNKNOWN_TEXT = (
    "MakeMKV could not decrypt this disc: its volume key is unknown and could not be downloaded. "
    "MakeMKV fetches keys from its online server over HTTPS (TCP 443); check that your firewall or router allows "
    "it, then re-insert the disc."
)
_FAILURE_TEXT: dict[ScanFailureReason, str] = {
    ScanFailureReason.VOLUME_KEY_UNKNOWN: _VOLUME_KEY_UNKNOWN_TEXT,
    ScanFailureReason.DISC_OPEN_FAILED: (
        "MakeMKV could not open this disc. Check that it is clean and undamaged and that the drive can read it, "
        "then re-insert it."
    ),
    ScanFailureReason.DRIVE_READ_ERROR: (
        "The drive couldn't read this disc (medium errors). Clean or check the disc and insert it again."
    ),
    ScanFailureReason.TIMED_OUT: (
        "MakeMKV took too long to read this disc and was stopped. Re-insert the disc to try again; if it keeps "
        "happening, check the disc and the drive."
    ),
    ScanFailureReason.MAKEMKV_EXPIRED: (
        "This MakeMKV build has expired and refuses to scan discs. Update the ripper image to get a current one."
    ),
    ScanFailureReason.MAKEMKV_ERROR: ("MakeMKV could not scan this disc. The job log has MakeMKV's last output."),
    ScanFailureReason.NO_TITLES: (
        "MakeMKV listed no titles on this disc, so it has nothing to rip. Check the disc and insert it again."
    ),
    ScanFailureReason.NO_DISC: (
        "The disc is no longer in the drive, so MakeMKV could not read it. Put it back and retry, or eject to end "
        "this job."
    ),
    ScanFailureReason.DRIVE_BUSY: (
        "The drive is busy with another job, so MakeMKV did not read this disc. Retry once the drive is free, or "
        "eject to end this job."
    ),
}


_PROBE_LIMIT_SECONDS = re.compile(r"exceeded (\d+(?:\.\d+)?)s")


def _count(n: int, unit: str) -> str:
    """Pure: `1 minute`, `2 minutes`."""
    return f"{n} {unit}" if n == 1 else f"{n} {unit}s"


def _spoken_limit(seconds: float) -> str:
    """Pure: a limit in seconds as words: `20 seconds`, `1 minute`, `1 minute 30 seconds`, `25 minutes`."""
    minutes, secs = divmod(round(seconds), 60)
    parts = ([_count(minutes, "minute")] if minutes else []) + ([_count(secs, "second")] if secs or not minutes else [])
    return " ".join(parts)


def _probe_timeout_text(failure: ScanFailure) -> str:
    """Pure: the probe time-limit sentence, naming the limit when the detail carries it in seconds."""
    match = _PROBE_LIMIT_SECONDS.search(failure.detail)
    limit = f"longer than {_spoken_limit(float(match.group(1)))}" if match else "too long"
    return f"Reading the disc took {limit}; ARM stopped. Eject, check the disc and insert it again."


def scan_failure_text(failure: ScanFailure) -> str:
    """Pure: the sentence that tells the operator why the scan failed and what to try."""
    if failure.reason is ScanFailureReason.PROBE_TIMEOUT:
        return _probe_timeout_text(failure)
    return _FAILURE_TEXT[failure.reason]


async def mark_job_failed(db: AsyncSession, hub: WSHub, job: Job, reason: str) -> None:
    """Mark the job FAILED with `reason`, release its parked sessions and announce `rip.failed` with the counts of
    its kept tracks (none for a job that never stored any). The caller commits."""
    tracks = (await db.execute(select(Track).where(col(Track.job_id) == job.id))).scalars().all()
    done, failed, total = rip_outcome_counts(tracks)
    job.status = JobStatus.FAILED
    job.ripped_at = datetime.now(timezone.utc)
    job.failure_reason = reason
    db.add(job)
    await cancel_parked_applications(db, job)
    await hub.emit(
        topic="ripper.events",
        event_type="rip.failed",
        payload={
            "job_id": job.id,
            "drive_id": job.drive_id,
            "status": job.status.value,
            "tracks_done": done,
            "tracks_failed": failed,
            "tracks_total": total,
            "reason": reason,
        },
        job_id=job.id,
        session=db,
    )
    logger.warning("job_id=%s drive_id=%s failed: %s", job.id, job.drive_id, reason)


async def fail_job(db: AsyncSession, hub: WSHub, job: Job, reason: str) -> None:
    """`mark_job_failed`, then commit."""
    await mark_job_failed(db, hub, job, reason)
    await db.commit()
