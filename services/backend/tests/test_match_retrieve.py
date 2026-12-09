"""Retrieval: kind plan, call budget, merge, cache, details. Providers are answered by hand-built bodies shaped
like each provider's real response, through httpx.MockTransport."""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from arm_common import Config
from arm_common.schemas import ExternalIds, ScanTitle

from arm_backend.metadata import facts
from arm_backend.metadata.base import MetadataResult
from arm_backend.metadata.details_cache import TtlCache
from arm_backend.metadata.match.evidence import build_evidence
from arm_backend.metadata.match.queries import Query, build_queries
from arm_backend.metadata.match.retrieve import (
    Budget,
    Retriever,
    ids_of,
    other_kind,
    plan_kinds,
)
from arm_backend.metadata.omdb import omdb_runtime
from arm_backend.metadata.tmdb import tmdb_runtime
from arm_backend.metadata.tvdb import series_to_result
from arm_backend.metadata.tvmaze import show_to_result

from tests._provider_fakes import (
    NOW,
    OMDB,
    TMDB,
    Fake,
    br2049_evidence,
    br2049_fake,
    cfg,
    evidence,
    fake_sources,
    make,
    omdb_row,
    tmdb_movie,
    tmdb_movie_detail,
    tmdb_tv,
    tvdb_row,
    tvmaze_show,
)


# --- kind plan --------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("p_tv", "kinds"),
    [
        (0.9, ("tv",)),
        (0.75, ("tv",)),
        (0.8, ("tv",)),
        (0.6, ("movie", "tv")),
        (0.4, ("movie", "tv")),
        (0.25, ("movie",)),
        (0.15, ("movie",)),
    ],
)
def test_plan_kinds(p_tv: float, kinds: tuple[str, ...]) -> None:
    assert plan_kinds(p_tv) == kinds


def test_other_kind_is_the_one_not_searched() -> None:
    assert other_kind(("movie",)) == "tv"
    assert other_kind(("tv",)) == "movie"
    assert other_kind(("movie", "tv")) is None


# --- one movie disc ---------------------------------------------------------------------------------------------------


async def test_blade_runner_merges_across_providers_and_fills_the_runtime() -> None:
    fake = br2049_fake()
    retriever, _ = make(fake)
    ev = br2049_evidence()
    budget = Budget()

    found = await retriever.search(cfg(), ev, build_queries(ev), ("movie",), budget)

    by_title = {r.candidate.title: r.candidate for r in found}
    winner = by_title["Blade Runner 2049"]
    assert winner.providers == ("tmdb", "omdb")
    assert winner.provider_rank == 0
    assert winner.runtime_minutes == 164
    assert winner.year == 2017
    assert dict(winner.ids) == {"tmdb": "335984", "imdb": "tt1856101"}
    # The list rows carry no runtime, and only the promising row was detailed.
    assert by_title["Blade Runner"].runtime_minutes is None
    assert by_title["Blade Runner Black Out 2022"].runtime_minutes is None
    assert (budget.list_calls, budget.detail_calls, budget.cached) == (2, 1, 0)
    assert [r.url.path for r in fake.calls(TMDB)] == ["/3/search/movie", "/3/movie/335984"]
    assert [r.result.provider for r in found if r.candidate.title == "Blade Runner 2049"] == ["tmdb"]


async def test_the_list_search_skips_the_per_row_detail_calls() -> None:
    fake = br2049_fake()
    retriever, _ = make(fake)
    ev = evidence("BLADE_RUNNER_2049")  # no runtime evidence: no details at all
    await retriever.search(cfg(), ev, build_queries(ev), ("movie",), Budget())
    assert [r.url.path for r in fake.calls(TMDB)] == ["/3/search/movie"]


async def test_no_detail_call_without_runtime_evidence() -> None:
    fake = br2049_fake()
    retriever, _ = make(fake)
    ev = evidence("BLADE_RUNNER_2049")
    budget = Budget()
    found = await retriever.search(cfg(), ev, build_queries(ev), ("movie",), budget)
    assert budget.detail_calls == 0
    assert all(r.candidate.runtime_minutes is None for r in found)


