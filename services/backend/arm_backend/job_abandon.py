"""The shared job-abandon transition: status -> ABANDONED, its parked
session applications cancelled, plus the two WS events, used by `routers/jobs.py` `abandon_job` and `iso_rips.cancel_iso_rip`
so the two callers never drift apart. Neither commits here — each caller
owns its own commit point.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from arm_backend.raw_cleanup_settings import resolve_delete_raw
from arm_backend.session_drain import cancel_parked_applications
from arm_common import Job, JobStatus

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from arm_backend.ws import WSHub


async def abandon_job_transition(db: AsyncSession, hub: WSHub, job: Job, *, delete_raw: bool | None = None) -> bool:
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
    the rmtree against any orphaned partial-rip directory. Returns the
    resolved `delete_raw`.
    """
    delete_raw = await resolve_delete_raw(db, delete_raw, "remove_raw_on_abandon")
    job.status = JobStatus.ABANDONED
    db.add(job)
    # A parked application would otherwise promise "applies when the rip
    # finishes" for a rip that never will.
    await cancel_parked_applications(db, job)
    await db.flush()

    payload: dict[str, Any] = {
        "job_id": job.id,
        "drive_id": job.drive_id,
        "status": job.status.value,
        "delete_raw": delete_raw,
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
    return delete_raw
