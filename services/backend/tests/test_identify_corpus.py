"""The labelled identify corpus: the identify path produces each case's expected identity, no corpus file carries a
credential, and the replay harness behaves as the corpus relies on."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from arm_common import DiscType, Job, JobStatus, MediaType
from arm_common.schemas.identify import IdentifyReport, ReportCandidate
from arm_common.schemas import ScanResult

from tests._fakes import FakeSession
from tests.identify_corpus_catalog import CatalogTransport
from tests.identify_corpus_harness import (
    CORPUS_DIR,
    CorpusOutcome,
    RecordingTransport,
    ReplayTransport,
    describe,
    format_table,
    load_cases,
    meets,
    providers_transport,
    secret_findings,
    run_case,
    write_recorded_case,
)
from tests.identify_corpus_new_path import read_outcome, run_new_path

CASES = load_cases()
NOW = datetime(2026, 12, 10, tzinfo=UTC)


# --- the corpus ----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("case", CASES, ids=[c.name for c in CASES])
def test_new_path_meets_expected(case: Any) -> None:
    outcome = run_case(case, run_new_path)
    table = format_table([(case, case.old, outcome, outcome)])
    assert outcome.misses == (), table
    assert meets(case.expected, outcome), table


def test_replay_redacts_nothing_secret() -> None:
    files = sorted(CORPUS_DIR.rglob("*.json"))
    assert files
    assert {path.name: secret_findings(path) for path in files if secret_findings(path)} == {}
    for path in sorted((CORPUS_DIR / "providers").glob("*.json")):
        assert json.loads(path.read_text())["mode"] in {"catalog", "replay"}


def test_secret_findings_catch_keys_tokens_and_hex_values(tmp_path: Path) -> None:
    key = "0123456789abcdef0123456789abcdef"
    replay = tmp_path / "replay.json"
    replay.write_text(
        json.dumps(
            {
                "mode": "replay",
                "responses": {
                    f"tmdb GET /3/search/tv?api_key={key}&query=x": {"status": 200, "body": {}},
                    "tvdb POST /v4/login?": {"status": 200, "body": {"data": {"token": "eyJsecret"}}},
                    "tvdb GET /v4/search?query=x": {"status": 200, "body": {"data": {"token": "redacted"}}},
                },
            }
        )
    )
    catalog = tmp_path / "catalog.json"
    catalog.write_text(json.dumps({"mode": "catalog", "works": [{"title": key}]}))
    case = tmp_path / "case.json"
    case.write_text(json.dumps({"headers": {"Authorization": "Bearer x"}}))
    assert secret_findings(replay) == [
        "word api_key",
        f"key tmdb GET /3/search/tv?api_key={key}&query=x",
        "token in tvdb POST /v4/login?",
    ]
    assert secret_findings(catalog) == [f"hex {key}"]
    assert secret_findings(case) == ["word Authorization"]


def test_every_case_names_a_providers_file_and_a_decision() -> None:
    assert len(CASES) >= 20
    for case in CASES:
        assert (CORPUS_DIR / "providers" / case.providers).is_file()
        assert case.expected.decision in {"apply", "hold", "miss"}


# --- replay and record ---------------------------------------------------------------------------------------------


async def test_replay_answers_a_recorded_request_and_404s_the_rest() -> None:
    key = "tmdb GET /3/search/tv?page=1&query=Friends"
    transport = ReplayTransport({key: {"status": 200, "body": {"results": []}}})
    async with httpx.AsyncClient(transport=transport) as http:
        hit = await http.get("https://api.themoviedb.org/3/search/tv", params={"query": "Friends", "page": 1})
        miss = await http.get("https://api.tvmaze.com/search/shows", params={"q": "Friends"})
    assert (hit.status_code, hit.json()) == (200, {"results": []})
    assert miss.status_code == 404
    assert transport.misses == ["tvmaze GET /search/shows?q=Friends"]


def _provider(request: httpx.Request) -> httpx.Response:
    if request.url.path == "/v4/login":
        return httpx.Response(200, json={"status": "success", "data": {"token": "eyJsecret"}})
    if request.url.host == "www.omdbapi.com":
        return httpx.Response(200, text="not json")
    if request.url.host == "api.tvmaze.com":
        return httpx.Response(204)
    return httpx.Response(200, json={"results": [{"id": 1, "name": "Friends"}]})


async def test_recording_keeps_responses_without_keys_or_tokens() -> None:
    recorder = RecordingTransport(httpx.MockTransport(_provider))
    async with httpx.AsyncClient(transport=recorder) as http:
        search = await http.get(
            "https://api.themoviedb.org/3/search/tv", params={"query": "Friends", "api_key": "0" * 32}
        )
        await http.post("https://api4.thetvdb.com/v4/login", json={"apikey": "k"})
        await http.get("https://www.omdbapi.com/", params={"s": "Friends", "apikey": "k"})
        await http.get("https://api.tvmaze.com/search/shows", params={"q": "Friends"})
    assert search.json() == {"results": [{"id": 1, "name": "Friends"}]}
    assert recorder.recorded == {
        "tmdb GET /3/search/tv?query=Friends": {"status": 200, "body": {"results": [{"id": 1, "name": "Friends"}]}},
        "tvdb POST /v4/login?": {"status": 200, "body": {"status": "success", "data": {"token": "redacted"}}},
        "omdb GET /?s=Friends": {"status": 200, "body": "not json"},
        "tvmaze GET /search/shows?q=Friends": {"status": 204, "body": None},
    }


def test_an_unknown_host_keys_by_its_host_name() -> None:
    request = httpx.Request("GET", "https://example.org/x", params={"b": "2", "a": "1"})
    from tests.identify_corpus_harness import request_key

    assert request_key(request) == "example.org GET /x?a=1&b=2"


# --- cases, outcomes and the table ---------------------------------------------------------------------------------


def _outcome(**kw: Any) -> CorpusOutcome:
    return CorpusOutcome(decision="apply", work={"title": "Friends", "year": 1994, "kind": "tv"}, **kw)


def test_an_outcome_round_trips_through_json_and_ignores_misses_when_compared() -> None:
    holds = {"placement:episode_runtime:tmdb": ["ambiguous"]}
    outcome = _outcome(season=1, disc=2, episode_order=[["0", 1, 7]], placement_holds=holds, misses=("x",))
    assert CorpusOutcome.from_json(outcome.to_json()) == outcome


def test_placement_holds_are_compared_and_shown() -> None:
    held = _outcome(placement_holds={"placement:episode_runtime:tmdb": ["ambiguous"], "placement:feature_classes": []})
    clean = _outcome(placement_holds={"placement:episode_runtime:tmdb": []})
    assert not meets(clean, held)
    assert describe(held) == "apply Friends (1994) tv holds[tmdb:ambiguous feature_classes:-]"


def test_run_case_hands_the_runner_the_case_and_reports_misses(tmp_path: Path) -> None:
    case = CASES[0]
    (tmp_path / case.providers).write_text('{"mode": "replay", "responses": {}}')
    seen: list[Any] = []

    def runner(scan: ScanResult, source_name: str | None, now: datetime, transport: Any) -> CorpusOutcome:
        seen.append((scan, source_name, now))
        transport.misses.append("tmdb GET /x?")
        return _outcome()

    outcome = run_case(case, runner, providers_dir=tmp_path)
    assert seen == [(case.scan, case.source_name, case.now)]
    assert outcome.misses == ("tmdb GET /x?",)


def test_a_recorded_case_is_written_with_its_expected_left_empty(tmp_path: Path) -> None:
    scan = ScanResult(disc_type=DiscType.DVD, volume_label="FRIENDS_S1_DISC2")
    path = write_recorded_case(
        tmp_path,
        "job_1",
        scan=scan,
        source_name=None,
        now=NOW,
        recorded={"b": {"status": 200, "body": {}}, "a": {"status": 404, "body": {}}},
        old=CorpusOutcome(decision="miss"),
    )
    data = json.loads(path.read_text())
    assert (data["expected"], data["expected_confidence"], data["providers"]) == (None, "check", "job_1.json")
    assert data["old"]["decision"] == "miss" and data["scan"]["volume_label"] == "FRIENDS_S1_DISC2"
    providers = json.loads((tmp_path / "providers" / "job_1.json").read_text())
    assert (providers["mode"], list(providers["responses"])) == ("replay", ["a", "b"])


async def test_a_replay_providers_file_answers_exactly_what_it_recorded(tmp_path: Path) -> None:
    key = "tvmaze GET /search/shows?q=Lost"
    path = tmp_path / "lost.json"
    path.write_text(json.dumps({"mode": "replay", "responses": {key: {"status": 200, "body": [{"score": 1}]}}}))
    transport = providers_transport(path)
    async with httpx.AsyncClient(transport=transport) as http:
        hit = await http.get("https://api.tvmaze.com/search/shows", params={"q": "Lost"})
        miss = await http.get("https://api.tvmaze.com/search/shows", params={"q": "LOST"})
    assert (hit.json(), miss.status_code, transport.misses) == (
        [{"score": 1}],
        404,
        ["tvmaze GET /search/shows?q=LOST"],
    )


def test_a_catalog_providers_file_is_served_as_a_catalog() -> None:
    transport = providers_transport(CORPUS_DIR / "providers" / "kolchak.json")
    assert isinstance(transport, CatalogTransport)
    assert [w.year for w in transport.catalog.search("tmdb", "kolchak", frozenset({"tv"}))] == [1974]


def test_describe_names_the_decision_work_shortlist_disc_and_episodes() -> None:
    assert describe(None) == "-"
    assert describe(CorpusOutcome(decision="miss")) == "miss"
    held = CorpusOutcome(
        decision="hold",
        season=1,
        shortlist=[{"title": "BSG", "year": 1978, "kind": "tv"}, {"title": "BSG", "year": 2004, "kind": "tv"}],
    )
    assert describe(held) == "hold [BSG (1978) tv | BSG (2004) tv] S1DNone"
    placed = _outcome(season=1, disc=1, episode_order=[["00801.mpls", 1, 1], ["2", 1, 2]])
    assert describe(placed) == "apply Friends (1994) tv S1D1 00801:1x1 2:1x2"


def test_the_table_marks_each_case_and_counts_matches() -> None:
    case = CASES[0]
    wrong = CorpusOutcome(decision="miss", misses=("tmdb GET /x?",))
    table = format_table(
        [(case, case.expected, None, case.expected), (case, wrong, None, wrong), (case, None, None, None)]
    )
    lines = table.splitlines()
    assert lines[0] == f"✓ {case.name}"
    assert lines[4] == f"✗ {case.name}"
    assert lines[8] == "    misses:   1 unrecorded request(s): tmdb GET /x?"
    assert lines[-1] == "1/3 match expected"


# --- reading the job back ------------------------------------------------------------------------------------------


def _candidate(title: str, year: int, score: float) -> ReportCandidate:
    return ReportCandidate(title=title, year=year, kind="tv", score=score)


def _held_job(report: IdentifyReport) -> FakeSession:
    db = FakeSession()
    db.rows["jobs"] = [
        Job(
            id="job_1",
            drive_id="drv_x",
            disc_type=DiscType.DVD,
            status=JobStatus.AWAITING_REVIEW,
            media_type=MediaType.TV,
            metadata_json={"identify_report": report.model_dump(mode="json")},
        )
    ]
    return db


def test_a_held_match_offers_the_held_candidate_itself() -> None:
    lost = _candidate("Lost", 2004, 90.0)
    report = IdentifyReport(decision="accept", candidates=[lost], held=lost, identified_at=NOW)
    assert read_outcome(_held_job(report), "job_1") == CorpusOutcome(
        decision="hold", shortlist=[{"title": "Lost", "year": 2004, "kind": "tv"}], placement_holds={}
    )


def test_a_held_shortlist_offers_the_rows_its_report_counts() -> None:
    rows = [_candidate("BSG", 2004, 70.0), _candidate("BSG", 1978, 69.0), _candidate("BSG: B&C", 2012, 40.0)]
    report = IdentifyReport(decision="shortlist", candidates=rows, shortlist=2, held=rows[0], identified_at=NOW)
    assert read_outcome(_held_job(report), "job_1").shortlist == [
        {"title": "BSG", "year": 2004, "kind": "tv"},
        {"title": "BSG", "year": 1978, "kind": "tv"},
    ]


def _hold(*rows: tuple[str, int]) -> CorpusOutcome:
    shortlist = [{"title": t, "year": y, "kind": "tv"} for t, y in rows]
    return CorpusOutcome(decision="hold", season=1, shortlist=shortlist)


@pytest.mark.parametrize(
    ("actual", "ok"),
    [
        (_hold(("BSG", 2004), ("BSG", 1978)), True),
        (_hold(("BSG", 1978), ("BSG", 2004), ("BSG: B&C", 2012)), True),  # another close row may follow
        (_hold(("BSG: B&C", 2012), ("BSG", 1978), ("BSG", 2004)), False),  # the best row must be an expected one
        (_hold(("BSG", 1978)), False),  # every expected row must be offered
        (_hold(), False),
        (replace(_hold(("BSG", 2004), ("BSG", 1978)), season=2), False),  # the rest must be equal
        (None, False),
    ],
)
def test_a_hold_meets_its_expected_rows_when_it_offers_them_best_first(actual: Any, ok: bool) -> None:
    assert meets(_hold(("BSG", 1978), ("BSG", 2004)), actual) is ok


def test_anything_but_a_hold_must_equal_its_expected_outcome() -> None:
    assert meets(_outcome(), _outcome())
    assert not meets(_outcome(), _outcome(season=1))
    assert meets(CorpusOutcome(decision="hold"), CorpusOutcome(decision="hold"))
