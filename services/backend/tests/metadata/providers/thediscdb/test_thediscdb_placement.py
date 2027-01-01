"""TheDiscDB disc-map entries read as placements."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest

from arm_common.enums import DiscType

from arm_backend.identify.facts.model import DiscFacts, DiscIds, DiscStructure, StructureTitle
from arm_backend.metadata.providers.thediscdb.placement import build_placements, parse_duration
from arm_backend.metadata.providers.thediscdb.snapshot import DiscMapMatch


def _facts(*source_files: str) -> DiscFacts:
    """A Blu-ray whose titles are feature-length playlists named `source_files`, refs `t0`, `t1`, ..."""
    titles = tuple(
        StructureTitle(f"t{i}", i, 7200 + i, None, name, None, None, (), None, None)
        for i, name in enumerate(source_files)
    )
    return DiscFacts(
        disc_type=DiscType.BLURAY,
        source_name=None,
        scan_at=datetime(2026, 1, 1, tzinfo=UTC),
        texts=(),
        set_position=None,
        structure=DiscStructure(titles, False, None, (), (), True),
        ids=DiscIds(None, None, {"TheDiscDB": "ABC"}),
        p_tv=0.0,
    )


def _movie_match(item_titles: dict[str, str], metadata: dict[str, Any], title_slug: str) -> DiscMapMatch:
    """A movie release whose disc lists one `MainMovie` item per source file."""
    entries = [
        {"SourceFile": name, "Duration": "", "Comment": "", "Item": {"Type": "MainMovie", "Title": title}}
        for name, title in item_titles.items()
    ]
    return DiscMapMatch(
        kind="movie",
        title_slug=title_slug,
        release_slug="r1",
        disc={"Index": 1, "Titles": entries},
        metadata=metadata,
        release={},
        release_seasons=None,
    )


@pytest.mark.parametrize(
    ("item_title", "edition"),
    [
        ("Round Midnight", None),
        ("round midnight", None),
        ("Round Midnight: The Final Cut", "The Final Cut"),
        ("Round Midnight (Extended Edition)", "Extended Edition"),
        ("Round Midnights", "Round Midnights"),
    ],
)
def test_a_main_movie_titled_as_the_film_names_no_edition(item_title: str, edition: str | None) -> None:
    """TheDiscDB titles a cut after the film as often as after the cut: the film's own name is no edition."""
    match = _movie_match(
        {"00800.mpls": item_title, "00801.mpls": "Director's Cut"}, {"Title": "Round Midnight"}, "round-midnight-1986"
    )
    tracks, _ = build_placements(match, _facts("00800.mpls", "00801.mpls"))
    assert tracks["t0"].edition == edition
    assert tracks["t1"].edition == "Director's Cut"


def test_editions_of_a_release_with_no_title_keep_each_items_title_whole() -> None:
    match = _movie_match({"00800.mpls": "Theatrical", "00801.mpls": "Director's Cut"}, {}, "")
    tracks, _ = build_placements(match, _facts("00800.mpls", "00801.mpls"))
    assert (tracks["t0"].edition, tracks["t1"].edition) == ("Theatrical", "Director's Cut")


def test_a_lone_main_movie_names_no_edition() -> None:
    match = _movie_match({"00800.mpls": "Theatrical"}, {"Title": "Round Midnight"}, "round-midnight-1986")
    tracks, _ = build_placements(match, _facts("00800.mpls"))
    assert tracks["t0"].edition is None


def test_parse_duration() -> None:
    assert parse_duration("1:02:03") == 3723
    assert parse_duration("45:05") == 2705
    assert parse_duration("") is None
    assert parse_duration("12") is None
    assert parse_duration("a:b") is None
