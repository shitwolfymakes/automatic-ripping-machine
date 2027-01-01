"""Evicting the colliding tasks a session apply with overwrite takes over: its own job's, and replaced earlier rips'."""

from __future__ import annotations

from collections.abc import Collection, Mapping

from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from arm_common import SessionApplication, TranscodeTask, TranscodeTaskStatus


async def evict_colliding_tasks(db: AsyncSession, paths_by_job: Mapping[str, Collection[str]]) -> None:
    """Delete each job's live tasks at its own soon-to-be-reused paths: `paths_by_job` maps a job id to the paths
    it may lose tasks at.

    Called on the overwrite=True branch of an apply. We delete the QUEUED/DONE/FAILED/CANCELLED rows at those
    paths so the new fan-out doesn't trip the partial unique index on `output_path`. IN_PROGRESS at the same
    path is a hard refusal: a live transcoder is actively writing and can't be safely displaced; the user should
    cancel that task explicitly first.

    Scoped per job: the applying job at every colliding path, and an earlier rip of the same disc the apply
    replaces only at the paths it holds, so a replaced job's other rows (a failed task at a path it never wrote,
    say) stay. The caller decides which jobs may be named; a collision owned by any other job is reported as a
    hard `skipped_reason="collisions"` before this function is called, even when overwrite=True.

    Empty `session_applications` left behind (all their tasks evicted) get cleaned up here so the JobDetail page
    doesn't accumulate husk rows on every re-apply.
    """
    rows: list[TranscodeTask] = []
    for job_id, paths in paths_by_job.items():
        rows.extend(await _tasks_at(db, job_id, paths))
    if not rows:
        # FS-only collision (no DB row to evict): atomic_output will clobber the on-disk file via the
        # .arm-inprogress rename dance.
        return
    in_progress = [r for r in rows if r.status == TranscodeTaskStatus.IN_PROGRESS]
    if in_progress:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"refusing overwrite: {len(in_progress)} task(s) still in_progress at "
                "colliding paths — cancel them first, then re-apply"
            ),
        )

    affected_app_ids = {r.session_application_id for r in rows}
    for row in rows:
        await db.delete(row)
    await db.flush()

    # Drop session_applications that now have zero remaining tasks. If any
    # other tasks still link to the application, leave it alone.
    for app_id in affected_app_ids:
        remaining = (
            await db.execute(select(TranscodeTask).where(col(TranscodeTask.session_application_id) == app_id).limit(1))
        ).scalar_one_or_none()
        if remaining is not None:
            continue
        app = (
            await db.execute(select(SessionApplication).where(col(SessionApplication.id) == app_id))
        ).scalar_one_or_none()
        if app is not None:
            await db.delete(app)
    await db.flush()


async def _tasks_at(db: AsyncSession, job_id: str, paths: Collection[str]) -> list[TranscodeTask]:
    """`job_id`'s tasks at `paths` that an eviction concerns: the evictable ones and the running ones it refuses."""
    application_ids = [
        row.id
        for row in (
            await db.execute(select(SessionApplication.id).where(col(SessionApplication.job_id) == job_id))
        ).all()
    ]
    if not application_ids or not paths:
        # A job that never fanned out a task holds nothing to evict.
        return []
    return list(
        (
            await db.execute(
                select(TranscodeTask)
                .where(col(TranscodeTask.output_path).in_(tuple(paths)))
                .where(col(TranscodeTask.session_application_id).in_(application_ids))
                .where(col(TranscodeTask.status).in_((*_EVICTABLE_STATES, TranscodeTaskStatus.IN_PROGRESS)))
            )
        )
        .scalars()
        .all()
    )


_EVICTABLE_STATES: tuple[TranscodeTaskStatus, ...] = (
    TranscodeTaskStatus.QUEUED,
    TranscodeTaskStatus.DONE,
    TranscodeTaskStatus.FAILED,
    TranscodeTaskStatus.CANCELLED,
)