async def test_only_three_details_and_only_promising_candidates() -> None:
    fake = Fake()
    titles = [f"Matrix {n}" for n in range(1, 6)]
    fake.tmdb_search[("movie", "Matrix")] = [
        tmdb_movie(100 + n, t, f"{2000 + n}-01-01") for n, t in enumerate(titles, 1)
    ]
    for n in range(1, 6):
        fake.tmdb_detail[("movie", 100 + n)] = tmdb_movie_detail(
            100 + n, f"Matrix {n}", f"{2000 + n}-01-01", 120, f"tt{n}"
        )
    retriever, _ = make(fake)
    ev = evidence("MATRIX", minutes=120)
    budget = Budget()
    found = await retriever.search(cfg(movie_sources=["tmdb"]), ev, build_queries(ev), ("movie",), budget)
    assert budget.detail_calls == 3
    assert sum(r.candidate.runtime_minutes is not None for r in found) == 3
    assert len([r for r in fake.calls(TMDB) if "/movie/" in r.url.path]) == 3


async def test_a_candidate_below_the_pre_score_floor_is_not_detailed() -> None:
    fake = Fake()
    fake.tmdb_search[("movie", "Heat")] = [tmdb_movie(1, "Totally Different Words", "1995-12-15")]
    retriever, _ = make(fake)
    ev = evidence("HEAT", minutes=170)
    budget = Budget()
    await retriever.search(cfg(movie_sources=["tmdb"]), ev, build_queries(ev), ("movie",), budget)
    assert budget.detail_calls == 0


async def test_details_of_one_title_found_by_tmdb_alone_merge_with_omdb_by_imdb_id() -> None:
    """The two providers spell the title differently, so the list merge misses; the IMDb id joins them."""
    fake = Fake()
    fake.tmdb_search[("movie", "Blade Runner 2049")] = [tmdb_movie(335984, "Blade Runner 2049", "2017-10-04")]
    fake.omdb_search[("movie", "Blade Runner 2049")] = [omdb_row("Blade Runner 2049 - Extended", "2017", "tt1856101")]
    fake.tmdb_detail[("movie", 335984)] = tmdb_movie_detail(335984, "Blade Runner 2049", "2017-10-04", 164, "tt1856101")
    retriever, _ = make(fake)
    ev = br2049_evidence()
    found = await retriever.search(cfg(), ev, build_queries(ev), ("movie",), Budget())
    assert len(found) == 1
    assert found[0].candidate.providers == ("tmdb", "omdb")
    assert found[0].candidate.runtime_minutes == 164


async def test_two_films_with_one_title_stay_two_candidates() -> None:
    fake = Fake()
    fake.tmdb_search[("movie", "Total Recall")] = [
        tmdb_movie(861, "Total Recall", "1990-06-01"),
        tmdb_movie(64635, "Total Recall", "2012-08-02"),
    ]
    fake.omdb_search[("movie", "Total Recall")] = [
        omdb_row("Total Recall", "1990", "tt0100802"),
        omdb_row("Total Recall", "2012", "tt1386703"),
    ]
    retriever, _ = make(fake)
    ev = evidence("TOTAL_RECALL")
    found = await retriever.search(cfg(), ev, build_queries(ev), ("movie",), Budget())
    assert sorted((r.candidate.year, r.candidate.providers) for r in found) == [
        (1990, ("tmdb", "omdb")),
        (2012, ("tmdb", "omdb")),
    ]


async def test_the_best_ranked_providers_result_is_the_one_kept_for_apply() -> None:
    fake = br2049_fake()
    retriever, _ = make(fake)
    ev = evidence("BLADE_RUNNER_2049")
    found = await retriever.search(cfg(movie_sources=["omdb", "tmdb"]), ev, build_queries(ev), ("movie",), Budget())
    top = next(r for r in found if r.candidate.title == "Blade Runner 2049")
    assert top.result.provider == "omdb"
    assert top.candidate.provider_rank == 0
    assert top.candidate.providers == ("omdb", "tmdb")


