"""The work identifier: each media profile's strategies in order, one verdict."""

from __future__ import annotations

import asyncio
import sqlite3
import re
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from arm_common import Config
from arm_common.enums import DiscType
from arm_common.schemas.identify import ReportTocCandidate
from arm_common.schemas.video_extension import VideoExtension

from arm_backend.external_http import LookupTimeout
from arm_backend.identify.facts.model import DiscFacts
from arm_backend.identify.profiles import PROFILES, IdentifyProfileId
from arm_backend.identify.work import identify as identify_module
from arm_backend.identify.work.identify import identify_work
from arm_backend.identify.work.model import WorkMatchKind
from arm_backend.identify.work.provider_calls import ProviderCalls
from arm_backend.identify.work.retrieve import clear_cache
from arm_backend.identify.work.strategies import STRATEGIES
from arm_backend.identify.work.strategies.thediscdb import DiscMapStrategy
from arm_backend.identify.work.strategy import NoQueriesStrategy
from arm_backend.metadata.providers.thediscdb.snapshot import DiscMapMatch
from arm_backend.metadata.base import ProviderRecord, ProviderRef
from arm_common.schemas.music_extension import MusicExtension
from tests._identify_work import disc, text
from tests._provider_fakes import fake_sources
from tests._strategy_fakes import (
    FakeSource,
    cd,
    cfg,
    ids,
    providers,
    result,
    returning,
    searching,
    snapshot_entry,
    video_disc,
)

