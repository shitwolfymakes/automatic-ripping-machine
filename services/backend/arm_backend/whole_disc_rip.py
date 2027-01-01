"""Copying a disc MakeMKV could not read: the whole disc dumped with dd, as a data disc or a full-disc ISO image.

The card of a structure-scan Blu-ray whose title read failed offers these in place of Start. Each routes the job
through a built-in session and swaps its titles for the one whole-disc dump that session's rip preset takes; the
rip itself is the dd path a data disc takes (`arm_ripper.rip.dispatcher`), and rip-complete applies the session.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal

from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from arm_backend.identify.resolve.claims import record_preset
from arm_backend.job_events import log_whole_disc_rip
from arm_backend.stored_scan import stored_scan
from arm_backend.title_map_service import NotAStructureScan
from arm_backend.track_selection import select_tracks
from arm_common import DiscType, Job, RipPreset, Session
from arm_common.models import Track

WholeDiscCopy = Literal["data", "iso"]

# The built-in session each copy routes through: the data disc's copy, or the full-disc dump.
SESSION_BY_COPY: dict[WholeDiscCopy, str] = {"data": "ses_builtin_data_copy", "iso": "ses_builtin_iso_dump"}


class WholeDiscSessionMissing(Exception):
    """The built-in session (or its rip preset) for the copy is not seeded."""


async def switch_to_whole_disc(db: AsyncSession, job: Job, copy_as: WholeDiscCopy) -> None:
    """Route the job through the built-in session for `copy_as` and replace its tracks with the single whole-disc
    dump that session's rip preset selects: `data` selects as for a data disc, `iso` as the ISO preset does for a
    DVD or Blu-ray. Flushes; the caller commits (starting the rip).

    Raises WholeDiscSessionMissing when the session or its rip preset is not seeded, and NotAStructureScan for a
    job with no stored scan (the copy is offered once a title read failed, which takes a structure scan, so the
    route never gets here).
    """
    session_id = SESSION_BY_COPY[copy_as]
    sess = (await db.execute(select(Session).where(col(Session.id) == session_id))).scalar_one_or_none()
    preset = (
        None
        if sess is None
        else (await db.execute(select(RipPreset).where(col(RipPreset.id) == sess.rip_preset_id))).scalar_one_or_none()
    )
    if preset is None:
        raise WholeDiscSessionMissing(session_id)
    scan = stored_scan(job)
    if scan is None:
        raise NotAStructureScan(job.id)
    if copy_as == "data":
        scan = scan.model_copy(update={"disc_type": DiscType.DATA})
    dump = select_tracks(job.id, scan, preset)
    for old in (await db.execute(select(Track).where(col(Track.job_id) == job.id))).scalars().all():
        await db.delete(old)
    db.add_all(dump)
    job.pending_session_id = session_id
    record_preset(job, dump, now=datetime.now(timezone.utc))
    db.add(job)
    await db.flush()
    log_whole_disc_rip(job, copy_as, session_id)
