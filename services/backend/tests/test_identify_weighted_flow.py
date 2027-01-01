"""The identify route around the work verdict: how each decision becomes a job status, and what the report keeps."""

from __future__ import annotations

from typing import Any

from arm_common import Config
from fastapi import FastAPI
from fastapi.testclient import TestClient

from arm_backend.identify.work.model import ProviderCall, SearchQuery
from arm_backend.identify.work.provider_calls import ProviderCalls
from arm_backend.metadata.base import ProviderRecord, ProviderRef
from tests._fakes import FakeSession
from tests._identify_app import FakeWork, install
from tests._logs import LineCapture
from tests._strategy_fakes import FakeSource, returning
from tests.test_ripper_router import (
    _SERVICE_AUTH,
    _config,
    _drive,
    _Hub,
    _movie_preset,
    _scan_dict,
)
from arm_backend.db import get_session
from arm_backend.routers import ripper as ripper_router


def _app(db: FakeSession, work: FakeWork, providers: Any = None) -> FastAPI:
    app = FastAPI()
    app.state.ws_hub = _Hub()
    install(app, work=work, **({"providers": providers} if providers is not None else {}))
    app.include_router(ripper_router.router)

    async def _session() -> FakeSession:
        return db

    app.dependency_overrides[get_session] = _session
    return app


def _post(db: FakeSession, work: FakeWork, scan: dict[str, Any] | None = None, providers: Any = None) -> Any:
    with TestClient(_app(db, work, providers)) as client:
        return client.post(
            "/api/ripper/identify",
            json={"drive_id": "drv_x", "scan_result": scan or _scan_dict()},
            headers=_SERVICE_AUTH,
        )


def _db(**cfg: Any) -> FakeSession:
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config(**cfg)]
    db.rows["rip_presets"] = [_movie_preset()]
    return db


HIT = ProviderRecord(
    title="Heat", year=1995, kind="movie", ids={"tmdb": "949", "tmdb_kind": "movie"}, ref=ProviderRef(provider="tmdb")
)
TOTAL_RECALL = ProviderRecord(
    title="Total Recall", year=1990, kind="movie", ids={"tmdb": "861"}, ref=ProviderRef(provider="tmdb", ref="861")
)
TOTAL_RECALL_2012 = ProviderRecord(
    title="Total Recall", year=2012, kind="movie", ids={"tmdb": "64635"}, ref=ProviderRef(provider="tmdb")
)


def _close(**kw: Any) -> FakeWork:
    return FakeWork(shortlist=[TOTAL_RECALL, TOTAL_RECALL_2012], **kw)


def _report(out: dict[str, Any]) -> dict[str, Any]:
    report: dict[str, Any] = out["metadata_json"]["identify_report"]
    return report


# --- decisions to job states ---------------------------------------------------------------------------------------


def test_an_accepted_hit_is_applied_and_its_report_is_kept() -> None:
    out = _post(_db(), FakeWork(HIT)).json()
    assert (out["status"], out["title"], out["year"]) == ("identified", "Heat", 1995)
    report = _report(out)
    assert report["decision"] == "accept" and report["held"] is None
    assert report["candidates"][0]["title"] == "Heat"


def test_an_accepted_hit_with_auto_apply_off_is_held_and_keeps_its_report() -> None:
    out = _post(_db(movie_auto_apply=False), FakeWork(HIT)).json()
    assert out["status"] == "awaiting_review" and out["wait_start_time"] is None
    report = _report(out)
    assert report["held"]["title"] == "Heat" and report["hold_reasons"] == ["auto_apply_off"]
    assert report["decision"] == "accept"


