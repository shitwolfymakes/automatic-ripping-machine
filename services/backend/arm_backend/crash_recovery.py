"""Crash recovery.

`reset_job_for_recovery` resets a single RIPPING job's unsettled tracks
back to `queued` (incrementing `attempts`) and stamps `resumed_from_crash`
on the job. On a DVD / Blu-ray title rip, a `done` track whose file is still
on disk at its recorded size stays `done`: the resumed rip skips it instead of
ripping it again. The CD, data and backup rips read the whole disc again, so
their `done` tracks are queued like the rest.
Idempotent: a track already at `queued` is left alone, so re-running the
helper neither inflates `attempts` nor double-stamps. A track that was
`done` and is ripped again loses its stage row: its staged copy is of the
rip being redone. The caller removes the returned files after its commit.

`sweep_in_flight_jobs` finds every job with `status='ripping'` and feeds
each through `reset_job_for_recovery`. Used both at backend startup
(lifespan hook) and on-demand from the per-job `/resume` endpoint.

A backend restart is not a rip crash: the ripper is a separate container
and keeps ripping. The startup sweep is told which drives' rippers the boot
reconcile adopted and when each container started (`should_recover`). A
job is left alone only when its ripper container has been running since
before the rip began (`job.started_at`, stamped each time a ripper starts a
rip attempt: rip-start and `/resume`); a container that is gone, or that started after the
rip began (a ripper restarted mid-rip only resumes through `/resume`, which
its boot probe may never reach), is the real crash and the job is reset.
`/resume` is the ripper itself asking, so it always resets.
"""

from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import Callable, Mapping
from datetime import datetime
from pathlib import Path
from typing import NamedTuple

from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from arm_backend.staging import drop_stages, unlink_staged_copies
from arm_backend.utils import as_utc
from arm_common import Job, JobStatus, TrackStatus
from arm_common.enums import UNRIPPED_TRACK_STATUSES
from arm_common.models import Track
from arm_common.rip_route import keeps_settled_titles

logger = logging.getLogger("arm_backend.crash_recovery")


def _finished_file_intact(track: Track) -> bool:
    """Whether a DONE track's file is on disk at the size the rip recorded.

    MakeMKV writes a title's final size only when it closes the file, so a
    matching size tells a finished file from one a crash cut short. Runs in a
    thread: the raw folder may be on NFS, where a stat can block.
    """
    if track.output_path is None or track.size_bytes is None:
        return False
    try:
        return os.stat(track.output_path).st_size == track.size_bytes
    except OSError:
        return False


class RecoveryReset(NamedTuple):
    """What `reset_job_for_recovery` did: tracks re-queued, and staged copies to remove after the commit."""

    touched: int
    released: list[Path]


async def reset_job_for_recovery(db: AsyncSession, job: Job) -> RecoveryReset:
    """Reset one job for crash recovery. Caller commits, then passes `released`
    to `unlink_staged_copies`.

    - Set `job.resumed_from_crash = True` (no-op if already true).
    - For every track on the job that is not QUEUED, SKIPPED or CANCELLED (never to be read, so nothing to redo),
      set status to QUEUED and increment `attempts`. Tracks already QUEUED are left alone (idempotent re-runs do not inflate
      counters). A DONE track whose file is intact is kept DONE when the job's rip skips finished titles
      (`keeps_settled_titles`); on a rip that reads the whole disc again it is queued, since the ripper would
      rewrite its file and report it again.
    - Drop the stage rows of the DONE tracks set back to QUEUED.
    """
    job.resumed_from_crash = True
    all_tracks = (await db.execute(select(Track).where(col(Track.job_id) == job.id))).scalars().all()
    keeps = keeps_settled_titles(job.disc_type, [t.kind for t in all_tracks])
    touched = 0
    redone: list[str] = []
    for track in all_tracks:
        if track.status == TrackStatus.QUEUED or track.status in UNRIPPED_TRACK_STATUSES:
            continue
        if keeps and track.status == TrackStatus.DONE and await asyncio.to_thread(_finished_file_intact, track):
            continue
        if track.status == TrackStatus.DONE:
            redone.append(track.id)
        track.status = TrackStatus.QUEUED
        track.attempts = (track.attempts or 0) + 1
        touched += 1
    if touched:
        logger.info(
            "crash recovery: job_id=%s reset %d track(s) to queued",
            job.id,
            touched,
        )
    return RecoveryReset(touched, await drop_stages(db, redone))


def ripper_predates_rip(container_started_at: datetime | None, rip_started_at: datetime | None) -> bool:
    """Whether the ripper container has been running since before the rip
    began. An unknown time on either side answers False."""
    if container_started_at is None or rip_started_at is None:
        return False
    return as_utc(container_started_at) < as_utc(rip_started_at)


def should_recover(job: Job, adopted: Mapping[str, datetime | None]) -> bool:
    """Whether a RIPPING job at backend startup is a crashed rip. `adopted`
    maps each drive whose running ripper the boot reconcile adopted to when
    that container started. Only a ripper running since before the rip began
    is still ripping it."""
    if job.drive_id is None or job.drive_id not in adopted:
        return True
    return not ripper_predates_rip(adopted[job.drive_id], job.started_at)


async def sweep_in_flight_jobs(db_factory: Callable[[], AsyncSession], adopted: Mapping[str, datetime | None]) -> int:
    """Run `reset_job_for_recovery` against every RIPPING job that
    `should_recover` calls crashed (`adopted` is the boot reconcile's adopted
    drives and their containers' start times). Single transaction. Returns
    the number of jobs reset.

    Accepts a session factory rather than a live session because this is
    called from the FastAPI lifespan, before the request scope exists.
    """
    async with db_factory() as session:
        return await _sweep(session, adopted)


async def _sweep(db: AsyncSession, adopted: Mapping[str, datetime | None]) -> int:
    ripping = (await db.execute(select(Job).where(col(Job.status) == JobStatus.RIPPING))).scalars().all()
    jobs = [job for job in ripping if should_recover(job, adopted)]
    if not jobs:
        return 0
    released: list[Path] = []
    for job in jobs:
        released += (await reset_job_for_recovery(db, job)).released
    await db.commit()
    unlink_staged_copies(released)
    logger.info("crash recovery sweep: reset %d in-flight job(s)", len(jobs))
    return len(jobs)