IDENTIFY_DIR = Path(identify_module.__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def _fresh_cache() -> Iterator[None]:
    clear_cache()
    yield
    clear_cache()


def _with_snapshot(match: DiscMapMatch | None, looked_up: list[DiscFacts] | None = None) -> dict[str, Any]:
    def lookup(facts: DiscFacts) -> DiscMapMatch | None:
        if looked_up is not None:
            looked_up.append(facts)
        return match

    return {**STRATEGIES, "thediscdb": DiscMapStrategy(lookup=lookup)}


async def run_identifier(
    facts: DiscFacts,
    prov: ProviderCalls,
    *,
    config: Config | None = None,
    seconds: float = 25.0,
    strategies: dict[str, Any] | None = None,
) -> Any:
    extra = {"strategies": strategies} if strategies is not None else {}
    return await identify_work(facts, prov, config or prov.cfg, deadline=time.monotonic() + seconds, **extra)


def _tmdb(rows: dict[str, list[ProviderRecord]], **caps: Any) -> FakeSource:
    return FakeSource("tmdb", {"movie", "tv"}, search_candidates=searching(rows), **caps)


def _searches(prov: ProviderCalls) -> int:
    return sum(a.capability == "search_candidates" for a in prov.attempts)


# --- exact strategies ---------------------------------------------------------------------------------------------


async def test_fingerprint_exact_ends_identification() -> None:
    hit = result("The Matrix", year=1999, ids=ids(imdb="tt0133093", tmdb="603"))
    arm = FakeSource("arm_server", set(), lookup_fingerprint=returning(hit))
    prov = providers(arm, _tmdb({"movie": [result("The Matrix", year=1999)]}))
    verdict = await run_identifier(video_disc(crc64="abc"), prov, strategies=_with_snapshot(None))
    assert verdict.decision is WorkMatchKind.EXACT
    assert verdict.strategy == "fingerprint" and verdict.profile is IdentifyProfileId.MOVIE
    assert verdict.thresholds == PROFILES[IdentifyProfileId.MOVIE].thresholds
    assert not verdict.auto_pickable and verdict.queries == ()
    (top,) = verdict.ranked
    assert (top.candidate.title, top.candidate.result.ref.provider) == ("The Matrix", "arm_server")
    # Scored under the profile, for the report.
    assert [f.name for f in top.features] == list(PROFILES[IdentifyProfileId.MOVIE].weights)
    assert _searches(prov) == 0
    assert [a.capability for a in verdict.attempts] == ["lookup_fingerprint"]


async def test_thediscdb_release_ends_walk_before_the_fingerprint() -> None:
    arm_calls: list[tuple[object, ...]] = []
    arm = FakeSource("arm_server", set(), lookup_fingerprint=returning(result("Other"), arm_calls))
    prov = providers(arm)
    verdict = await run_identifier(
        video_disc(crc64="abc"), prov, strategies=_with_snapshot(snapshot_entry(kind="series"))
    )
    assert verdict.decision is WorkMatchKind.EXACT and verdict.strategy == "thediscdb"
    assert verdict.profile is IdentifyProfileId.TV
    assert verdict.top.candidate.title == "The Matrix"
    assert arm_calls == []


async def test_thediscdb_skipped_when_disabled() -> None:
    looked_up: list[DiscFacts] = []
    prov = providers(_tmdb({}))
    strategies = _with_snapshot(snapshot_entry(), looked_up)
    verdict = await run_identifier(
        video_disc(), prov, config=cfg(provider_settings={"thediscdb": {"enabled": False}}), strategies=strategies
    )
    assert looked_up == []
    assert verdict.decision is WorkMatchKind.NO_MATCH
    assert _searches(prov) == 1


async def test_exact_strategies_run_once_across_profiles() -> None:
    looked_up: list[DiscFacts] = []
    await run_identifier(video_disc(p_tv=0.5), providers(_tmdb({})), strategies=_with_snapshot(None, looked_up))
    assert len(looked_up) == 1


# --- weighted search ----------------------------------------------------------------------------------------------


async def test_weighted_accepts_a_clear_movie() -> None:
    rows = {
        "movie": [
            result(
                "The Matrix",
                year=1999,
                ref=ProviderRef(ref="603"),
                extension=VideoExtension(kind="video", runtime_minutes=136),
            )
        ]
    }
    prov = providers(_tmdb(rows))
    verdict = await run_identifier(
        video_disc("THE_MATRIX", feature_seconds=(8160,)), prov, strategies=_with_snapshot(None)
    )
    assert verdict.decision is WorkMatchKind.ACCEPT
    assert verdict.strategy == "weighted_search" and verdict.profile is IdentifyProfileId.MOVIE
    assert [q.text for q in verdict.queries] == ["the matrix"]
    assert [a.capability for a in verdict.attempts] == ["search_candidates"]


async def test_weighted_pools_both_kinds() -> None:
    rows = {
        "movie": [
            result(
                "Foo", year=2001, ref=ProviderRef(ref="1"), extension=VideoExtension(kind="video", runtime_minutes=136)
            )
        ],
        "tv": [result("Foo Show", "tv", 2005, ref=ProviderRef(ref="2"))],
    }
    omdb = FakeSource("omdb", {"movie", "tv"}, search_candidates=searching({"movie": rows["movie"]}))
    prov = providers(_tmdb(rows), omdb, movie_sources=["tmdb", "omdb"])
    facts = video_disc("FOO", p_tv=0.5, feature_seconds=(8160,))
    verdict = await run_identifier(facts, prov, strategies=_with_snapshot(None))
    kinds = [s.candidate.kind for s in verdict.ranked]
    assert sorted(kinds) == ["movie", "tv"]
    # One verdict, judged under the profile of the top candidate's kind; each candidate scored under its own.
    assert verdict.profile is IdentifyProfileId(kinds[0])
    assert verdict.decision is WorkMatchKind.ACCEPT and kinds[0] == "movie"
    tv = next(s for s in verdict.ranked if s.candidate.kind == "tv")
    movie = next(s for s in verdict.ranked if s.candidate.kind == "movie")
    assert "set_fit" in [f.name for f in tv.features]
    assert "set_fit" not in [f.name for f in movie.features]
    assert verdict.ranked[0].score >= verdict.ranked[1].score
    # Both kinds come from one search pass.
    assert _searches(prov) == 3


async def test_weighted_shortlist_is_judged_by_the_top_profile() -> None:
    rows = {
        "movie": [
            result("Foo", year=2001, ref=ProviderRef(ref="1")),
            result("Foo", year=1980, ref=ProviderRef(ref="3")),
        ]
    }
    verdict = await run_identifier(video_disc("FOO"), providers(_tmdb(rows)), strategies=_with_snapshot(None))
    assert verdict.decision is WorkMatchKind.SHORTLIST
    assert verdict.strategy == "weighted_search"


async def test_candidates_under_the_floor_are_no_match() -> None:
    rows = {"movie": [result("Completely Different Words", year=1950)]}
    verdict = await run_identifier(video_disc("FOO"), providers(_tmdb(rows)), strategies=_with_snapshot(None))
    assert verdict.decision is WorkMatchKind.NO_MATCH
    assert verdict.strategy is None and verdict.profile is IdentifyProfileId.MOVIE
    assert len(verdict.ranked) == 1


async def test_one_provider_failing_still_scores_the_others() -> None:
    async def times_out(*_a: Any, **_kw: Any) -> list[ProviderRecord]:
        raise LookupTimeout("tmdb timed out")

    tvmaze = FakeSource("tvmaze", {"tv"}, search_candidates=searching({"tv": [result("Kolchak", "tv", 1974)]}))
    tmdb = FakeSource("tmdb", {"movie", "tv"}, search_candidates=times_out)
    prov = providers(tmdb, tvmaze, episode_sources=["tmdb", "tvmaze"])
    verdict = await run_identifier(video_disc("KOLCHAK", p_tv=0.9), prov, strategies=_with_snapshot(None))
    assert verdict.top.candidate.title == "Kolchak"
    assert {(a.provider, a.status) for a in verdict.attempts} == {("tmdb", "timeout"), ("tvmaze", "ok")}


async def test_label_without_a_title_is_no_match_with_no_search() -> None:
    prov = providers(_tmdb({"movie": [result("Dvd Video")]}))
    verdict = await run_identifier(video_disc("DVD_VIDEO"), prov, strategies=_with_snapshot(None))
    assert verdict.decision is WorkMatchKind.NO_MATCH and verdict.ranked == ()
    assert verdict.profile is IdentifyProfileId.MOVIE
    assert verdict.thresholds == PROFILES[IdentifyProfileId.MOVIE].thresholds
    assert prov.attempts == []


# --- ids of the applied work ---------------------------------------------------------------------------------------


async def test_thediscdb_tmdb_exact_tv_result_gains_its_tvdb_id() -> None:
    found = result("Kolchak", "tv", 1974, ids=ids(tmdb="5084", tmdb_kind="tv"))
    known = ids(imdb="tt0071003", tvdb="77170", tmdb="5084", tmdb_kind="tv")
    tmdb = FakeSource("tmdb", {"movie", "tv"}, lookup_imdb=returning(found), external_ids=returning(known))
    entry = snapshot_entry(kind="series", imdb="tt0071003", tmdb=None)
    verdict = await run_identifier(video_disc(p_tv=0.9), providers(tmdb), strategies=_with_snapshot(entry))
    assert verdict.decision is WorkMatchKind.EXACT and verdict.strategy == "thediscdb"
    assert verdict.top.candidate.ids == known
    assert verdict.top.candidate.result.ids == known
    assert [a.capability for a in verdict.attempts] == ["lookup_imdb", "external_ids"]


async def test_an_accepted_weighted_result_gains_missing_ids() -> None:
    rows = {
        "movie": [
            result(
                "The Matrix",
                year=1999,
                ids=ids(tmdb="603"),
                extension=VideoExtension(kind="video", runtime_minutes=136),
            )
        ]
    }
    known = ids(imdb="tt0133093", tmdb="603", tmdb_kind="movie")
    prov = providers(_tmdb(rows, external_ids=returning(known)))
    verdict = await run_identifier(
        video_disc("THE_MATRIX", feature_seconds=(8160,)), prov, strategies=_with_snapshot(None)
    )
    assert verdict.decision is WorkMatchKind.ACCEPT
    assert verdict.top.candidate.ids == known
    assert verdict.attempts[-1].capability == "external_ids"


async def test_a_deadline_reached_while_filling_ids_keeps_the_verdict() -> None:
    async def hangs(*_a: Any, **_kw: Any) -> None:
        await asyncio.sleep(60)

    rows = {
        "movie": [
            result(
                "The Matrix",
                year=1999,
                ids=ids(tmdb="603"),
                extension=VideoExtension(kind="video", runtime_minutes=136),
            )
        ]
    }
    prov = providers(_tmdb(rows, external_ids=hangs))
    verdict = await run_identifier(
        video_disc("THE_MATRIX", feature_seconds=(8160,)), prov, seconds=0.2, strategies=_with_snapshot(None)
    )
    assert verdict.decision is WorkMatchKind.ACCEPT
    assert verdict.top.candidate.ids == ids(tmdb="603")
    assert [(a.capability, a.status) for a in verdict.attempts][-1] == ("external_ids", "timeout")


# --- music --------------------------------------------------------------------------------------------------------


def _musicbrainz(answer: object) -> FakeSource:
    return FakeSource("musicbrainz", {"music"}, lookup_disc_id=returning(answer))


async def test_music_disc_id_exact() -> None:
    hit = result("Abbey Road", "music", 1969, extension=MusicExtension(kind="music", disc_number=1))
    verdict = await run_identifier(cd(), providers(_musicbrainz(hit)))
    assert verdict.decision is WorkMatchKind.EXACT
    assert verdict.strategy == "music_disc_id" and verdict.profile is IdentifyProfileId.MUSIC
    assert verdict.top.candidate.result.extension.disc_number == 1
    assert len(verdict.attempts) == 1


async def test_music_ambiguous_toc_shortlists() -> None:
    tocs = [ReportTocCandidate(id="r1", title="B Album"), ReportTocCandidate(id="r2", title="A Album")]
    hit = result("B Album", "music", extension=MusicExtension(kind="music", toc_candidates=tocs))
    mb = FakeSource("musicbrainz", {"music"}, lookup_disc_id=returning(None), lookup_toc=returning(hit))
    verdict = await run_identifier(cd(), providers(mb))
    assert verdict.decision is WorkMatchKind.SHORTLIST
    assert verdict.strategy == "music_track_layout" and verdict.profile is IdentifyProfileId.MUSIC
    assert [s.candidate.title for s in verdict.ranked] == ["B Album", "A Album"]
    assert not verdict.auto_pickable
    assert [(a.capability, a.status) for a in verdict.attempts] == [("lookup_disc_id", "miss"), ("lookup_toc", "ok")]


async def test_a_disc_id_miss_then_the_layout_asks_musicbrainz_once_each() -> None:
    asked: list[str] = []
    release = {"id": "r1", "title": "Abbey Road", "date": "1969", "media": []}

    def musicbrainz(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.path)
        if request.url.path == "/ws/2/discid/-":
            return httpx.Response(200, json={"releases": [release]})
        return httpx.Response(404)

    # Every real source over handlers with no rate-limit pause.
    prov = ProviderCalls.for_config(cfg(), fake_sources(musicbrainz))
    verdict = await run_identifier(cd(), prov)
    assert verdict.decision is WorkMatchKind.EXACT and verdict.strategy == "music_track_layout"
    assert asked == ["/ws/2/discid/mb-disc", "/ws/2/discid/-"]


async def test_music_miss_is_no_match_under_the_music_profile() -> None:
    verdict = await run_identifier(cd(), providers(_musicbrainz(None)))
    assert verdict.decision is WorkMatchKind.NO_MATCH and verdict.profile is IdentifyProfileId.MUSIC


async def test_cd_without_a_disc_id_makes_no_provider_call() -> None:
    calls: list[tuple[object, ...]] = []
    mb = FakeSource("musicbrainz", {"music"}, lookup_disc_id=returning(None, calls), lookup_toc=returning(None, calls))
    prov = providers(mb)
    verdict = await run_identifier(cd(disc_id=None), prov)
    assert verdict.decision is WorkMatchKind.NO_MATCH and verdict.profile is IdentifyProfileId.MUSIC
    assert calls == [] and prov.attempts == []


async def test_data_disc_no_match() -> None:
    prov = providers(_tmdb({"movie": [result("Foo")]}))
    verdict = await run_identifier(disc(text("FOO"), disc_type=DiscType.DATA), prov)
    assert verdict.decision is WorkMatchKind.NO_MATCH
    assert verdict.profile is None and verdict.thresholds is None and verdict.strategy is None
    assert prov.attempts == []


# --- deadline -----------------------------------------------------------------------------------------------------


async def _hangs(*_a: Any, **_kw: Any) -> list[ProviderRecord]:
    await asyncio.sleep(60)
    return []


async def test_deadline_returns_partial_with_timeout() -> None:
    arm = FakeSource("arm_server", set(), lookup_fingerprint=returning(None))
    tvmaze = FakeSource("tvmaze", {"tv"}, search_candidates=searching({"tv": [result("Foo", "tv")]}))
    tmdb = FakeSource("tmdb", {"movie", "tv"}, search_candidates=_hangs)
    prov = providers(arm, tmdb, tvmaze, episode_sources=["tmdb", "tvmaze"])
    verdict = await run_identifier(
        video_disc("FOO", p_tv=0.9, crc64="abc"), prov, seconds=0.2, strategies=_with_snapshot(None)
    )
    assert verdict.decision is WorkMatchKind.NO_MATCH and verdict.profile is IdentifyProfileId.TV
    statuses = [(a.provider, a.capability, a.status) for a in verdict.attempts]
    # The finished fingerprint miss, the call that answered before the cut and the one cut in flight are kept.
    assert statuses[:-1] == [
        ("arm_server", "lookup_fingerprint", "miss"),
        ("tvmaze", "search_candidates", "ok"),
        ("tmdb", "search_candidates", "timeout"),
    ]
    # The searches the cut strategy planned are in the report.
    assert [q.text for q in verdict.queries] == ["foo"]
    timeout = verdict.attempts[-1]
    assert (timeout.provider, timeout.capability, timeout.status) == ("identify", "walk", "timeout")
    assert timeout.query == "weighted_search"


async def test_deadline_keeps_what_finished_strategies_found() -> None:
    hit = result(
        "B Album",
        "music",
        extension=MusicExtension(
            kind="music", toc_candidates=[ReportTocCandidate(id="r1", title="B"), ReportTocCandidate(id="r2")]
        ),
    )
    pending = FakeSource("musicbrainz", {"music"}, lookup_disc_id=returning(hit), lookup_toc=returning(hit))
    later = {**STRATEGIES, "music_disc_id": STRATEGIES["music_track_layout"], "music_track_layout": _Hanging()}
    verdict = await run_identifier(cd(), providers(pending), seconds=0.2, strategies=later)
    assert verdict.decision is WorkMatchKind.SHORTLIST and len(verdict.ranked) == 2
    assert verdict.attempts[-1].status == "timeout"


class _Hanging(NoQueriesStrategy):
    id = "music_track_layout"

    def applies_to(self, facts: DiscFacts, cfg: Config) -> str | None:
        return None

    async def run(self, facts: DiscFacts, providers: ProviderCalls) -> Any:
        await asyncio.sleep(60)


class _OwnTimeout(NoQueriesStrategy):
    id = "thediscdb"

    def applies_to(self, facts: DiscFacts, cfg: Config) -> str | None:
        return None

    async def run(self, facts: DiscFacts, providers: ProviderCalls) -> Any:
        raise TimeoutError("snapshot read timed out")


async def test_a_strategy_timing_out_on_its_own_is_an_error_and_the_walk_goes_on() -> None:
    rows = {"movie": [result("The Matrix", year=1999, extension=VideoExtension(kind="video", runtime_minutes=136))]}
    prov = providers(_tmdb(rows))
    strategies = {**STRATEGIES, "thediscdb": _OwnTimeout()}
    verdict = await run_identifier(video_disc("THE_MATRIX", feature_seconds=(8160,)), prov, strategies=strategies)
    assert verdict.decision is WorkMatchKind.ACCEPT and verdict.strategy == "weighted_search"
    failed = verdict.attempts[0]
    assert (failed.provider, failed.capability, failed.query, failed.status) == (
        "identify",
        "walk",
        "thediscdb",
        "error",
    )
    assert failed.error == "snapshot read timed out"


def _broken_snapshot(_facts: DiscFacts) -> DiscMapMatch | None:
    raise sqlite3.DatabaseError("database disk image is malformed")


async def test_a_thediscdb_lookup_that_raises_behaves_as_no_match_and_the_walk_goes_on() -> None:
    rows = {"movie": [result("The Matrix", year=1999, extension=VideoExtension(kind="video", runtime_minutes=136))]}
    prov = providers(_tmdb(rows))
    strategies = {**STRATEGIES, "thediscdb": DiscMapStrategy(lookup=_broken_snapshot)}
    facts = video_disc("THE_MATRIX", feature_seconds=(8160,), thediscdb="2D61282D8DA5EAC2CA87B451BCE9A055")
    verdict = await run_identifier(facts, prov, strategies=strategies)
    assert verdict.decision is WorkMatchKind.ACCEPT and verdict.strategy == "weighted_search"
    failed = verdict.attempts[0]
    assert (failed.provider, failed.query, failed.status) == ("identify", "thediscdb", "error")
    assert failed.error == "database disk image is malformed"


async def test_a_passed_deadline_runs_nothing() -> None:
    prov = providers(_tmdb({"movie": [result("The Matrix", year=1999)]}))
    verdict = await run_identifier(video_disc(), prov, seconds=-1, strategies=_with_snapshot(None))
    assert verdict.decision is WorkMatchKind.NO_MATCH
    assert [a.status for a in verdict.attempts] == ["timeout"]
    assert verdict.attempts[0].query == "thediscdb"


async def test_cancelling_the_walk_is_not_swallowed() -> None:
    prov = providers(FakeSource("tmdb", {"movie", "tv"}, search_candidates=_hangs))
    task = asyncio.create_task(run_identifier(video_disc(), prov, strategies=_with_snapshot(None)))
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


# --- structure ----------------------------------------------------------------------------------------------------


def test_attempts_are_returned_not_contextvar() -> None:
    importing = re.compile(r"^\s*(import contextvars|from contextvars import)", re.MULTILINE)
    offenders = [p.name for p in IDENTIFY_DIR.rglob("*.py") if importing.search(p.read_text(encoding="utf-8"))]
    assert offenders == []


async def test_verdict_carries_the_disc_runtime() -> None:
    """The verdict keeps the disc's own runtime for the report, on a miss as on a hit."""
    prov = providers(_tmdb({}))
    verdict = await run_identifier(video_disc("FOO", feature_seconds=(6780,)), prov, strategies=_with_snapshot(None))
    assert verdict.decision is WorkMatchKind.NO_MATCH
    assert verdict.disc_runtime_minutes == 113.0
    hit = await run_identifier(
        video_disc(crc64="abc"),
        providers(FakeSource("arm_server", set(), lookup_fingerprint=returning(result("The Matrix")))),
        strategies=_with_snapshot(None),
    )
    assert hit.decision is WorkMatchKind.EXACT and hit.disc_runtime_minutes is None
