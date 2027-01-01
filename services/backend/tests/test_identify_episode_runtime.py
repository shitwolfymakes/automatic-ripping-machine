"""The episode_runtime placement: match a TV disc's titles against provider episode lists."""

from __future__ import annotations

import asyncio
import dataclasses
from typing import Any

import pytest

from arm_common import Config
from arm_common.enums import MediaType, TrackRole

from arm_backend.external_http import LookupError, LookupMiss
from arm_backend.identify.facts.model import DiscFacts
from arm_backend.identify.place import episode_runtime
from arm_backend.identify.place.episode_runtime import (
    EpisodeRuntimePlacer,
    SeasonFit,
    hold_reasons,
    order_titles,
    season_scan_order,
)
from arm_backend.identify.place.model import PlacementContext, PlacementResult
from arm_backend.identify.profiles import EPISODE_HOLDS, IdentifyProfileId
from arm_backend.identify.resolve.claims import REQUEST_KEYS
from arm_backend.identify.work.model import (
    ScoredCandidate,
    WorkCandidate,
    WorkMatchKind,
    WorkVerdict,
)
from arm_backend.identity.episodes.continuity import SiblingDisc
from arm_backend.identity.episodes.model import Episode, MatchResult, TitleIn, TitleMatch
from arm_backend.metadata.base import ProviderRecord
from arm_backend.metadata.providers import registry
from arm_backend.metadata.providers.registry import ProviderSpec
from tests._episode_fakes import (
    DISC,
    DISTINCT,
    REALISTIC,
    SHOW_IDS,
    FakeProvider,
    episode_ctx,
    episode_facts,
    keyed,
    make_season,
    track_view,
    track_views,
)


def _run(ctx: PlacementContext, facts: DiscFacts | None = None) -> tuple[PlacementResult, ...]:
    return asyncio.run(EpisodeRuntimePlacer().run(facts or episode_facts(), None, ctx))


def _one(ctx: PlacementContext, facts: DiscFacts | None = None) -> PlacementResult:
    [result] = _run(ctx, facts)
    return result


def _episodes(result: PlacementResult) -> dict[str, int | None]:
    return {ref: p.episode for ref, p in result.tracks.items()}


# ---------------------------------------------------------------------------
# Title order: m2ts clip number, else MakeMKV index
# ---------------------------------------------------------------------------


def test_kolchak_m2ts_order_fixes_off_by_one() -> None:
    """MakeMKV lists the disc's first episode last; the clip numbers give play order."""
    tracks = (
        track_view(0, 2880, clip=2),
        track_view(1, 1800, clip=3),
        track_view(2, 2220, clip=4),
        track_view(3, 1500, clip=1),
    )
    provider = FakeProvider(seasons={1: make_season(1, DISTINCT)})

    result = _one(episode_ctx(tracks, [provider]))

    assert result.status == "ok"
    assert _episodes(result) == {"3": 3, "0": 4, "1": 5, "2": 6}
    assert result.evidence["order"] == "clip"
    assert [t.ref for t in order_titles(tracks)] == ["3", "0", "1", "2"]


def test_index_order_when_clip_missing() -> None:
    tracks = (track_view(1, 2880), track_view(0, 1500))

    assert [t.ref for t in order_titles(tracks)] == ["0", "1"]
    provider = FakeProvider(seasons={1: make_season(1, DISTINCT)})
    assert _one(episode_ctx(tracks, [provider])).evidence["order"] == "index"


def test_mixed_clip_presence_falls_back_to_index() -> None:
    tracks = (track_view(0, 1500, clip=9), track_view(1, 2880), track_view(2, 1800, clip=1))

    assert [t.ref for t in order_titles(tracks)] == ["0", "1", "2"]
    provider = FakeProvider(seasons={1: make_season(1, DISTINCT)})
    assert _one(episode_ctx(tracks, [provider])).evidence["order"] == "index"


def test_ineligible_tracks_do_not_decide_the_order() -> None:
    """An excluded track without a clip number does not force index order."""
    tracks = (track_view(0, 2880, clip=2), track_view(1, 1500, clip=1), track_view(2, 600, excluded=True))

    assert [t.ref for t in order_titles(tracks)] == ["1", "0"]


def test_eligibility_rules() -> None:
    tracks = (
        *track_views(DISC),
        track_view(5, 5400, role=TrackRole.MAIN),
        track_view(6, 1980, role=TrackRole.EPISODE),
        track_view(7, 1980, role=TrackRole.EXTRA),
        track_view(8, None),
        track_view(9, 2400, excluded=True),
        track_view(10, 2400, role=TrackRole.EPISODE, placed=True),
    )

    assert order_titles(tracks) == [TitleIn(r, s) for r, s in zip("01236", [*DISC, 1980], strict=True)]


# ---------------------------------------------------------------------------
# A confident match
# ---------------------------------------------------------------------------


def test_applies_a_confident_match() -> None:
    provider = FakeProvider(seasons={1: make_season(1, DISTINCT)})

    result = _one(episode_ctx(providers=[provider]))

    assert result.method == "episode_runtime"
    assert result.source == "placement:episode_runtime:tmdb"
    assert result.round == "scan"
    assert result.status == "ok"
    assert result.hold_reasons == ()
    assert {ref: (p.role, p.season, p.episode, p.episode_name) for ref, p in result.tracks.items()} == {
        "0": (TrackRole.EPISODE, 1, 3, "Name 3"),
        "1": (TrackRole.EPISODE, 1, 4, "Name 4"),
        "2": (TrackRole.EPISODE, 1, 5, "Name 5"),
        "3": (TrackRole.EPISODE, 1, 6, "Name 6"),
    }
    assert result.job.season is None  # the season came from the job, not a scan
    assert result.evidence == {
        "order": "index",
        "season_scanned": False,
        "tolerance": 300,
        "show_id": "100",
        "season": 1,
        "disc_number": None,
        "coverage": 1.0,
        "cost": result.evidence["cost"],
        "nominal_runtimes": False,
        "ambiguous": False,
        "sibling_conflict": False,
        "play_all": [],
        "skipped": [],
    }
    assert isinstance(result.evidence["cost"], float)
    assert result.alternatives == ()