# --- cache ------------------------------------------------------------------------------------------------------------


async def test_a_second_identify_of_the_same_disc_makes_no_provider_call() -> None:
    fake = br2049_fake()
    retriever, _ = make(fake)
    ev = br2049_evidence()
    first = await retriever.search(cfg(), ev, build_queries(ev), ("movie",), Budget())
    seen = len(fake.requests)
    second_budget = Budget()
    second = await retriever.search(cfg(), ev, build_queries(ev), ("movie",), second_budget)
    assert len(fake.requests) == seen
    assert (second_budget.list_calls, second_budget.detail_calls, second_budget.cached) == (0, 0, 3)
    assert [r.candidate for r in second] == [r.candidate for r in first]


async def test_a_cached_result_is_a_copy_the_caller_may_edit() -> None:
    fake = br2049_fake()
    retriever, _ = make(fake)
    ev = evidence("BLADE_RUNNER_2049")
    first = await retriever.search(cfg(), ev, build_queries(ev), ("movie",), Budget())
    first[0].result.external_ids.imdb = "edited"
    again = await retriever.search(cfg(), ev, build_queries(ev), ("movie",), Budget())
    assert again[0].result.external_ids.imdb != "edited"


async def test_a_cached_answer_is_still_reported_as_an_attempt() -> None:
    fake = br2049_fake()
    retriever, attempts = make(fake)
    ev = evidence("BLADE_RUNNER_2049")
    await retriever.search(cfg(), ev, build_queries(ev), ("movie",), Budget())
    attempts.clear()
    await retriever.search(cfg(), ev, build_queries(ev), ("movie",), Budget())
    assert sorted((a[0], a[3]) for a in attempts) == [("omdb", "hit"), ("tmdb", "hit")]


async def test_errors_are_never_cached() -> None:
    fake = br2049_fake()
    fake.fail[TMDB] = 500
    retriever, _ = make(fake)
    ev = evidence("BLADE_RUNNER_2049")
    await retriever.search(cfg(movie_sources=["tmdb"]), ev, build_queries(ev), ("movie",), Budget())
    fake.fail.clear()
    budget = Budget()
    found = await retriever.search(cfg(movie_sources=["tmdb"]), ev, build_queries(ev), ("movie",), budget)
    assert budget.list_calls == 1
    assert found


async def test_cache_entries_expire() -> None:
    now = [0.0]
    fake = br2049_fake()
    retriever, _ = make(fake, cache=TtlCache(3600.0, 512, clock=lambda: now[0]))
    ev = evidence("BLADE_RUNNER_2049")
    await retriever.search(cfg(), ev, build_queries(ev), ("movie",), Budget())
    now[0] = 3601.0
    budget = Budget()
    await retriever.search(cfg(), ev, build_queries(ev), ("movie",), budget)
    assert budget.list_calls == 2


# --- budget -----------------------------------------------------------------------------------------------------------


async def test_list_calls_are_capped_at_twelve_in_query_order() -> None:
    fake = Fake()
    retriever, _ = make(fake)
    queries = [Query(f"Title {n}", "label", "v1") for n in "abcd"]  # 4 queries
    ev = evidence("X")
    budget = Budget()
    # both kinds, tmdb + omdb for movies and tmdb + tvmaze + tvdb for tv: 5 per query, 20 wanted
    await retriever.search(cfg(), ev, queries, ("movie", "tv"), budget)
    assert budget.list_calls == 12
    asked = [r.url.params.get("query") or r.url.params.get("s") or r.url.params.get("q") for r in fake.requests]
    assert "Title d" not in asked
    assert "Title a" in asked and "Title c" in asked


async def test_the_budget_carries_across_passes() -> None:
    fake = Fake()
    retriever, _ = make(fake)
    ev = evidence("X")
    budget = Budget()
    first = [Query(f"Title {n}", "label", "v1") for n in "abcd"]
    await retriever.search(cfg(), ev, first, ("movie",), budget)  # 8 calls
    await retriever.search(cfg(), ev, first, ("tv",), budget)  # 12 wanted, 4 left
    assert budget.list_calls == 12


