"""Failing a job with a reason the operator can read."""

import logging
from datetime import datetime, timezone

from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from arm_backend.rip_outcome import rip_outcome_counts
from arm_backend.session_drain import cancel_parked_applications
from arm_backend.ws import WSHub
from arm_common import Job, JobStatus, Track

logger = logging.getLogger("arm_backend.job_failure")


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
