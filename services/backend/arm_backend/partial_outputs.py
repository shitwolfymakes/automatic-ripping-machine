"""The partial output a transcode task leaves behind: `<output>.arm-inprogress`.

A transcoder writes its output beside the final path and renames it on a clean
finish (`arm_common.fileops.atomic_output`); an encode that stops early leaves
the partial in place, and the task's row names it. The Backend removes the
partial once the task is gone for good: at startup for every task that stopped
before finishing, and when a cancel or a delete removes a task row that is not
DONE. Only this database's tasks are looked at: another ARM may share the media
folder, and a partial no task here owns can be its running encode. Two tasks
of this ARM naming one path are an old attempt and a new one, so the path
stays while any running task writes it.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Sequence
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from arm_common import Track, TranscodeTask, TranscodeTaskStatus
from arm_common.fileops import inprogress_path, remove_path
from arm_common.path_containment import safe_join

logger = logging.getLogger(__name__)


def remove_partial_output(media_root: Path, output_path: str) -> bool:
    """Delete the partial file or folder beside `output_path`; True when there was one and it is gone.

    The partial is named the way its writers name it (`inprogress_path` of the joined final path), so a
    folder output written as `Title/` is found, and a partial that is a symlink is unlinked, not followed."""
    try:
        path = inprogress_path(safe_join(media_root, output_path))
        if not path.exists():
            return False
        remove_path(path)
    except (OSError, ValueError) as exc:
        logger.warning("failed to delete arm-inprogress orphan output_path=%s err=%s", output_path, exc)
        return False
    logger.info("swept arm-inprogress orphan path=%s", path)
    return True


def partial_output_paths(tasks: Iterable[TranscodeTask], writing: Iterable[TranscodeTask]) -> list[str]:
    """The output paths of `tasks` whose partials may go, each once, sorted.

    A done task has none (it renamed its partial away), and a path a task in
    `writing` still produces stays."""
    live = {task.output_path for task in writing}
    return sorted(
        {
            task.output_path
            for task in tasks
            if task.output_path and task.status != TranscodeTaskStatus.DONE and task.output_path not in live
        }
    )


async def tasks_in_progress(db: AsyncSession, *, except_ids: Iterable[str] = ()) -> list[TranscodeTask]:
    """The tasks a transcoder is writing for, other than `except_ids`."""
    skip = set(except_ids)
    rows = (
        (await db.execute(select(TranscodeTask).where(col(TranscodeTask.status) == TranscodeTaskStatus.IN_PROGRESS)))
        .scalars()
        .all()
    )
    return [task for task in rows if task.id not in skip]


async def stopped_tasks(db: AsyncSession) -> list[TranscodeTask]:
    """The tasks that stopped before finishing: neither done nor being written."""
    stopped = [
        status
        for status in TranscodeTaskStatus
        if status not in (TranscodeTaskStatus.DONE, TranscodeTaskStatus.IN_PROGRESS)
    ]
    return list((await db.execute(select(TranscodeTask).where(col(TranscodeTask.status).in_(stopped)))).scalars().all())


async def job_tasks(db: AsyncSession, job_id: str) -> list[TranscodeTask]:
    """Every transcode task of the job's tracks."""
    track_ids = [row.id for row in (await db.execute(select(Track.id).where(col(Track.job_id) == job_id))).all()]
    if not track_ids:
        return []
    return list(
        (await db.execute(select(TranscodeTask).where(col(TranscodeTask.source_track_id).in_(track_ids))))
        .scalars()
        .all()
    )


async def remove_partial_outputs(db: AsyncSession, media_root: Path, tasks: Sequence[TranscodeTask]) -> int:
    """Remove the partials of `tasks`, which stopped for good or are about to be deleted.

    A path another running task writes stays. Returns the number removed."""
    if not tasks or not media_root.exists():
        return 0
    writing = await tasks_in_progress(db, except_ids=[task.id for task in tasks])
    return sum(remove_partial_output(media_root, path) for path in partial_output_paths(tasks, writing))
