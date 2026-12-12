"""Retrieval over hand-built provider bodies served through httpx.MockTransport."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from arm_common import Config

from arm_backend.external_http import LookupError, LookupMiss, LookupTimeout
from arm_backend.identify.facts.model import DiscFacts, TextSource
from arm_backend.identify.profiles import PROFILES, IdentifyProfileId
from arm_backend.identify.work import retrieve as retrieve_module
from arm_backend.identify.work.model import SearchQuery, WorkCandidate
from arm_backend.identify.work.provider_calls import ProviderCalls
from arm_backend.identify.work.queries import build_queries
from arm_backend.identify.work.retrieve import clear_cache, retrieve
from arm_backend.metadata.base import ProviderRecord, ProviderRef
from arm_backend.metadata.sources import Kind
from tests._identify_work import disc, text
from tests._provider_fakes import (
    OMDB,
    TMDB,
    TVMAZE,
    Fake,
    br2049_fake,
    cfg,
    fake_sources,
    omdb_row,
    tmdb_movie,
    tmdb_tv,
    tvdb_row,
    tvmaze_show,
)

MOVIE = PROFILES[IdentifyProfileId.MOVIE]
TV = PROFILES[IdentifyProfileId.TV]


@pytest.fixture(autouse=True)
def _fresh_cache() -> Iterator[None]:
    clear_cache()
    yield
    clear_cache()


class AkaFake(Fake):
    """`Fake` plus TVmaze's `/shows/{id}/akas`."""

    def __init__(self) -> None:
        super().__init__()
        self.tvmaze_akas: dict[int, list[str]] = {}

    def _tvmaze(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/akas"):
            show_id = int(request.url.path.split("/")[2])
            return httpx.Response(200, json=[{"name": n, "country": None} for n in self.tvmaze_akas.get(show_id, [])])
        return super()._tvmaze(request)

    def aka_ids(self) -> list[int]:
        return [int(r.url.path.split("/")[2]) for r in self.calls(TVMAZE) if r.url.path.endswith("/akas")]


def providers(fake: Fake, **kw: Any) -> ProviderCalls:
    return ProviderCalls.for_config(cfg(**kw), fake_sources(fake))


def movie_disc(*raw: tuple[str, TextSource], minutes: float | None = 163) -> DiscFacts:
    feature = (round(minutes * 60),) if minutes else ()
    return disc(*(text(r, s) for r, s in raw), p_tv=0.1, feature_seconds=feature, structured=bool(feature))


def tv_disc(label: str) -> DiscFacts:
    return disc(text(label), p_tv=0.9, episodic=True, episode_seconds=50 * 60)


async def run(facts: DiscFacts, kinds: tuple[Kind, ...], prov: ProviderCalls, **kw: Any) -> tuple[WorkCandidate, ...]:
    queries = kw.pop("queries", None) or build_queries(facts)
    profile = kw.pop("profile", TV if kinds == ("tv",) else MOVIE)
    return await retrieve(facts, queries, kinds, prov, profile=profile)


def by_title(found: tuple[WorkCandidate, ...]) -> dict[str, WorkCandidate]:
    return {c.title: c for c in found}


def kolchak_fake() -> AkaFake:
    fake = AkaFake()
    fake.tvmaze_search["kolchak"] = [tvmaze_show(1, "Kolchak: The Night Stalker", "1974-09-13", 51, "tt0071003", 77)]
    fake.tvdb_search["kolchak"] = [tvdb_row(77, "Kolchak The Night Stalker (1974)", "1974", "tt0071003")]
    return fake


# --- merge ------------------------------------------------------------------------------------------------------------


async def test_merge_on_imdb_id() -> None:
    found = await run(tv_disc("KOLCHAK"), ("tv",), providers(kolchak_fake()))
    assert len(found) == 1
    assert [m.provider for m in found[0].members] == ["tvmaze", "tvdb"]
    assert found[0].ids.get("imdb") == "tt0071003"
    assert (found[0].ids.get("tvmaze"), found[0].ids.get("tvdb")) == ("1", "77")


async def test_merge_keeps_all_member_titles() -> None:
    found = await run(tv_disc("KOLCHAK"), ("tv",), providers(kolchak_fake()))
    (only,) = found
    assert only.title == "Kolchak: The Night Stalker"
    assert "Kolchak The Night Stalker (1974)" in only.titles
    assert [m.title for m in only.members] == ["Kolchak: The Night Stalker", "Kolchak The Night Stalker (1974)"]
    assert only.runtimes == (51.0,)
    assert only.result.ref.provider == "tvmaze"


def kolchak_split_fake() -> AkaFake:
    """Kolchak BD disc 1 on hifi: TMDb's row has no IMDb id, TVmaze dates the show 1972, TVDB's row carries the
    IMDb id. TVmaze is searched before TVDB, and both queries find the same rows."""
    fake = AkaFake()
    for query in ("kolchak", "kolchak the night stalker"):
        fake.tmdb_search[("tv", query)] = [tmdb_tv(5084, "Kolchak: The Night Stalker", "1974-09-13")]
        fake.tvmaze_search[query] = [
            tvmaze_show(3564, "Kolchak: The Night Stalker", "1972-01-11", 60, "tt0071003", 74463)
        ]
        fake.tvdb_search[query] = [tvdb_row(74463, "Kolchak: The Night Stalker", "1974", "tt0071003")]
    return fake


async def test_rows_that_share_a_provider_id_are_one_work_whatever_their_years() -> None:
    fake = kolchak_split_fake()
    queries = [
        SearchQuery("kolchak", "volume_label", "core"),
        SearchQuery("kolchak the night stalker", "volume_label", "core"),
    ]
    found = await run(
        tv_disc("KOLCHAK"), ("tv",), providers(fake, episode_sources=["tmdb", "tvmaze", "tvdb"]), queries=queries
    )
    (only,) = found
    assert [(m.provider, m.provider_ref) for m in only.members] == [
        ("tmdb", "5084"),
        ("tvmaze", "3564"),
        ("tvdb", "series-74463"),
    ]
    assert (only.ids.get("imdb"), only.ids.get("tvmaze"), only.ids.get("tvdb")) == ("tt0071003", "3564", "74463")


def _record(provider: str, ref: str, **ids: str) -> ProviderRecord:
    return ProviderRecord("Show", 1974, "tv", ProviderRef(provider, ref), dict(ids))


def _group(**members: ProviderRecord) -> Any:
    return retrieve_module._Group("tv", {p: retrieve_module._Hit(r, 0) for p, r in members.items()})


def test_a_second_record_of_a_provider_takes_the_slot_when_the_group_names_its_id() -> None:
    group = _group(tmdb=_record("tmdb", "5084", tmdb="5084", tvdb="74463"), tvdb=_record("tvdb", "series-1", tvdb="1"))
    groups = [group]
    offered = retrieve_module._Hit(_record("tvdb", "series-74463", tvdb="74463", tmdb="5084"), 3)
    retrieve_module._add(groups, "tv", "tvdb", offered)
    assert groups == [group]
    assert group.members["tvdb"].result.ref.ref == "series-74463"


def test_the_held_record_keeps_the_slot_when_the_group_names_its_id_or_names_none() -> None:
    named = _group(tmdb=_record("tmdb", "5084", tvdb="74463"), tvdb=_record("tvdb", "series-74463", tvdb="74463"))
    retrieve_module._offer(named, "tvdb", retrieve_module._Hit(_record("tvdb", "series-2", tvdb="2"), 0))
    assert named.members["tvdb"].result.ref.ref == "series-74463"
    unnamed = _group(tmdb=_record("tmdb", "5084"), tvdb=_record("tvdb", "series-1", tvdb="1"))
    retrieve_module._offer(unnamed, "tvdb", retrieve_module._Hit(_record("tvdb", "series-2", tvdb="2"), 0))
    assert unnamed.members["tvdb"].result.ref.ref == "series-1"


def test_a_provider_without_an_id_key_names_no_id() -> None:
    assert retrieve_module._named_ids(_group(tmdb=_record("tmdb", "1", tvdb="2")), "unregistered") == set()


def test_ids_match_when_every_shared_key_agrees_and_kind_tags_agree() -> None:
    match = retrieve_module._id_match
    assert match({"tvmaze": "3564"}, {"tvmaze": "3564", "imdb": "tt1"}) is True
    assert match({"tvmaze": "1", "imdb": "tt1"}, {"tvmaze": "2", "imdb": "tt1"}) is False
    assert match({"tvdb": "1"}, {"tvdb": "2"}) is False
    assert match({"tmdb": "5", "tmdb_kind": "tv"}, {"tmdb": "5", "tmdb_kind": "movie"}) is False
    assert match({"tmdb": "5", "tmdb_kind": "tv"}, {"tmdb": "5"}) is True
    assert match({"tmdb": "5"}, {"tvdb": "5", "tmdb_kind": "tv"}) is None


async def test_a_tv_movie_whose_cross_reference_names_its_series_stays_apart() -> None:
    """The 1972 TV movie The Night Stalker: TVmaze lists it with the series' TVDB id but its own IMDb id."""
    fake = AkaFake()
    fake.tvmaze_search["night stalker"] = [
        tvmaze_show(3564, "Kolchak: The Night Stalker", "1974-09-13", 51, "tt0071003", 74463),
        tvmaze_show(9001, "The Night Stalker", "1972-01-11", 74, "tt0067490", 74463),
    ]
    queries = [SearchQuery("night stalker", "volume_label", "core")]
    found = await run(tv_disc("NIGHT_STALKER"), ("tv",), providers(fake), queries=queries)
    assert sorted((c.title, c.ids.get("imdb")) for c in found) == [
        ("Kolchak: The Night Stalker", "tt0071003"),
        ("The Night Stalker", "tt0067490"),
    ]


def test_a_shared_id_does_not_join_rows_whose_other_ids_conflict() -> None:
    group = _group(tvmaze=_record("tvmaze", "3564", tvmaze="3564", tvdb="74463"))
    assert retrieve_module._belongs(_record("tvdb", "series-99999", tvmaze="3564", tvdb="99999"), group) is False
    assert retrieve_module._belongs(_record("tvdb", "series-74463", tvmaze="3564", tvdb="74463"), group) is True


async def test_merge_on_title_and_year_within_one() -> None:
    fake = br2049_fake()
    found = await run(movie_disc(("Blade Runner 2049", "bd_title")), ("movie",), providers(fake))
    winner = by_title(found)["Blade Runner 2049"]
    assert [m.provider for m in winner.members] == ["tmdb", "omdb"]
    assert winner.year == 2017


async def test_two_films_with_one_title_stay_apart() -> None:
    fake = Fake()
    fake.tmdb_search[("movie", "dune")] = [tmdb_movie(1, "Dune", "2021-09-15"), tmdb_movie(2, "Dune", "1984-12-14")]
    found = await run(movie_disc(("DUNE", "volume_label"), minutes=None), ("movie",), providers(fake))
    assert sorted(c.year or 0 for c in found) == [1984, 2021]


async def test_the_same_entry_found_by_two_queries_is_one_candidate() -> None:
    fake = Fake()
    row = tmdb_movie(1, "Alien", "1979-05-25")
    fake.tmdb_search[("movie", "alien")] = [row]
    fake.tmdb_search[("movie", "alien covenant")] = [row, tmdb_movie(2, "Alien: Covenant", "2017-05-09")]
    facts = movie_disc(("Alien - Covenant", "bd_title"), minutes=None)
    found = await run(facts, ("movie",), providers(fake, movie_sources=["tmdb"]))
    assert sorted(c.title for c in found) == ["Alien", "Alien: Covenant"]
    assert [len(c.members) for c in found] == [1, 1]


async def test_a_film_and_a_show_with_one_title_stay_apart() -> None:
    fake = Fake()
    fake.tmdb_search[("movie", "fargo")] = [tmdb_movie(1, "Fargo", "1996-03-08")]
    fake.tmdb_search[("tv", "fargo")] = [tmdb_tv(2, "Fargo", "2014-04-15")]
    facts = movie_disc(("FARGO", "volume_label"), minutes=None)
    found = await run(facts, ("movie", "tv"), providers(fake, movie_sources=["tmdb"], episode_sources=["tmdb"]))
    assert sorted(c.kind for c in found) == ["movie", "tv"]


def _tv_pairs(tmdb_rows: list[dict[str, Any]], tvmaze_rows: list[dict[str, Any]], label: str) -> AkaFake:
    fake = AkaFake()
    fake.tmdb_search[("tv", label)] = tmdb_rows
    fake.tvmaze_search[label] = tvmaze_rows
    return fake


async def _tv_found(fake: AkaFake, label: str) -> tuple[WorkCandidate, ...]:
    prov = providers(fake, episode_sources=["tvmaze", "tmdb"])
    return await run(tv_disc(label.upper().replace(" ", "_")), ("tv",), prov)


@pytest.mark.parametrize(
    ("label", "tmdb_title", "tmdb_date", "tvmaze_title", "tvmaze_date", "members"),
    [
        ("the office", "The Office", "2005-03-24", "The Office (US)", "2005-03-24", [2]),
        ("the office", "The Office (UK)", "2001-07-09", "The Office (US)", "2005-03-24", [1, 1]),
        ("queer as folk", "Queer as Folk (US)", "2000-12-03", "Queer as Folk (UK)", "1999-02-23", [1, 1]),
        ("queer as folk", "Queer as Folk", "2000-12-03", "Queer as Folk (US)", "2000-12-03", [2]),
    ],
)
async def test_regions_merge_only_when_compatible(
    label: str, tmdb_title: str, tmdb_date: str, tvmaze_title: str, tvmaze_date: str, members: list[int]
) -> None:
    fake = _tv_pairs(
        [tmdb_tv(1, tmdb_title, tmdb_date)],
        [tvmaze_show(2, tvmaze_title, tvmaze_date, 30, "tt0386676", 3)],
        label,
    )
    found = await _tv_found(fake, label)
    assert sorted(len(c.members) for c in found) == members


async def test_a_yearless_row_takes_the_year_in_its_title() -> None:
    fake = _tv_pairs(
        [tmdb_tv(1, "Battlestar Galactica (2003)", "")],
        [tvmaze_show(2, "Battlestar Galactica", "1978-09-17", 60, "tt0076984", 3)],
        "battlestar galactica",
    )
    found = await _tv_found(fake, "battlestar galactica")
    assert sorted(len(c.members) for c in found) == [1, 1]
    assert [c.year for c in found if c.members[0].provider == "tmdb"] == [None]


@pytest.mark.parametrize(
    ("title", "old", "new"),
    [("Battlestar Galactica", "1978-09-17", "2004-10-18"), ("Doctor Who", "1963-11-23", "2005-03-26")],
)
async def test_remakes_years_apart_stay_apart(title: str, old: str, new: str) -> None:
    label = title.casefold()
    fake = _tv_pairs(
        [tmdb_tv(1, title, old), tmdb_tv(2, title, new)],
        [tvmaze_show(3, title, old, 60, "tt1", 4), tvmaze_show(5, title, new, 45, "tt2", 6)],
        label,
    )
    found = await _tv_found(fake, label)
    assert sorted((c.year, [m.provider for m in c.members]) for c in found) == [
        (int(old[:4]), ["tvmaze", "tmdb"]),
        (int(new[:4]), ["tvmaze", "tmdb"]),
    ]


async def test_a_trailing_article_merges_with_the_leading_one() -> None:
    fake = Fake()
    fake.tmdb_search[("movie", "the thing")] = [tmdb_movie(1, "The Thing", "1982-06-25")]
    fake.omdb_search[("movie", "the thing")] = [omdb_row("Thing, The", "1982", "tt0084787")]
    found = await run(movie_disc(("THE_THING", "volume_label"), minutes=None), ("movie",), providers(fake))
    assert [[m.provider for m in c.members] for c in found] == [["tmdb", "omdb"]]
    assert found[0].titles == ("Thing, The",)


# --- budgets ----------------------------------------------------------------------------------------------------------


async def test_budget_list_calls_capped_at_12() -> None:
    fake = Fake()
    prov = providers(fake)
    queries = tuple(SearchQuery(f"title {n}", "volume_label", "core") for n in "abcdefghij")
    await run(movie_disc(("X", "volume_label")), ("movie",), prov, queries=queries)
    assert len(fake.requests) == 12
    assert len(prov.attempts) == 12
    assert {a.capability for a in prov.attempts} == {"search_candidates"}


async def test_list_calls_run_in_parallel() -> None:
    fake = Fake()
    fake.delay = 0.02
    queries = tuple(SearchQuery(f"title {n}", "volume_label", "core") for n in "abcd")
    await run(movie_disc(("X", "volume_label")), ("movie",), providers(fake, movie_sources=["tmdb"]), queries=queries)
    assert fake.peak[TMDB] > 1


async def test_detail_call_fills_the_runtime_of_a_promising_candidate_only() -> None:
    fake = br2049_fake()
    found = await run(movie_disc(("Blade Runner 2049", "bd_title")), ("movie",), providers(fake))
    titles = by_title(found)
    assert titles["Blade Runner 2049"].runtimes == (164.0,)
    assert titles["Blade Runner 2049"].ids.get("imdb") == "tt1856101"
    assert titles["Blade Runner"].runtimes == ()
    assert [r.url.path for r in fake.calls(TMDB)] == ["/3/search/movie", "/3/movie/335984"]


async def test_no_detail_call_without_runtime_evidence() -> None:
    fake = br2049_fake()
    await run(movie_disc(("Blade Runner 2049", "bd_title"), minutes=None), ("movie",), providers(fake))
    assert [r.url.path for r in fake.calls(TMDB)] == ["/3/search/movie"]


async def test_detail_calls_capped_at_three() -> None:
    fake = Fake()
    rows = [tmdb_movie(n, "Heat", f"{1990 + n}-01-01") for n in range(1, 6)]
    fake.tmdb_search[("movie", "heat")] = rows
    for n in range(1, 6):
        fake.tmdb_detail[("movie", n)] = {**rows[n - 1], "runtime": 170, "external_ids": {"imdb_id": f"tt{n}"}}
    await run(movie_disc(("HEAT", "volume_label")), ("movie",), providers(fake, movie_sources=["tmdb"]))
    assert len([r for r in fake.calls(TMDB) if r.url.path.startswith("/3/movie/")]) == 3


async def test_details_merge_with_another_provider_by_imdb_id() -> None:
    fake = Fake()
    fake.tmdb_search[("movie", "le fabuleux destin")] = [tmdb_movie(194, "Le Fabuleux Destin", "2001-04-25")]
    fake.tmdb_detail[("movie", 194)] = {
        **tmdb_movie(194, "Le Fabuleux Destin", "2001-04-25"),
        "runtime": 122,
        "external_ids": {"imdb_id": "tt0211915"},
    }
    fake.omdb_search[("movie", "le fabuleux destin")] = [omdb_row("Amélie", "2001", "tt0211915")]
    facts = movie_disc(("LE_FABULEUX_DESTIN", "volume_label"), minutes=122)
    found = await run(facts, ("movie",), providers(fake), profile=MOVIE)
    (merged,) = found
    assert [m.provider for m in merged.members] == ["tmdb", "omdb"]
    assert merged.runtimes == (122.0,)
    assert merged.titles == ("Amélie",)


async def test_tvmaze_akas_top_three_only() -> None:
    fake = AkaFake()
    shows = [
        tvmaze_show(1, "Kolchak", "1974-09-13", 51, "tt1", 11),
        tvmaze_show(2, "Kolchak Files", "1990-01-01", 50, "tt2", 12),
        tvmaze_show(3, "The Kolchak Papers", "1991-01-01", 50, "tt3", 13),
        tvmaze_show(4, "Night Gallery", "1970-01-01", 50, "tt4", 14),
        tvmaze_show(5, "Unrelated Show", "1980-01-01", 50, "tt5", 15),
    ]
    fake.tvmaze_search["kolchak"] = shows
    fake.tvmaze_akas[1] = ["Kolchak: The Night Stalker", "Kolchak"]
    found = await run(tv_disc("KOLCHAK"), ("tv",), providers(fake, episode_sources=["tvmaze"]))
    assert sorted(fake.aka_ids()) == [1, 2, 3]
    assert by_title(found)["Kolchak"].titles == ("Kolchak: The Night Stalker",)


async def test_no_akas_for_tv_candidates_without_a_tvmaze_member() -> None:
    fake = AkaFake()
    fake.tvdb_search["kolchak"] = [tvdb_row(77, "Kolchak", "1974", "tt0071003")]
    await run(tv_disc("KOLCHAK"), ("tv",), providers(fake))
    assert fake.aka_ids() == []


# --- year retry -------------------------------------------------------------------------------------------------------


def _year_fake() -> Fake:
    fake = Fake()
    fake.tmdb_search[("movie", "the thing")] = [tmdb_movie(1, "The Thing", "2011-10-12")]
    fake.tmdb_search[("movie", "the thing|1982")] = [tmdb_movie(2, "The Thing", "1982-06-25")]
    return fake


async def test_a_trusted_year_no_result_carries_triggers_one_filtered_tmdb_retry() -> None:
    fake = _year_fake()
    facts = movie_disc(("The_Thing_(1982).iso", "iso_name"), minutes=None)
    found = await run(facts, ("movie",), providers(fake, movie_sources=["tmdb"]))
    assert sorted(c.year or 0 for c in found) == [1982, 2011]
    assert [r.url.params.get("year") for r in fake.calls(TMDB)] == [None, "1982"]


async def test_the_year_retry_searches_the_query_without_the_year() -> None:
    fake = _year_fake()
    facts = movie_disc(("The_Thing_1982_(1982).iso", "iso_name"), minutes=None)
    await run(facts, ("movie",), providers(fake, movie_sources=["tmdb"]))
    retry = [r.url.params for r in fake.calls(TMDB) if r.url.params.get("year")]
    assert [(p["query"], p["year"]) for p in retry] == [("the thing", "1982")]


async def test_no_year_retry_when_a_result_has_the_year_or_the_year_is_weak() -> None:
    fake = _year_fake()
    await run(movie_disc(("The_Thing_(2011).iso", "iso_name"), minutes=None), ("movie",), providers(fake))
    await run(movie_disc(("THE_THING_1982", "volume_label"), minutes=None), ("movie",), providers(fake))
    assert all(r.url.params.get("year") is None for r in fake.calls(TMDB))


async def test_no_year_retry_for_tv_or_without_tmdb() -> None:
    fake = _year_fake()
    facts = movie_disc(("The_Thing_(1982).iso", "iso_name"), minutes=None)
    await run(facts, ("tv",), providers(fake), profile=TV)
    await run(facts, ("movie",), providers(fake, movie_sources=["omdb"]))
    assert all(r.url.params.get("year") is None for r in fake.calls(TMDB))


async def test_no_year_retry_without_queries() -> None:
    fake = _year_fake()
    facts = movie_disc(("The_Thing_(1982).iso", "iso_name"), minutes=None)
    await retrieve(facts, (), ("movie",), providers(fake), profile=MOVIE)
    assert fake.requests == []


# --- cache ------------------------------------------------------------------------------------------------------------


async def test_a_second_identify_of_the_same_disc_makes_no_provider_call() -> None:
    fake = br2049_fake()
    facts = movie_disc(("Blade Runner 2049", "bd_title"))
    first = await run(facts, ("movie",), providers(fake))
    calls = len(fake.requests)
    again = providers(fake)
    second = await run(facts, ("movie",), again)
    assert len(fake.requests) == calls
    assert [c.title for c in second] == [c.title for c in first]
    assert {a.ms for a in again.attempts} == {0}
    assert {a.status for a in again.attempts} == {"ok"}


async def test_the_cache_keys_on_folded_query_text() -> None:
    fake = br2049_fake()
    facts = movie_disc(("Blade Runner 2049", "bd_title"))
    await run(facts, ("movie",), providers(fake))
    calls = len(fake.requests)
    queries = (SearchQuery("BLADE RUNNER 2049", "volume_label", "core"),)
    await run(facts, ("movie",), providers(fake), queries=queries)
    assert len(fake.requests) == calls


async def test_errors_are_never_cached() -> None:
    fake = br2049_fake()
    fake.fail[TMDB] = 500
    facts = movie_disc(("Blade Runner 2049", "bd_title"))
    await run(facts, ("movie",), providers(fake, movie_sources=["tmdb"]))
    del fake.fail[TMDB]
    found = await run(facts, ("movie",), providers(fake, movie_sources=["tmdb"]))
    assert "Blade Runner 2049" in by_title(found)


async def test_a_cached_result_is_a_copy() -> None:
    fake = br2049_fake()
    facts = movie_disc(("Blade Runner 2049", "bd_title"))
    first = await run(facts, ("movie",), providers(fake))
    first[0].result.title = "edited"
    second = await run(facts, ("movie",), providers(fake))
    assert "edited" not in {c.result.title for c in second}


def test_clear_cache_empties_the_module_cache() -> None:
    retrieve_module._CACHE.put(("x",), [])
    clear_cache()
    assert retrieve_module._CACHE.get(("x",)) is None


# --- provider failures ------------------------------------------------------------------------------------------------


async def test_provider_error_recorded_not_raised() -> None:
    fake = kolchak_fake()
    fake.fail[TMDB] = 500
    prov = providers(fake, episode_sources=["tmdb", "tvmaze"])
    found = await run(tv_disc("KOLCHAK"), ("tv",), prov)
    assert [c.title for c in found] == ["Kolchak: The Night Stalker"]
    tmdb = [a for a in prov.attempts if a.provider == "tmdb"]
    assert [(a.status, a.query) for a in tmdb] == [("error", "kolchak")]
    assert tmdb[0].error


async def test_a_provider_timeout_is_recorded() -> None:
    fake = kolchak_fake()
    fake.fail[TVMAZE] = "timeout"
    prov = providers(fake)
    found = await run(tv_disc("KOLCHAK"), ("tv",), prov)
    assert [c.title for c in found] == ["Kolchak The Night Stalker (1974)"]
    assert ("tvmaze", "timeout") in {(a.provider, a.status) for a in prov.attempts}


async def test_an_empty_answer_is_a_miss() -> None:
    prov = providers(Fake(), movie_sources=["omdb"])
    assert await run(movie_disc(("NOTHING_HERE", "volume_label")), ("movie",), prov) == ()
    assert [(a.provider, a.status, a.count) for a in prov.attempts] == [("omdb", "miss", 0)]


# --- providers --------------------------------------------------------------------------------------------------------


class _Scripted:
    """A movie source whose search does what the test says."""

    id = "tmdb"
    media_types = frozenset({"movie"})

    def __init__(self, outcome: Any) -> None:
        self.outcome = outcome

    def configured(self, cfg: Config | None) -> str | None:
        return None

    async def search_candidates(self, cfg: Config, kind: str, title: str, limit: int = 10, **_: Any) -> Any:
        if isinstance(self.outcome, BaseException):
            raise self.outcome
        if self.outcome == "slow":
            await asyncio.sleep(1)
        return self.outcome

    async def details(self, cfg: Config, kind: str, provider_id: str) -> ProviderRecord:
        return ProviderRecord(title="X", year=None, kind="movie", ids={"imdb": "tt1"})


def scripted(outcome: Any, **kw: Any) -> ProviderCalls:
    return ProviderCalls(cfg(movie_sources=["tmdb"]), {"tmdb": _Scripted(outcome)}, **kw)  # type: ignore[dict-item]


@pytest.mark.parametrize(
    ("outcome", "status"),
    [
        (LookupMiss("none"), "miss"),
        (LookupTimeout("slow"), "timeout"),
        (TimeoutError(), "timeout"),
        (LookupError("bad"), "error"),
        (httpx.ConnectError("down"), "error"),
        (httpx.ReadTimeout("slow"), "timeout"),
    ],
)
async def test_call_records_a_provider_failure_and_returns_none(outcome: BaseException, status: str) -> None:
    prov = scripted(outcome)
    assert await prov.call("tmdb", "search_candidates", "movie", "x", query_text="x") is None
    (attempt,) = prov.attempts
    assert (attempt.provider, attempt.capability, attempt.query, attempt.status) == (
        "tmdb",
        "search_candidates",
        "x",
        status,
    )
    assert attempt.count == 0


async def test_call_cuts_a_slow_provider_at_its_timeout() -> None:
    prov = scripted("slow", timeout=0.01, slack=0.0)
    assert await prov.call("tmdb", "search_candidates", "movie", "x") is None
    assert prov.attempts[0].status == "timeout"


async def test_call_lets_cancellation_through() -> None:
    with pytest.raises(asyncio.CancelledError):
        await scripted(asyncio.CancelledError()).call("tmdb", "search_candidates", "movie", "x")


async def test_call_raises_programming_errors() -> None:
    with pytest.raises(TypeError):
        await scripted(TypeError("bug")).call("tmdb", "search_candidates", "movie", "x")


async def test_call_counts_a_single_record_as_one() -> None:
    prov = scripted([])
    found = await prov.call("tmdb", "details", "movie", "1", query_text="1")
    assert found is not None
    assert (prov.attempts[0].status, prov.attempts[0].count) == ("ok", 1)


async def test_call_rejects_an_unknown_provider_or_capability() -> None:
    prov = scripted([])
    with pytest.raises(ValueError, match="tvdb"):
        await prov.call("tvdb", "search_candidates")
    with pytest.raises(ValueError, match="akas"):
        await prov.call("tmdb", "akas", "1")


def test_for_config_keeps_configured_sources_in_setting_order() -> None:
    prov = ProviderCalls.for_config(
        cfg(provider_settings={"omdb": {"api_key": None}}, movie_sources=["omdb", "tmdb"]), fake_sources(Fake())
    )
    assert prov.ordered("movie") == ("tmdb",)
    assert prov.supports("tmdb", "search_candidates")
    assert not prov.supports("omdb", "search_candidates")
    assert not prov.supports("tmdb", "akas")
    assert prov.ordered("music") == ("musicbrainz",)


async def test_a_source_without_a_key_is_not_called() -> None:
    fake = br2049_fake()
    await run(
        movie_disc(("Blade Runner 2049", "bd_title")),
        ("movie",),
        providers(fake, provider_settings={"omdb": {"api_key": None}}),
    )
    assert fake.calls(OMDB) == []


async def test_call_records_a_none_answer_as_a_miss() -> None:
    prov = scripted(None)
    assert await prov.call("tmdb", "search_candidates", "movie", "x") is None
    assert (prov.attempts[0].status, prov.attempts[0].count, prov.attempts[0].error) == ("miss", 0, None)