async def test_budget_counts_mirror_the_spec_worst_case() -> None:
    assert Budget().list_left + Budget().detail_left + Budget().retry_left == 16


# --- year retry (D70) -------------------------------------------------------------------------------------------------


async def test_a_trusted_year_that_no_result_carries_triggers_one_filtered_tmdb_retry() -> None:
    fake = Fake()
    fake.tmdb_search[("movie", "Blade Runner 2049")] = [tmdb_movie(78, "Blade Runner", "1982-06-25")]
    fake.tmdb_search[("movie", "Blade Runner 2049|2017")] = [tmdb_movie(335984, "Blade Runner 2049", "2017-10-04")]
    retriever, _ = make(fake)
    ev = br2049_evidence()
    budget = Budget()
    found = await retriever.search(cfg(movie_sources=["tmdb"]), ev, build_queries(ev), ("movie",), budget)
    assert {r.candidate.title for r in found} == {"Blade Runner", "Blade Runner 2049"}
    searches = [r for r in fake.calls(TMDB) if r.url.path == "/3/search/movie"]
    assert [r.url.params.get("year") for r in searches] == [None, "2017"]
    assert budget.list_calls == 2


async def test_no_year_retry_when_a_result_already_has_the_year() -> None:
    fake = br2049_fake()
    retriever, _ = make(fake)
    ev = br2049_evidence()
    await retriever.search(cfg(), ev, build_queries(ev), ("movie",), Budget())
    assert all(r.url.params.get("year") is None for r in fake.calls(TMDB))


async def test_no_year_retry_for_a_weak_year() -> None:
    fake = Fake()
    fake.tmdb_search[("movie", "Alien")] = [tmdb_movie(1, "Aliens", "1986-07-18")]
    retriever, _ = make(fake)
    ev = evidence("ALIEN_1979")  # a bare label year: reliability 0.3
    budget = Budget()
    await retriever.search(cfg(movie_sources=["tmdb"]), ev, build_queries(ev), ("movie",), budget)
    assert all(r.url.params.get("year") is None for r in fake.calls(TMDB))


async def test_no_year_retry_for_a_tv_pass_or_without_tmdb() -> None:
    fake = Fake()
    retriever, _ = make(fake)
    ev = br2049_evidence()
    await retriever.search(cfg(), ev, build_queries(ev), ("tv",), Budget())
    await retriever.search(cfg(movie_sources=["omdb"]), ev, build_queries(ev), ("movie",), Budget())
    assert all(r.url.params.get("year") is None for r in fake.calls(TMDB))


async def test_the_year_retry_answer_is_cached() -> None:
    fake = Fake()
    fake.tmdb_search[("movie", "Blade Runner 2049")] = [tmdb_movie(78, "Blade Runner", "1982-06-25")]
    fake.tmdb_search[("movie", "Blade Runner 2049|2017")] = [tmdb_movie(335984, "Blade Runner 2049", "2017-10-04")]
    retriever, _ = make(fake)
    ev = br2049_evidence()
    fake.tmdb_detail[("movie", 335984)] = tmdb_movie_detail(335984, "Blade Runner 2049", "2017-10-04", 164, "tt1856101")
    await retriever.search(cfg(movie_sources=["tmdb"]), ev, build_queries(ev), ("movie",), Budget())
    seen = len(fake.requests)
    budget = Budget()
    found = await retriever.search(cfg(movie_sources=["tmdb"]), ev, build_queries(ev), ("movie",), budget)
    assert len(fake.requests) == seen
    assert budget.list_calls == 0
    assert {r.candidate.title for r in found} == {"Blade Runner", "Blade Runner 2049"}