def test_unnamed_episode_gets_placeholder_name() -> None:
    provider = FakeProvider(seasons={1: make_season(1, DISTINCT, names={3: None})})

    result = _one(episode_ctx(providers=[provider]))

    assert result.tracks["0"].episode_name == "Episode 3"
    assert result.tracks["1"].episode_name == "Name 4"


def test_extra_and_play_all_titles_get_role_extra() -> None:
    # 300 s trailer between episodes; the last title is a play-all of E3-E6.
    provider = FakeProvider(seasons={1: make_season(1, DISTINCT)})

    result = _one(episode_ctx([1500, 300, 2880, 1800, 2220, 8400], [provider]))

    assert result.tracks["1"] == episode_runtime.TrackPlacement(role=TrackRole.EXTRA)
    assert result.tracks["5"].role == TrackRole.EXTRA
    assert result.evidence["skipped"] == ["1"]
    assert result.evidence["play_all"] == ["5"]
    assert [result.tracks[r].episode for r in "0234"] == [3, 4, 5, 6]


def test_anchor_counts_only_eligible_titles(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[int] = []
    real = episode_runtime.start_anchor

    def spy(*args: Any, **kwargs: Any) -> Any:
        seen.append(kwargs["n_titles"])
        return real(*args, **kwargs)

    monkeypatch.setattr(episode_runtime, "start_anchor", spy)
    tracks = (*track_views(DISC), track_view(10, 1500, excluded=True), track_view(11, 2880, excluded=True))
    provider = FakeProvider(seasons={1: make_season(1, DISTINCT)})

    result = _one(episode_ctx(tracks, [provider], disc_number=2, disc_total=4))

    assert seen == [4]
    assert result.evidence["disc_number"] == 2
    assert [result.tracks[r].episode for r in "0123"] == [3, 4, 5, 6]


def test_margin_stored() -> None:
    provider = FakeProvider(seasons={1: make_season(1, DISTINCT)})

    result = _one(episode_ctx(providers=[provider]))

    assert result.margin is not None
    assert result.margin > 1.3


def test_margin_none_without_an_alternative() -> None:
    provider = FakeProvider(seasons={1: make_season(1, [1500])})

    result = _one(episode_ctx([1500], [provider]))

    assert result.margin is None


def test_rerun_re_places_a_title_this_method_set_to_extra() -> None:
    """A role this method set on an earlier run stays open; another source's role does not."""
    mine = track_view(1, 2880, role=TrackRole.EXTRA, role_source="placement:episode_runtime:tmdb")
    theirs = track_view(1, 2880, role=TrackRole.EXTRA, role_source="placement:disc_map")
    provider = FakeProvider(seasons={1: make_season(1, DISTINCT)})

    rerun = _one(episode_ctx((track_view(0, 1500), mine, track_view(2, 1800), track_view(3, 2220)), [provider]))

    assert _episodes(rerun) == {"0": 3, "1": 4, "2": 5, "3": 6}
    assert [t.ref for t in order_titles((track_view(0, 1500), theirs))] == ["0"]


def test_tolerance_override_wins_over_config() -> None:
    provider = FakeProvider(seasons={1: make_season(1, DISTINCT)})

    result = _one(
        episode_ctx(providers=[provider], cfg=keyed(episode_match_tolerance_seconds=45), tolerance_override=400)
    )

    assert result.evidence["tolerance"] == 400


def test_tolerance_comes_from_config() -> None:
    provider = FakeProvider(seasons={1: make_season(1, DISTINCT)})

    result = _one(episode_ctx(providers=[provider], cfg=keyed(episode_match_tolerance_seconds=45)))

    assert result.evidence["tolerance"] == 45


# ---------------------------------------------------------------------------
# Held results
# ---------------------------------------------------------------------------


def test_identical_runtimes_are_held_as_ambiguous() -> None:
    provider = FakeProvider(seasons={1: make_season(1, [2580] * 10)})

    result = _one(episode_ctx([2580] * 4, [provider]))

    assert result.status == "ok"
    assert "ambiguous" in result.hold_reasons
    assert result.evidence["ambiguous"] is True
    assert all(p.episode is not None for p in result.tracks.values())


def test_auto_apply_off_is_not_a_placement_hold() -> None:
    provider = FakeProvider(seasons={1: make_season(1, DISTINCT)})

    result = _one(episode_ctx(providers=[provider], cfg=keyed(episode_auto_apply=False)))

    assert result.hold_reasons == ()


def test_nominal_runtimes_hold() -> None:
    # TVmaze-style: every episode listed at 60 min, real episodes run ~44 min.
    provider = FakeProvider("tvmaze", seasons={1: make_season(1, [3600] * 10)})

    result = _one(episode_ctx([2640, 2700, 2580, 2660], [provider]))

    assert result.source == "placement:episode_runtime:tvmaze"
    assert result.evidence["nominal_runtimes"] is True
    assert "nominal_runtimes" in result.hold_reasons
    assert all(p.episode is not None for p in result.tracks.values())


def test_runtimes_that_cannot_tell_the_titles_apart_are_held_not_trusted() -> None:
    """Kolchak BD disc 1 on hifi against TVDB: E1 and E2 free (later discs hold the rest), four 51-minute titles.
    The aligner skipped the two middle titles to save a few seconds and placed the 1st and 4th at 0.96 and 0.91."""
    tracks = (
        track_view(0, 3072, clip=8),
        track_view(2, 3095, clip=9),
        track_view(5, 3093, clip=11),
        track_view(6, 3034, clip=12),
    )
    provider = FakeProvider("tvdb", seasons={1: make_season(1, [3060] * 20)})
    siblings = {1: (SiblingDisc(2, frozenset(range(3, 21))),)}

    result = _one(episode_ctx(tracks, [provider], disc_number=1, disc_total=4, siblings=siblings))

    assert _episodes(result) == {"0": 1, "2": 2, "5": None, "6": None}
    assert {result.tracks[ref].confidence for ref in ("0", "2")} == {0.0}
    assert "ambiguous" in result.hold_reasons


@pytest.mark.parametrize("disc", [{}, {"disc_number": 2, "disc_total": 3}])
def test_realistic_runtimes_still_place_and_apply(disc: dict[str, int]) -> None:
    provider = FakeProvider(seasons={1: make_season(1, REALISTIC)})

    result = _one(episode_ctx(REALISTIC[4:8], [provider], **disc), episode_facts(1))

    assert _episodes(result) == {"0": 5, "1": 6, "2": 7, "3": 8}
    assert result.hold_reasons == ()


def test_a_hinted_season_with_realistic_runtimes_stops_the_scan() -> None:
    seasons = {1: make_season(1, [2650] * 10), 2: make_season(2, REALISTIC), 3: make_season(3, [2700] * 10)}
    provider = FakeProvider(seasons=seasons)

    result = _one(episode_ctx(REALISTIC[2:6], [provider], season=None), episode_facts(None, 2))

    assert provider.seasons_fetched() == [2]
    assert result.job.season == 2
    assert _episodes(result) == {"0": 3, "1": 4, "2": 5, "3": 6}
    assert result.hold_reasons == ()


# 26 sitcom-length episodes (seed-2 runtimes of the reviewer's probe); the disc holds E11-E23 without E17.
_SITCOM = [1334, 1343, 1341, 1412, 1363, 1508, 1491, 1398, 1384, 1475, 1374, 1475, 1329]
_SITCOM += [1468, 1494, 1360, 1430, 1483, 1420, 1505, 1450, 1415, 1459, 1433, 1448, 1388]


def test_a_disc_missing_one_episode_mid_run_is_held_not_applied() -> None:
    """The trade-off of preferring disc order: a disc that really lacks one episode mid-run (E17 here) is placed as
    one contiguous run, E11-E22, since skipping E17 costs about as much as the runtime differences it explains.
    The titles after the gap land one episode early, so the fit is held at no confidence for the operator to
    check instead of being applied."""
    disc = [rt for number, rt in enumerate(_SITCOM, start=1) if 11 <= number <= 23 and number != 17]
    provider = FakeProvider(seasons={1: make_season(1, _SITCOM)})

    result = _one(episode_ctx(disc, [provider]))

    assert [result.tracks[str(i)].episode for i in range(12)] == list(range(11, 23))
    assert {p.confidence for p in result.tracks.values()} == {0.0}
    assert result.hold_reasons == ("ambiguous", "low_confidence")


def test_slot_runtimes_that_fit_are_not_nominal() -> None:
    provider = FakeProvider(seasons={1: make_season(1, [600, 1800, 2700, 1200, 2400, 3000])})

    result = _one(episode_ctx([1800, 2700, 1200, 2400], [provider]))

    assert result.evidence["nominal_runtimes"] is False
    assert result.hold_reasons == ()


def test_nominal_rule_still_fires_when_episodes_do_not_fit() -> None:
    provider = FakeProvider(seasons={1: make_season(1, [3000] * 10)})

    result = _one(episode_ctx([1800] * 4, [provider]))

    assert "nominal_runtimes" in result.hold_reasons
    assert result.evidence["nominal_runtimes"] is True


def test_extras_alone_do_not_trigger_the_nominal_rule() -> None:
    provider = FakeProvider(seasons={1: make_season(1, [2700] * 10)})

    result = _one(episode_ctx([2700] * 4 + [120] * 10, [provider]))

    assert result.evidence["nominal_runtimes"] is False


def test_anchor_ignores_extras_when_counting_titles() -> None:
    # Four 45-minute episodes and ten 2-minute extras on disc 2 of 3 of a ten-episode season.
    provider = FakeProvider(seasons={1: make_season(1, [2700] * 10)})

    result = _one(episode_ctx([2700] * 4 + [120] * 10, [provider], disc_number=2, disc_total=3))

    assert sorted(p.episode for p in result.tracks.values() if p.episode is not None) == [4, 5, 6, 7]


def test_episode_shaped_titles() -> None:
    titles = [TitleIn("a", 2700), TitleIn("b", 120)]

    assert len(episode_runtime.episode_shaped(titles, make_season(1, [2700] * 3), 300)) == 1
    assert len(episode_runtime.episode_shaped(titles, make_season(1, [None] * 3), 300)) == 2


# ---------------------------------------------------------------------------
# Siblings and operator-placed tracks
# ---------------------------------------------------------------------------


def test_sibling_held_episodes_are_never_crossed(monkeypatch: pytest.MonkeyPatch) -> None:
    pattern = [1320, 2580, 1500, 2880, 1800] * 3
    seen: list[list[SiblingDisc]] = []
    real = episode_runtime.start_anchor

    def spy(*args: Any, **kwargs: Any) -> Any:
        seen.append(list(kwargs["siblings"]))
        return real(*args, **kwargs)

    monkeypatch.setattr(episode_runtime, "start_anchor", spy)
    held = SiblingDisc(2, frozenset({6, 7, 8, 9, 10}))
    provider = FakeProvider(seasons={1: make_season(1, pattern)})

    result = _one(episode_ctx([1320, 2580, 1500, 2880], [provider], disc_number=3, siblings={1: (held,)}))

    assert seen == [[held]]
    episodes = sorted(p.episode for p in result.tracks.values() if p.episode is not None)
    assert not any(6 <= e <= 10 for e in episodes)
    assert result.evidence["sibling_conflict"] is False


def test_sibling_conflict_hold() -> None:
    """A sibling holding these episodes on the same disc number is a re-rip of this disc."""
    provider = FakeProvider(seasons={1: make_season(1, REALISTIC)})
    earlier = SiblingDisc(1, frozenset({1, 2, 3, 4}))

    result = _one(episode_ctx(REALISTIC[:4], [provider], disc_number=1, siblings={1: (earlier,)}))

    assert "sibling_conflict" in result.hold_reasons
    assert result.evidence["sibling_conflict"] is True
    assert all(p.episode is not None for p in result.tracks.values())


def test_sibling_with_unknown_disc_number_claims_nothing_and_conflicts(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[list[SiblingDisc]] = []
    real = episode_runtime.start_anchor

    def spy(*args: Any, **kwargs: Any) -> Any:
        seen.append(list(kwargs["siblings"]))
        return real(*args, **kwargs)

    monkeypatch.setattr(episode_runtime, "start_anchor", spy)
    provider = FakeProvider(seasons={1: make_season(1, DISTINCT)})

    result = _one(episode_ctx(providers=[provider], disc_number=2, siblings={1: (SiblingDisc(None, frozenset({1})),)}))

    assert seen == [[]]
    assert "sibling_conflict" in result.hold_reasons


def test_sibling_holding_no_episodes_is_no_conflict() -> None:
    provider = FakeProvider(seasons={1: make_season(1, DISTINCT)})

    result = _one(episode_ctx(providers=[provider], siblings={1: (SiblingDisc(None, frozenset()),)}))

    assert result.evidence["sibling_conflict"] is False
    assert result.hold_reasons == ()


def test_a_scanned_season_uses_its_own_siblings() -> None:
    provider = FakeProvider(seasons={1: make_season(1, DISTINCT)})
    same_disc = (SiblingDisc(None, frozenset({1})),)

    scanned = _one(episode_ctx(providers=[provider], season=None, siblings={1: same_disc}))
    other_season = _one(episode_ctx(providers=[provider], season=None, siblings={2: same_disc}))

    assert "sibling_conflict" in scanned.hold_reasons
    assert other_season.evidence["sibling_conflict"] is False


def test_sibling_season_is_tried_first_and_stops_the_scan() -> None:
    # Disc 1 of season 7 (E1, E2) is already ripped; this is disc 2 holding E3-E6.
    provider = FakeProvider(seasons={n: make_season(n, DISTINCT) for n in range(1, 10)})
    disc_1 = SiblingDisc(1, frozenset({1, 2}))

    result = _one(episode_ctx(providers=[provider], season=None, disc_number=2, siblings={7: (disc_1,)}))

    assert provider.seasons_fetched() == [7]
    assert result.evidence["scan_stopped_early"] is True
    assert result.job.season == 7
    assert [result.tracks[r].episode for r in "0123"] == [3, 4, 5, 6]


def test_held_sibling_season_does_not_stop_the_scan() -> None:
    """A sibling job's season orders the scan even when it holds no episodes; its held fit never stops it."""
    provider = FakeProvider(seasons={1: make_season(1, DISTINCT), 2: make_season(2, [2000] * 10)})

    result = _one(
        episode_ctx(providers=[provider], season=None, disc_number=2, siblings={2: (SiblingDisc(1, frozenset()),)})
    )

    assert provider.seasons_fetched() == [2, 1]
    assert result.job.season == 1
    assert result.evidence["scan_stopped_early"] is False


def test_operator_placed_excluded() -> None:
    tracks = (
        track_view(0, 1500),
        track_view(1, 2880, role=TrackRole.EPISODE, placed=True),
        track_view(2, 1800),
        track_view(3, 2220),
    )
    provider = FakeProvider(seasons={1: make_season(1, DISTINCT)})

    result = _one(episode_ctx(tracks, [provider], operator_placed={1: frozenset({4})}))

    assert "1" not in result.tracks
    assert 4 not in {p.episode for p in result.tracks.values()}


def test_operator_placed_track_mid_disc_splits_the_alignment_into_runs(monkeypatch: pytest.MonkeyPatch) -> None:
    """A pick in the middle of the disc (E4 of E3-E6) splits the season into the
    runs E1-E3 and E5-E10; no placement crosses the operator's episode."""
    from arm_backend.identity.episodes.continuity import _runs

    runs: list[list[list[int]]] = []
    real = episode_runtime.align_runs

    def spy(titles: Any, remaining: Any, **kwargs: Any) -> Any:
        runs.append([[e.number for e in eps] for _, eps in _runs(remaining, kwargs["claimed"])])
        return real(titles, remaining, **kwargs)

    monkeypatch.setattr(episode_runtime, "align_runs", spy)
    tracks = (
        track_view(0, 1500),
        track_view(1, 2880, role=TrackRole.EPISODE, placed=True),
        track_view(2, 1800),
        track_view(3, 2220),
    )
    provider = FakeProvider(seasons={1: make_season(1, DISTINCT)})

    result = _one(episode_ctx(tracks, [provider], operator_placed={1: frozenset({4})}))

    assert runs == [[[1, 2, 3], [5, 6, 7, 8, 9, 10]]]
    assert {ref: p.episode for ref, p in result.tracks.items() if p.episode is not None} == {"2": 5, "3": 6}


def test_operator_placed_track_in_another_season_reserves_nothing_here() -> None:
    provider = FakeProvider(seasons={1: make_season(1, DISTINCT)})

    result = _one(episode_ctx(providers=[provider], operator_placed={2: frozenset({4})}))

    assert 4 in {p.episode for p in result.tracks.values()}


# ---------------------------------------------------------------------------
# Providers: order, stop rule, skips, errors
# ---------------------------------------------------------------------------


def test_empty_episode_sources_runs_no_provider() -> None:
    provider = FakeProvider(seasons={1: make_season(1, DISTINCT)})

    assert _run(episode_ctx(providers=[provider], cfg=keyed(episode_sources=[]))) == ()
    assert provider.calls == []


def test_operator_order_decides_which_provider_runs_first() -> None:
    tmdb = FakeProvider(seasons={1: make_season(1, DISTINCT)})
    tvmaze = FakeProvider("tvmaze", seasons={1: make_season(1, DISTINCT)})

    results = _run(episode_ctx(providers=[tmdb, tvmaze], cfg=keyed(episode_sources=["tvmaze", "tmdb"])))

    assert [r.source for r in results] == ["placement:episode_runtime:tvmaze"]  # stop rule
    assert tmdb.calls == []


def test_explicit_only_source_runs_even_when_disabled() -> None:
    tvdb = FakeProvider("tvdb", seasons={1: make_season(1, DISTINCT)})

    results = _run(episode_ctx(providers=[tvdb], cfg=keyed(episode_sources=["tmdb"]), only_source="tvdb"))

    assert [r.source for r in results] == ["placement:episode_runtime:tvdb"]


def test_only_source_narrows_and_unknown_providers_are_ignored() -> None:
    tmdb = FakeProvider()
    tvdb = FakeProvider("tvdb", seasons={1: make_season(1, DISTINCT)})
    anidb = FakeProvider("anidb")

    results = _run(episode_ctx(providers=[anidb, tmdb, tvdb], only_source="tvdb"))
    assert [r.source for r in results] == ["placement:episode_runtime:tvdb"]
    assert tmdb.calls == []

    assert _run(episode_ctx(providers=[anidb, tmdb, tvdb], only_source="nope")) == ()
    assert anidb.calls == []


def test_pinned_disabled_source_still_runs_first() -> None:
    tmdb = FakeProvider(seasons={1: make_season(1, DISTINCT)})
    tvdb = FakeProvider("tvdb", seasons={1: make_season(1, DISTINCT)})

    results = _run(episode_ctx(providers=[tmdb, tvdb], cfg=keyed(episode_sources=["tmdb"]), pinned="tvdb"))

    assert [r.source for r in results] == ["placement:episode_runtime:tvdb"]
    assert tmdb.calls == []


@pytest.fixture
def anilist() -> Any:
    """An episode provider whose provider id (`anilist`) differs from the id key of its show ids."""
    provider = ProviderSpec(
        id="anilist",
        label="AniList",
        id_key="anilist_show",
        kinds=frozenset({"tv"}),
        settings_lists=frozenset({"episode_sources"}),
    )
    registry.register(provider)
    yield
    registry.unregister("anilist")


@pytest.mark.usefixtures("anilist")
def test_a_provider_whose_id_differs_from_its_id_key_is_asked_and_pinned() -> None:
    tmdb = FakeProvider(seasons={1: make_season(1, DISTINCT)})
    other = FakeProvider("anilist", seasons={1: make_season(1, DISTINCT)})
    ids = {**SHOW_IDS, "anilist_show": "9"}
    cfg = keyed(episode_sources=["tmdb", "anilist"])

    pinned = _run(episode_ctx(providers=[tmdb, other], cfg=cfg, show_ids=ids, pinned="anilist"))
    ranked = _run(episode_ctx(providers=[other], cfg=cfg, show_ids=ids))
    no_show = _one(episode_ctx(providers=[other], cfg=cfg, show_ids={"anilist": "9"}))

    assert [(r.source, r.status) for r in pinned] == [("placement:episode_runtime:anilist", "ok")]
    assert pinned[0].inputs["show_id"] == "9" and pinned[0].evidence["show_id"] == "9"
    assert tmdb.calls == [] and other.seasons_fetched() == [1, 1]
    assert [(r.source, r.status) for r in ranked] == [("placement:episode_runtime:anilist", "ok")]
    assert (no_show.status, no_show.evidence["detail"]) == ("skipped", "no show id")


def test_a_provider_without_a_spec_or_show_ids_is_not_asked() -> None:
    registry.register(ProviderSpec(id="keyless", label="Keyless", kinds=frozenset({"tv"})))
    try:
        stray = FakeProvider("keyless", seasons={1: make_season(1, DISTINCT)})
        results = _run(episode_ctx(providers=[stray], only_source="keyless"))
    finally:
        registry.unregister("keyless")
    assert results == () and stray.calls == []


def test_unknown_pin_is_ignored() -> None:
    tmdb = FakeProvider(seasons={1: make_season(1, DISTINCT)})

    results = _run(episode_ctx(providers=[tmdb], pinned="nope"))

    assert [r.source for r in results] == ["placement:episode_runtime:tmdb"]


def test_stop_after_confident_provider() -> None:
    first = FakeProvider(seasons={1: make_season(1, DISTINCT)})
    second = FakeProvider("tvmaze", seasons={1: make_season(1, DISTINCT)})

    results = _run(episode_ctx(providers=[second, first]))

    assert [r.source for r in results] == ["placement:episode_runtime:tmdb"]
    assert second.calls == []


def test_held_result_does_not_stop_the_next_provider() -> None:
    first = FakeProvider(seasons={1: make_season(1, [2580] * 10)})
    second = FakeProvider("tvmaze", seasons={1: make_season(1, [2580] * 10)})

    results = _run(episode_ctx([2580] * 4, [first, second]))

    assert [r.source for r in results] == ["placement:episode_runtime:tmdb", "placement:episode_runtime:tvmaze"]
    assert results[0].hold_reasons
    assert ("season", 1) in second.calls


def test_low_coverage_does_not_stop_the_next_provider() -> None:
    """A confident fit that places under 80 % of the titles lets the next provider try."""
    tracks = [1500, 300, 2880, 1800, 400, 2220]
    first = FakeProvider(seasons={1: make_season(1, DISTINCT)})
    second = FakeProvider("tvmaze", seasons={1: make_season(1, DISTINCT)})

    results = _run(episode_ctx(tracks, [first, second]))

    assert results[0].hold_reasons == ()
    assert results[0].evidence["coverage"] < EPISODE_HOLDS.coverage_stop
    assert len(results) == 2


def test_skipped_reasons() -> None:
    no_key = FakeProvider()
    backing_off = FakeProvider("tvmaze", backing_off=True)
    no_id = FakeProvider("tvdb")
    cfg = Config(id=1, provider_settings={"tvdb": {"api_key": "vk"}})

    results = _run(episode_ctx(providers=[no_key, backing_off, no_id], cfg=cfg, show_ids={"tmdb": "1", "tvmaze": "2"}))

    assert [(r.source, r.status, r.evidence["detail"]) for r in results] == [
        ("placement:episode_runtime:tmdb", "skipped", "no tmdb key configured"),
        ("placement:episode_runtime:tvmaze", "error", "svc backing off, next try in 5 s"),
        ("placement:episode_runtime:tvdb", "skipped", "no show id"),
    ]
    assert all(r.tracks == {} and r.margin is None for r in results)
    assert no_key.network_calls() == []
    assert backing_off.network_calls() == []
    assert no_id.network_calls() == []


def test_movie_kind_tmdb_id_is_no_show_id() -> None:
    tmdb = FakeProvider(seasons={1: make_season(1, DISTINCT)})

    result = _one(episode_ctx(providers=[tmdb], show_ids={"tmdb": "603", "tmdb_kind": "movie"}))

    assert (result.status, result.evidence["detail"]) == ("skipped", "no show id")


def test_provider_error_is_an_error_result() -> None:
    provider = FakeProvider(error=LookupError("HTTP 503"))

    result = _one(episode_ctx(providers=[provider]))

    assert result.status == "error"
    assert result.evidence == {
        "order": "index",
        "season_scanned": False,
        "tolerance": 300,
        "detail": "LookupError: HTTP 503",
    }
    assert result.tracks == {}


def test_unexpected_exception_is_an_error_and_next_provider_runs(caplog: pytest.LogCaptureFixture) -> None:
    broken = FakeProvider(error=RuntimeError("boom"))
    good = FakeProvider("tvmaze", seasons={1: make_season(1, DISTINCT)})

    results = _run(episode_ctx(providers=[broken, good]))

    assert [r.status for r in results] == ["error", "ok"]
    assert results[0].evidence["detail"] == "RuntimeError: boom"
    assert "Traceback" in caplog.text


def test_no_eligible_titles_makes_no_provider_call() -> None:
    provider = FakeProvider(seasons={1: make_season(1, DISTINCT)})

    assert _run(episode_ctx((), [provider])) == ()
    assert provider.calls == []


def test_no_episodes_matched_is_a_miss() -> None:
    provider = FakeProvider(seasons={1: make_season(1, [6010] * 10)})

    result = _one(episode_ctx(providers=[provider]))

    assert result.status == "miss"
    assert result.evidence["detail"] == "no episodes matched"
    assert result.evidence["show_id"] == "100"
    assert result.evidence["coverage"] == 0.0
    assert result.tracks == {}


# ---------------------------------------------------------------------------
# Season scan
# ---------------------------------------------------------------------------


def test_unknown_season_scans_and_proposes_the_best() -> None:
    provider = FakeProvider(
        seasons={
            1: make_season(1, [6010] * 10),
            2: make_season(2, DISTINCT),
            3: make_season(3, [1500, 2880, 6010, 6010, 6010]),
        },
        season_list=[1, 2, 3, 4],
    )

    result = _one(episode_ctx(providers=[provider], season=None))

    assert result.job.season == 2
    assert result.evidence["season_scanned"] is True
    assert result.evidence["season"] is None
    assert result.tracks["0"].season == 2
    assert result.tracks["0"].episode == 3
    assert result.alternatives == ({"season": 3, "coverage": 0.5, "matches": 2},)
    assert result.evidence["scan_stopped_early"] is False
    assert ("season", 4) in provider.calls  # LookupMiss skipped that season


def test_no_fetchable_season_is_a_miss() -> None:
    provider = FakeProvider(season_list=list(range(1, 13)))

    result = _one(episode_ctx(providers=[provider], season=None))

    assert provider.seasons_fetched() == list(range(1, 13))
    assert (result.status, result.evidence["detail"]) == ("miss", "no episodes matched")
    assert "coverage" not in result.evidence


def test_seasons_miss_is_show_not_found() -> None:
    provider = FakeProvider()

    async def gone(show_id: str) -> list[int]:
        raise LookupMiss("show 100 not found")

    provider.seasons = gone  # type: ignore[method-assign]

    result = _one(episode_ctx(providers=[provider], season=None))

    assert (result.status, result.evidence["detail"]) == ("miss", "show not found")


def test_empty_season_list_is_a_miss() -> None:
    provider = FakeProvider(season_list=[])

    result = _one(episode_ctx(providers=[provider], season=None))

    assert (result.status, result.evidence["detail"]) == ("miss", "no seasons listed")


def test_near_tied_seasons_are_held() -> None:
    provider = FakeProvider(seasons={1: make_season(1, DISTINCT), 2: make_season(2, DISTINCT)})

    result = _one(episode_ctx(providers=[provider], season=None))

    assert "near_tie" in result.hold_reasons
    assert result.job.season == 1
    assert result.alternatives == ({"season": 2, "coverage": 1.0, "matches": 4},)


def _tie_season(number: int, first_runtime: int) -> list[Episode]:
    # DISC fits E1-E4 exactly except E1, whose delta sets the mean cost.
    return make_season(number, [first_runtime, 2880, 1800, 2220, 6010, 6010])


def test_near_tie_ratio_about_five_percent_is_a_tie() -> None:
    provider = FakeProvider(seasons={1: _tie_season(1, 1600), 2: _tie_season(2, 1605)})

    result = _one(episode_ctx(providers=[provider], season=None))

    assert result.job.season == 1
    assert "near_tie" in result.hold_reasons


def test_near_tie_ratio_about_twenty_percent_is_a_thin_win() -> None:
    provider = FakeProvider(seasons={1: _tie_season(1, 1600), 2: _tie_season(2, 1625)})

    result = _one(episode_ctx(providers=[provider], season=None))

    assert result.job.season == 1
    assert result.hold_reasons == ("thin_win",)


def test_clear_scan_win_applies() -> None:
    provider = FakeProvider(seasons={1: _tie_season(1, 1600), 2: _tie_season(2, 1750)})

    result = _one(episode_ctx(providers=[provider], season=None))

    assert result.job.season == 1
    assert result.hold_reasons == ()


def test_known_season_is_never_a_thin_win() -> None:
    provider = FakeProvider(seasons={1: _tie_season(1, 1600), 2: _tie_season(2, 1625)})

    result = _one(episode_ctx(providers=[provider], season=1))

    assert result.hold_reasons == ()
    assert ("seasons", "100") not in provider.calls


def test_season_scan_has_no_cap() -> None:
    provider = FakeProvider(seasons={1: make_season(1, DISTINCT)}, season_list=list(range(1, 12)))

    result = _one(episode_ctx(providers=[provider], season=None))

    assert result.job.season == 1
    assert provider.seasons_fetched() == list(range(1, 12))


def test_season_scan_order_puts_hint_then_siblings_then_the_rest() -> None:
    order = season_scan_order([1, 2, 3, 4, 5, 6], hint=4, sibling_seasons=[6, 2])
    assert order == [(4, True), (2, True), (6, True), (1, False), (3, False), (5, False)]
    assert season_scan_order([1, 2, 3], hint=None, sibling_seasons=[]) == [(1, False), (2, False), (3, False)]
    assert season_scan_order([1, 2], hint=9, sibling_seasons=[7]) == [(1, False), (2, False)]


def test_nothing_known_scans_every_season_and_never_stops_early() -> None:
    seasons = {n: make_season(n, [600 * n + i for i in range(10)]) for n in range(1, 16)}
    seasons[13] = make_season(13, DISTINCT)
    provider = FakeProvider(seasons=seasons)

    result = _one(episode_ctx(providers=[provider], season=None))

    assert result.job.season == 13
    assert sorted(provider.seasons_fetched()) == list(range(1, 16))
    assert result.evidence["scan_stopped_early"] is False


def test_season_scan_hint_first() -> None:
    """The disc text's season is tried first, and its confident fit stops the scan."""
    provider = FakeProvider(seasons={n: make_season(n, DISTINCT) for n in range(1, 7)})

    result = _one(episode_ctx(providers=[provider], season=None), episode_facts(None, 4))

    assert provider.seasons_fetched() == [4]
    assert result.job.season == 4
    assert result.evidence["scan_stopped_early"] is True
    assert result.hold_reasons == ()


def test_hint_season_that_is_the_only_season_did_not_stop_early() -> None:
    provider = FakeProvider(seasons={4: make_season(4, DISTINCT)})

    result = _one(episode_ctx(providers=[provider], season=None), episode_facts(4))

    assert provider.seasons_fetched() == [4]
    assert result.evidence["scan_stopped_early"] is False


def test_held_hint_season_does_not_stop_the_scan() -> None:
    provider = FakeProvider(seasons={1: make_season(1, DISTINCT), 2: make_season(2, [2000] * 10)})

    result = _one(episode_ctx(providers=[provider], season=None), episode_facts(2))

    assert provider.seasons_fetched() == [2, 1]
    assert result.job.season == 1
    assert result.evidence["scan_stopped_early"] is False


def test_hint_season_reads_the_first_text_with_a_season() -> None:
    assert episode_runtime.hint_season(episode_facts(None, 3, 5)) == 3
    assert episode_runtime.hint_season(episode_facts(None, None)) is None
    assert episode_runtime.hint_season(episode_facts()) is None


# ---------------------------------------------------------------------------
# Hold reasons
# ---------------------------------------------------------------------------


def _result(n: int = 4, *, cost: float = 40, coverage: float = 1.0, conf: float = 0.9, ambiguous: bool = False) -> Any:
    matches = tuple(TitleMatch(str(i), 1, i + 1, None, None, 0, conf) for i in range(n))
    return MatchResult(matches, (), (), cost, coverage, ambiguous)


# A runner-up far behind (half the coverage, a much worse mean cost): no tie, no thin win.
_FAR = _result(2, cost=4000, coverage=0.5)


@pytest.mark.parametrize(
    ("code", "fit", "runner_up", "scanned"),
    [
        (None, {}, _FAR, True),
        (None, {}, None, True),
        ("ambiguous", {"result": _result(ambiguous=True)}, _FAR, True),
        ("low_coverage", {"result": _result(coverage=0.4)}, _FAR, True),
        ("low_confidence", {"result": _result(conf=0.2)}, _FAR, True),
        ("near_tie", {}, _result(cost=42), False),
        ("thin_win", {}, _result(2, cost=40, coverage=0.5), True),
        ("nominal_runtimes", {"nominal": True}, _FAR, True),
        ("sibling_conflict", {"sibling_conflict": True}, _FAR, True),
    ],
)
def test_hold_reasons_table(code: str | None, fit: dict[str, Any], runner_up: Any, scanned: bool) -> None:
    """Each hold-reason code, by name, fires on its own."""
    season_fit = SeasonFit(**{"result": _result(), "nominal": False, "sibling_conflict": False, **fit})
    ranked = [(1, season_fit.result)] + ([(2, runner_up)] if runner_up is not None else [])
    assert hold_reasons(season_fit, ranked, scanned=scanned) == ((code,) if code else ())


def test_near_tie_needs_the_same_coverage_and_count() -> None:
    fit = SeasonFit(_result(), nominal=False, sibling_conflict=False)
    assert hold_reasons(fit, [(1, fit.result), (2, _result(3, cost=30, coverage=1.0))], scanned=False) == ()


# ---------------------------------------------------------------------------
# Gate
# ---------------------------------------------------------------------------


def _verdict(kind: str) -> WorkVerdict:
    candidate = WorkCandidate(
        kind=kind,  # type: ignore[arg-type]
        title="Show",
        titles=(),
        year=None,
        end_year=None,
        ids={},
        runtimes=(),
        members=(),
        origin_countries=(),
        result=ProviderRecord(title="Show", year=None, kind="tv"),
    )
    return WorkVerdict(
        WorkMatchKind.ACCEPT,
        "weighted_search",
        IdentifyProfileId.TV,
        (ScoredCandidate(candidate, (), 80.0),),
        None,
        (),
        (),
        False,
    )


def test_operator_set_tv_job_with_only_a_tvdb_id_is_placed() -> None:
    tvdb = FakeProvider("tvdb", seasons={1: make_season(1, DISTINCT)})
    ctx = episode_ctx(providers=[tvdb], show_ids={"tvdb": "300"}, media_type=MediaType.TV)

    assert EpisodeRuntimePlacer().applies_to(episode_facts(), None, ctx) is None
    result = _one(dataclasses.replace(ctx, cfg=keyed(episode_sources=["tvdb"])))
    assert result.status == "ok"
    assert [result.tracks[r].episode for r in "0123"] == [3, 4, 5, 6]


def test_applies_to() -> None:
    method = EpisodeRuntimePlacer()
    plain = episode_ctx(show_ids={})

    assert method.id == "episode_runtime"
    assert method.round == "scan"
    assert method.applies_to(episode_facts(), _verdict("tv"), plain) is None
    assert method.applies_to(episode_facts(), _verdict("movie"), plain) == "not a tv disc"
    assert method.applies_to(episode_facts(), None, plain) == "not a tv disc"
    assert method.applies_to(episode_facts(), None, episode_ctx()) is None  # TV-kind TMDb id
    operator_tv = episode_ctx(show_ids={"tvdb": "300"}, media_type=MediaType.TV)
    assert method.applies_to(episode_facts(), None, operator_tv) is None
    episode = dataclasses.replace(plain, tracks=(track_view(0, 1500, role=TrackRole.EPISODE),))
    assert method.applies_to(episode_facts(), None, episode) is None


def test_provider_of_round_trips_source_id() -> None:
    assert episode_runtime.provider_of(episode_runtime.source_id("tvdb")) == "tvdb"
    assert episode_runtime.provider_of("placement:disc_map") is None
    assert episode_runtime.provider_of("placement:episode_runtime:") is None
    assert episode_runtime.provider_of("episodes_tvdb") is None


def test_every_result_carries_its_request_as_inputs() -> None:
    ok = FakeProvider(seasons={1: make_season(1, DISTINCT)})
    failing = FakeProvider("tvmaze", error=LookupError("tvmaze down"))
    ctx = episode_ctx(
        providers=[failing, ok],
        cfg=keyed(episode_sources=["tvmaze", "tmdb"]),
        show_ids={"tmdb": "1", "tvmaze": "2"},
        disc_number=2,
    )

    error, placed = _run(ctx)

    assert (error.status, placed.status) == ("error", "ok")
    tolerance = placed.inputs["tolerance"]
    assert error.inputs == {"show_id": "2", "season": 1, "disc_number": 2, "tolerance": tolerance}
    assert placed.inputs == {"show_id": "1", "season": 1, "disc_number": 2, "tolerance": tolerance}
    assert set(REQUEST_KEYS) <= set(placed.inputs)


def test_backing_off_without_a_show_id_is_skipped_not_an_error() -> None:
    backing_off = FakeProvider("tvmaze", backing_off=True)

    [result] = _run(episode_ctx(providers=[backing_off], show_ids={}))

    assert (result.status, result.evidence["detail"]) == ("skipped", "no show id")
