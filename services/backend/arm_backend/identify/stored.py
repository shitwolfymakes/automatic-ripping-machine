"""Stage inputs read back from what a job stores: the work verdict its report records, its placement claims,
its state for Decide, and the operator's source settings for Resolve."""

from __future__ import annotations

import logging
from collections.abc import Collection, Mapping, Sequence
from types import MappingProxyType

from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from arm_common import Config, Job, JobStatus, Track
from arm_common.enums import DiscType, MediaType, PreviouslyRippedAction
from arm_common.schemas import previously_ripped_job_id
from arm_common.schemas.identify import IdentifyReport, ReportCandidate, WorkDisposition
from arm_common.schemas.identity import IdentityClaims, SourceClaims

from arm_backend.constants import CONFIG_SINGLETON_ID
from arm_backend.identify.decide import IdentifyDecisionInputs
from arm_backend.identify.facts.model import TEXT_ORDER
from arm_backend.identify.place.context import enabled_texts
from arm_backend.identify.place.episode_runtime import SOURCE_PREFIX as EPISODE_PREFIX
from arm_backend.identify.place.model import JobPlacement, PlacementResult, TrackPlacement
from arm_backend.identify.profiles import PROFILES, IdentifyProfile, IdentifyProfileId
from arm_backend.identify.report import candidate_record
from arm_backend.identify.resolve.claims import forget_placements_outside
from arm_backend.identify.resolve.precedence import (
    DISC_MAP_PREFIX,
    HINT_PREFIX,
    PLACEMENT_PREFIX,
    effective_round,
    placement_method,
)
from arm_backend.identify.work.model import ScoredCandidate, WorkCandidate, WorkMatchKind, WorkVerdict
from arm_backend.identify.settings import DISC_MAP, disc_map_rank, episode_sources_setting
from arm_backend.metadata.providers.registry import has_capability, in_settings_list
from arm_backend.title_map_service import titles_read_view

logger = logging.getLogger(__name__)

REPORT_KEY = "identify_report"

_PROFILE_BY_MEDIA_TYPE: Mapping[MediaType, IdentifyProfileId] = MappingProxyType(
    {
        MediaType.MOVIE: IdentifyProfileId.MOVIE,
        MediaType.TV: IdentifyProfileId.TV,
        MediaType.MUSIC: IdentifyProfileId.MUSIC,
    }
)


async def load_config(session: AsyncSession) -> Config:
    return (await session.execute(select(Config).where(col(Config.id) == CONFIG_SINGLETON_ID))).scalar_one()


async def job_tracks(session: AsyncSession, job_id: str) -> list[Track]:
    return list((await session.execute(select(Track).where(col(Track.job_id) == job_id))).scalars().all())


def stored_report(job: Job) -> IdentifyReport | None:
    """The job's identify report; None when it has none or it no longer validates."""
    raw = (job.metadata_json or {}).get(REPORT_KEY)
    if raw is None:
        return None
    try:
        return IdentifyReport.model_validate(raw)
    except ValidationError as e:
        logger.warning("identify_report invalid job_id=%s; ignoring it: %s", job.id, e)
        return None


def _scored(row: ReportCandidate) -> ScoredCandidate:
    result = candidate_record(row)
    candidate = WorkCandidate(
        kind=row.kind,
        title=row.title,
        titles=(),
        year=row.year,
        end_year=None,
        ids=row.ids,
        runtimes=(),
        members=(),
        origin_countries=(),
        result=result,
    )
    return ScoredCandidate(candidate, (), row.score)


def load_verdict(job: Job) -> WorkVerdict | None:
    """The work verdict the job's report records, as far as placement and Decide need it: decision, strategy,
    profile, the top candidate's kind and ids, and whether its top row may be picked automatically."""
    report = stored_report(job)
    if report is None:
        return None
    return WorkVerdict(
        decision=WorkMatchKind(report.decision),
        strategy=report.strategy,
        profile=IdentifyProfileId(report.profile) if report.profile else None,
        ranked=tuple(_scored(row) for row in report.candidates[:1]),
        thresholds=None,
        queries=(),
        attempts=(),
        auto_pickable=report.auto_pickable,
    )


def stored_call(job: Job) -> WorkDisposition | None:
    """What was decided about the job's work verdict; None when nothing was yet (no report, or it waits for its
    title map)."""
    report = stored_report(job)
    return report.outcome if report is not None else None


def _hold_reasons(source: SourceClaims) -> tuple[str, ...]:
    raw = source.extra.get("hold_reasons")
    return tuple(str(r) for r in raw) if isinstance(raw, list) else ()


