"""What a rip is frozen to at Start: the invocation the rip method in force and the ticks pick, and in a per-title rip the
unticked titles, which are never read, so their tracks are SKIPPED. So are, in any rip, the unticked titles MakeMKV
did not list."""

import logging
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from arm_backend.constants import CONFIG_SINGLETON_ID
from arm_backend.min_title_length import env_min_title_length_seconds, min_title_length_seconds
from arm_backend.rip_settings import resolve_rip_method
from arm_backend.stored_scan import stored_scan
from arm_backend.title_map_service import title_numbers, unrippable_refs
from arm_common import Config, Drive, Job, RipInvocation, RipMethod, Track, TrackKind, TrackStatus
from arm_common.schemas import RipPlanView, ScanResult, ScanTitle
from arm_common.schemas.job_metadata import flag_is_set

logger = logging.getLogger(__name__)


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


def _rip_title(track: Track | None, title: ScanTitle) -> RipTitle:
    """MakeMKV's title with its track's tick; the track's size stands in where MakeMKV gave none. A title no track has
    counts as unticked, and is untracked."""
    size = title.size_bytes
    if size is None and track is not None:
        size = track.expected_size_bytes
    return RipTitle(
        ticked=track is not None and not track.excluded,
        size_bytes=size,
        seconds=title.duration_seconds,
        tracked=track is not None,
    )


def _tracks_by_number(scan: ScanResult, tracks: Sequence[Track]) -> dict[int, Track]:
    """The tracks by MakeMKV title number (`title_numbers`: the title map's for a structure scan, whose tracks are
    numbered by their place on the disc; else the numeric ref each track carries)."""
    numbers = title_numbers(scan, tracks)
    return {numbers[t.source_ref]: t for t in tracks if t.source_ref in numbers}


def rip_titles(scan: ScanResult, tracks: Sequence[Track], min_length_seconds: int) -> list[RipTitle]:
    """The titles an `mkv all` rip writes: those MakeMKV lists that are at least `min_length_seconds` long."""
    by_number = _tracks_by_number(scan, tracks)
    return [_rip_title(by_number.get(t.index), t) for t in scan.titles if t.duration_seconds >= min_length_seconds]


def _weights(titles: Sequence[RipTitle]) -> list[int]:
    """What each title counts for: its size, its length when a size is missing, else one each."""
    for figures in ([t.size_bytes for t in titles], [t.seconds for t in titles]):
        known = [f for f in figures if f is not None]
        if len(known) == len(titles) and sum(known) > 0:
            return known
    return [1] * len(titles)


def ticked_percent(titles: Sequence[RipTitle]) -> int:
    """The share of the disc the ticked titles make up, rounded down, so comparing it with a whole-number threshold
    answers as the exact share does. 100 for a disc with nothing to weigh."""
    weights = _weights(titles)
    ticked = sum(w for w, t in zip(weights, titles, strict=True) if t.ticked)
    return ticked * 100 // sum(weights) if weights else 100


def _method_invocation(method: RipMethod, titles: Sequence[RipTitle], full_disc_percent: int | None) -> RipInvocation:
    """The invocation a rip method picks from the ticks alone. Auto rips the whole disc in one pass when the ticked
    titles make up at least `full_disc_percent` of it, which also writes the unticked titles, and only the ticked
    titles, one at a time, below it. None (a job from before the setting) is 100: per title as soon as a title is
    unticked."""
    if method is RipMethod.PER_TITLE:
        return RipInvocation.PER_TITLE
    threshold = 100 if full_disc_percent is None else full_disc_percent
    if method is RipMethod.AUTO and ticked_percent(titles) < threshold:
        return RipInvocation.PER_TITLE
    return RipInvocation.MKV_ALL


def choose_invocation(method: RipMethod, titles: Sequence[RipTitle], full_disc_percent: int | None) -> RipInvocation:
    """The invocation a rip method runs. A title no track names forces a per-title rip whatever the method: `mkv all`
    would write it too, and its file would shift the positional pairing of every later title onto the wrong track.
    Otherwise the method picks (`_method_invocation`)."""
    if not all(t.tracked for t in titles):
        return RipInvocation.PER_TITLE
    return _method_invocation(method, titles, full_disc_percent)


def effective_min_length(override: int | None, floor_seconds: int) -> int:
    """The shortest title the rip writes: the routed session's minimum, never below the one the scan listed titles
    with (the ripper applies the same rule)."""
    return floor_seconds if override is None else max(override, floor_seconds)


async def _config(session: AsyncSession) -> Config | None:
    return (await session.execute(select(Config).where(col(Config.id) == CONFIG_SINGLETON_ID))).scalar_one_or_none()


async def _settings_in_force(session: AsyncSession, job: Job, own_method: RipMethod) -> tuple[RipMethod, int | None]:
    """The rip method and the Auto threshold a job that has not started rips with: the settings as they are now, and
    the method the operator set for this disc over theirs. With no config row, what the job recorded."""
    cfg = await _config(session)
    if cfg is None:
        return own_method, job.rip_auto_full_disc_percent
    if flag_is_set(job.metadata_json, "rip_method_overridden"):
        return own_method, cfg.rip_auto_full_disc_percent
    drive = (await session.execute(select(Drive).where(col(Drive.id) == job.drive_id))).scalar_one_or_none()
    return resolve_rip_method(cfg, drive), cfg.rip_auto_full_disc_percent


