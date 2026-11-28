"""The shared job-abandon transition: status -> ABANDONED, its parked
session applications cancelled, plus the two WS events, used by `routers/jobs.py` `abandon_job` and `iso_rips.cancel_iso_rip`
so the two callers never drift apart. Neither commits here — each caller
owns its own commit point.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

from arm_backend.config import settings, staging_root
from arm_backend.job_files import remove_staging_dir
from sqlmodel import col, select

from arm_backend.session_drain import cancel_parked_applications
from arm_backend.stager import cancel_job_staging
from arm_common import Job, JobStatus

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from arm_backend.ws import WSHub


def is_drives_current_job(job_id: str, newest_job_id: str) -> bool:
    """Whether the abandoned job is the newest job on its drive, so the disc
    seated there (if any) is its disc. A later job on the drive means a later
    disc went in after this one, and that disc is not this job's to eject."""
    return newest_job_id == job_id


async def _newest_job_id_on_drive(db: AsyncSession, drive_id: str) -> str:
    """The id of the drive's newest job, of any status (ULID ids sort by creation). The
    job being abandoned is on the drive, so there is always one."""
    stmt = select(Job).where(col(Job.drive_id) == drive_id).order_by(col(Job.id).desc()).limit(1)
    newest: Job = (await db.execute(stmt)).scalar_one()
    return newest.id


async def _eject_on_abandon(db: AsyncSession, job: Job) -> bool:
    """The `eject` flag of the `job.abandoned` command: a job whose drive is gone has no disc to give back."""
    if job.drive_id is None:
        return False
    return is_drives_current_job(job.id, await _newest_job_id_on_drive(db, job.drive_id))


async def abandon_job_transition(db: AsyncSession, hub: WSHub, job: Job, *, delete_raw: bool = False) -> None:
    """Move a non-terminal job to `abandoned` and tell the ripper to clean up.

    Two cases the ripper handles via the `job.abandoned` WS command:
      * AWAITING_USER_ID / AWAITING_REVIEW — the ripper is parked; the waiter
        polls, sees the non-matching status, exits cleanly.
      * RIPPING — the ripper has an active scan/identify/rip pipeline. The
        WS handler cancels the asyncio task, which kills the makemkvcon
        subprocess so file handles release on `/raw/<id>/`.

    `delete_raw` is plumbed in the WS payload because only the ripper has
    `/raw` mounted; doing the rmtree here would silently no-op. Even when
    there's no active task, the ripper still runs the rmtree against any
    orphaned partial-rip directory. The staged copies live under the
    backend's own mount, so the backend removes `<staging>/<id>/` itself.

    `eject` is true only when this job is the drive's current job: an idle
    ripper gives back a seated disc only on the backend's word that it
    belongs to the abandoned job.
    """
    if delete_raw:
        # Before the staging folder goes, so a running copy cannot recreate files inside it.
        await cancel_job_staging(job.id)
    job.status = JobStatus.ABANDONED
    db.add(job)
    # A parked application would otherwise promise "applies when the rip
    # finishes" for a rip that never will.
    await cancel_parked_applications(db, job)
    await db.flush()
    if delete_raw:
        await asyncio.to_thread(remove_staging_dir, job.id, staging_root(settings))

    payload: dict[str, Any] = {
        "job_id": job.id,
        "drive_id": job.drive_id,
        "status": job.status.value,
        "delete_raw": delete_raw,
        "eject": await _eject_on_abandon(db, job),
    }
    # Tell the ripper: cancel any active rip on this drive matching the
    # job, optionally rmtree /raw/<id>/. Also wakes a parked
    # `_await_resolution` waiter (handler treats the message as a generic
    # "drive state changed; re-poll" signal).
    await hub.emit(
        topic=f"ripper.commands.{job.drive_id}",
        event_type="job.abandoned",
        payload=payload,
        job_id=job.id,
        session=db,
    )
    await hub.emit(
        topic="ripper.events",
        event_type="rip.abandoned",
        payload=payload,
        job_id=job.id,
        session=db,
    )