def test_a_close_shortlist_with_block_on_miss_waits_with_no_countdown() -> None:
    """A close shortlist follows the miss path: with block_on_miss it waits for the operator's pick, flagged
    unidentified, its rows in the report for the card."""
    out = _post(_db(), _close()).json()
    assert out["status"] == "awaiting_review" and out["wait_start_time"] is None
    # Filed under the miss title, not a candidate's: the rows wait in the report for the operator.
    assert (out["title"], out.get("year")) == ("My Disc", None)
    assert "work:weighted_search" not in out["metadata_json"]["identity_claims"]["sources"]
    assert out["media_type"] == "movie"
    flags = out["metadata_json"]["flags"]
    assert flags["unidentified"] is True and flags["blocked_miss"] is True
    report = _report(out)
    assert report["decision"] == "shortlist" and report["hold_reasons"] == ["close"]
    assert report["held"]["title"] == "Total Recall" and report["held"]["year"] == 1990
    assert [(c["year"], c["provider"]) for c in report["candidates"]] == [(1990, "tmdb"), (2012, "tmdb")]


def test_a_shortlist_does_not_block_an_unattended_install() -> None:
    out = _post(_db(block_on_miss=False), _close()).json()
    assert out["status"] == "identified"
    assert out["metadata_json"]["flags"]["unidentified"] is True
    # Kept, so the card can still ask after the rip.
    assert _report(out)["hold_reasons"] == ["close"]


def test_no_match_is_a_miss_with_its_attempts_reported() -> None:
    miss = ProviderCall("tmdb", "search_candidates", "my disc", "miss", 0, 1, None)
    out = _post(_db(), FakeWork(attempts=[miss])).json()
    assert out["status"] == "awaiting_review"
    report = _report(out)
    assert report["decision"] == "no_match" and report["candidates"] == []
    assert report["attempts"][0]["query"] == "my disc"


def test_a_timeout_reports_the_walk_cut_short() -> None:
    out = _post(_db(), FakeWork(raise_timeout=True)).json()
    assert out["status"] == "awaiting_review"
    assert out["metadata_json"]["flags"]["dispatch_timeout"] is True
    assert _report(out)["attempts"][-1]["status"] == "timeout"


def test_a_cd_hit_reports_its_disc_id_match() -> None:
    hit = ProviderRecord(title="Album", year=1999, kind="music", ref=ProviderRef(provider="musicbrainz"))
    out = _post(_db(), FakeWork(hit), _scan_dict("cd")).json()
    assert out["status"] == "identified"
    assert (_report(out)["strategy"], _report(out)["profile"]) == ("music_disc_id", "music")


def test_a_fingerprint_match_is_exact() -> None:
    out = _post(_db(), FakeWork(fingerprint_result=HIT)).json()
    assert (out["status"], out["title"]) == ("identified", "Heat")
    assert (_report(out)["decision"], _report(out)["strategy"]) == ("exact", "fingerprint")


# --- the job log's not-identified line ---------------------------------------------------------------------------


def _searched(work: FakeWork, text: str) -> FakeWork:
    async def identify(facts: Any, providers: Any, cfg: Any, *, deadline: float) -> Any:
        verdict = await FakeWork.identify(work, facts, providers, cfg, deadline=deadline)
        from dataclasses import replace

        return replace(verdict, queries=(SearchQuery(text, "volume_label", "full"),))

    work.identify = identify  # type: ignore[method-assign]
    return work


def test_a_no_match_with_no_query_or_candidate_says_so(job_log: LineCapture) -> None:
    _post(_db(), FakeWork())
    [missed] = job_log.lines(event="identify.missed")
    assert missed["fields"] == {"provider": None, "reason": "no source answered"}


def test_a_no_match_miss_line_names_the_searched_title(job_log: LineCapture) -> None:
    _post(_db(), _searched(FakeWork(), "blade runner"))
    [missed] = job_log.lines(event="identify.missed")
    assert missed["fields"]["reason"].startswith('no close match for "blade runner"')
    assert missed["msg"].endswith("; waiting for review")


