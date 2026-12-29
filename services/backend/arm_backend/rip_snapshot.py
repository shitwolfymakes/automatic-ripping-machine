"""What a rip is frozen to at Start: the invocation the job's rip method and ticks pick, and in a per-title rip the
unticked titles, which are never read, so their tracks are SKIPPED. So are, in any rip, the unticked titles MakeMKV
did not list."""

from collections.abc import Sequence

from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from arm_backend.constants import CONFIG_SINGLETON_ID
from arm_backend.min_title_length import env_min_title_length_seconds, min_title_length_seconds
from arm_backend.title_map_service import unrippable_refs
from arm_common import Config, Job, RipInvocation, RipMethod, Track, TrackKind, TrackStatus
from arm_common.schemas import ScanResult


def tracks_to_skip(tracks: Sequence[Track], invocation: RipInvocation) -> list[Track]:
    """The tracks a rip started with `invocation` will not read: per-title only, the unticked, still-queued video
    titles. `mkv all` writes every eligible title whatever is ticked, so it skips none."""
    return [t for t in tracks if _is_unticked(t)] if invocation is RipInvocation.PER_TITLE else []


def _is_unticked(track: Track) -> bool:
    """Whether `track` is an unticked video title the rip has not reached."""
    return track.excluded and track.status == TrackStatus.QUEUED and track.kind == TrackKind.VIDEO_TITLE


def skip_unlisted_titles(job: Job, tracks: Sequence[Track]) -> None:
    """SKIP the unticked titles MakeMKV did not list, which no invocation can read; the caller commits. Done at
    rip-start, not at Start: the operator may press Start before MakeMKV's list is in. A ticked one stays queued,
    so the rip reports it as failed."""
    scan = stored_scan(job)
    unlisted = frozenset() if scan is None else unrippable_refs(scan)
    for track in tracks:
        if track.source_ref in unlisted and _is_unticked(track):
            track.status = TrackStatus.SKIPPED


def eligible_titles(scan: ScanResult, min_length_seconds: int) -> frozenset[int]:
    """The MakeMKV title numbers an `mkv all` rip writes: the scan's titles at least `min_length_seconds` long."""
    return frozenset(t.index for t in scan.titles if t.duration_seconds >= min_length_seconds)


def stored_scan(job: Job) -> ScanResult | None:
    """The scan stored on the job, or None when it has none."""
    scan_dict = (job.metadata_json or {}).get("scan_result")
    return ScanResult.model_validate(scan_dict) if scan_dict else None


def ticked_titles(tracks: Sequence[Track]) -> frozenset[int]:
    """The MakeMKV title numbers of the ticked video titles: a video title track's index is the title number the scan
    gave it."""
    return frozenset(t.index for t in tracks if not t.excluded and t.kind == TrackKind.VIDEO_TITLE)


def choose_invocation(method: RipMethod, eligible: frozenset[int], ticked: frozenset[int]) -> RipInvocation:
    """The invocation a rip method runs. Auto reads per title when an eligible title is not ticked (an eligible title
    with no track counts as unticked), else the whole disc in one pass, which writes the same set."""
    if method is RipMethod.MKV_ALL:
        return RipInvocation.MKV_ALL
    if method is RipMethod.PER_TITLE or eligible - ticked:
        return RipInvocation.PER_TITLE
    return RipInvocation.MKV_ALL


def effective_min_length(override: int | None, floor_seconds: int) -> int:
    """The shortest title the rip writes: the routed session's minimum, never below the one the scan listed titles
    with (the ripper applies the same rule)."""
    return floor_seconds if override is None else max(override, floor_seconds)


async def title_length_floor(session: AsyncSession, job: Job) -> int:
    """The minimum title length the job's scan listed titles with, or the configured one for a scan that did not
    record it."""
    recorded = ((job.metadata_json or {}).get("scan_result") or {}).get("min_title_length_seconds")
    if recorded is not None:
        return int(recorded)
    cfg = (await session.execute(select(Config).where(col(Config.id) == CONFIG_SINGLETON_ID))).scalar_one_or_none()
    return env_min_title_length_seconds() if cfg is None else min_title_length_seconds(cfg)


async def freeze_rip_plan(session: AsyncSession, job: Job, min_length_override: int | None) -> None:
    """Choose `job.rip_invocation` from the job's rip method and its ticks, record the shortest title the rip writes
    (`rip_min_length_seconds`), and SKIP the unticked titles of a per-title rip; the caller commits. A no-op once the invocation is set (a second Start path, a resume), for a job
    with no method, and for a track that is no video title (a CD, a data or whole-disc dump)."""
    if job.rip_invocation is not None or job.rip_method is None:
        return
    tracks = (await session.execute(select(Track).where(col(Track.job_id) == job.id))).scalars().all()
    if not tracks or any(t.kind != TrackKind.VIDEO_TITLE for t in tracks):
        return
    scan = stored_scan(job)
    if scan is None:
        return
    min_length = effective_min_length(min_length_override, await title_length_floor(session, job))
    eligible = eligible_titles(scan, min_length)
    job.rip_invocation = choose_invocation(job.rip_method, eligible, ticked_titles(tracks))
    job.metadata_json = {**(job.metadata_json or {}), "rip_min_length_seconds": min_length}
    session.add(job)
    for track in tracks_to_skip(tracks, job.rip_invocation):
        track.status = TrackStatus.SKIPPED
        session.add(track)
    await session.flush()
