"""What identify records on a job before the work is identified: the scan and ISO name, the disc's fingerprints,
its hint claims, the session the operator chose, the earlier rip it repeats, and whether identification ran out of time."""

from __future__ import annotations

import logging

from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from arm_common import DiscFingerprint, Job, Session
from arm_common.schemas import ScanResult, with_flags

from arm_backend.identify.facts.hints import hint_claims
from arm_backend.identify.facts.model import DiscFacts
from arm_backend.identify.resolve.claims import put_source
from arm_backend.identify.facts.source_name import SOURCE_NAME_KEY
from arm_backend.identify.work.model import WorkVerdict

logger = logging.getLogger(__name__)


def record_scan(job: Job, scan: ScanResult, source_name: str | None) -> None:
    """Store the scan and the ISO name it is read with, for every later re-read (placement, re-identify)."""
    job.metadata_json = {
        **(job.metadata_json or {}),
        "scan_result": scan.model_dump(mode="json"),
        SOURCE_NAME_KEY: source_name,
    }


async def persist_fingerprints(session: AsyncSession, job: Job, scan: ScanResult) -> None:
    """Store each fingerprint algorithm of the scan once per job (lower-cased); an algorithm the job already has is
    skipped, so identifying the same disc again inserts nothing."""
    rows = (await session.execute(select(DiscFingerprint).where(col(DiscFingerprint.job_id) == job.id))).scalars()
    seen = {row.algo for row in rows.all()}
    for fp in scan.fingerprints:
        algo = fp.algo.lower()
        if not algo or not fp.value or algo in seen:
            continue
        seen.add(algo)
        session.add(DiscFingerprint(job_id=job.id, algo=algo, value=fp.value))
    await session.flush()


def put_hints(job: Job, facts: DiscFacts) -> None:
    """Store the disc texts' hint claims."""
    for source_id, claims in hint_claims(facts).items():
        put_source(job, source_id, claims)


async def adopt_pending_session(session: AsyncSession, job: Job, session_id: str | None) -> None:
    """Route the job into the session the operator chose at a manual trigger. It must land before anything resolves
    the job's rip preset (the review tracks). A session deleted since is ignored, so routing falls back to the
    routes and the drive default."""
    if session_id is None:
        return
    chosen = (await session.execute(select(Session).where(col(Session.id) == session_id))).scalar_one_or_none()
    if chosen is None:
        logger.warning("identify job_id=%s: pending session %s no longer exists; ignoring it", job.id, session_id)
        return
    job.pending_session_id = session_id


def mark_previously_ripped(job: Job, previous_job_id: str | None) -> None:
    """Name the earlier rip this disc repeats; Decide holds the job for it under on_previously_ripped=hold."""
    if previous_job_id is not None:
        job.metadata_json = {**(job.metadata_json or {}), "previously_ripped": {"job_id": previous_job_id}}


def timed_out(verdict: WorkVerdict) -> bool:
    """Whether the identify deadline cut identification."""
    return any(a.provider == "identify" and a.status == "timeout" for a in verdict.attempts)


def mark_timeout(job: Job, verdict: WorkVerdict) -> None:
    """Set the `dispatch_timeout` flag when the identify deadline cut identification."""
    if timed_out(verdict):
        logger.info("identify dispatch_timeout job_id=%s", job.id)
        job.metadata_json = with_flags(job.metadata_json, dispatch_timeout=True)
