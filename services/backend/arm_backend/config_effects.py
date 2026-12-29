"""What an identity-source config change sets off after it is committed: every live job settled and placed again."""

import logging

from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from arm_backend.identify.orchestrator import IdentifyOrchestrator
from arm_common import Job, JobStatus, SessionApplication
from arm_common.enums import NON_TERMINAL_JOB_STATUSES

logger = logging.getLogger("arm_backend.config_effects")

# Ripped jobs are re-resolved only while no session has been applied: once
# transcodes exist their output paths were built from the identity as it was.
_RERESOLVE_JOB_STATUSES = NON_TERMINAL_JOB_STATUSES | {JobStatus.RIPPED_AWAITING_IDENTIFY}
_RERESOLVE_IF_UNAPPLIED_STATUSES = frozenset({JobStatus.RIPPED, JobStatus.RIPPED_PARTIAL})


async def reresolve_identity(session: AsyncSession, orchestrator: IdentifyOrchestrator) -> None:
    """Settle every live job again after the source settings changed, and place it again (a newly enabled
    episode source has no stored claims yet). Per job: lock, then `replace`, which settles, commits, emits and
    schedules placement. A failure is logged and skipped; the PATCH has already committed and never fails here."""
    try:
        candidates = [
            (job.id, job.status)
            for job in (
                await session.execute(
                    select(Job).where(
                        col(Job.status).in_(list(_RERESOLVE_JOB_STATUSES | _RERESOLVE_IF_UNAPPLIED_STATUSES))
                    )
                )
            )
            .scalars()
            .all()
        ]
        applied = {
            application.job_id
            for application in (
                await session.execute(
                    select(SessionApplication).where(
                        col(SessionApplication.job_id).in_([job_id for job_id, _ in candidates])
                    )
                )
            )
            .scalars()
            .all()
        }
    except Exception:  # noqa: BLE001 - never fail the config PATCH
        logger.warning("identity source change: listing live jobs failed", exc_info=True)
        return
    job_ids = [
        job_id
        for job_id, job_status in candidates
        if job_status not in _RERESOLVE_IF_UNAPPLIED_STATUSES or job_id not in applied
    ]
    for job_id in job_ids:
        try:
            job = (
                await session.execute(
                    select(Job).where(col(Job.id) == job_id).with_for_update().execution_options(populate_existing=True)
                )
            ).scalar_one_or_none()
            if job is None:
                continue
            await orchestrator.replace(session, job, trigger="settings")
        except Exception:  # noqa: BLE001 - one job must not stop the rest
            await session.rollback()
            logger.warning("identity source change: re-resolving job_id=%s failed", job_id, exc_info=True)
    if job_ids:
        logger.info("identity source change: re-resolved %d live job(s)", len(job_ids))
