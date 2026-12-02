"""Load the session applications and transcode tasks of a set of jobs.

Shared by the job views (transcode progress, `can_delete`) and the job delete
check, so both see the same tasks. Single-table queries rather than a join,
which FakeSession can't evaluate.
"""

from collections.abc import Collection, Iterable

from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from arm_backend.gpu_claim import gpu_claimed_task_ids
from arm_common import SessionApplication, TranscodeTaskStatus
from arm_common.models import TranscodeTask


async def apps_and_tasks_for(
    session: AsyncSession, job_ids: Collection[str], *, lock_tasks: bool = False
) -> tuple[dict[str, list[SessionApplication]], dict[str, list[TranscodeTask]]]:
    """The session applications and transcode tasks of the given jobs, grouped by job id.

    `lock_tasks` selects the tasks FOR UPDATE, holding their row locks until
    the transaction ends. They are taken in (created_at, id) order, the order
    the dispatcher locks queued tasks in, so a dispatcher pass and a locking
    caller never wait on each other in a cycle.
    """
    if not job_ids:
        return {}, {}
    sa_rows = (
        (await session.execute(select(SessionApplication).where(col(SessionApplication.job_id).in_(tuple(job_ids)))))
        .scalars()
        .all()
    )
    sas_by_job: dict[str, list[SessionApplication]] = {}
    for sa in sa_rows:
        sas_by_job.setdefault(sa.job_id, []).append(sa)
    job_of = {sa.id: sa.job_id for sa in sa_rows}
    if not job_of:
        return sas_by_job, {}
    query = select(TranscodeTask).where(col(TranscodeTask.session_application_id).in_(tuple(job_of)))
    if lock_tasks:
        query = query.order_by(col(TranscodeTask.created_at), col(TranscodeTask.id)).with_for_update()
    task_rows = (await session.execute(query)).scalars().all()
    tasks_by_job: dict[str, list[TranscodeTask]] = {}
    for t in task_rows:
        tasks_by_job.setdefault(job_of[t.session_application_id], []).append(t)
    return sas_by_job, tasks_by_job


async def gpu_claimed_queued_tasks(session: AsyncSession, tasks: Iterable[TranscodeTask]) -> set[str]:
    """The ids of the queued tasks among `tasks` that a GPU row is claimed by."""
    return await gpu_claimed_task_ids(session, [t.id for t in tasks if t.status == TranscodeTaskStatus.QUEUED])
