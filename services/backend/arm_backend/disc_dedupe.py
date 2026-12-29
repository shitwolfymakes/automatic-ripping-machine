"""Find an existing job to reuse for a re-scanned disc, so a ripper restart /
re-identify on a disc-in-drive does not mint a duplicate Job; and find an
earlier rip of the same disc (on any drive) for the on_previously_ripped gate.

Caller (identify) supplies the scan and its (algo, value) fingerprints. We look
up the drive's non-terminal jobs and decide, in order:
  1. a job sharing any fingerprint is this disc's;
  2. a job that stored an algorithm the scan also has, with a different value,
     holds a different disc;
  3. otherwise a job whose stored scan has the same disc type, volume label and
     title list is this disc's (see `same_disc_scan`).
A matched job in a pre-rip status is reused (refresh scan, preserve identity +
pending_session_id); a ripping one is returned in flight (restart race). No
match -> None (caller creates a fresh Job).
A scan with no fingerprints but a MusicBrainz disc id (every readable audio CD:
the ripper computes the id locally) instead matches only a pre-rip job whose
stored scan has the same disc id, so the held CD seen again lands in its job.

FakeSession can't evaluate a multi-table JOIN, so we fetch candidate jobs by
drive+status, then match fingerprints in Python — mirroring drives.py:_current_job.
"""

from __future__ import annotations

from datetime import datetime

import logging
from collections.abc import Mapping, Sequence, Set
from typing import Literal, NamedTuple

from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from arm_common.enums import NON_TERMINAL_JOB_STATUSES, POST_RIP_JOB_STATUSES, PRE_RIP_JOB_STATUSES
from arm_common.models.disc_fingerprint import DiscFingerprint
from arm_common.models.job import Job
from arm_common.schemas.ripper import ScanResult

logger = logging.getLogger("arm_backend")

# algo -> value for each candidate job id.
StoredFingerprints = Mapping[str, Mapping[str, str]]


class ReuseDecision(NamedTuple):
    job: Job
    action: Literal["reuse", "in_flight"]


async def find_reusable_job_for_disc(
    session: AsyncSession,
    *,
    drive_id: str,
    scan: ScanResult,
    fingerprints: Sequence[tuple[str, str]],
    same_source: bool = False,
) -> ReuseDecision | None:
    """Return a ReuseDecision for the non-terminal job on `drive_id` that holds
    the scanned disc (see the module docstring for the order); else None.

    `same_source` says the drive only ever holds one disc (a virtual drive
    over an ISO or disc folder): the newest non-terminal job on it is that
    disc's when the scan has no fingerprints, so a ripper started again for a
    parked rip lands in the job the operator is looking at instead of minting
    another.
    """
    wanted = {(a, v) for a, v in fingerprints if a and v}
    candidates = await _drive_jobs(session, drive_id)
    if not candidates:
        return None
    if same_source and not wanted:
        newest = max(candidates, key=lambda j: (j.created_at is not None, j.created_at or datetime.min, j.id))
        return _decision_for(newest)
    if scan.musicbrainz_disc_id and not wanted:
        return _reuse_by_disc_id(candidates, scan.musicbrainz_disc_id)
    stored = await _stored_fingerprints(session, candidates)
    matched = _job_sharing_a_fingerprint(candidates, stored, wanted) or _job_with_the_same_scan(
        [j for j in candidates if not _fingerprints_conflict(stored.get(j.id, {}), wanted)], scan
    )
    return _decision_for(matched) if matched is not None else None


async def _drive_jobs(session: AsyncSession, drive_id: str) -> Sequence[Job]:
    """Every non-terminal job on `drive_id`."""
    return (
        (
            await session.execute(
                select(Job)
                .where(col(Job.drive_id) == drive_id)
                .where(col(Job.status).in_(tuple(NON_TERMINAL_JOB_STATUSES)))
            )
        )
        .scalars()
        .all()
    )


async def _stored_fingerprints(session: AsyncSession, jobs: Sequence[Job]) -> dict[str, dict[str, str]]:
    """The fingerprints stored for `jobs`, as algo -> value per job id."""
    rows: Sequence[DiscFingerprint] = (
        (
            await session.execute(
                select(DiscFingerprint).where(col(DiscFingerprint.job_id).in_(tuple(j.id for j in jobs)))
            )
        )
        .scalars()
        .all()
    )
    stored: dict[str, dict[str, str]] = {}
    for fp in rows:
        stored.setdefault(fp.job_id, {})[fp.algo] = fp.value
    return stored


def _job_sharing_a_fingerprint(
    jobs: Sequence[Job], stored: StoredFingerprints, wanted: Set[tuple[str, str]]
) -> Job | None:
    """The first of `jobs` with a stored fingerprint in `wanted`."""
    return next((j for j in jobs if wanted & set(stored.get(j.id, {}).items())), None)


def _fingerprints_conflict(stored: Mapping[str, str], wanted: Set[tuple[str, str]]) -> bool:
    """True when the job stored an algorithm the scan also has, with a different value: a different disc."""
    return any(stored.get(algo, value) != value for algo, value in wanted)


def _job_with_the_same_scan(jobs: Sequence[Job], scan: ScanResult) -> Job | None:
    """The first of `jobs` whose stored scan is of the same disc as `scan`."""
    return next((j for j in jobs if _stored_scan_matches(j, scan)), None)


