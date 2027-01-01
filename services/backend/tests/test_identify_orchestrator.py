"""The identify orchestrator end to end on an in-memory session, with every provider call answered by the corpus
catalogs: how each decision becomes job columns, claims, a report, a status, events and log lines, and when
placement is scheduled."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from arm_backend.identify import events as events_module
from arm_backend.identify import orchestrator as orchestrator_module
from arm_backend.identify import transitions as transitions_module
from arm_backend.identify.decide import IdentifyDecision, IdentifyDecisionKind, HoldReason
from arm_backend.identify.facts.source_name import stored_source_name
from arm_backend.identify.orchestrator import IdentifyOrchestrator, JobBusy, NoStoredScan
from arm_backend.identify.resolve.claims import claims_of, put_source, record_manual_job, set_unsure
from arm_backend.identify.stored import load_verdict
from arm_backend.identify.work.identify import identify_work
from arm_backend.identify.work.model import ScoredCandidate, WorkMatchKind, WorkVerdict
from arm_backend.identify.work.pick import refetch_top
from arm_backend.identify.work.provider_calls import ProviderCalls
from arm_backend.metadata.base import ProviderRecord, ProviderRef
from arm_backend.metadata.providers.registry import build_online_sources, build_sessions
from arm_backend.rip_preset_resolution import RipPresetUnavailable
from arm_backend.title_map_service import apply_titles_report
from arm_common import (
    DiscFingerprint,
    DiscType,
    Job,
    JobStatus,
    MediaType,
    Track,
)
from arm_common.enums import MissMediaType
from arm_common.schemas import MusicMeta, ScanResult, ReportTocCandidate, flag_is_set
from arm_common.schemas.identify import IdentifyReport, ReportCall
from arm_common.schemas.identity import SourceClaims, TrackClaim
from arm_common.schemas.ripper import TitlesReport
from tests._identify_work import cand
from tests._identify_world import BR2049_ISO
from tests._identify_world import make_config as _cfg
from tests._identify_world import scan as _scan
from tests._identify_world import world as _world
from tests._logs import LineCapture
from tests._services import no_wait_services
from tests._strategy_fakes import FakeSource, returning
from tests.bd_structure_scans import br3d_makemkv_titles, br3d_structure_scan
from tests.test_ripper_router import _session_row
from arm_common.schemas.music_extension import MusicExtension


def _labelled(label: str, disc_type: DiscType = DiscType.DVD) -> ScanResult:
    return _scan("movie_the_matrix_ntsc").model_copy(update={"volume_label": label, "disc_type": disc_type})


def _report(job: Job) -> dict[str, Any]:
    return job.metadata_json["identify_report"]  # type: ignore[index, no-any-return]


def _messages(job_log: LineCapture, event: str) -> list[str]:
    return [line["msg"] for line in job_log.lines(event=event)]


# --- apply -------------------------------------------------------------------------------------------------------


async def test_new_movie_disc_applies(job_log: LineCapture) -> None:
    w = _world(disc_type=DiscType.BLURAY)

    decision = await w.identify(_scan("movie_1917"))

    assert decision.status is IdentifyDecisionKind.APPLY
    job = w.job
    assert (job.title, job.year, job.media_type, job.status) == ("1917", 2019, MediaType.MOVIE, JobStatus.IDENTIFIED)
    assert job.identity_provenance is not None and job.identity_provenance["title"] == "work:weighted_search"
    sources = claims_of(job).sources
    assert sources["work:weighted_search"].suggestion is False
    assert sources["hint:volume_label"].job.title == "1917"
    report = _report(job)
    assert (report["decision"], report["held"], report["auto_picked"]) == ("accept", None, False)
    assert job.metadata_json["identity"]["provider"] == "tmdb"
    assert job.metadata_json["scan_result"]["volume_label"] == "1917"
    assert w.placement.scheduled == [("job_1", "identify")]
    assert w.db.committed == 1
    assert w.events == ["job.identity_updated"]
    assert _messages(job_log, "identify.resolved") == ["identified: 1917 (2019), TMDb title search"]


async def test_review_gate_parks_an_applied_disc_with_a_countdown_and_its_tracks() -> None:
    w = _world(disc_type=DiscType.BLURAY, hold_for_review=True)

    decision = await w.identify(_scan("movie_1917"))

    assert (decision.status, decision.review_countdown) == (IdentifyDecisionKind.APPLY, True)
    assert w.job.status == JobStatus.AWAITING_REVIEW and w.job.wait_start_time is not None
    assert sorted(t.source_ref for t in w.db.rows["tracks"]) == ["00100.mpls", "00800.mpls"]
    assert claims_of(w.job).sources["preset"].tracks
    assert w.events[-1] == "rip.awaiting_review"


async def test_tv_disc_applies_and_schedules_placement() -> None:
    w = _world("breaking_bad.json")

    decision = await w.identify(_scan("breaking_bad_s1_d1"))

    assert decision.status is IdentifyDecisionKind.APPLY
    job = w.job
    assert (job.title, job.media_type, job.season, job.disc_number) == ("Breaking Bad", MediaType.TV, 1, 1)
    assert job.status == JobStatus.IDENTIFIED
    assert w.placement.scheduled == [("job_1", "identify")]
    verdict = load_verdict(job)
    assert verdict is not None and verdict.top is not None
    assert (verdict.decision, verdict.profile, verdict.top.candidate.kind) == (WorkMatchKind.ACCEPT, "tv", "tv")


# --- hold ----------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("cfg", "status", "countdown", "events", "outcome"),
    [
        ({"block_on_miss": True}, JobStatus.AWAITING_REVIEW, False, ["rip.needs_user_input"], "waiting for review"),
        (
            {"hold_for_review": True},
            JobStatus.AWAITING_REVIEW,
            True,
            ["rip.awaiting_review"],
            "ripping when the review countdown ends",
        ),
        ({}, JobStatus.IDENTIFIED, False, [], "ripping as unidentified"),
    ],
)
async def test_shortlist_holds_with_suggestion_columns(
    job_log: LineCapture, cfg: dict[str, Any], status: JobStatus, countdown: bool, events: list[str], outcome: str
) -> None:
    w = _world("movie_total_recall.json", miss_media_type=MissMediaType.TV, **cfg)

    decision = await w.identify(_scan("movie_total_recall"))

    assert (decision.status, decision.reasons) == (IdentifyDecisionKind.MISS, (HoldReason.CLOSE,))
    job = w.job
    # The close rows do not name the job: it keeps its miss title, routed by the miss type.
    assert (job.title, job.year, job.media_type) == ("Total Recall", None, MediaType.TV)
    assert job.identity_provenance is not None and job.identity_provenance["title"] == "hint:volume_label"
    assert job.status == status and (job.wait_start_time is not None) is countdown
    assert flag_is_set(job.metadata_json, "unidentified")
    assert flag_is_set(job.metadata_json, "blocked_miss") is bool(cfg.get("block_on_miss"))
    assert "work:weighted_search" not in claims_of(job).sources
    report = _report(job)
    assert report["held"]["title"] == "Total Recall" and report["held"]["year"] == 1990
    assert report["hold_reasons"] == ["close"]
    assert len(report["candidates"]) == 2
    assert w.db.rows["tracks"]
    assert [e for e in w.events if e.startswith("rip.")] == events
    [line] = _messages(job_log, "identify.shortlisted")
    assert line.startswith("shortlisted: 2 close candidates for ")
    assert line.endswith(f"best: Total Recall (1990), score 72; {outcome}")


async def test_a_confident_match_with_auto_apply_off_is_held_as_a_suggestion(job_log: LineCapture) -> None:
    w = _world(disc_type=DiscType.BLURAY, movie_auto_apply=False)

    decision = await w.identify(_scan("movie_1917"))

    assert decision.reasons == (HoldReason.AUTO_APPLY_OFF,)
    assert w.job.status == JobStatus.AWAITING_REVIEW and w.job.wait_start_time is None
    assert w.job.media_type == MediaType.MOVIE
    assert claims_of(w.job).sources["work:weighted_search"].suggestion is True
    assert _report(w.job)["held"]["title"] == "1917"
    assert _messages(job_log, "identify.held") == ["held: movie hit '1917' held for confirmation (auto-apply off)"]


async def test_previously_ripped_hold(job_log: LineCapture) -> None:
    w = _world(disc_type=DiscType.BLURAY)

    decision = await w.identify(_scan("movie_1917"), previous_job_id="job_prev")

    assert (decision.status, decision.reasons) == (IdentifyDecisionKind.HOLD, (HoldReason.PREVIOUSLY_RIPPED,))
    assert w.job.status == JobStatus.AWAITING_REVIEW and w.job.wait_start_time is None
    assert w.job.metadata_json["previously_ripped"] == {"job_id": "job_prev"}
    assert _report(w.job)["held"] is None
    held = [e for e in w.hub.events if e["event_type"] == "rip.awaiting_review"]
    assert held[0]["payload"]["previous_job_id"] == "job_prev"
    assert _messages(job_log, "identify.held") == ["held: disc already ripped as job_prev"]


# --- auto-pick -----------------------------------------------------------------------------------------------------


def _pickable(*, provider_ref: str | None = None) -> Any:
    """An identifier whose shortlist is auto-pickable (its top row pointed at `provider_ref` when given)."""

    async def identify(*args: Any, **kw: Any) -> WorkVerdict:
        verdict = await identify_work(*args, **kw)
        top = verdict.ranked[0]
        if provider_ref is not None:
            result = replace(top.candidate.result, ref=replace(top.candidate.result.ref, ref=provider_ref))
            top = replace(top, candidate=replace(top.candidate, result=result))
        return replace(verdict, ranked=(top, *verdict.ranked[1:]), auto_pickable=True)

    return identify


async def test_auto_pick_refetches_the_top_row_and_applies_it(job_log: LineCapture) -> None:
    w = _world("movie_total_recall.json", identifier=_pickable(), movie_auto_pick_best=True)

    decision = await w.identify(_scan("movie_total_recall"))

    assert (decision.status, decision.auto_pick) == (IdentifyDecisionKind.APPLY, True)
    assert (w.job.title, w.job.year, w.job.status) == ("Total Recall", 1990, JobStatus.IDENTIFIED)
    assert claims_of(w.job).sources["work:weighted_search"].suggestion is False
    assert _report(w.job)["auto_picked"] is True
    assert job_log.events("identify.auto_picked", "identify.resolved") == ["identify.auto_picked", "identify.resolved"]


async def test_a_failed_auto_pick_refetch_holds_the_shortlist() -> None:
    w = _world("movie_total_recall.json", identifier=_pickable(provider_ref="999999"), movie_auto_pick_best=True)

    decision = await w.identify(_scan("movie_total_recall"))

    assert (decision.status, decision.reasons) == (IdentifyDecisionKind.MISS, (HoldReason.CLOSE,))
    assert "work:weighted_search" not in claims_of(w.job).sources
    assert _report(w.job)["auto_picked"] is False and _report(w.job)["held"] is not None


# --- miss ----------------------------------------------------------------------------------------------------------


async def test_no_match_uses_hint_title(job_log: LineCapture) -> None:
    w = _world()

    decision = await w.identify(_labelled("THE_UNLISTED_PICTURE"))

    assert (decision.status, decision.miss_mode) == (IdentifyDecisionKind.MISS, "park")
    job = w.job
    assert not any(sid.startswith("work:") for sid in claims_of(job).sources)
    assert job.title == claims_of(job).sources["hint:volume_label"].job.title == "The Unlisted Picture"
    assert job.identity_provenance is not None and job.identity_provenance["title"] == "hint:volume_label"
    assert (job.status, job.media_type) == (JobStatus.IDENTIFIED, MediaType.MOVIE)
    assert flag_is_set(job.metadata_json, "unidentified")
    assert w.db.rows["tracks"]
    assert _messages(job_log, "identify.missed") == [
        'not identified: no close match for "the unlisted picture"; ripping as unidentified'
    ]


async def test_a_blocked_video_miss_waits_for_the_operator() -> None:
    w = _world(block_on_miss=True)

    await w.identify(_labelled("THE_UNLISTED_PICTURE"))

    assert w.job.status == JobStatus.AWAITING_REVIEW and w.job.wait_start_time is None
    assert flag_is_set(w.job.metadata_json, "blocked_miss")
    assert w.events[-1] == "rip.needs_user_input"


async def test_a_label_with_no_title_misses_with_no_query(job_log: LineCapture) -> None:
    w = _world("bare_label.json", hold_for_review=True)

    await w.identify(_scan("bare_season_1_disc_2"))

    assert w.job.status == JobStatus.AWAITING_REVIEW and w.job.wait_start_time is not None
    assert (w.job.season, w.job.disc_number) == (1, 2)
    assert _messages(job_log, "identify.missed") == [
        "not identified: no source answered; ripping when the review countdown ends"
    ]


async def test_timeout_sets_flag_and_parks(monkeypatch: pytest.MonkeyPatch, job_log: LineCapture) -> None:
    monkeypatch.setattr(orchestrator_module, "IDENTIFY_SECONDS", -1.0)
    w = _world(block_on_miss=True)

    decision = await w.identify(_scan("movie_the_matrix_ntsc"))

    assert (decision.status, decision.miss_mode) == (IdentifyDecisionKind.MISS, "block")
    assert flag_is_set(w.job.metadata_json, "dispatch_timeout")
    assert w.job.status == JobStatus.AWAITING_REVIEW
    attempts = _report(w.job)["attempts"]
    assert (attempts[-1]["provider"], attempts[-1]["status"]) == ("identify", "timeout")
    assert _messages(job_log, "identify.missed") == ["not identified: lookup took longer than 25 s; waiting for review"]


async def test_an_audio_cd_is_named_by_its_label_and_rips_unidentified(job_log: LineCapture) -> None:
    w = _world(disc_type=DiscType.CD, block_on_miss=True)

    decision = await w.identify(ScanResult(disc_type=DiscType.CD, volume_label="SOME_ALBUM_DISC_2"))

    assert (decision.status, decision.miss_mode) == (IdentifyDecisionKind.MISS, None)
    # The label's title only: a CD proposes no disc number from its markers.
    hint = claims_of(w.job).sources["hint:volume_label"].job
    assert hint.model_dump(exclude_none=True) == {"title": "Some Album"}
    assert (w.job.title, w.job.disc_number) == ("Some Album", None)
    assert w.job.status == JobStatus.IDENTIFIED and flag_is_set(w.job.metadata_json, "unidentified")
    assert w.db.rows["tracks"] == []
    assert _messages(job_log, "identify.missed") == ["not identified: no source answered; ripping as unidentified"]


@pytest.mark.parametrize(
    ("block", "status", "unidentified", "events"),
    [
        (True, JobStatus.AWAITING_USER_ID, False, ["rip.needs_user_input"]),
        (False, JobStatus.IDENTIFIED, True, []),
    ],
)
async def test_a_data_disc_miss_waits_or_rips(
    block: bool, status: JobStatus, unidentified: bool, events: list[str]
) -> None:
    w = _world(disc_type=DiscType.DATA, block_on_miss=block)

    await w.identify(ScanResult(disc_type=DiscType.DATA, volume_label="BACKUP"))

    assert w.job.status == status
    assert w.job.title == "Backup"
    assert flag_is_set(w.job.metadata_json, "unidentified") is unidentified
    assert [e for e in w.events if e.startswith("rip.")] == events


# --- wait (title map pending) --------------------------------------------------------------------------------------


async def test_structure_scan_waits_no_placement(job_log: LineCapture) -> None:
    w = _world("movie_blade_runner_2049.json", disc_type=DiscType.BLURAY, source_path=BR2049_ISO)

    decision = await w.identify(br3d_structure_scan())

    assert decision.status is IdentifyDecisionKind.WAIT
    assert w.placement.scheduled == []
    assert w.job.status == JobStatus.AWAITING_REVIEW and w.job.wait_start_time is None
    assert stored_source_name(w.job) == "Blade_Runner_2049_(2017)_[3D]"
    assert _messages(job_log, "identify.held") == ["held: waiting for the disc's title list"]

    again = await w.orchestrator.replace(w.db, w.job, trigger="title_map")
    assert again.status is IdentifyDecisionKind.WAIT and w.placement.scheduled == []

    scan = br3d_structure_scan().model_copy(update={"titles": br3d_makemkv_titles()})
    w.job.metadata_json = {**w.job.metadata_json, "scan_result": scan.model_dump(mode="json")}
    landed = await w.orchestrator.replace(w.db, w.job, trigger="title_map")

    assert landed.status is IdentifyDecisionKind.APPLY
    assert w.placement.scheduled == [("job_1", "title_map")]
    assert w.placement.calls[-3:] == ["invalidate", "release", "schedule:title_map"]
    assert w.job.title == "Blade Runner 2049" and w.job.status == JobStatus.IDENTIFIED
    # The settle that ends the wait logs the outcome identify would have.
    assert _messages(job_log, "identify.resolved") == ["identified: Blade Runner 2049 (2017), TMDb title search"]


async def test_title_map_replaces_the_placed_refs_without_a_search() -> None:
    """A title map landing settles the job through `replace`: the tracks keep their playlist refs and take
    MakeMKV's sizes and names, the claims stay keyed by those refs, placement is scheduled, and the disc is not
    identified again, so no provider request is made."""
    requests: list[httpx.Request] = []

    def count(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={})

    w = _world("movie_blade_runner_2049.json", disc_type=DiscType.BLURAY, source_path=BR2049_ISO)
    await w.identify(br3d_structure_scan())
    before = {t.source_ref: (t.expected_size_bytes, t.playlist_name) for t in w.db.rows["tracks"]}
    assert w.placement.scheduled == []
    http = httpx.AsyncClient(transport=httpx.MockTransport(count))
    services = no_wait_services(http)
    online = build_online_sources(services, build_sessions(services))
    w.orchestrator = IdentifyOrchestrator(w.hub, w.placement, lambda c: ProviderCalls.for_config(c, online))  # type: ignore[arg-type]

    await apply_titles_report(w.db, w.orchestrator, w.job, TitlesReport(titles=br3d_makemkv_titles()))

    after = {t.source_ref: (t.expected_size_bytes, t.playlist_name) for t in w.db.rows["tracks"]}
    claimed = {ref for src in claims_of(w.job).sources.values() for ref in src.tracks}
    assert requests == []
    assert after.keys() == before.keys() and after != before
    assert claimed and claimed <= after.keys()
    assert w.placement.scheduled == [("job_1", "title_map")]


def _structure_identifier(decision: WorkMatchKind, *, pickable: bool = False) -> Any:
    """An identifier that reads the Blade Runner 2049 structure scan as `decision` (auto-pickable when `pickable`)."""

    async def identify(*args: Any, **kw: Any) -> WorkVerdict:
        verdict = await identify_work(*args, **kw)
        if decision is WorkMatchKind.NO_MATCH:
            return replace(verdict, decision=decision, strategy=None, ranked=())
        return replace(verdict, decision=decision, auto_pickable=pickable)

    return identify


async def _wait_then_map(identifier: Any, **cfg: Any) -> tuple[Any, IdentifyDecision]:
    """Identify the structure scan (which waits for its title map), then land the map; the world and the settle."""
    w = _world(
        "movie_blade_runner_2049.json", disc_type=DiscType.BLURAY, source_path=BR2049_ISO, identifier=identifier, **cfg
    )
    waited = await w.identify(br3d_structure_scan())
    assert waited.status is IdentifyDecisionKind.WAIT and _report(w.job)["outcome"] is None
    scan = br3d_structure_scan().model_copy(update={"titles": br3d_makemkv_titles()})
    w.job.metadata_json = {**w.job.metadata_json, "scan_result": scan.model_dump(mode="json")}
    return w, await w.orchestrator.replace(w.db, w.job, trigger="title_map")


async def test_a_waiting_shortlist_is_auto_picked_once_the_title_map_lands(job_log: LineCapture) -> None:
    w, landed = await _wait_then_map(
        _structure_identifier(WorkMatchKind.SHORTLIST, pickable=True), movie_auto_pick_best=True
    )

    assert (landed.status, landed.auto_pick) == (IdentifyDecisionKind.APPLY, True)
    assert (w.job.title, w.job.status) == ("Blade Runner 2049", JobStatus.IDENTIFIED)
    assert claims_of(w.job).sources["work:weighted_search"].suggestion is False
    report = _report(w.job)
    # The stored report is restated, not rebuilt: the identify's queries stay.
    assert (report["outcome"], report["auto_picked"]) == ("auto_picked", True) and report["queries"]
    assert job_log.events("identify.auto_picked", "identify.resolved") == ["identify.auto_picked", "identify.resolved"]


async def test_a_waiting_close_shortlist_is_routed_as_a_miss_once_the_title_map_lands(job_log: LineCapture) -> None:
    w, landed = await _wait_then_map(_structure_identifier(WorkMatchKind.SHORTLIST))

    assert (landed.status, landed.reasons) == (IdentifyDecisionKind.MISS, (HoldReason.CLOSE,))
    # The close rows do not name the job: no work claim, no provider record, the disc's own title.
    assert "work:weighted_search" not in claims_of(w.job).sources
    assert w.job.identity_provenance is not None and w.job.identity_provenance["title"].startswith("hint:")
    assert "provider_raw" not in w.job.metadata_json
    assert flag_is_set(w.job.metadata_json, "unidentified")
    assert _report(w.job)["outcome"] == "close_miss"
    [line] = _messages(job_log, "identify.shortlisted")
    assert line.startswith("shortlisted: ")


async def test_a_waiting_match_with_auto_apply_off_is_held_once_the_title_map_lands(job_log: LineCapture) -> None:
    w, landed = await _wait_then_map(_structure_identifier(WorkMatchKind.ACCEPT), movie_auto_apply=False)

    assert (landed.status, landed.reasons) == (IdentifyDecisionKind.HOLD, (HoldReason.AUTO_APPLY_OFF,))
    assert claims_of(w.job).sources["work:weighted_search"].suggestion is True
    assert _report(w.job)["outcome"] == "held"
    assert _messages(job_log, "identify.held")[-1] == (
        "held: movie hit 'Blade Runner 2049' held for confirmation (auto-apply off)"
    )


async def test_a_waiting_miss_keeps_the_miss_titles_and_routes_by_the_miss_type() -> None:
    w = _world(
        "movie_blade_runner_2049.json",
        disc_type=DiscType.BLURAY,
        source_path=BR2049_ISO,
        identifier=_structure_identifier(WorkMatchKind.NO_MATCH),
        miss_media_type=MissMediaType.TV,
    )

    decision = await w.identify(br3d_structure_scan())

    assert (decision.status, decision.miss_tracks) == (IdentifyDecisionKind.WAIT, True)
    assert w.job.media_type == MediaType.TV
    assert w.job.identity_provenance is not None and w.job.identity_provenance["media_type"] == "preset"
    assert claims_of(w.job).sources["preset"].job.media_type == MediaType.TV
    assert not flag_is_set(w.job.metadata_json, "unidentified")


async def test_a_status_move_alone_is_announced() -> None:
    w, landed = await _wait_then_map(_structure_identifier(WorkMatchKind.ACCEPT))
    before = len(w.events)
    w.job.status, w.job.wait_start_time = JobStatus.AWAITING_REVIEW, None

    await w.orchestrator.settle(w.db, w.job, "placement")

    assert w.job.status == JobStatus.IDENTIFIED
    assert w.events[before:] == ["job.identity_updated"]


# --- settle from placement -----------------------------------------------------------------------------------------


async def test_a_placement_hold_leaves_an_identified_job_identified_and_unsure(job_log: LineCapture) -> None:
    w = _world("breaking_bad.json")
    await w.identify(_scan("breaking_bad_s1_d1"))
    w.db.rows["tracks"] = [Track(id="trk_1", job_id="job_1", index=1, source_ref="1")]
    held = SourceClaims(
        suggestion=True,
        round="scan",
        tracks={"1": TrackClaim(season=1, episode=1)},
        extra={"hold_reasons": ["gap"]},
    )
    put_source(w.job, "placement:episode_runtime:tmdb", held)
    put_source(w.job, "placement:episode_runtime:tvdb", SourceClaims(status="error"))

    decision = await w.orchestrator.settle(w.db, w.job, "placement")

    assert (decision.status, decision.reasons) == (IdentifyDecisionKind.HOLD, (HoldReason.EPISODE_HOLD,))
    report = _report(w.job)
    assert report["decision"] == "accept" and report["held"] is None
    assert report["hold_reasons"] == ["episode_hold"]
    assert [(p["method"], p["status"]) for p in report["placements"]] == [
        ("episode_runtime", "ok"),
        ("episode_runtime", "error"),
    ]
    assert w.job.status == JobStatus.IDENTIFIED and claims_of(w.job).unsure is True
    assert w.db.rows["tracks"][0].episode_number == 1
    assert "rip.awaiting_review" not in w.events
    assert _messages(job_log, "identify.held") == []


async def test_a_later_apply_leaves_an_identified_job_where_it_is() -> None:
    w = _world("breaking_bad.json")
    await w.identify(_scan("breaking_bad_s1_d1"))
    w.db.rows["config"][0].hold_for_review = True

    decision = await w.orchestrator.settle(w.db, w.job, "placement")

    assert (decision.status, decision.review_countdown) == (IdentifyDecisionKind.APPLY, True)
    assert w.job.status == JobStatus.IDENTIFIED and w.job.wait_start_time is None
    assert w.db.rows["tracks"] == []


# --- a work is decided once -----------------------------------------------------------------------------------------


async def test_an_auto_picked_work_stays_applied_when_the_pick_switch_is_turned_off() -> None:
    w = _world("movie_total_recall.json", identifier=_pickable(), movie_auto_pick_best=True)
    await w.identify(_scan("movie_total_recall"))
    w.db.rows["config"][0].movie_auto_pick_best = False

    decision = await w.orchestrator.replace(w.db, w.job, trigger="settings")

    assert (decision.status, decision.auto_pick) == (IdentifyDecisionKind.APPLY, True)
    assert (w.job.title, w.job.year, w.job.status) == ("Total Recall", 1990, JobStatus.IDENTIFIED)
    assert not flag_is_set(w.job.metadata_json, "unidentified")
    assert _report(w.job)["outcome"] == "auto_picked"


async def test_an_applied_work_stays_applied_when_auto_apply_is_turned_off() -> None:
    w = _world(disc_type=DiscType.BLURAY)
    await w.identify(_scan("movie_1917"))
    w.db.rows["config"][0].movie_auto_apply = False

    decision = await w.orchestrator.settle(w.db, w.job, "placement")

    assert decision.status is IdentifyDecisionKind.APPLY and decision.reasons == ()
    assert w.job.status == JobStatus.IDENTIFIED
    assert claims_of(w.job).sources["work:weighted_search"].suggestion is False
    assert _report(w.job)["outcome"] == "applied"


async def test_settle_leaves_the_status_of_a_job_past_its_rip() -> None:
    w = _world(status=JobStatus.RIPPED)
    put_source(w.job, "hint:volume_label", SourceClaims(job={"title": "x"}))  # type: ignore[arg-type]

    decision = await w.orchestrator.settle(w.db, w.job, "settings")

    assert decision.status is IdentifyDecisionKind.MISS
    assert w.job.status == JobStatus.RIPPED and w.job.title == "x"
    assert "identify_report" not in w.job.metadata_json


# --- re-identify ---------------------------------------------------------------------------------------------------


async def test_reidentify_keeps_manual() -> None:
    w = _world(disc_type=DiscType.BLURAY)
    await w.identify(_scan("movie_1917"))
    record_manual_job(w.job, {"title": "Nineteen Seventeen"})
    put_source(w.job, "placement:feature_classes", SourceClaims())

    decision = await w.orchestrator.reidentify(w.db, w.job, discard_manual=False)

    assert decision.status is IdentifyDecisionKind.APPLY
    assert w.job.title == "Nineteen Seventeen" and w.job.year == 2019
    assert "placement:feature_classes" not in claims_of(w.job).sources
    assert w.placement.calls[-3:] == ["invalidate", "schedule:identify", "release"]

    await w.orchestrator.reidentify(w.db, w.job, discard_manual=True)

    assert w.job.title == "1917"


async def test_reidentify_to_a_miss_forgets_the_old_provider_record() -> None:
    w = _world(disc_type=DiscType.BLURAY)
    await w.identify(_scan("movie_1917"))
    assert w.job.metadata_json["identity"]["provider"] == "tmdb" and w.job.metadata_json["provider_raw"]
    w.orchestrator._identifier = _structure_identifier(WorkMatchKind.NO_MATCH)

    decision = await w.orchestrator.reidentify(w.db, w.job, discard_manual=False)

    assert decision.status is IdentifyDecisionKind.MISS
    md = w.job.metadata_json
    assert "provider_raw" not in md
    assert md.get("identity", {}).get("provider", "unknown") == "unknown" and "overview" not in md.get("identity", {})
    assert w.job.poster_url is None and w.job.year is None


async def test_reidentify_refused_while_ripping() -> None:
    w = _world(status=JobStatus.RIPPING)
    w.job.metadata_json = {"scan_result": _scan("movie_1917").model_dump(mode="json")}

    with pytest.raises(JobBusy) as raised:
        await w.orchestrator.reidentify(w.db, w.job, discard_manual=False)

    assert raised.value.job_id == "job_1"
    assert w.placement.calls == [] and w.job.title is None


async def test_reidentify_needs_a_stored_scan() -> None:
    w = _world(status=JobStatus.IDENTIFIED)

    with pytest.raises(NoStoredScan):
        await w.orchestrator.reidentify(w.db, w.job, discard_manual=False)


async def test_reidentify_clears_a_stale_timeout_flag() -> None:
    w = _world(disc_type=DiscType.BLURAY)
    await w.identify(_scan("movie_1917"))
    w.job.metadata_json = {**w.job.metadata_json, "flags": {"dispatch_timeout": True}}

    await w.orchestrator.reidentify(w.db, w.job, discard_manual=False)

    assert not flag_is_set(w.job.metadata_json, "dispatch_timeout")


async def test_identify_of_a_reused_job_clears_a_stale_timeout_flag(job_log: LineCapture) -> None:
    w = _world()
    w.job.metadata_json = {"flags": {"dispatch_timeout": True}}

    await w.identify(_labelled("THE_UNLISTED_PICTURE"))

    assert not flag_is_set(w.job.metadata_json, "dispatch_timeout")
    [line] = _messages(job_log, "identify.missed")
    assert line.startswith('not identified: no close match for "the unlisted picture"')


# --- intake --------------------------------------------------------------------------------------------------------


async def test_fingerprints_are_stored_once_per_algorithm() -> None:
    w = _world()
    w.db.rows["disc_fingerprints"] = [DiscFingerprint(job_id="job_1", algo="crc64", value="old")]
    raw = _labelled("THE_UNLISTED_PICTURE").model_dump(mode="json")
    raw["fingerprints"] = [
        {"algo": "CRC64", "value": "a"},
        {"algo": "md5", "value": "b"},
        {"algo": "MD5", "value": "c"},
        {"algo": "", "value": "d"},
    ]

    await w.identify(ScanResult.model_validate(raw))

    assert sorted((f.algo, f.value) for f in w.db.rows["disc_fingerprints"]) == [("crc64", "old"), ("md5", "b")]


async def test_a_pending_session_is_adopted_only_when_it_exists() -> None:
    w = _world(disc_type=DiscType.BLURAY)
    w.db.rows["sessions"] = [_session_row("ses_1")]

    await w.identify(_scan("movie_1917"), pending_session_id="ses_gone")
    assert w.job.pending_session_id is None

    await w.identify(_scan("movie_1917"), pending_session_id="ses_1")
    assert w.job.pending_session_id == "ses_1"


def test_stored_source_name_ignores_a_value_that_is_not_text() -> None:
    job = Job(id="j", drive_id="d", disc_type=DiscType.DVD, metadata_json={"identify_source_name": 3})
    assert stored_source_name(job) is None


# --- music ---------------------------------------------------------------------------------------------------------

CD_SCAN = ScanResult(disc_type=DiscType.CD, musicbrainz_disc_id="mb-disc", cd_toc="1 3 1000 150 400 700")


def _musicbrainz(*, disc_id: ProviderRecord | None, toc: ProviderRecord | None) -> dict[str, Any]:
    return {
        "musicbrainz": FakeSource(
            "musicbrainz", {"music"}, lookup_disc_id=returning(disc_id), lookup_toc=returning(toc)
        )
    }


async def test_several_releases_fitting_a_cd_hold_it_with_their_toc(job_log: LineCapture) -> None:
    tocs = [ReportTocCandidate(id="r1", title="B Album"), ReportTocCandidate(id="r2", title="A Album")]
    hit = ProviderRecord(
        title="B Album",
        year=None,
        kind="music",
        ref=ProviderRef(provider="musicbrainz"),
        extension=MusicExtension(kind="music", toc_candidates=tocs),
    )
    w = _world(disc_type=DiscType.CD, sources=_musicbrainz(disc_id=None, toc=hit))

    decision = await w.identify(CD_SCAN)

    assert decision.reasons == (HoldReason.AMBIGUOUS_TOC,)
    assert [c["id"] for c in _report(w.job)["toc_candidates"]] == ["r1", "r2"]
    assert _messages(job_log, "identify.held") == [
        "held: music hit 'B Album' held for confirmation (several releases fit the track layout)"
    ]


async def test_a_cd_found_by_its_disc_id_applies_with_its_artist(job_log: LineCapture) -> None:
    hit = ProviderRecord(
        title="Abbey Road",
        year=1969,
        kind="music",
        ref=ProviderRef(provider="musicbrainz"),
        extension=MusicExtension(kind="music", music=MusicMeta(artist="The Beatles")),
    )
    w = _world(disc_type=DiscType.CD, sources=_musicbrainz(disc_id=hit, toc=None))

    decision = await w.identify(CD_SCAN)

    assert decision.status is IdentifyDecisionKind.APPLY
    assert (w.job.title, w.job.media_type) == ("Abbey Road", MediaType.MUSIC)
    assert _messages(job_log, "identify.resolved") == [
        "identified: The Beatles - Abbey Road (1969), MusicBrainz disc ID"
    ]


# --- smaller pieces ------------------------------------------------------------------------------------------------


async def test_a_placement_guess_turning_sure_restarts_the_review_countdown() -> None:
    w = _world(disc_type=DiscType.BLURAY, hold_for_review=True)
    await w.identify(_scan("movie_1917"))
    set_unsure(w.job, True)
    long_ago = datetime(2020, 1, 1, tzinfo=UTC)
    w.job.wait_start_time = long_ago

    await w.orchestrator.settle(w.db, w.job, "placement")

    assert claims_of(w.job).unsure is False
    assert w.job.wait_start_time is not None and w.job.wait_start_time > long_ago


def test_an_invalid_stored_report_is_no_verdict(caplog: pytest.LogCaptureFixture) -> None:
    job = Job(id="j", drive_id="d", disc_type=DiscType.DVD, metadata_json={"identify_report": {"decision": "x"}})
    assert load_verdict(job) is None
    assert "identify_report invalid" in caplog.text


async def test_no_tracks_are_kept_without_a_scan_or_a_preset(monkeypatch: pytest.MonkeyPatch) -> None:
    w = _world()
    assert await transitions_module.persist_tracks(w.db, w.job, "review", _cfg()) is False

    async def unavailable(*_a: Any) -> Any:
        raise RipPresetUnavailable("no_default", "no preset")

    monkeypatch.setattr(transitions_module, "resolve_rip_preset_for_job", unavailable)
    w.job.metadata_json = {"scan_result": _scan("movie_1917").model_dump(mode="json")}
    assert await transitions_module.persist_tracks(w.db, w.job, "miss", _cfg()) is False


async def test_auto_pick_refetch_needs_a_top_row_with_a_provider_record() -> None:
    providers = ProviderCalls(_cfg(), {})
    empty = WorkVerdict(WorkMatchKind.SHORTLIST, "weighted_search", None, (), None, (), (), True)
    assert await refetch_top(providers, empty) is None
    top = ScoredCandidate(cand("Alien"), (), 70.0)
    assert await refetch_top(providers, replace(empty, ranked=(top,))) is None


def _report_of(**kw: Any) -> IdentifyReport:
    return IdentifyReport(**{"decision": "accept", "identified_at": datetime(2026, 12, 10, tzinfo=UTC), **kw})


def test_a_miss_names_the_provider_call_it_ended_on() -> None:
    def attempt(**kw: Any) -> ReportCall:
        return ReportCall(**{"provider": "musicbrainz", "capability": "lookup_disc_id", "count": 0, "ms": 1, **kw})

    assert events_module.attempt_cause(attempt(status="miss", query="mb-1")) == ("musicbrainz", "no match for mb-1")
    assert events_module.attempt_cause(attempt(status="error", error="HTTP 500")) == ("musicbrainz", "HTTP 500")
    assert events_module.attempt_cause(attempt(status="timeout")) == ("musicbrainz", "timeout")


@pytest.mark.parametrize(
    ("provider", "method"),
    [("thediscdb", "release"), ("tmdb", "imdb")],
)
def test_a_release_match_is_named_by_how_its_record_was_found(provider: str, method: str) -> None:
    job = Job(id="j", drive_id="d", disc_type=DiscType.BLURAY)
    record = ProviderRecord(title="Heat", year=1995, kind="movie", ref=ProviderRef(provider=provider))
    assert events_module.identified_by(job, _report_of(strategy="thediscdb"), record) == (provider, method)


def test_an_operator_title_is_named_as_theirs() -> None:
    job = Job(id="j", drive_id="d", disc_type=DiscType.BLURAY, identity_provenance={"title": "manual"})
    assert events_module.identified_by(job, _report_of(), None) == ("operator", "edit")


def test_a_hold_with_no_candidate_says_auto_apply_is_off(job_log: LineCapture) -> None:
    job = Job(id="j", drive_id="d", disc_type=DiscType.BLURAY, status=JobStatus.AWAITING_REVIEW)
    hold = IdentifyDecision(IdentifyDecisionKind.HOLD, (HoldReason.AUTO_APPLY_OFF, HoldReason.PLACEMENT_CONFLICT))
    events_module.log_outcome(job, hold, _report_of(), None)
    assert _messages(job_log, "identify.held") == ["held: auto-apply off", "held: placements disagree on some tracks"]