async def title_length_floor(session: AsyncSession, job: Job) -> int:
    """The minimum title length the job's scan listed titles with, or the configured one for a scan that did not
    record it."""
    recorded = ((job.metadata_json or {}).get("scan_result") or {}).get("min_title_length_seconds")
    if recorded is not None:
        return int(recorded)
    cfg = await _config(session)
    return env_min_title_length_seconds() if cfg is None else min_title_length_seconds(cfg)


@dataclass(frozen=True)
class RipPlan:
    """How Start rips a disc: the invocation, the method and Auto threshold that picked it, and every title `mkv all`
    could write (at least `min_length_seconds` long)."""

    method: RipMethod
    full_disc_percent: int | None
    invocation: RipInvocation
    titles: list[RipTitle]
    min_length_seconds: int

    @property
    def forced_per_title(self) -> bool:
        """Whether a title no track names made this a per-title rip where the method alone rips the whole disc."""
        alone = _method_invocation(self.method, self.titles, self.full_disc_percent)
        return self.invocation is RipInvocation.PER_TITLE and alone is RipInvocation.MKV_ALL


async def plan_rip(
    session: AsyncSession, job: Job, tracks: Sequence[Track], min_length_override: int | None
) -> RipPlan | None:
    """The plan the settings in force and the job's ticks make now; nothing is changed. None once the invocation is set, for
    a job with no method, until MakeMKV's titles are in (Start may come first; rip-start then has them), and for a
    disc with a track that is no video title."""
    if job.rip_invocation is not None or job.rip_method is None:
        return None
    if not tracks or any(t.kind != TrackKind.VIDEO_TITLE for t in tracks):
        return None
    scan = stored_scan(job)
    if scan is None or not scan.titles:
        return None
    min_length = effective_min_length(min_length_override, await title_length_floor(session, job))
    titles = rip_titles(scan, tracks, min_length)
    method, percent = await _settings_in_force(session, job, job.rip_method)
    return RipPlan(method, percent, choose_invocation(method, titles, percent), titles, min_length)


def rip_plan_view(plan: RipPlan) -> RipPlanView:
    """The plan as the review shows it: how many titles the rip would write, and their size when all are known."""
    whole_disc = plan.invocation is RipInvocation.MKV_ALL
    sizes = [t.size_bytes for t in plan.titles if whole_disc or t.ticked]
    known = [s for s in sizes if s is not None]
    return RipPlanView(
        method=plan.method,
        full_disc_percent=plan.full_disc_percent,
        ticked_percent=ticked_percent(plan.titles),
        invocation=plan.invocation,
        forced_per_title=plan.forced_per_title,
        titles=len(sizes),
        disc_titles=len(plan.titles),
        size_bytes=sum(known) if len(known) == len(sizes) else None,
        min_length_seconds=plan.min_length_seconds,
    )


def _plan_summary(plan: RipPlan) -> str:
    """The plan as Start logs it: the invocation, and the method, share and threshold behind it. A threshold of None
    reads as 100, as `_method_invocation` takes it."""
    mode = "full disc" if plan.invocation is RipInvocation.MKV_ALL else "single titles"
    threshold = 100 if plan.full_disc_percent is None else plan.full_disc_percent
    forced = ", forced by a title no track names" if plan.forced_per_title else ""
    return (
        f"{mode} (method {plan.method.value}, {ticked_percent(plan.titles)}% ticked, "
        f"full disc from {threshold}%{forced})"
    )


async def freeze_rip_plan(session: AsyncSession, job: Job, min_length_override: int | None) -> None:
    """Choose `job.rip_invocation` from the settings in force and the job's ticks, record it with those settings and
    the shortest title the rip writes (`rip_min_length_seconds`), and SKIP the unticked titles of a per-title rip; the
    caller commits. A no-op when `plan_rip` has no plan: once the invocation is set (a second Start path, a resume),
    for a job with no method or whose MakeMKV titles are not in yet, and for a track that is no video title (a CD, a
    data or whole-disc dump)."""
    tracks = (await session.execute(select(Track).where(col(Track.job_id) == job.id))).scalars().all()
    plan = await plan_rip(session, job, tracks, min_length_override)
    if plan is None:
        return
    job.rip_method = plan.method
    job.rip_auto_full_disc_percent = plan.full_disc_percent
    job.rip_invocation = plan.invocation
    logger.info("rip plan: %s job_id=%s", _plan_summary(plan), job.id)
    job.metadata_json = {**(job.metadata_json or {}), "rip_min_length_seconds": plan.min_length_seconds}
    session.add(job)
    for track in tracks_to_skip(tracks, job.rip_invocation):
        track.status = TrackStatus.SKIPPED
        session.add(track)
    await session.flush()