async def test_a_failed_year_retry_is_not_cached() -> None:
    fake = Fake()
    fake.tmdb_search[("movie", "Blade Runner 2049")] = [tmdb_movie(78, "Blade Runner", "1982-06-25")]
    retriever, _ = make(fake)
    ev = br2049_evidence()
    real = fake._tmdb

    def failing_year_search(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={}) if request.url.params.get("year") else real(request)

    fake._tmdb = failing_year_search  # type: ignore[method-assign]
    found = await retriever.search(cfg(movie_sources=["tmdb"]), ev, build_queries(ev), ("movie",), Budget())
    assert {r.candidate.title for r in found} == {"Blade Runner"}
    fake._tmdb = real  # type: ignore[method-assign]
    budget = Budget()
    await retriever.search(cfg(movie_sources=["tmdb"]), ev, build_queries(ev), ("movie",), budget)
    assert budget.retry_left == 0


# --- merge edges ------------------------------------------------------------------------------------------------------


async def test_the_same_entry_found_by_two_queries_is_one_candidate() -> None:
    fake = Fake()
    row = tmdb_movie(335984, "Blade Runner 2049", "2017-10-04")
    fake.tmdb_search[("movie", "Blade Runner 2049")] = [row]
    fake.tmdb_search[("movie", "Blade Runner")] = [row]
    retriever, _ = make(fake)
    queries = [Query("Blade Runner 2049", "label", "v1"), Query("Blade Runner", "label", "v3")]
    found = await retriever.search(cfg(movie_sources=["tmdb"]), evidence("X"), queries, ("movie",), Budget())
    assert [r.candidate.title for r in found] == ["Blade Runner 2049"]


async def test_a_film_and_a_show_with_one_title_stay_apart() -> None:
    fake = Fake()
    fake.tmdb_search[("movie", "Fargo")] = [tmdb_movie(275, "Fargo", "1996-03-08")]
    fake.tmdb_search[("tv", "Fargo")] = [tmdb_tv(60622, "Fargo", "2014-04-15")]
    retriever, _ = make(fake)
    found = await retriever.search(
        cfg(movie_sources=["tmdb"], episode_sources=["tmdb"]),
        evidence("X"),
        [Query("Fargo", "label", "v1")],
        ("movie", "tv"),
        Budget(),
    )
    assert sorted(r.candidate.kind for r in found) == ["movie", "tv"]


async def test_a_row_without_any_id_gets_no_detail_call() -> None:
    fake = Fake()
    fake.omdb_search[("movie", "Blade Runner 2049")] = [omdb_row("Blade Runner 2049", "2017", "N/A")]
    retriever, _ = make(fake)
    ev = br2049_evidence()
    budget = Budget()
    found = await retriever.search(cfg(movie_sources=["omdb"]), ev, build_queries(ev), ("movie",), budget)
    assert [r.candidate.title for r in found] == ["Blade Runner 2049"]
    assert budget.detail_calls == 0


async def test_a_retriever_without_an_attempt_sink_still_searches() -> None:
    retriever = Retriever(fake_sources(br2049_fake()))
    ev = evidence("BLADE_RUNNER_2049")
    found = await retriever.search(cfg(), ev, build_queries(ev), ("movie",), Budget())
    assert found


class _SearchOnly:
    """A movie source that searches but has no details capability."""

    id = "tmdb"
    media_types = frozenset({"movie"})

    def configured(self, cfg: Config | None) -> str | None:
        return None

    async def search_candidates(self, cfg: Config, kind: str, title: str, limit: int = 10, **_: Any) -> list[Any]:
        ids = ExternalIds(tmdb="1", tmdb_kind="movie")
        return [MetadataResult(title=title, year=2017, kind="movie", external_ids=ids, provider_ref="1")]


class _NoCapabilities:
    id = "tmdb"
    media_types = frozenset({"movie"})

    def configured(self, cfg: Config | None) -> str | None:
        return None


async def test_a_source_without_a_details_capability_keeps_the_candidate() -> None:
    retriever = Retriever({"tmdb": _SearchOnly()})  # type: ignore[dict-item]
    ev = br2049_evidence()
    budget = Budget()
    found = await retriever.search(cfg(movie_sources=["tmdb"]), ev, build_queries(ev), ("movie",), budget)
    assert [r.candidate.runtime_minutes for r in found] == [None]
    assert budget.detail_calls == 1


