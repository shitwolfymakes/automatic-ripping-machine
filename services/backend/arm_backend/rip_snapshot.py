"""What a rip is frozen to at Start: the invocation the job's rip method and ticks pick, and in a per-title rip the
unticked titles, which are never read, so their tracks are SKIPPED. So are, in any rip, the unticked titles MakeMKV
did not list."""

from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from arm_backend.constants import CONFIG_SINGLETON_ID
from arm_backend.min_title_length import env_min_title_length_seconds, min_title_length_seconds
from arm_backend.stored_scan import stored_scan
from arm_backend.title_map_service import start_blocker, title_numbers, unrippable_refs
from arm_common import Config, Job, RipInvocation, RipMethod, Track, TrackKind, TrackStatus
from arm_common.schemas import RipPlanView, ScanResult, ScanTitle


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


@dataclass(frozen=True)
class RipTitle:
    """A title the rip can write, as the Auto method weighs it; a size or length of None is not known. `tracked`
    is whether a track names it: an untracked title is MakeMKV-only, and no rip may write it (see
    `choose_invocation`)."""

    ticked: bool
    size_bytes: int | None
    seconds: int | None
    tracked: bool = True


def _track_size(track: Track) -> int | None:
    return track.expected_size_bytes if track.size_bytes is None else track.size_bytes


def _track_seconds(track: Track) -> int | None:
    return track.expected_duration_seconds if track.duration_seconds is None else track.duration_seconds


def _rip_title(track: Track | None, title: ScanTitle) -> RipTitle:
    """The scan's title with its track's tick and figures. A title no track has counts as unticked."""
    if track is None:
        return RipTitle(ticked=False, size_bytes=title.size_bytes, seconds=title.duration_seconds, tracked=False)
    size, seconds = _track_size(track), _track_seconds(track)
    return RipTitle(
        ticked=not track.excluded,
        size_bytes=title.size_bytes if size is None else size,
        seconds=title.duration_seconds if seconds is None else seconds,
    )


def _tracks_by_number(scan: ScanResult, tracks: Sequence[Track]) -> dict[int, Track]:
    """The tracks by MakeMKV title number (`title_numbers`: the title map's for a structure scan, whose tracks are
    numbered by their place on the disc; else the numeric ref each track carries)."""
    numbers = title_numbers(scan, tracks)
    return {numbers[t.source_ref]: t for t in tracks if t.source_ref in numbers}


def rip_titles(scan: ScanResult, tracks: Sequence[Track], min_length_seconds: int) -> list[RipTitle]:
    """The titles at least `min_length_seconds` long that an `mkv all` rip writes: MakeMKV's, or the tracks while
    MakeMKV has not listed any (Start may come first)."""
    if not scan.titles:
        lengths = [(t, _track_seconds(t)) for t in tracks]
        return [
            RipTitle(ticked=not t.excluded, size_bytes=_track_size(t), seconds=seconds)
            for t, seconds in lengths
            if seconds is None or seconds >= min_length_seconds
        ]
    by_number = _tracks_by_number(scan, tracks)
    return [_rip_title(by_number.get(t.index), t) for t in scan.titles if t.duration_seconds >= min_length_seconds]


def _weights(titles: Sequence[RipTitle]) -> list[int]:
    """What each title counts for: its size, its length when a size is missing, else one each."""
    for figures in ([t.size_bytes for t in titles], [t.seconds for t in titles]):
        known = [f for f in figures if f is not None]
        if len(known) == len(titles) and sum(known) > 0:
            return known
    return [1] * len(titles)


def _rips_whole_disc(titles: Sequence[RipTitle], full_disc_percent: int) -> bool:
    """Whether the ticked titles make up at least `full_disc_percent` of the disc: a disc with nothing to weigh or
    nothing unticked always does."""
    weights = _weights(titles)
    ticked = sum(w for w, t in zip(weights, titles, strict=True) if t.ticked)
    return ticked * 100 >= full_disc_percent * sum(weights)


def choose_invocation(method: RipMethod, titles: Sequence[RipTitle], full_disc_percent: int | None) -> RipInvocation:
    """The invocation a rip method runs. A title no track names forces a per-title rip whatever the method: `mkv all`
    would write it too, and its file would shift the positional pairing of every later title onto the wrong track.
    Otherwise Auto rips the whole disc in one pass when the ticked titles make up at least `full_disc_percent` of
    it, which also writes the unticked titles, and only the ticked titles, one at a time, below it. None (a job from
    before the setting) is 100: per title as soon as a title is unticked."""
    if method is RipMethod.PER_TITLE or not all(t.tracked for t in titles):
        return RipInvocation.PER_TITLE
    if method is RipMethod.AUTO and not _rips_whole_disc(
        titles, 100 if full_disc_percent is None else full_disc_percent
    ):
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


@dataclass(frozen=True)
class RipPlan:
    """How Start rips a disc: the invocation, and every title `mkv all` could write (at least `min_length_seconds`
    long)."""

    invocation: RipInvocation
    titles: list[RipTitle]
    min_length_seconds: int


async def plan_rip(
    session: AsyncSession, job: Job, tracks: Sequence[Track], min_length_override: int | None
) -> RipPlan | None:
    """The plan the job's rip method and its ticks make now; nothing is changed. None once the invocation is set, for
    a job with no method or no scan, and for a disc with a track that is no video title. Also None while a structure
    scan waits for MakeMKV's titles: the plan is made of their numbers, so a Start pressed before they arrive leaves
    it to the ripper's rip-start, which runs once they are in."""
    if job.rip_invocation is not None or job.rip_method is None:
        return None
    if start_blocker(job, tracks) is not None or not tracks or any(t.kind != TrackKind.VIDEO_TITLE for t in tracks):
        return None
    scan = stored_scan(job)
    if scan is None:
        return None
    min_length = effective_min_length(min_length_override, await title_length_floor(session, job))
    titles = rip_titles(scan, tracks, min_length)
    return RipPlan(choose_invocation(job.rip_method, titles, job.rip_auto_full_disc_percent), titles, min_length)


def rip_plan_view(plan: RipPlan) -> RipPlanView:
    """The plan as the review shows it: how many titles the rip would write, and their size when all are known."""
    whole_disc = plan.invocation is RipInvocation.MKV_ALL
    sizes = [t.size_bytes for t in plan.titles if whole_disc or t.ticked]
    known = [s for s in sizes if s is not None]
    return RipPlanView(
        invocation=plan.invocation,
        titles=len(sizes),
        size_bytes=sum(known) if len(known) == len(sizes) else None,
        min_length_seconds=plan.min_length_seconds,
    )


async def freeze_rip_plan(session: AsyncSession, job: Job, min_length_override: int | None) -> None:
    """Choose `job.rip_invocation` from the job's rip method and its ticks, record the shortest title the rip writes
    (`rip_min_length_seconds`), and SKIP the unticked titles of a per-title rip; the caller commits. A no-op when
    `plan_rip` has no plan: once the invocation is set (a second Start path, a resume), for a job with no method, and
    for a track that is no video title (a CD, a data or whole-disc dump), and while MakeMKV's titles are awaited."""
    tracks = (await session.execute(select(Track).where(col(Track.job_id) == job.id))).scalars().all()
    plan = await plan_rip(session, job, tracks, min_length_override)
    if plan is None:
        return
    job.rip_invocation = plan.invocation
    job.metadata_json = {**(job.metadata_json or {}), "rip_min_length_seconds": plan.min_length_seconds}
    session.add(job)
    for track in tracks_to_skip(tracks, job.rip_invocation):
        track.status = TrackStatus.SKIPPED
        session.add(track)
    await session.flush()