def stored_placement(source_id: str, source: SourceClaims) -> PlacementResult:
    """A stored placement claim set as the result Decide and the report read: method, round, status, margin, hold
    reasons and the roles it gave."""
    return PlacementResult(
        method=placement_method(source_id),
        source=source_id,
        round=effective_round(source),
        status=source.status,
        tracks={ref: TrackPlacement(role=claim.role) for ref, claim in source.tracks.items()},
        job=JobPlacement(),
        margin=source.margin,
        hold_reasons=_hold_reasons(source),
        evidence={},
        alternatives=(),
    )


def stored_placements(claims: IdentityClaims, only: Collection[str] | None = None) -> tuple[PlacementResult, ...]:
    """Every stored placement result in claim order, or those of `only` (source ids)."""
    return tuple(
        stored_placement(sid, source)
        for sid, source in claims.sources.items()
        if sid.startswith(PLACEMENT_PREFIX) and (only is None or sid in only)
    )


def job_profile(job: Job, verdict: WorkVerdict | None) -> IdentifyProfileId | None:
    """The profile a job resolves and places under: its media type (an operator's choice included), else the work
    verdict's; None when neither names one."""
    by_type = _PROFILE_BY_MEDIA_TYPE.get(job.media_type) if job.media_type is not None else None
    return by_type or (verdict.profile if verdict is not None else None)


def forget_placements_of_other_kinds(job: Job, media_type: MediaType | None) -> bool:
    """Forget the stored placements made by methods a job of `media_type` is not placed with (a show's episodes on a
    job now a film, a film's roles on a job now a show): no placer of the new kind replaces them, so they would
    stay on the tracks. Nothing is forgotten for a kind no profile places (none, or data). Returns whether anything
    was removed; the caller settles, which takes the forgotten placements off the tracks."""
    profile = _PROFILE_BY_MEDIA_TYPE.get(media_type) if media_type is not None else None
    return profile is not None and forget_placements_outside(job, PROFILES[profile].placements)


def resolve_profile(job: Job, verdict: WorkVerdict | None) -> IdentifyProfile:
    """The profile the job resolves under (`job_profile`), movie when none is named."""
    return PROFILES[job_profile(job, verdict) or IdentifyProfileId.MOVIE]


def waits_for_title_map(job: Job, tracks: Sequence[Track]) -> bool:
    """A structure scan still waiting for MakeMKV's titles: its refs are re-keyed once the title map lands."""
    return titles_read_view(job, tracks).state == "pending"


def job_state(job: Job, tracks: Sequence[Track], cfg: Config) -> IdentifyDecisionInputs:
    """What Decide needs to know about the job beyond its identity."""
    return IdentifyDecisionInputs(
        ripping=job.status == JobStatus.RIPPING,
        title_map_pending=waits_for_title_map(job, tracks),
        previously_ripped=previously_ripped_job_id(job.metadata_json) is not None,
        on_previously_ripped=str(cfg.on_previously_ripped or PreviouslyRippedAction.HOLD),
        hold_for_review=bool(cfg.hold_for_review),
        block_on_miss=bool(cfg.block_on_miss),
        paused=bool(cfg.ripping_paused),
        is_cd=job.disc_type == DiscType.CD,
    )


def _disc_map_rank(cfg: Config, profile: IdentifyProfileId) -> int | None:
    """Where the disc map's placements rank: on a TV job, where its provider sits in the TV shows list (None when
    the operator unchecked it); on any other job above every episode provider (-1, before the list's first), since
    only episode placements are ranked."""
    if profile is not IdentifyProfileId.TV:
        return -1
    return disc_map_rank(episode_sources_setting(cfg))


def claim_ranks(cfg: Config, profile: IdentifyProfileId) -> dict[str, int]:
    """Within-tier rank of the ranked sources: the disc texts in their fixed order, the episode providers and the
    disc map in the operator's TV shows order."""
    ranks = {f"{HINT_PREFIX}{text}": i for i, text in enumerate(TEXT_ORDER)}
    order = episode_sources_setting(cfg)
    ranks.update({f"{EPISODE_PREFIX}{p}": i for i, p in enumerate(order) if not has_capability(p, DISC_MAP)})
    disc_map = _disc_map_rank(cfg, profile)
    if disc_map is not None:
        ranks[DISC_MAP_PREFIX] = disc_map
    return ranks


def disabled_sources(cfg: Config, profile: IdentifyProfileId) -> frozenset[str]:
    """The ranked sources the operator unchecked: episode providers, the disc map on a TV job, and disc texts not
    enabled."""
    providers = set(episode_sources_setting(cfg))
    texts = enabled_texts(cfg)
    listable = [p for p in in_settings_list("episode_sources") if not has_capability(p, DISC_MAP)]
    episode = {f"{EPISODE_PREFIX}{p}" for p in listable if p not in providers}
    disc_map = {DISC_MAP_PREFIX} if _disc_map_rank(cfg, profile) is None else set()
    hints = {f"{HINT_PREFIX}{t}" for t in TEXT_ORDER if t not in texts}
    return frozenset(episode | disc_map | hints)
