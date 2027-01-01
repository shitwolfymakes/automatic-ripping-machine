"""Stage rows: the DB side of copying ripped tracks from /raw into staging.

Pure DB helpers. The copy itself is `arm_backend.stager`."""

from __future__ import annotations

import logging
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from arm_backend.config import Settings, staging_root
from arm_backend.transcode_apply import requeue_failed_task
from arm_common import StageStatus, Track, TrackKind, TrackStage, TranscodeTask, TranscodeTaskStatus
from arm_common.models._columns import enum_value_str

if TYPE_CHECKING:
    from arm_backend.ws.hub import WSHub

logger = logging.getLogger("arm_backend.staging")

STAGING_EVENTS_TOPIC = "staging.events"

# How an encode task failed because its source's stage failed starts; a stage retry requeues those tasks.
STAGE_FAILED_TASK_ERROR = "staging the source failed"


def stage_failed_task_error(stage: TrackStage) -> str:
    """The `last_error` of an encode task failed because `stage` failed."""
    return f"{STAGE_FAILED_TASK_ERROR}: {stage.last_error or 'no reason recorded'}"


def dest_path_for(settings: Settings, track: Track) -> Path:
    """`<staging root>/<job_id>/<the track's path under its raw job dir>`.

    Raises ValueError when the track has no output path or it lies outside `<raw>/<job_id>`."""
    if not track.output_path:
        raise ValueError(f"track {track.id} has no output_path")
    return staged_path_for_source(settings, track.job_id, track.output_path)


def staged_path_for_source(settings: Settings, job_id: str, source: str) -> Path:
    """Where the raw file `source` of job `job_id` is staged; ValueError when it lies outside `<raw>/<job_id>`."""
    return staging_root(settings) / job_id / Path(source).relative_to(Path(settings.RAW_ROOT) / job_id)


def stage_payload(stage: TrackStage) -> dict[str, Any]:
    """The payload every `staging.events` event carries."""
    return {
        "track_id": stage.track_id,
        "job_id": stage.job_id,
        "stage_id": stage.id,
        "status": enum_value_str(stage.status),
        "attempts": stage.attempts,
        "last_error": stage.last_error,
        "bytes_durable": stage.bytes_durable,
        "linked": stage.linked,
    }


async def emit_stage_event(hub: WSHub, db: AsyncSession, event_type: str, stage: TrackStage) -> None:
    """Persist and publish a `staging.events` event for `stage` on `db`'s transaction."""
    await hub.emit(
        topic=STAGING_EVENTS_TOPIC,
        event_type=event_type,
        payload=stage_payload(stage),
        job_id=stage.job_id,
        track_id=stage.track_id,
        session=db,
    )


async def stage_for_track(db: AsyncSession, track_id: str) -> TrackStage | None:
    """The track's stage row, if it has one."""
    return (await db.execute(select(TrackStage).where(col(TrackStage.track_id) == track_id))).scalar_one_or_none()


def _new_stage_row(settings: Settings, track: Track) -> TrackStage | None:
    """A PENDING row for `track`, or None when the track can't be staged (no file, a folder, a stray path)."""
    if not track.output_path or track.kind == TrackKind.DISC_BACKUP:
        return None
    try:
        dest = dest_path_for(settings, track)
    except ValueError:
        logger.warning("stage skipped track_id=%s: output_path %s is outside its raw dir", track.id, track.output_path)
        return None
    return TrackStage(
        track_id=track.id,
        job_id=track.job_id,
        status=StageStatus.PENDING,
        source_path=track.output_path,
        dest_path=str(dest),
    )


async def _staged_track_ids(db: AsyncSession, track_ids: list[str]) -> set[str]:
    """The ids among `track_ids` that already have a stage row, whatever its status."""
    rows = await db.execute(select(TrackStage.track_id).where(col(TrackStage.track_id).in_(track_ids)))
    return {str(r) for r in rows.scalars().all()}


async def ensure_stage_rows(
    db: AsyncSession, settings: Settings, tracks: Sequence[Track], hub: WSHub | None = None
) -> list[TrackStage]:
    """Insert a PENDING row for each track that has none; existing rows (any status) are left alone.

    Skips tracks without an output file and disabled (excluded) tracks, whose work is cancelled. Flushes and emits `stage.queued` per new row; does not commit.
    Returns the rows it created."""
    enabled = [t for t in tracks if not t.excluded]
    existing = await _staged_track_ids(db, [t.id for t in enabled])
    created = [row for t in enabled if t.id not in existing and (row := _new_stage_row(settings, t)) is not None]
    if not created:
        return []
    db.add_all(created)
    await db.flush()
    if hub is not None:
        for stage in created:
            await emit_stage_event(hub, db, "stage.queued", stage)
    return created


# Task statuses that mean the job is still transcoding.
_LIVE_TASK_STATUSES = (TranscodeTaskStatus.QUEUED, TranscodeTaskStatus.IN_PROGRESS)


async def _tasks_by_track(db: AsyncSession, track_ids: list[str]) -> dict[str, list[TranscodeTask]]:
    """The transcode tasks reading each of `track_ids`; a track without tasks is absent."""
    tasks = (
        (await db.execute(select(TranscodeTask).where(col(TranscodeTask.source_track_id).in_(track_ids))))
        .scalars()
        .all()
    )
    by_track: dict[str, list[TranscodeTask]] = {}
    for task in tasks:
        by_track.setdefault(task.source_track_id, []).append(task)
    return by_track


