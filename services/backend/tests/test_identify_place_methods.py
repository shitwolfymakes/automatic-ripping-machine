"""Scan-round placers: disc_map, feature_classes, track_listing."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any, cast

from arm_common import Config
from arm_common.enums import DiscType, TrackRole
from arm_common.schemas.job_metadata import MusicMeta, MusicTrackMeta
from arm_common.schemas.music_extension import MusicExtension

from arm_backend.identify.facts.model import DiscFacts, DiscIds, DiscStructure, StructureTitle
from arm_backend.identify.place.disc_map import DiscMapPlacer
from arm_backend.identify.place.feature_classes import FeatureClassesPlacer
from arm_backend.identify.place.model import PlacementContext, PlacementTrack
from arm_backend.identify.place.runner import placement_claims
from arm_backend.identify.place.track_listing import TrackListingPlacer
from arm_backend.identify.work.model import WorkVerdict
from arm_backend.metadata.base import ProviderRecord
from arm_backend.metadata.providers.thediscdb.snapshot import DiscMapMatch

_NOW = datetime(2026, 12, 12, tzinfo=UTC)


def _title(
    ref: str, index: int, seconds: int, source_file: str | None = None, cls: str | None = None, angle: int | None = None
) -> StructureTitle:
    return StructureTitle(ref, index, seconds, None, source_file, None, angle, (), None, cls)


def _facts(
    titles: list[StructureTitle], fingerprints: dict[str, str] | None = None, episodic: bool = False
) -> DiscFacts:
    return DiscFacts(
        disc_type=DiscType.BLURAY,
        source_name=None,
        scan_at=datetime(2026, 1, 1, tzinfo=UTC),
        texts=(),
        set_position=None,
        structure=DiscStructure(tuple(titles), episodic, None, (), (), True),
        ids=DiscIds(None, None, fingerprints if fingerprints is not None else {"TheDiscDB": "ABC"}),
        p_tv=0.0,
    )


def _ctx(
    titles: list[StructureTitle], enabled: bool = True, excluded: frozenset[str] = frozenset()
) -> PlacementContext:
    views = tuple(PlacementTrack(t.ref, t.index, t.seconds, None, False, t.ref in excluded, None) for t in titles)
    return PlacementContext(
        cfg=Config(id=1, provider_settings={"thediscdb": {"enabled": enabled}}),
        job_id="job1",
        tracks=views,
        season=None,
        disc_number=None,
        disc_total=None,
        show_ids={},
        siblings={},
        operator_placed={},
        pinned=None,
        only_source=None,
        episode_providers={},
    )


def _match(titles: list[dict[str, Any]], release_seasons: list[int] | None = None) -> DiscMapMatch:
    return DiscMapMatch(
        kind="series",
        title_slug="show-2020",
        release_slug="r1",
        disc={"Index": 2, "Titles": titles},
        metadata={},
        release={"Contributors": [{"Name": "Ann"}, {"Name": ""}, "x"]},
        release_seasons=release_seasons,
    )


def _entry(source_file: str | None, item: Any, duration: str = "", comment: str = "") -> dict[str, Any]:
    return {"SourceFile": source_file, "Duration": duration, "Comment": comment, "Item": item}


def _run(method: Any, facts: DiscFacts, ctx: PlacementContext, work: WorkVerdict | None = None) -> Any:
    (result,) = asyncio.run(method.run(facts, work, ctx))
    return result


def _work(kind: str, music: MusicMeta | None = None, disc_number: int | None = None) -> WorkVerdict:
    extension = MusicExtension(kind="music", music=music, disc_number=disc_number) if kind == "music" else None
    result = ProviderRecord(title="Work", year=None, kind=cast(Any, kind), extension=extension)
    top = SimpleNamespace(candidate=SimpleNamespace(kind=kind, result=result))
    return cast(WorkVerdict, SimpleNamespace(top=top))


def test_disc_map_main_movie_and_editions() -> None:
    titles = [
        _title("t0", 0, 7200, "00001.mpls"),
        _title("t1", 1, 7300, "00002.mpls"),
        _title("t2", 2, 300, "00003.mpls"),
    ]
    match = _match(
        [
            _entry("00001.MPLS", {"Type": "MainMovie", "Title": "Theatrical"}, comment="movie.mkv"),
            _entry("00002.mpls", {"Type": "MainMovie", "Title": "Director's Cut"}),
            _entry("00003.mpls", {"Type": "Trailer", "Title": "Teaser"}),
            _entry("00003.mpls", {"Type": "Featurette"}),  # duplicate join: first entry wins
            _entry("missing.mpls", {"Type": "Extra"}),
            "not a dict",
        ]
    )
    method = DiscMapPlacer(lambda facts: match)
    facts, ctx = _facts(titles), _ctx(titles)
    assert method.applies_to(facts, None, ctx) is None
    result = _run(method, facts, ctx)
    assert (result.method, result.source, result.round, result.status, result.margin) == (
        "disc_map",
        "placement:disc_map",
        "scan",
        "ok",
        None,
    )
    assert result.tracks["t0"].role is TrackRole.MAIN
    assert result.tracks["t0"].edition == "Theatrical"
    assert result.tracks["t0"].selected is True
    assert placement_claims(result, run_at=_NOW).tracks["t0"].filename is None  # a Comment never names the file
    assert result.tracks["t1"].edition == "Director's Cut"
    assert result.tracks["t2"].role is TrackRole.TRAILER
    assert result.tracks["t2"].selected is None
    assert result.evidence["contributors"] == ["Ann"]
    assert result.job.season is None


def test_disc_map_episode_join_by_source_file() -> None:
    titles = [
        _title("t0", 0, 2700, "00001.mpls", angle=1),
        _title("t0a2", 1, 2700, "00001.mpls", angle=2),
        _title("t1", 2, 2710, "00002.mpls"),
        _title("t2", 3, 2705, None),
        _title("t3", 4, 2705, None),
        _title("t4", 5, 900, "shared.mpls", angle=2),
        _title("t5", 6, 900, "shared.mpls", angle=3),
    ]
    match = _match(
        [
            _entry("00001.mpls", {"Type": "Episode", "Title": "Pilot", "Season": "1", "Episode": 1}),
            _entry("00002.mpls", {"Type": "Episode", "Season": 1, "Episode": "x"}),
            _entry("shared.mpls", {"Type": "Extra"}),
            _entry(None, {"Type": "Episode", "Season": 1, "Episode": 3}, duration="45:05"),
            _entry(None, {"Type": "Episode", "Season": 1}, duration="bad"),
            _entry(None, {"Type": "Episode", "Season": 1}),
            _entry(None, {"Type": "Episode", "Season": 1}, duration="0:12:00"),
        ],
        release_seasons=[1],
    )
    result = _run(DiscMapPlacer(lambda facts: match), _facts(titles), _ctx(titles))
    assert set(result.tracks) == {"t0", "t1"}  # t2/t3 are ambiguous by length; shared has no base angle
    assert result.tracks["t0"].role is TrackRole.EPISODE
    assert (result.tracks["t0"].season, result.tracks["t0"].episode, result.tracks["t0"].episode_name) == (
        1,
        1,
        "Pilot",
    )
    assert result.tracks["t1"].episode is None
    assert result.job.season == 1
    assert result.job.disc_number == 2


def test_disc_map_joins_a_lone_untagged_title_by_length() -> None:
    titles = [_title("t9", 0, 2705, None)]
    match = _match([_entry(None, {"Type": "Episode", "Season": 2, "Episode": 4}, duration="45:06")])
    result = _run(DiscMapPlacer(lambda facts: match), _facts(titles), _ctx(titles))
    assert result.tracks["t9"].episode == 4
    assert result.job.season == 2
    assert result.job.disc_number is None  # the release's seasons are unknown


def test_disc_map_skips_and_misses() -> None:
    titles = [_title("t0", 0, 100)]
    method = DiscMapPlacer(lambda facts: None)
    assert method.applies_to(_facts(titles), None, _ctx(titles, enabled=False)) == "disabled"
    assert method.applies_to(_facts(titles, {}), None, _ctx(titles)) == "no fingerprint"
    assert method.applies_to(_facts(titles, {"thediscdb": ""}), None, _ctx(titles)) == "no fingerprint"
    miss = _run(method, _facts(titles), _ctx(titles))
    assert (miss.status, dict(miss.tracks)) == ("miss", {})


def test_feature_classes_main_and_extras() -> None:
    titles = [
        _title("t0", 0, 7200, cls="primary"),
        _title("t1", 1, 600, cls="primary"),
        _title("t2", 2, 7200, cls="angle"),
        _title("t3", 3, 100, cls="bogus"),
        _title("t4", 4, 100, cls=None),
    ]
    method = FeatureClassesPlacer()
    facts, ctx = _facts(titles), _ctx(titles)
    assert method.applies_to(facts, _work("movie"), ctx) is None
    result = _run(method, facts, ctx)
    assert result.source == "placement:feature_classes"
    assert {r: p.role for r, p in result.tracks.items()} == {"t0": TrackRole.MAIN, "t1": TrackRole.EXTRA}
    assert all(p.selected is None and p.edition is None for p in result.tracks.values())


def test_feature_classes_names_editions() -> None:
    titles = [_title("t0", 0, 7200, cls="edition"), _title("t1", 1, 7500, cls="edition")]
    result = _run(FeatureClassesPlacer(), _facts(titles), _ctx(titles, excluded=frozenset({"t1"})))
    assert result.tracks["t0"].role is TrackRole.MAIN
    assert result.tracks["t0"].edition is None  # one kept member needs no name


def test_feature_classes_names_two_kept_editions() -> None:
    titles = [_title("t0", 0, 7200, cls="edition"), _title("t1", 1, 7500, cls="edition")]
    result = _run(FeatureClassesPlacer(), _facts(titles), _ctx(titles))
    # Numbered as the file name counts titles, from 1.
    assert {p.edition for p in result.tracks.values()} == {"Edition 1", "Edition 2"}


def test_feature_classes_skips_tv() -> None:
    titles = [_title("t0", 0, 2700, cls="primary")]
    method = FeatureClassesPlacer()
    assert method.applies_to(_facts(titles), _work("tv"), _ctx(titles)) == "not a movie"
    assert method.applies_to(_facts(titles, episodic=True), None, _ctx(titles)) == "episodic disc"
    assert method.applies_to(_facts([_title("t0", 0, 2700)]), None, _ctx(titles)) == "no title classes"


def test_track_listing_titles() -> None:
    music = MusicMeta(tracks=[MusicTrackMeta(title="One"), MusicTrackMeta(title="Two")])
    titles = [_title("a2", 2, 200), _title("a0", 0, 100), _title("a1", 1, 150)]
    method = TrackListingPlacer()
    work, ctx = _work("music", music, disc_number=2), _ctx(titles)
    assert method.applies_to(_facts(titles), work, ctx) is None
    result = _run(method, _facts(titles), ctx, work)
    assert result.source == "placement:track_listing"
    assert {r: (p.title, p.selected) for r, p in result.tracks.items()} == {
        "a0": ("One", True),
        "a1": ("Two", True),
    }
    assert result.job.disc_number == 2


def test_track_listing_without_a_listing() -> None:
    titles = [_title("a0", 0, 100)]
    method = TrackListingPlacer()
    for work in (None, _work("music"), _work("movie")):
        assert method.applies_to(_facts(titles), work, _ctx(titles)) == "no track listing"
    result = _run(method, _facts(titles), _ctx(titles), None)
    assert (dict(result.tracks), result.job.disc_number) == ({}, None)


def test_disc_map_never_claims_a_file_name_when_every_title_shares_one_comment() -> None:
    """TheDiscDB's Comment is the submitter's MakeMKV output name: on some discs every title carries the same one,
    and as a file name it would give every track the same output."""
    titles = [_title(f"t{i}", i, 2700, f"0000{i}.mpls") for i in range(3)]
    shared = "Battlestar Galactica- Season 4.0 (Disc 1).mkv"
    match = _match(
        [
            _entry(
                f"0000{i}.mpls",
                {"Type": "Episode", "Title": f"E{i}", "Season": "4", "Episode": str(i + 1)},
                comment=shared,
            )
            for i in range(3)
        ]
    )
    facts, ctx = _facts(titles), _ctx(titles)
    claims = placement_claims(_run(DiscMapPlacer(lambda facts: match), facts, ctx), run_at=_NOW)
    assert [claims.tracks[f"t{i}"].episode for i in range(3)] == [1, 2, 3]
    assert all(claims.tracks[f"t{i}"].filename is None for i in range(3))
