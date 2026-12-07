"""Remove a job's raw rip once its sessions are done (#887).

Each session carries `remove_raw_on_complete`. When a session application
settles DONE and its session has the option on, the job's `/raw/<job_id>/`
folder is removed, but only once nothing else needs it:

- another application on the job still in flight waits; its own settle runs
  this again, and the DONE application that asked still counts then;
- an application that ended FAILED or DONE_PARTIAL keeps the raw files, so a
  retry can read them;
- the rip itself must have finished (the job is in a terminal status).

The backend mounts the raw root (as it does for DELETE /api/jobs), so the
rmtree runs here, off the event loop.
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import TYPE_CHECKING

from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from arm_backend.config import settings
from arm_backend.job_files import remove_job_raw_dir
from arm_common import Job, Session
from arm_common.enums import TERMINAL_JOB_STATUSES, SessionApplicationStatus
from arm_common.models import SessionApplication

if TYPE_CHECKING:
    from arm_backend.transcode_apply import AggregateOutcome

logger = logging.getLogger(__name__)

_SETTLED: frozenset[SessionApplicationStatus] = frozenset(
    {
        SessionApplicationStatus.DONE,
        SessionApplicationStatus.DONE_PARTIAL,
        SessionApplicationStatus.FAILED,
        SessionApplicationStatus.CANCELLED,
    }
)
_NEEDS_RAW_FOR_RETRY: frozenset[SessionApplicationStatus] = frozenset(
    {SessionApplicationStatus.DONE_PARTIAL, SessionApplicationStatus.FAILED}
)


async def raw_removal_due(db: AsyncSession, job_id: str) -> bool:
    """Whether the job's sessions call for removing its raw folder now."""
    job = (await db.execute(select(Job).where(col(Job.id) == job_id))).scalar_one_or_none()
    if job is None or job.status not in TERMINAL_JOB_STATUSES:
        return False
    apps = (
        (await db.execute(select(SessionApplication).where(col(SessionApplication.job_id) == job_id))).scalars().all()
    )
    if any(a.status not in _SETTLED for a in apps):
        return False
    if any(a.status in _NEEDS_RAW_FOR_RETRY for a in apps):
        return False
    done_session_ids = {a.session_id for a in apps if a.status == SessionApplicationStatus.DONE}
    if not done_session_ids:
        return False
    sessions = (await db.execute(select(Session).where(col(Session.id).in_(done_session_ids)))).scalars().all()
    return any(s.remove_raw_on_complete for s in sessions)


async def remove_raw_after_sessions(db: AsyncSession, job_id: str) -> None:
    """Remove the job's raw folder when `raw_removal_due`. Called after a settle
    commits; a failure is logged, never raised into the caller."""
    try:
        if not await raw_removal_due(db, job_id):
            return
        removed = await asyncio.to_thread(remove_job_raw_dir, job_id, Path(settings.RAW_ROOT))
    except Exception:
        logger.exception("raw cleanup after sessions failed job_id=%s", job_id)
        return
    logger.info("raw cleanup after sessions job_id=%s raw_dir_removed=%d", job_id, removed)


async def remove_raw_when_session_settled(
    db: AsyncSession, application: SessionApplication, outcome: AggregateOutcome
) -> None:
    """The settle hook beside `log_session_settled`: after a committed terminal
    transition, remove the job's raw folder when its sessions call for it;
    nothing when the application did not settle. Never raises."""
    if outcome.event_type is not None:
        await remove_raw_after_sessions(db, application.job_id)
