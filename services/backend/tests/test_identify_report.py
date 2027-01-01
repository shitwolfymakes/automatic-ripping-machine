from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime

import pytest
from _identify_work import cand
from arm_common.schemas import JobMetadata, ReportTocCandidate
from arm_common.schemas.identify import HoldReason, IdentifyReport, WorkDisposition

from arm_backend.identify.place.model import JobPlacement, PlacementResult, TrackPlacement
from arm_backend.identify.profiles import PROFILES, IdentifyProfileId
from arm_backend.identify.report import build_report, candidate_record, candidate_result, with_outcome, with_pick
from arm_backend.identify.work.model import (
    ProviderCall,
    ScoredFeature,
    SearchQuery,
    ScoredCandidate,
    WorkMatchKind,
    WorkVerdict,
)
from arm_common.enums import TrackRole
from arm_common.schemas.video_extension import VideoExtension

NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)


def verdict(n: int = 7, attempts: int = 25, profile: IdentifyProfileId | None = IdentifyProfileId.MOVIE) -> WorkVerdict:
    ranked = tuple(
        ScoredCandidate(cand(f"T{i}", year=2000 + i), (ScoredFeature("title_fit", 0.9, "close"),), 90.0 - i)
        for i in range(n)
    )
    return WorkVerdict(
        decision=WorkMatchKind.SHORTLIST,
        strategy="weighted_search",
        profile=profile,
        ranked=ranked,
        thresholds=PROFILES[IdentifyProfileId.MOVIE].thresholds,
        queries=(SearchQuery("alien", "volume_label", "core"),),
        attempts=tuple(ProviderCall("tmdb", "search", "alien", "ok", i, 10, None) for i in range(attempts)),
        auto_pickable=False,
    )


def build(v: WorkVerdict, **kw):
    args = {"held": False, "hold_reasons": (), "outcome": None, "auto_picked": False, "now": NOW} | kw
    return build_report(v, **args)


def restate(report: IdentifyReport, **kw):
    args = {"held": False, "hold_reasons": (), "placements": (), "outcome": None, "auto_picked": False} | kw
    return with_outcome(report, **args)


def test_report_caps_candidates_at_5_and_attempts_at_20():
    report = build(verdict())
    assert [c.title for c in report.candidates] == ["T0", "T1", "T2", "T3", "T4"]
    assert len(report.attempts) == 20
    assert report.runner_up is not None and report.runner_up.title == "T1"


def test_report_fields_come_from_the_verdict():
    report = build(verdict(2), held=True, hold_reasons=["auto_apply_off"], auto_picked=True)
    top = report.candidates[0]
    assert report.decision == "shortlist" and report.profile == "movie" and report.strategy == "weighted_search"
    assert report.thresholds["accept"] == 65.0
    assert report.queries == ["alien"]
    assert top.features[0].weight == 45.0 and top.features[0].value == 0.9
    assert top.provider is None and top.year == 2000
    assert report.held == top
    assert report.hold_reasons == ["auto_apply_off"] and report.auto_picked
    assert report.identified_at == NOW


def test_report_not_held_and_empty_verdict():
    assert build(verdict(2)).held is None
    empty = WorkVerdict(WorkMatchKind.NO_MATCH, None, None, (), None, (), (), False)
    report = build(empty, held=True)
    assert report.held is None and report.candidates == [] and report.thresholds == {}
    assert report.profile is None and report.runner_up is None


def test_report_unknown_feature_weight_is_zero():
    v = verdict(1, profile=IdentifyProfileId.MUSIC)
    assert build(v).candidates[0].features[0].weight == 0.0


def test_report_summarises_placements_and_toc():
    placement = PlacementResult(
        "disc_map",
        "placement:disc_map",
        "scan",
        "ok",
        {"a": TrackPlacement(role=TrackRole.EPISODE), "b": TrackPlacement()},
        JobPlacement(),
        0.4,
        ("close",),
        {},
        (),
    )
    report = build(verdict(1), placements=[placement], toc_candidates=[ReportTocCandidate(id="x")])
    summary = report.placements[0]
    assert (summary.method, summary.round, summary.status, summary.margin) == ("disc_map", "scan", "ok", 0.4)
    assert summary.hold_reasons == ["close"] and summary.tracks_placed == 1
    assert report.toc_candidates == [ReportTocCandidate(id="x")]


