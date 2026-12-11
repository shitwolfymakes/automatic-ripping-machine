"""Placement model types: construction, `placed_refs`, and the method Protocol."""

from __future__ import annotations

import asyncio
import dataclasses
from typing import cast

import pytest

from arm_common import Config
from arm_common.enums import TrackRole

from arm_backend.identify.facts.model import DiscFacts
from arm_backend.identify.place.model import (
    JobPlacement,
    PlacementContext,
    Placer,
    PlacementResult,
    TrackPlacement,
    PlacementTrack,
)
from arm_backend.identify.work.model import WorkVerdict


def _result(tracks: dict[str, TrackPlacement]) -> PlacementResult:
    return PlacementResult(
        method="fake",
        source="placement:fake",
        round="scan",
        status="ok",
        tracks=tracks,
        job=JobPlacement(season=1, disc_number=2),
        margin=None,
        hold_reasons=(),
        evidence={},
        alternatives=(),
    )


def _ctx() -> PlacementContext:
    return PlacementContext(
        cfg=cast(Config, object()),
        job_id="j1",
        tracks=(PlacementTrack("t0", 0, 1500, None, False, False, None),),
        season=1,
        disc_number=2,
        disc_total=None,
        show_ids={},
        siblings={},
        operator_placed={},
        pinned=None,
        only_source=None,
        episode_providers={},
    )


def test_context_and_placement_track_optional_fields_default_to_none() -> None:
    ctx = _ctx()
    assert ctx.tolerance_override is None
    assert ctx.tracks[0].role_source is None


def test_track_placement_defaults_to_undecided() -> None:
    placement = TrackPlacement()
    assert all(getattr(placement, f.name) is None for f in dataclasses.fields(placement))


def test_types_are_frozen() -> None:
    with pytest.raises(dataclasses.FrozenInstanceError):
        TrackPlacement().role = TrackRole.EPISODE  # type: ignore[misc]


def test_placed_refs_only_counts_tracks_with_a_role() -> None:
    result = _result(
        {
            "t0": TrackPlacement(role=TrackRole.EPISODE, episode=1),
            "t1": TrackPlacement(episode=2),
            "t2": TrackPlacement(role=TrackRole.EXTRA),
        }
    )
    assert result.placed_refs == frozenset({"t0", "t2"})


def test_placed_refs_empty() -> None:
    assert _result({}).placed_refs == frozenset()


class _FakeMethod:
    id = "fake"
    round = "scan"

    def applies_to(self, facts: DiscFacts, work: WorkVerdict | None, ctx: PlacementContext) -> str | None:
        return None if ctx.tracks else "no tracks"

    async def run(
        self, facts: DiscFacts, work: WorkVerdict | None, ctx: PlacementContext
    ) -> tuple[PlacementResult, ...]:
        return (_result({"t0": TrackPlacement(role=TrackRole.EPISODE)}),)


def _drive(method: Placer, ctx: PlacementContext) -> tuple[PlacementResult, ...]:
    facts = cast(DiscFacts, object())
    assert method.applies_to(facts, None, ctx) is None
    return asyncio.run(method.run(facts, None, ctx))


def test_fake_method_satisfies_protocol() -> None:
    (result,) = _drive(_FakeMethod(), _ctx())
    assert result.placed_refs == frozenset({"t0"})


def test_fake_method_reports_skip_reason() -> None:
    ctx = dataclasses.replace(_ctx(), tracks=())
    assert _FakeMethod().applies_to(cast(DiscFacts, object()), None, ctx) == "no tracks"
