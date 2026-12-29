"""The shared job-abandon transition: status -> ABANDONED, its parked session applications cancelled, plus the WS
events. `routers/jobs.py` `abandon_job`, `iso_rips.cancel_iso_rip`, the ripper's `recovery-abandon` and
`disc-removed` endpoints and identify's replaced-disc cleanup all abandon through it, so they never drift apart.
Nothing in this module commits: each caller owns its commit point.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

from sqlmodel import col, select

from arm_backend.config import settings, staging_root
from arm_backend.job_files import remove_staging_dir
from arm_backend.raw_cleanup_settings import resolve_delete_raw
from arm_backend.session_drain import cancel_parked_applications
from arm_backend.stager import cancel_job_staging
from arm_common import Job, JobStatus
from arm_common.enums import PRE_RIP_JOB_STATUSES

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from arm_backend.ws import WSHub


def abandons_on_disc_removal(status: JobStatus) -> bool:
    """Whether a disc leaving the drive abandons a job in `status`: only a job still waiting to rip. A ripping job's
    rip handles drive loss itself, and a finished or abandoned one has nothing left to end."""
    return status in PRE_RIP_JOB_STATUSES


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


async def _command_ripper_abandon(db: AsyncSession, hub: WSHub, job: Job, payload: dict[str, Any]) -> None:
    """Tell the ripper: cancel any active rip on this drive matching the job, optionally rmtree /raw/<id>/, and
    give the disc back when `eject` says it is this job's. Also wakes a parked waiter, which re-polls the job."""
    await hub.emit(
        topic=f"ripper.commands.{job.drive_id}",
        event_type="job.abandoned",
        payload={**payload, "eject": await _eject_on_abandon(db, job)},
        job_id=job.id,
        session=db,
    )


async def abandon_job_transition(
    db: AsyncSession, hub: WSHub, job: Job, *, delete_raw: bool | None = None, command_ripper: bool = True
) -> bool:
    """Move a non-terminal job to `abandoned` and tell the ripper to clean up.

    Two cases the ripper handles via the `job.abandoned` WS command:
      * AWAITING_USER_ID / AWAITING_REVIEW — the ripper is parked; the waiter
        polls, sees the non-matching status, exits cleanly.
      * RIPPING — the ripper has an active scan/identify/rip pipeline. The
        WS handler cancels the asyncio task, which kills the makemkvcon
        subprocess so file handles release on `/raw/<id>/`.

    `delete_raw` is plumbed in the WS payload because the ripper must stop
    makemkvcon before the rmtree. Left as None, the `remove_raw_on_abandon`
    setting decides. Even when there's no active task, the ripper still runs
    the rmtree against any orphaned partial-rip directory. The staged copies
    live under the backend's own mount and nothing reads them once the job is
    abandoned, so the backend stops its staging and removes `<staging>/<id>/`
    whatever `delete_raw` says. Returns the resolved `delete_raw`.

    `eject` is true only when this job is the drive's current job: an idle
    ripper gives back a seated disc only on the backend's word that it
    belongs to the abandoned job.

    `command_ripper=False` skips the `job.abandoned` command when the ripper
    itself asked for the abandon and has already stopped working on the job.
    Nothing then removes raw files, so `delete_raw` resolves to False.
    """
    delete_raw = await resolve_delete_raw(db, delete_raw, "remove_raw_on_abandon") if command_ripper else False
    # Before the staging folder goes, so a running copy cannot recreate files inside it.
    await cancel_job_staging(job.id)
    job.status = JobStatus.ABANDONED
    db.add(job)
    # A parked application would otherwise promise "applies when the rip
    # finishes" for a rip that never will.
    await cancel_parked_applications(db, job)
    await db.flush()
    await asyncio.to_thread(remove_staging_dir, job.id, staging_root(settings))

    payload: dict[str, Any] = {
        "job_id": job.id,
        "drive_id": job.drive_id,
        "status": job.status.value,
        "delete_raw": delete_raw,
    }
    if command_ripper:
        await _command_ripper_abandon(db, hub, job, payload)
    await hub.emit(
        topic="ripper.events",
        event_type="rip.abandoned",
        payload=payload,
        job_id=job.id,
        session=db,
    )
    return delete_raw


async def abandon_jobs_whose_disc_was_replaced(db: AsyncSession, hub: WSHub, drive_id: str) -> list[Job]:
    """A different disc is being identified on this drive, so the drive's jobs still waiting to rip lost their disc:
    abandon each, with no ripper command (the ripper is the caller). Returns the abandoned jobs, for the caller to
    log once its commit makes the abandon durable."""
    on_drive = (await db.execute(select(Job).where(col(Job.drive_id) == drive_id))).scalars().all()
    replaced = [job for job in on_drive if abandons_on_disc_removal(job.status)]
    for job in replaced:
        await abandon_job_transition(db, hub, job, command_ripper=False)
    return replaced
