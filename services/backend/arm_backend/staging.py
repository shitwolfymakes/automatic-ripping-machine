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
    relative = Path(track.output_path).relative_to(Path(settings.RAW_ROOT) / track.job_id)
    return staging_root(settings) / track.job_id / relative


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

    Skips tracks without an output file. Flushes and emits `stage.queued` per new row; does not commit.
    Returns the rows it created."""
    existing = await _staged_track_ids(db, [t.id for t in tracks])
    created = [row for t in tracks if t.id not in existing and (row := _new_stage_row(settings, t)) is not None]
    if not created:
        return []
    db.add_all(created)
    await db.flush()
    if hub is not None:
        for stage in created:
            await emit_stage_event(hub, db, "stage.queued", stage)
    return created


async def _all_tasks_done(db: AsyncSession, track_id: str) -> bool:
    """True when the track has transcode tasks and every one is DONE."""
    tasks = (
        (await db.execute(select(TranscodeTask).where(col(TranscodeTask.source_track_id) == track_id))).scalars().all()
    )
    return bool(tasks) and all(t.status == TranscodeTaskStatus.DONE for t in tasks)


def unlink_staged_copy(path: Path | None) -> None:
    """Remove a released staged file, after the transaction that dropped its row committed.

    `None` (nothing was released) is a no-op; a copy already gone or one that won't unlink is logged, not raised."""
    if path is None:
        return
    try:
        path.unlink(missing_ok=True)
    except OSError as exc:
        logger.warning("staged copy not removed path=%s: %s", path, exc)


async def release_if_settled(db: AsyncSession, track_id: str) -> Path | None:
    """Delete the track's stage row once every transcode task for the track is DONE; return the file to unlink.

    A FAILED or live task keeps the row, so a retry needs no re-copy. Call it after a task reached DONE
    (flushed). The row delete joins the caller's transaction; the caller commits, then passes the returned
    path to `unlink_staged_copy`, so a failed commit never leaves a STAGED row without its file."""
    stage = await stage_for_track(db, track_id)
    if stage is None or not await _all_tasks_done(db, track_id):
        return None
    await db.delete(stage)
    return Path(stage.dest_path)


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
