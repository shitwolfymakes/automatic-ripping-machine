"""Sibling discs of the same show: which live jobs they are, and which seasons and episodes they hold."""

from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from arm_common import Job, JobStatus, Track
from arm_common.enums import MediaType
from arm_common.schemas import ExternalIds

from arm_backend.identity.episodes.continuity import SiblingDisc
from arm_backend.identify.resolve.ids import current_ids

# Jobs that never produced a disc's episodes; they are not siblings.
_DEAD_STATUSES = frozenset({JobStatus.FAILED, JobStatus.ABANDONED})


async def sibling_rows(session: AsyncSession, job: Job) -> list[tuple[Job, list[Track]]]:
    """Other live TV jobs of the same show (a shared show id, not the title
    string), with their tracks; a job with no external ids has none. Failed
    and abandoned jobs never hold episodes. Tracks load only for these."""
    ids = current_ids(job)
    if not ids:
        return []
    stmt = select(Job).where(col(Job.media_type) == MediaType.TV)
    jobs = [
        j
        for j in (await session.execute(stmt)).scalars().all()
        if j.id != job.id and j.status not in _DEAD_STATUSES and _shares_id(ids, current_ids(j))
    ]
    if not jobs:
        return []
    tracks = (await session.execute(select(Track).where(col(Track.job_id).in_([j.id for j in jobs])))).scalars().all()
    return [(j, [t for t in tracks if t.job_id == j.id]) for j in jobs]


def _shares_id(ids: ExternalIds, other: ExternalIds) -> bool:
    return any(other.get(key) == value for key, value in ids.items())


def episode_range(first: int, last: int | None) -> range:
    """The episode numbers a track holds: `first` through a double episode's
    `last`, or `first` alone when `last` is unset or below it."""
    return range(first, max(last or first, first) + 1)


def _held_numbers(sibling: Job, tracks: Sequence[Track], season: int) -> frozenset[int]:
    numbers: set[int] = set()
    for t in tracks:
        track_season = t.season if t.season is not None else sibling.season
        if track_season != season or t.episode_number is None:
            continue
        numbers.update(episode_range(t.episode_number, t.episode_number_end))
    return frozenset(numbers)


def _seasons_of(sibling: Job, tracks: Sequence[Track]) -> set[int]:
    """Every season a sibling job holds: its own season and each track's."""
    return {season for season in (sibling.season, *(t.season for t in tracks)) if season is not None}


def siblings_by_season(rows: Sequence[tuple[Job, list[Track]]]) -> dict[int, tuple[SiblingDisc, ...]]:
    """Season -> the sibling discs holding it, ascending, each with the episode numbers it holds there (empty when
    its tracks carry none yet: the season still counts as one the siblings hold)."""
    by_season: dict[int, list[SiblingDisc]] = {}
    for sibling, tracks in rows:
        for season in _seasons_of(sibling, tracks):
            disc = SiblingDisc(sibling.disc_number, _held_numbers(sibling, tracks, season))
            by_season.setdefault(season, []).append(disc)
    return {season: tuple(by_season[season]) for season in sorted(by_season)}
