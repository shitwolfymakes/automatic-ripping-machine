"""Find an existing job to reuse for a re-scanned disc, so a ripper restart /
re-identify on a disc-in-drive does not mint a duplicate Job; and find an
earlier rip of the same disc (on any drive) for the on_previously_ripped gate.

Caller (identify) supplies the scan's (algo, value) fingerprints and its
MusicBrainz disc id. We look up the drive's non-terminal jobs and match by any
shared fingerprint:
  - pre-rip status  -> reuse  (refresh scan, preserve identity + pending_session_id)
  - ripping         -> in_flight (restart-race; return the live job)
  - no match        -> None  (caller creates a fresh Job)
A scan with no fingerprints (every audio CD scan) instead matches a pre-rip job
whose stored scan has the same MusicBrainz disc id, so the held CD seen again
lands in its job.

FakeSession can't evaluate a multi-table JOIN, so we fetch candidate jobs by
drive+status, then match fingerprints in Python — mirroring drives.py:_current_job.
"""

from __future__ import annotations

from datetime import datetime

import logging
from collections.abc import Sequence
from typing import Literal, NamedTuple

from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from arm_common.enums import NON_TERMINAL_JOB_STATUSES, POST_RIP_JOB_STATUSES, PRE_RIP_JOB_STATUSES
from arm_common.models.disc_fingerprint import DiscFingerprint
from arm_common.models.job import Job

logger = logging.getLogger("arm_backend")


class ReuseDecision(NamedTuple):
    job: Job
    action: Literal["reuse", "in_flight"]


async def find_reusable_job_for_disc(
    session: AsyncSession,
    *,
    drive_id: str,
    fingerprints: Sequence[tuple[str, str]],
    musicbrainz_disc_id: str = "",
    same_source: bool = False,
) -> ReuseDecision | None:
    """Return a ReuseDecision if a non-terminal job on the same drive shares
    any (algo, value) fingerprint with the caller's scan; else None.

    A scan without fingerprints reuses the drive's waiting job whose stored
    scan has the same non-empty `musicbrainz_disc_id` (see
    `waiting_job_with_disc_id`).

    `same_source` says the drive only ever holds one disc (a virtual drive
    over an ISO or disc folder): the newest non-terminal job on it is that
    disc's, fingerprints or not, so a ripper started again for a parked rip
    lands in the job the operator is looking at instead of minting another.

    Steps (single-table queries + Python matching, FakeSession-compatible):
      1. Fetch all non-terminal jobs for the given drive_id.
      2. Fetch all DiscFingerprint rows whose job_id is among those candidates.
      3. Match (algo, value) in Python; return on first hit.
    """
    wanted = {(a, v) for a, v in fingerprints if a and v}
    if not wanted and not same_source and not musicbrainz_disc_id:
        return None

    # Step 1: candidate jobs — drive_id match + non-terminal status.
    candidates: Sequence[Job] = (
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
    if not candidates:
        return None
    if same_source and not wanted:
        newest = max(candidates, key=lambda j: (j.created_at is not None, j.created_at or datetime.min, j.id))
        return ReuseDecision(job=newest, action="reuse" if newest.status in PRE_RIP_JOB_STATUSES else "in_flight")
    if not wanted:
        return _reuse_by_disc_id(candidates, musicbrainz_disc_id)
    by_id = {j.id: j for j in candidates}

    # Step 2: fingerprints for those jobs.
    fps: Sequence[DiscFingerprint] = (
        (await session.execute(select(DiscFingerprint).where(col(DiscFingerprint.job_id).in_(tuple(by_id.keys())))))
        .scalars()
        .all()
    )

    # Step 3: Python match — first fingerprint hit wins.
    matched_job: Job | None = None
    for fp in fps:
        if (fp.algo, fp.value) in wanted:
            matched_job = by_id[fp.job_id]
            break

    if matched_job is None:
        return None

    action: Literal["reuse", "in_flight"] = "reuse" if matched_job.status in PRE_RIP_JOB_STATUSES else "in_flight"
    return ReuseDecision(job=matched_job, action=action)


def stored_musicbrainz_disc_id(job: Job) -> str:
    """The MusicBrainz disc id of the scan identify stored on `job`, or "" when it has none."""
    scan = (job.metadata_json or {}).get("scan_result") or {}
    return scan.get("musicbrainz_disc_id") or ""


def waiting_job_with_disc_id(candidates: Sequence[Job], disc_id: str) -> Job | None:
    """The first pre-rip job among `candidates` whose stored scan has `disc_id`; None for an empty id or no such job."""
    if not disc_id:
        return None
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
    wanted = {(a, v) for a, v in fingerprints if a and v}
    if not wanted:
        return []
    fps: Sequence[DiscFingerprint] = (
        (
            await session.execute(
                select(DiscFingerprint).where(col(DiscFingerprint.value).in_(tuple({v for _, v in wanted})))
            )
        )
        .scalars()
        .all()
    )
    job_ids = {fp.job_id for fp in fps if (fp.algo, fp.value) in wanted}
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