def _releasable(tasks: list[TranscodeTask], *, job_settled: bool) -> bool:
    """Whether no task will read the staged copy again: every task is DONE, or there is none and the job
    has stopped transcoding. A FAILED or CANCELLED task keeps it, so a retry needs no re-copy."""
    if not tasks:
        return job_settled
    return all(t.status == TranscodeTaskStatus.DONE for t in tasks)


async def has_other_unfinished_task(db: AsyncSession, track_id: str, task_id: str) -> bool:
    """Whether a task other than `task_id` on the track is not DONE, so may still read its staged copy.

    Mirrors `_releasable`: a queued, running, FAILED or CANCELLED task (its retry reads the stage) all count."""
    tasks = (await _tasks_by_track(db, [track_id])).get(track_id, [])
    return any(t.id != task_id and t.status != TranscodeTaskStatus.DONE for t in tasks)


def unlink_staged_copies(paths: Sequence[Path]) -> None:
    """Remove released staged files, after the transaction that dropped their rows committed.

    A copy already gone or one that won't unlink is logged, not raised."""
    for path in paths:
        try:
            path.unlink(missing_ok=True)
        except OSError as exc:
            logger.warning("staged copy not removed path=%s: %s", path, exc)


async def release_if_settled(db: AsyncSession, track_id: str) -> list[Path]:
    """Delete the stage rows of the track's job that no transcode task will read again; return the files.

    A track's row goes once every task for it is DONE; a FAILED or live task keeps it. Once none of the
    job's tasks is queued or in progress, the rows of tracks with no task at all go too (a track staged as
    it finished ripping that no session encodes). Call it after a task reached DONE or FAILED (flushed).
    The deletes join the caller's transaction; the caller commits, then passes the files to
    `unlink_staged_copies`, so a failed commit never leaves a STAGED row without its file."""
    track = (await db.execute(select(Track).where(col(Track.id) == track_id))).scalar_one_or_none()
    if track is None:
        return []
    stages = (await db.execute(select(TrackStage).where(col(TrackStage.job_id) == track.job_id))).scalars().all()
    if not stages:
        return []
    job_tracks = (await db.execute(select(Track).where(col(Track.job_id) == track.job_id))).scalars().all()
    tasks = await _tasks_by_track(db, [t.id for t in job_tracks])
    job_settled = not any(t.status in _LIVE_TASK_STATUSES for ts in tasks.values() for t in ts)
    released = [s for s in stages if _releasable(tasks.get(s.track_id, []), job_settled=job_settled)]
    for stage in released:
        await db.delete(stage)
    return [Path(s.dest_path) for s in released]


async def drop_stages(db: AsyncSession, track_ids: Sequence[str]) -> list[Path]:
    """Delete the stage rows of tracks that left DONE (re-queued to rip again); return their files.

    A staged copy holds the bytes of the rip being redone, so it must not be encoded. The deletes join the
    caller's transaction; the caller commits, then passes the files to `unlink_staged_copies`."""
    if not track_ids:
        return []
    stages = (await db.execute(select(TrackStage).where(col(TrackStage.track_id).in_(list(track_ids))))).scalars().all()
    for stage in stages:
        await db.delete(stage)
    return [Path(s.dest_path) for s in stages]


async def release_excluded_stage(db: AsyncSession, track_id: str, *, hub: WSHub | None = None) -> list[Path]:
    """Delete the stage row of a disabled (excluded) track, announcing `stage.released` on `hub`; return its file.

    The row stays while a queued or in-progress task still reads the copy (the exclude hook cancels those
    first, and `cancel_running` releases the row once a running one is gone). A row the stager is copying is
    deleted too. The delete joins the caller's transaction. Once it commits, the caller passes the files to
    `unlink_staged_copies` and stops a copy in flight with `cancel_track_staging` (the copy removes its own
    files)."""
    track = (await db.execute(select(Track).where(col(Track.id) == track_id))).scalar_one_or_none()
    if track is None or not track.excluded:
        return []
    stage = (
        await db.execute(select(TrackStage).where(col(TrackStage.track_id) == track_id).with_for_update())
    ).scalar_one_or_none()
    if stage is None:
        return []
    tasks = (await _tasks_by_track(db, [track_id])).get(track_id, [])
    if any(t.status in _LIVE_TASK_STATUSES for t in tasks):
        return []
    if hub is not None:
        await emit_stage_event(hub, db, "stage.released", stage)
    return await drop_stages(db, [track_id])


class StageNotRetryable(Exception):
    """The stage is not FAILED, so there is nothing to retry."""


async def retry_failed_stage(db: AsyncSession, hub: WSHub, stage: TrackStage) -> None:
    """Re-queue a FAILED stage with a fresh attempt budget, requeue the encode tasks its failure failed, and
    announce it. Flushes; does not commit.

    Raises `StageNotRetryable` for any other status."""
    if stage.status != StageStatus.FAILED:
        raise StageNotRetryable(enum_value_str(stage.status))
    stage.status = StageStatus.PENDING
    stage.attempts = 0
    for task in await _tasks_failed_by_stage(db, stage.track_id):
        await requeue_failed_task(db, hub, task)
    await db.flush()
    await emit_stage_event(hub, db, "stage.retried", stage)


async def _tasks_failed_by_stage(db: AsyncSession, track_id: str) -> list[TranscodeTask]:
    """The track's FAILED tasks whose error says its stage failed (only an encode task is failed so)."""
    failed = (
        (
            await db.execute(
                select(TranscodeTask).where(
                    col(TranscodeTask.source_track_id) == track_id,
                    col(TranscodeTask.status) == TranscodeTaskStatus.FAILED,
                )
            )
        )
        .scalars()
        .all()
    )
    return [t for t in failed if (t.last_error or "").startswith(f"{STAGE_FAILED_TASK_ERROR}:")]
