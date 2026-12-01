"""Stage a track as soon as it finishes ripping, while later titles still rip.

Every finished track is staged while the stager runs, except a disabled (excluded) one. No session, route
or auto-apply decides it, and a job held for review stages too: identity edits never change which file a
track is. A session's fan-out later finds the row already there."""

from __future__ import annotations

import logging
from collections.abc import Sequence

from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from arm_backend.config import settings
from arm_backend.stager import stager_running, wake_active_stager
from arm_backend.staging import ensure_stage_rows
from arm_backend.ws import WSHub
from arm_common import Job, Track, TrackStage

logger = logging.getLogger("arm_backend.early_staging")


async def _queue_stages(db: AsyncSession, hub: WSHub, tracks: Sequence[Track]) -> list[TrackStage]:
    """Queue a stage row for each enabled track that has none, while the stager runs; returns the new rows.

    Flushes; does not commit."""
    if not stager_running():
        return []
    return await ensure_stage_rows(db, settings, [t for t in tracks if not t.excluded], hub)


async def stage_finished_track(db: AsyncSession, hub: WSHub, track: Track) -> None:
    """Queue a stage row for a track that just finished ripping, unless it is disabled or no stager runs.

    Commits when it queued one. Never raises: staging is a head start for the transcode, not part of the rip."""
    try:
        job = (await db.execute(select(Job).where(col(Job.id) == track.job_id))).scalar_one_or_none()
        if job is None:
            return
        if await _queue_stages(db, hub, [track]):
            await db.commit()
            wake_active_stager()
    except Exception as exc:  # noqa: BLE001 - must never fail the track's DONE update
        await db.rollback()
        logger.warning("early staging skipped track_id=%s: %s", track.id, exc)