def _stored_scan_matches(job: Job, scan: ScanResult) -> bool:
    """True when identify stored a scan on `job` and it is of the same disc as `scan`."""
    stored = stored_scan(job)
    return stored is not None and same_disc_scan(stored, scan)


def _decision_for(job: Job) -> ReuseDecision:
    """Reuse a job still waiting to rip; a job past that is in flight."""
    return ReuseDecision(job=job, action="reuse" if job.status in PRE_RIP_JOB_STATUSES else "in_flight")


def stored_scan(job: Job) -> ScanResult | None:
    """The scan identify stored on `job`, or None when it has none or it no longer validates."""
    raw = (job.metadata_json or {}).get("scan_result")
    if not raw:
        return None
    try:
        return ScanResult.model_validate(raw)
    except ValidationError:
        logger.warning("job %s: stored scan no longer validates; it matches no rescan", job.id)
        return None


def same_disc_scan(a: ScanResult, b: ScanResult) -> bool:
    """True when two scans read the same disc: same disc type and volume label,
    and the same non-empty list of titles longer than the larger of the two
    scans' minimum title lengths (a title at that length may be listed by one
    scan and not the other, so it is left out of both)."""
    if a.disc_type != b.disc_type or (a.volume_label or "") != (b.volume_label or ""):
        return False
    floor = max(a.min_title_length_seconds or 0, b.min_title_length_seconds or 0)
    titles = _title_shapes(a, floor)
    return bool(titles) and titles == _title_shapes(b, floor)


def _title_shapes(scan: ScanResult, floor_seconds: int) -> list[tuple[int, int, int]]:
    """Duration, chapter count and size of each title longer than `floor_seconds`,
    sorted. Title indexes are left out: MakeMKV numbers only the titles it lists,
    so they shift with the minimum title length."""
    return sorted(
        (t.duration_seconds, t.chapter_count or 0, t.size_bytes or 0)
        for t in scan.titles
        if t.duration_seconds > floor_seconds
    )


def stored_musicbrainz_disc_id(job: Job) -> str:
    """The MusicBrainz disc id of the scan identify stored on `job`, or "" when it has none."""
    scan = (job.metadata_json or {}).get("scan_result") or {}
    return scan.get("musicbrainz_disc_id") or ""


def waiting_job_with_disc_id(candidates: Sequence[Job], disc_id: str) -> Job | None:
    """The first pre-rip job among `candidates` whose stored scan has the non-empty `disc_id`; None for no such job."""
    return next(
        (j for j in candidates if j.status in PRE_RIP_JOB_STATUSES and stored_musicbrainz_disc_id(j) == disc_id),
        None,
    )


def _reuse_by_disc_id(candidates: Sequence[Job], disc_id: str) -> ReuseDecision | None:
    """Reuse the waiting job that holds the disc with this MusicBrainz disc id, if there is one."""
    held = waiting_job_with_disc_id(candidates, disc_id)
    return ReuseDecision(job=held, action="reuse") if held is not None else None


async def find_previous_rips(
    session: AsyncSession,
    *,
    fingerprints: Sequence[tuple[str, str]],
) -> list[Job]:
    """Every earlier rip of this disc, newest first: jobs on any drive in
    POST_RIP_JOB_STATUSES sharing any (algo, value) fingerprint with the scan.
    Failed and abandoned jobs never count; deleting a job deletes its
    fingerprints, so a deleted rip no longer matches.
    """
    job_ids = await _jobs_with_a_fingerprint(session, fingerprints)
    if not job_ids:
        return []
    ripped: Sequence[Job] = (
        (
            await session.execute(
                select(Job)
                .where(col(Job.id).in_(tuple(job_ids)))
                .where(col(Job.status).in_(tuple(POST_RIP_JOB_STATUSES)))
            )
        )
        .scalars()
        .all()
    )
    # ULIDs sort by creation, so the greatest id is the newest rip.
    return sorted(ripped, key=lambda j: j.id, reverse=True)


async def _jobs_with_a_fingerprint(session: AsyncSession, fingerprints: Sequence[tuple[str, str]]) -> set[str]:
    """The ids of every job storing any non-empty (algo, value) of `fingerprints`."""
    wanted = {(a, v) for a, v in fingerprints if a and v}
    if not wanted:
        return set()
    fps: Sequence[DiscFingerprint] = (
        (
            await session.execute(
                select(DiscFingerprint).where(col(DiscFingerprint.value).in_(tuple({v for _, v in wanted})))
            )
        )
        .scalars()
        .all()
    )
    return {fp.job_id for fp in fps if (fp.algo, fp.value) in wanted}


async def jobs_of_the_same_disc(session: AsyncSession, job_id: str) -> set[str]:
    """The ids of the other jobs sharing a disc fingerprint with `job_id`, whatever their status.

    A job with no fingerprints shares a disc with none.
    """
    rows: Sequence[DiscFingerprint] = (
        (await session.execute(select(DiscFingerprint).where(col(DiscFingerprint.job_id) == job_id))).scalars().all()
    )
    return await _jobs_with_a_fingerprint(session, [(fp.algo, fp.value) for fp in rows]) - {job_id}
