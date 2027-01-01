"""Work strategies: each one alone, over in-process provider fakes."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from arm_common.schemas.identify import ReportTocCandidate

from arm_backend.identify.facts.model import DiscFacts
from arm_backend.identify.profiles import PROFILES
from arm_backend.identify.work.retrieve import clear_cache
from arm_backend.identify.work.strategies import STRATEGIES
from arm_backend.identify.work.strategies.fingerprint import FingerprintStrategy
from arm_backend.identify.work.strategies.music import MusicDiscIdStrategy, MusicTrackLayoutStrategy
from arm_backend.identify.work.strategies.thediscdb import DiscMapStrategy
from arm_backend.identify.work.strategies.weighted_search import WeightedSearchStrategy
from arm_backend.external_http import ServicePolicy
from arm_backend.identify.place.model import JobPlacement
from arm_backend.metadata.base import ProviderRef
from arm_common.schemas.music_extension import MusicExtension
from arm_backend.metadata.providers import registry
from arm_backend.metadata.providers.registry import DiscMapSource, ProviderSpec
from arm_backend.metadata.providers.thediscdb.snapshot import DiscMapMatch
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


@pytest.fixture(autouse=True)
def _fresh_cache() -> Iterator[None]:
    clear_cache()
    yield
    clear_cache()


def _entry(match: DiscMapMatch | None) -> DiscMapStrategy:
    return DiscMapStrategy(lookup=lambda _facts: match)


# --- registry -----------------------------------------------------------------------------------------------------


def test_only_the_weighted_search_plans_queries() -> None:
    facts = video_disc("THE_MATRIX")
    planned = {sid: s.planned_queries(facts) for sid, s in STRATEGIES.items()}
    assert [q.text for q in planned.pop("weighted_search")] == ["the matrix"]
    assert set(planned.values()) == {()}


def test_every_profile_strategy_is_registered() -> None:
    named = {sid for p in PROFILES.values() for sid in p.strategies}
    assert named == set(STRATEGIES)
    assert all(STRATEGIES[sid].id == sid for sid in named)


@pytest.fixture
def fake_disc_map() -> Iterator[None]:
    """A provider of its own whose disc map names every disc `Fake Release` (1990)."""
    spec = ProviderSpec(
        id="fakemap",
        label="Fake map",
        service="fakemap",
        http_policy=ServicePolicy(min_interval_s=0.0),
        disc_map=DiscMapSource(
            fingerprint=lambda facts: "fp",
            lookup=lambda facts: "entry",
            imdb_id=lambda entry: None,
            kind=lambda entry: "movie",
            record=lambda entry: result("Fake Release", year=1990, ref=ProviderRef(provider="fakemap")),
            placements=lambda entry, facts: ({}, JobPlacement(), {}),
        ),
    )
    registry.register(spec)
    yield
    registry.unregister(spec.id)


async def test_thediscdb_reads_each_enabled_disc_maps_own_lookup_by_default(fake_disc_map: None) -> None:
    found = await DiscMapStrategy().run(video_disc(), providers(provider_settings={"thediscdb": {"enabled": False}}))
    assert [(c.title, c.year, c.result.ref.provider) for c in found.candidates] == [("Fake Release", 1990, "fakemap")]


async def test_thediscdb_finds_nothing_when_no_disc_map_names_the_disc() -> None:
    found = await _entry(None).run(video_disc(), providers())
    assert found.candidates == () and not found.exact


# --- thediscdb ----------------------------------------------------------------------------------------------------


async def test_thediscdb_release_name_is_the_work_when_refetch_misses() -> None:
    calls: list[tuple[object, ...]] = []
    tmdb = FakeSource("tmdb", {"movie", "tv"}, lookup_imdb=returning(None, calls))
    prov = providers(tmdb)
    found = await _entry(snapshot_entry()).run(video_disc(), prov)
    assert found.exact
    assert calls == [("tt0133093",)]
    (cand,) = found.candidates
    assert (cand.title, cand.year, cand.kind) == ("The Matrix", 1999, "movie")
    assert (
        cand.ids.get("imdb") == "tt0133093" and cand.ids.get("tmdb") == "603" and cand.ids.get("tmdb_kind") == "movie"
    )
    assert cand.result.ref.provider == "thediscdb"
    assert cand.result.ref.raw == {"thediscdb_release": "the-matrix-1999-blu-ray"}
    assert [(a.provider, a.capability, a.status) for a in found.attempts] == [("tmdb", "lookup_imdb", "miss")]


async def test_thediscdb_release_name_is_the_work_without_a_keyed_provider() -> None:
    found = await _entry(snapshot_entry(kind="series", tmdb=None)).run(video_disc(), providers())
    assert found.exact and found.attempts == ()
    (cand,) = found.candidates
    assert cand.kind == "tv"
    assert cand.ids.get("tmdb") is None and cand.ids.get("tmdb_kind") is None


async def test_thediscdb_entry_without_an_imdb_id_names_the_work_with_no_call() -> None:
    calls: list[tuple[object, ...]] = []
    tmdb = FakeSource("tmdb", {"movie", "tv"}, lookup_imdb=returning(None, calls))
    found = await _entry(snapshot_entry(imdb=None)).run(video_disc(), providers(tmdb))
    assert found.exact and calls == []
    assert found.candidates[0].ids.get("imdb") is None


async def test_thediscdb_refetches_the_work_by_imdb_id() -> None:
    hit = result("The Matrix", year=1999, ids=ids(tmdb="603"), ref=ProviderRef(ref="603"))
    tmdb = FakeSource("tmdb", {"movie", "tv"}, lookup_imdb=returning(hit))
    found = await _entry(snapshot_entry()).run(video_disc(), providers(tmdb))
    (cand,) = found.candidates
    assert found.exact
    assert cand.result.ref.provider == "tmdb"
    # The id it was found by is kept on the record.
    assert cand.ids.get("imdb") == "tt0133093" and cand.ids.get("tmdb") == "603"
    assert [(m.provider, m.provider_ref) for m in cand.members] == [("tmdb", "603")]


async def test_thediscdb_miss_or_untitled_entry_finds_nothing() -> None:
    untitled = snapshot_entry()
    untitled.metadata, untitled.title_slug = {}, ""
    for match in (None, untitled):
        found = await _entry(match).run(video_disc(), providers())
        assert not found.exact and found.candidates == ()


def test_thediscdb_skipped_when_disabled() -> None:
    strategy = _entry(snapshot_entry())
    assert strategy.applies_to(video_disc(), cfg(provider_settings={"thediscdb": {"enabled": False}})) == "disabled"
    assert strategy.applies_to(video_disc(), cfg()) is None


# --- fingerprint --------------------------------------------------------------------------------------------------


def _arm_server(answer: object, calls: list[tuple[object, ...]] | None = None) -> FakeSource:
    return FakeSource("arm_server", set(), lookup_fingerprint=returning(answer, calls))


def test_fingerprint_applies_only_to_a_crc64_disc_with_the_service_on() -> None:
    strategy = FingerprintStrategy()
    assert strategy.applies_to(video_disc(crc64="abc"), cfg()) is None
    assert strategy.applies_to(video_disc(), cfg()) == "no fingerprint"
    assert (
        strategy.applies_to(video_disc(crc64="abc"), cfg(provider_settings={"arm_server": {"enabled": False}}))
        == "disabled"
    )


def test_providers_hold_the_fingerprint_sources_unless_switched_off() -> None:
    assert providers(_arm_server(None)).fingerprinters("crc64") == ("arm_server",)
    assert providers(_arm_server(None)).fingerprinters("md5") == ()
    assert (
        providers(_arm_server(None), provider_settings={"arm_server": {"enabled": False}}).fingerprinters("crc64") == ()
    )


async def test_fingerprint_hit_is_exact() -> None:
    calls: list[tuple[object, ...]] = []
    hit = result("The Matrix", year=1999, ids=ids(imdb="tt0133093"))
    found = await FingerprintStrategy().run(video_disc(crc64="abc"), providers(_arm_server(hit, calls)))
    assert found.exact and calls == [("crc64", "abc")]
    (cand,) = found.candidates
    assert cand.result.ref.provider == "arm_server" and cand.ids == ids(imdb="tt0133093")
    assert [a.capability for a in found.attempts] == ["lookup_fingerprint"]


async def test_fingerprint_miss_finds_nothing() -> None:
    found = await FingerprintStrategy().run(video_disc(crc64="abc"), providers(_arm_server(None)))
    assert not found.exact and found.candidates == ()
    assert [a.status for a in found.attempts] == ["miss"]


def test_fingerprint_ignores_algorithms_no_provider_looks_up() -> None:
    strategy = FingerprintStrategy()
    assert (
        strategy.applies_to(video_disc(md5="abc"), cfg()) == "no fingerprint for any provider's algorithm (have: md5)"
    )
    assert strategy.applies_to(video_disc(crc64=""), cfg()) == "no fingerprint"
    assert strategy.applies_to(video_disc(md5="x", crc64="abc"), cfg()) is None


def test_fingerprint_skip_names_the_fingerprints_the_disc_has() -> None:
    disc = video_disc(thediscdb="ABC", matrix256="def")
    assert (
        FingerprintStrategy().applies_to(disc, cfg())
        == "no fingerprint for any provider's algorithm (have: matrix256, thediscdb)"
    )


async def test_fingerprint_tries_each_fingerprint_until_one_hits() -> None:
    calls: list[tuple[object, ...]] = []
    hit = result("The Matrix", year=1999)
    found = await FingerprintStrategy().run(video_disc(md5="x", crc64="abc"), providers(_arm_server(hit, calls)))
    assert found.exact and calls == [("crc64", "abc")]


# --- weighted search ----------------------------------------------------------------------------------------------


def test_weighted_search_needs_a_searchable_title() -> None:
    assert WeightedSearchStrategy().applies_to(video_disc("DVD_VIDEO"), cfg()) == "no searchable title"
    assert WeightedSearchStrategy().applies_to(video_disc("THE_MATRIX"), cfg()) is None


async def test_weighted_search_searches_the_kinds_of_every_video_profile() -> None:
    rows = {
        "movie": [result("Foo", year=2001, ref=ProviderRef(ref="1"))],
        "tv": [result("Foo", "tv", 2005, ref=ProviderRef(ref="2"))],
    }
    tmdb = FakeSource("tmdb", {"movie", "tv"}, search_candidates=searching(rows))
    found = await WeightedSearchStrategy().run(video_disc("FOO", p_tv=0.5), providers(tmdb))
    assert not found.exact
    assert sorted(c.kind for c in found.candidates) == ["movie", "tv"]
    assert [q.text for q in found.queries] == ["foo"]
    assert {a.capability for a in found.attempts} == {"search_candidates"}


async def test_weighted_search_of_a_movie_disc_searches_movies_only() -> None:
    rows = {"movie": [result("Foo", year=2001)], "tv": [result("Foo", "tv", 2005)]}
    tmdb = FakeSource("tmdb", {"movie", "tv"}, search_candidates=searching(rows))
    found = await WeightedSearchStrategy().run(video_disc("FOO", p_tv=0.1), providers(tmdb))
    assert [c.kind for c in found.candidates] == ["movie"]


# --- music --------------------------------------------------------------------------------------------------------


def _musicbrainz(answer: object, calls: list[tuple[object, ...]] | None = None) -> FakeSource:
    """MusicBrainz answering `answer` to both the disc-id and the TOC lookup."""
    return FakeSource(
        "musicbrainz", {"music"}, lookup_disc_id=returning(answer, calls), lookup_toc=returning(answer, calls)
    )


@pytest.mark.parametrize(
    ("facts", "disc_id_reason", "layout_reason"),
    [
        (cd(), None, None),
        (cd(toc=None), None, "no toc"),
        (cd(disc_id=None), "no disc id", "no disc id"),
    ],
)
def test_music_strategies_need_their_ids(facts: DiscFacts, disc_id_reason: str, layout_reason: str) -> None:
    assert MusicDiscIdStrategy().applies_to(facts, cfg()) == disc_id_reason
    assert MusicTrackLayoutStrategy().applies_to(facts, cfg()) == layout_reason


async def test_music_disc_id_exact_keeps_the_disc_number() -> None:
    calls: list[tuple[object, ...]] = []
    hit = result("Abbey Road", "music", 1969, extension=MusicExtension(kind="music", disc_number=2))
    found = await MusicDiscIdStrategy().run(cd(), providers(_musicbrainz(hit, calls)))
    assert found.exact and calls == [("mb-disc",)]
    assert found.candidates[0].result.extension.disc_number == 2
    assert found.candidates[0].result.ref.provider == "musicbrainz"


async def test_music_track_layout_one_release_is_exact() -> None:
    calls: list[tuple[object, ...]] = []
    hit = result("Abbey Road", "music", 1969)
    found = await MusicTrackLayoutStrategy().run(cd(), providers(_musicbrainz(hit, calls)))
    assert found.exact and len(found.candidates) == 1
    # The TOC alone: the disc id was already asked by `music_disc_id`.
    assert calls == [("1 3 1000 150 400 700",)]


async def test_music_track_layout_several_releases_are_candidates_in_toc_order() -> None:
    tocs = [
        ReportTocCandidate(id="r1", title="Abbey Road", date="1969-09-26", artist="The Beatles"),
        ReportTocCandidate(id="r2", title="Abbey Road (Remaster)", date="2009", artist="The Beatles"),
        ReportTocCandidate(id="r3", title=None, date=None),
    ]
    hit = result(
        "Abbey Road",
        "music",
        1969,
        ref=ProviderRef(ref="r1"),
        extension=MusicExtension(kind="music", toc_candidates=tocs),
    )
    found = await MusicTrackLayoutStrategy().run(cd(), providers(_musicbrainz(hit)))
    assert not found.exact
    assert [c.title for c in found.candidates] == ["Abbey Road", "Abbey Road (Remaster)", ""]
    assert [c.year for c in found.candidates] == [1969, 2009, None]
    # The top release keeps its full record, with every release the layout fits.
    assert found.candidates[0].result.extension.toc_candidates == tocs
    second = found.candidates[1]
    assert second.ids.get("musicbrainz_release") == "r2" and second.result.ref.provider == "musicbrainz"
    assert second.result.ref.ref == "r2" and second.kind == "music"


async def test_music_miss_finds_nothing() -> None:
    for strategy in (MusicDiscIdStrategy(), MusicTrackLayoutStrategy()):
        found = await strategy.run(cd(), providers(_musicbrainz(None)))
        assert not found.exact and found.candidates == ()


async def test_a_provider_without_the_capability_is_passed_over() -> None:
    found = await MusicDiscIdStrategy().run(cd(), providers(FakeSource("musicbrainz", {"music"})))
    assert found.candidates == () and found.attempts == ()