def test_with_outcome_restates_held_reasons_and_placements():
    placement = PlacementResult(
        "episode_runtime",
        "placement:episode_runtime:tmdb",
        "scan",
        "ok",
        {"a": TrackPlacement(role=TrackRole.EPISODE)},
        JobPlacement(),
        None,
        ("gap",),
        {},
        (),
    )
    report = build(replace(verdict(2), auto_pickable=True))
    assert (report.outcome, report.auto_pickable) == (None, True)
    held = restate(report, held=True, hold_reasons=[HoldReason.EPISODE_HOLD], placements=[placement])
    assert held.held == report.candidates[0] and held.hold_reasons == ["episode_hold"]
    assert [(p.method, p.tracks_placed) for p in held.placements] == [("episode_runtime", 1)]
    assert restate(build(verdict(0)), held=True).held is None
    assert restate(report).held is None
    picked = restate(report, outcome=WorkDisposition.AUTO_PICKED, auto_picked=True)
    assert (picked.outcome, picked.auto_picked) == (WorkDisposition.AUTO_PICKED, True)


def test_candidate_result_picks_by_index():
    report = build(verdict(3))
    assert candidate_result(report, 2).title == "T2"
    with pytest.raises(IndexError):
        candidate_result(report, 3)


def test_a_candidate_reads_back_as_its_provider_record():
    row = build(verdict(1)).candidates[0]
    record = candidate_record(row)
    assert (record.title, record.year, record.kind, record.ids) == (row.title, row.year, "movie", row.ids)


def test_an_operator_pick_decides_the_work():
    report = build(verdict(2), outcome=WorkDisposition.CLOSE_MISS)
    assert (with_pick(report, 1).picked, with_pick(report, 1).outcome) == (1, WorkDisposition.APPLIED)
    assert with_pick(report, None).outcome is WorkDisposition.APPLIED


def test_report_round_trips_through_job_metadata():
    report = build(verdict(3), held=True)
    md = JobMetadata(identify_report=report)
    again = JobMetadata.model_validate(md.model_dump(mode="json"))
    assert again.identify_report == report


def _exact(
    score: float, profile: IdentifyProfileId = IdentifyProfileId.MOVIE, decision: WorkMatchKind = WorkMatchKind.EXACT
):
    top = ScoredCandidate(cand("Round Midnight", year=1986), (), score)
    return WorkVerdict(
        decision=decision,
        strategy="thediscdb",
        profile=profile,
        ranked=(top,),
        thresholds=PROFILES[profile].thresholds,
        queries=(),
        attempts=(),
        auto_pickable=False,
    )


@pytest.mark.parametrize(
    ("v", "flagged"),
    [
        (_exact(12.0), True),  # the disc's text scores the exact match too low to agree
        (_exact(20.0), False),
        (_exact(12.0, decision=WorkMatchKind.ACCEPT), False),  # only an exact match is flagged
        (_exact(0.0, profile=IdentifyProfileId.MUSIC), False),  # a CD has no text to weigh
    ],
)
def test_an_exact_match_the_disc_text_contradicts_is_flagged(v: WorkVerdict, flagged: bool) -> None:
    assert build(v).text_disagrees is flagged


def test_no_match_is_never_flagged() -> None:
    nothing = WorkVerdict(WorkMatchKind.NO_MATCH, None, None, (), None, (), (), False)
    assert build(nothing).text_disagrees is False
    assert restate(build(_exact(12.0))).text_disagrees is True


def test_a_shortlist_report_counts_the_rows_it_offers() -> None:
    assert build(verdict(n=7)).shortlist == 5  # within the window, at most shortlist_max
    narrow = verdict(n=3)
    low = ScoredCandidate(cand("Far", year=1990), (), 50.0)  # more than the window below the best
    assert build(replace(narrow, ranked=(*narrow.ranked, low))).shortlist == 3
    assert build(_exact(90.0)).shortlist == 0
    assert build(replace(narrow, thresholds=None)).shortlist == 0


def test_candidate_runtime_comes_from_its_record() -> None:
    """Each report candidate carries its record's runtime for the shortlist's Runtime column; None when unknown."""
    v = verdict(n=2)
    timed_record = replace(v.ranked[0].candidate.result, extension=VideoExtension(kind="video", runtime_minutes=113.0))
    timed = replace(v.ranked[0].candidate, result=timed_record)
    v = replace(v, ranked=(replace(v.ranked[0], candidate=timed), v.ranked[1]))
    report = build(v)
    assert report.candidates[0].runtime_minutes == 113.0
    assert report.candidates[1].runtime_minutes is None


def test_report_keeps_the_disc_runtime() -> None:
    assert build(replace(verdict(n=1), disc_runtime_minutes=113.0)).disc_runtime_minutes == 113.0
    assert build(verdict(n=1)).disc_runtime_minutes is None