async def test_a_source_without_a_search_capability_finds_nothing() -> None:
    retriever = Retriever({"tmdb": _NoCapabilities()})  # type: ignore[dict-item]
    ev = br2049_evidence()
    assert await retriever.search(cfg(movie_sources=["tmdb"]), ev, build_queries(ev), ("movie",), Budget()) == []


# --- failures ---------------------------------------------------------------------------------------------------------


async def test_a_provider_that_times_out_drops_out_and_the_rest_are_still_merged() -> None:
    fake = br2049_fake()
    fake.fail[OMDB] = "timeout"
    retriever, attempts = make(fake)
    ev = br2049_evidence()
    found = await retriever.search(cfg(), ev, build_queries(ev), ("movie",), Budget())
    assert {r.candidate.title for r in found} >= {"Blade Runner 2049"}
    assert ("omdb", "movie", "list", "timeout", "Blade Runner 2049") in attempts
    assert ("tmdb", "movie", "list", "hit", "Blade Runner 2049") in attempts


async def test_a_slow_call_is_cut_at_the_provider_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("arm_backend.metadata.match.retrieve.SAFETY_SLACK_S", 0.0)
    fake = br2049_fake()
    fake.delay = 0.2
    retriever, attempts = make(fake, timeout=0.01)
    ev = evidence("BLADE_RUNNER_2049")
    found = await retriever.search(cfg(), ev, build_queries(ev), ("movie",), Budget())
    assert found == []
    assert {a[3] for a in attempts} == {"timeout"}


async def test_every_provider_failing_gives_no_candidates() -> None:
    fake = br2049_fake()
    fake.fail[TMDB] = 500
    fake.fail[OMDB] = 401
    retriever, attempts = make(fake)
    ev = evidence("BLADE_RUNNER_2049")
    assert await retriever.search(cfg(), ev, build_queries(ev), ("movie",), Budget()) == []
    assert {a[3] for a in attempts} == {"error"}


async def test_a_missing_detail_keeps_the_candidate_without_a_runtime() -> None:
    fake = br2049_fake()
    del fake.tmdb_detail[("movie", 335984)]
    retriever, attempts = make(fake)
    ev = br2049_evidence()
    found = await retriever.search(cfg(), ev, build_queries(ev), ("movie",), Budget())
    top = next(r for r in found if r.candidate.title == "Blade Runner 2049")
    assert top.candidate.runtime_minutes is None
    # A 404 is the provider's answer (a miss), not a fault.
    assert ("tmdb", "movie", "detail", "miss", "335984") in attempts


async def test_a_source_without_a_key_is_not_called() -> None:
    fake = br2049_fake()
    retriever, _ = make(fake)
    ev = evidence("BLADE_RUNNER_2049")
    await retriever.search(cfg(omdb_api_key=None), ev, build_queries(ev), ("movie",), Budget())
    assert fake.calls(OMDB) == []


# --- parallel calls ---------------------------------------------------------------------------------------------------


async def test_list_calls_run_in_parallel() -> None:
    fake = Fake()
    fake.delay = 0.02
    retriever, _ = make(fake)
    queries = [Query(f"Title {n}", "label", "v1") for n in "abcdef"]
    await retriever.search(cfg(movie_sources=["tmdb"]), evidence("X"), queries, ("movie",), Budget())
    assert fake.peak[TMDB] > 1


# --- tv ---------------------------------------------------------------------------------------------------------------


