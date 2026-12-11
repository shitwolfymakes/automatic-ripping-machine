"""Builds the stored identify report from a work verdict and what was done with it."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import asdict
from datetime import datetime

from arm_common.schemas.identify import (
    REPORT_MAX_ATTEMPTS,
    REPORT_MAX_CANDIDATES,
    HoldReason,
    IdentifyReport,
    ReportPlacement,
    ReportCall,
    ReportCandidate,
    ReportFeature,
    ReportTocCandidate,
    WorkDisposition,
)

from arm_backend.identify.place.model import PlacementResult
from arm_backend.identify.profiles import PROFILES
from arm_backend.identify.work.decide import shortlist_rows
from arm_backend.identify.work.model import ProviderCall, ScoredCandidate, WorkMatchKind, WorkVerdict
from arm_backend.metadata.base import ProviderRecord, ProviderRef, video_extension


def _report_candidate(scored: ScoredCandidate, weights: dict[str, float]) -> ReportCandidate:
    result = scored.candidate.result
    video = video_extension(result)
    return ReportCandidate(
        title=scored.candidate.title,
        year=scored.candidate.year,
        kind=scored.candidate.kind,
        provider=result.ref.provider,
        provider_ref=result.ref.ref,
        ids=scored.candidate.ids,
        poster_url=result.poster_url,
        runtime_minutes=video.runtime_minutes if video is not None else None,
        score=scored.score,
        features=[
            ReportFeature(name=f.name, value=f.value, weight=weights.get(f.name, 0.0), note=f.note)
            for f in scored.features
        ],
    )


def _report_attempt(attempt: ProviderCall) -> ReportCall:
    return ReportCall(**asdict(attempt))


def _placement_summary(placement: PlacementResult) -> ReportPlacement:
    return ReportPlacement(
        method=placement.method,
        round=placement.round,
        status=placement.status,
        margin=placement.margin,
        hold_reasons=list(placement.hold_reasons),
        tracks_placed=len(placement.placed_refs),
    )


def shortlist_size(verdict: WorkVerdict) -> int:
    """How many leading candidates the shortlist offers; 0 when the verdict is not a shortlist."""
    if verdict.decision is not WorkMatchKind.SHORTLIST or verdict.thresholds is None:
        return 0
    return len(shortlist_rows(verdict.ranked, verdict.thresholds))


def text_disagrees(verdict: WorkVerdict) -> bool:
    """An exact match whose disc text scores below its profile's `text_disagrees_below`."""
    top, t = verdict.top, verdict.thresholds
    if verdict.decision is not WorkMatchKind.EXACT or top is None or t is None:
        return False
    return top.score < t.text_disagrees_below


def build_report(
    verdict: WorkVerdict,
    *,
    held: bool,
    hold_reasons: Sequence[HoldReason],
    outcome: WorkDisposition | None,
    auto_picked: bool,
    now: datetime,
    placements: Sequence[PlacementResult] = (),
    toc_candidates: Sequence[ReportTocCandidate] = (),
) -> IdentifyReport:
    """The report for `verdict`; `held` marks the top candidate as held for the operator and `outcome` is what was
    decided about the work (None while it waits for the title map)."""
    weights = dict(PROFILES[verdict.profile].weights) if verdict.profile else {}
    candidates = [_report_candidate(s, weights) for s in verdict.ranked[:REPORT_MAX_CANDIDATES]]
    return IdentifyReport(
        decision=verdict.decision.value,
        strategy=verdict.strategy,
        profile=verdict.profile.value if verdict.profile else None,
        candidates=candidates,
        shortlist=shortlist_size(verdict),
        runner_up=_report_candidate(verdict.runner_up, weights) if verdict.runner_up else None,
        thresholds=asdict(verdict.thresholds) if verdict.thresholds else {},
        queries=[q.text for q in verdict.queries],
        attempts=[_report_attempt(a) for a in verdict.attempts[:REPORT_MAX_ATTEMPTS]],
        held=candidates[0] if held and candidates else None,
        hold_reasons=list(hold_reasons),
        outcome=outcome,
        auto_pickable=verdict.auto_pickable,
        auto_picked=auto_picked,
        text_disagrees=text_disagrees(verdict),
        disc_runtime_minutes=verdict.disc_runtime_minutes,
        toc_candidates=list(toc_candidates),
        placements=[_placement_summary(p) for p in placements],
        identified_at=now,
    )


def with_outcome(
    report: IdentifyReport,
    *,
    held: bool,
    hold_reasons: Sequence[HoldReason],
    placements: Sequence[PlacementResult],
    outcome: WorkDisposition | None,
    auto_picked: bool,
) -> IdentifyReport:
    """`report` restated for a later decision on the same work: what is held, why, the placements now stored, what
    was decided about the work and whether its top row was auto-picked."""
    return report.model_copy(
        update={
            "held": report.candidates[0] if held and report.candidates else None,
            "hold_reasons": list(hold_reasons),
            "placements": [_placement_summary(p) for p in placements],
            "outcome": outcome,
            "auto_picked": auto_picked,
        }
    )


def candidate_result(report: IdentifyReport, index: int) -> ReportCandidate:
    """The report's candidate at `index` (best first); IndexError when there is none."""
    return report.candidates[index]


def candidate_record(row: ReportCandidate) -> ProviderRecord:
    """A report candidate's own fields as a provider record: title, year, kind, provider, ids and poster."""
    return ProviderRecord(
        title=row.title,
        year=row.year,
        kind=row.kind,
        ids=row.ids,
        poster_url=row.poster_url,
        ref=ProviderRef(provider=row.provider, ref=row.provider_ref),
    )


def with_pick(report: IdentifyReport, picked: int | None) -> IdentifyReport:
    """`report` marking the candidate the operator accepted (None: none of them, a resolve). Either way the
    operator decided the work: it is applied."""
    return report.model_copy(update={"picked": picked, "outcome": WorkDisposition.APPLIED})