def test_a_shortlist_logs_its_own_event(job_log: LineCapture) -> None:
    _post(_db(block_on_miss=False), _close())
    assert job_log.lines(event="identify.missed") == []
    [line] = job_log.lines(event="identify.shortlisted")
    assert line["fields"]["shortlist"] == 2
    assert line["msg"] == (
        "shortlisted: 2 close candidates; best: Total Recall (1990), score 60; ripping as unidentified"
    )


def test_a_shortlist_line_names_the_searched_title_and_the_blocked_outcome(job_log: LineCapture) -> None:
    _post(_db(), _searched(_close(), "total recall"))
    [line] = job_log.lines(event="identify.shortlisted")
    assert line["msg"] == (
        'shortlisted: 2 close candidates for "total recall"; best: Total Recall (1990), score 60; waiting for review'
    )


# --- the "pick the best" switch ------------------------------------------------------------------------------------


class _Details:
    """A TMDb source whose `details` answers `found`; its calls are kept."""

    def __init__(self, found: ProviderRecord | None = TOTAL_RECALL) -> None:
        self.calls: list[tuple[Any, ...]] = []
        self.source = FakeSource("tmdb", {"movie", "tv"}, details=returning(found, self.calls))

    def providers(self, cfg: Config) -> ProviderCalls:
        return ProviderCalls(cfg, {"tmdb": self.source})  # type: ignore[dict-item]


def test_pick_best_applies_the_top_row_of_a_close_shortlist() -> None:
    details = _Details()
    out = _post(_db(movie_auto_pick_best=True), _close(pickable=True), providers=details.providers).json()
    assert (out["status"], out["title"], out["year"]) == ("identified", "Total Recall", 1990)
    assert details.calls == [("movie", "861")]
    report = _report(out)
    assert report["auto_picked"] is True and report["held"] is None
    assert report["decision"] == "shortlist"


def test_pick_best_logs_that_the_top_row_was_auto_picked(job_log: LineCapture) -> None:
    _post(_db(movie_auto_pick_best=True), _close(pickable=True), providers=_Details().providers)
    [line] = job_log.lines(event="identify.auto_picked")
    assert "applied the top one, 'Total Recall (1990)'" in line["msg"]


def test_pick_best_off_keeps_the_shortlist() -> None:
    details = _Details()
    out = _post(_db(movie_auto_pick_best=False), _close(pickable=True), providers=details.providers).json()
    assert out["status"] == "awaiting_review" and _report(out)["hold_reasons"] == ["close"]
    assert details.calls == []
    assert _report(out)["auto_picked"] is False


def test_pick_best_holds_when_the_guards_say_the_shortlist_is_not_pickable() -> None:
    details = _Details()
    out = _post(_db(movie_auto_pick_best=True), _close(pickable=False), providers=details.providers).json()
    assert out["status"] == "awaiting_review" and _report(out)["hold_reasons"] == ["close"]
    assert details.calls == []


def test_pick_best_follows_the_switch_of_the_rows_media_type() -> None:
    fargo = ProviderRecord(title="Fargo", year=2014, kind="tv", ref=ProviderRef(provider="tmdb", ref="60622"))
    film = ProviderRecord(title="Fargo", year=1996, kind="movie", ref=ProviderRef(provider="tmdb"))
    movie_only = _post(
        _db(movie_auto_pick_best=True),
        FakeWork(shortlist=[fargo, film], pickable=True),
        providers=_Details(fargo).providers,
    ).json()
    assert _report(movie_only)["hold_reasons"] == ["close"]
    tv = _post(
        _db(tv_auto_pick_best=True),
        FakeWork(shortlist=[fargo, film], pickable=True),
        providers=_Details(fargo).providers,
    ).json()
    assert (tv["status"], tv["title"]) == ("identified", "Fargo")


def test_pick_best_keeps_the_shortlist_when_the_provider_cannot_be_reached() -> None:
    out = _post(_db(movie_auto_pick_best=True), _close(pickable=True), providers=_Details(None).providers).json()
    assert out["status"] == "awaiting_review" and _report(out)["hold_reasons"] == ["close"]
    assert _report(out)["auto_picked"] is False