async def test_a_season_disc_merges_three_tv_sources_and_takes_the_episode_runtime_from_tvmaze() -> None:
    fake = Fake()
    fake.tmdb_search[("tv", "Kolchak The Night Stalker")] = [
        tmdb_tv(1, "Kolchak: The Night Stalker", "1974-09-13"),
        tmdb_tv(2, "Night Stalker", "2005-09-29"),
    ]
    fake.tvmaze_search["Kolchak The Night Stalker"] = [
        tvmaze_show(10, "Kolchak: The Night Stalker", "1974-09-13", 60, "tt0071054", 74000),
        tvmaze_show(11, "Night Stalker", "2005-09-29", 60, "tt0436992", 75000),
    ]
    fake.tvdb_search["Kolchak The Night Stalker"] = [tvdb_row(74000, "Kolchak: The Night Stalker", "1974", "tt0071054")]
    retriever, _ = make(fake)
    titles = [ScanTitle(index=i, duration_seconds=51 * 60) for i in range(5)]
    ev = build_evidence(
        bd_title=None,
        iso_name="Kolchak The Night Stalker - Disc 1 of 4.iso",
        label="KOLCHAK_THE_NIGHT_STALKER_DISC_1",
        titles=titles,
        structured=False,
        set_number=None,
        num_sets=None,
        now=NOW,
    )
    queries = build_queries(ev)
    assert len(queries) == 1
    budget = Budget()
    found = await retriever.search(cfg(), ev, queries, plan_kinds(ev.p_tv), budget)
    by_year = {r.candidate.year: r.candidate for r in found}
    assert set(by_year) == {1974, 2005}
    assert by_year[1974].providers == ("tmdb", "tvmaze", "tvdb")
    assert by_year[1974].runtime_minutes == 60
    assert dict(by_year[1974].ids) == {"tmdb": "1", "tvmaze": "10", "imdb": "tt0071054", "tvdb": "74000"}
    assert by_year[2005].providers == ("tmdb", "tvmaze")
    assert (budget.list_calls, budget.detail_calls) == (3, 0)
    assert fake.calls(OMDB) == []


# --- field readers ----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kind", "payload", "minutes"),
    [
        ("movie", {"runtime": 164}, 164.0),
        ("movie", {"runtime": 0}, None),
        ("movie", {}, None),
        ("tv", {"episode_run_time": [45, 50]}, 45.0),
        ("tv", {"episode_run_time": [], "last_episode_to_air": {"runtime": 42}}, 42.0),
        ("tv", {"episode_run_time": []}, None),
    ],
)
def test_tmdb_runtime(kind: str, payload: dict[str, Any], minutes: float | None) -> None:
    assert tmdb_runtime(payload, kind) == minutes  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("text", "minutes"), [("164 min", 164.0), ("2 h 44 min", 164.0), ("3 h", 180.0), ("N/A", None), (None, None)]
)
def test_omdb_runtime(text: str | None, minutes: float | None) -> None:
    assert omdb_runtime(text) == minutes


@pytest.mark.parametrize(
    ("show", "minutes"),
    [
        ({"runtime": 60, "averageRuntime": 58}, 58.0),
        ({"runtime": 60, "averageRuntime": None}, 60.0),
        ({"runtime": None, "averageRuntime": None}, None),
    ],
)
def test_tvmaze_runtime(show: dict[str, Any], minutes: float | None) -> None:
    result = show_to_result({"id": 1, "name": "Show", **show})
    assert result is not None
    assert result.runtime_minutes == minutes


@pytest.mark.parametrize(("entry", "minutes"), [({"averageRuntime": 45}, 45.0), ({"runtime": 50}, 50.0), ({}, None)])
def test_tvdb_runtime(entry: dict[str, Any], minutes: float | None) -> None:
    result = series_to_result({"id": "series-1", "name": "Show", **entry})
    assert result is not None
    assert result.runtime_minutes == minutes


def test_minutes_is_a_positive_number_or_none() -> None:
    assert [facts.minutes(v) for v in (45, "45", 0, -3, "x", None)] == [45.0, 45.0, None, None, None, None]


def test_ids_of_reads_the_typed_ids() -> None:
    ids = ExternalIds(tmdb="5", imdb="tt1", tvdb="9", tvmaze=None, tmdb_kind="movie")
    assert ids_of(MetadataResult(title="X", year=None, kind="movie", external_ids=ids)) == {
        "tmdb": "5",
        "imdb": "tt1",
        "tvdb": "9",
    }
    assert ids_of(MetadataResult(title="X", year=None, kind="movie")) == {}
