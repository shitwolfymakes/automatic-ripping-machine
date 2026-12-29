"""Placement from a provider's disc map: the provider's entry for the disc names each title's role, episode and
edition."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, ClassVar

from arm_backend.identify.facts.model import DiscFacts
from arm_backend.identify.place.model import JobPlacement, PlacementContext, PlacementResult, Round, scan_result
from arm_backend.identify.work.model import WorkVerdict
from arm_backend.metadata.providers.registry import DiscMapSource, with_capability


def _disc_maps(ctx: PlacementContext) -> tuple[DiscMapSource, ...]:
    """The disc maps of the providers the operator's config enables."""
    return tuple(s.disc_map for s in with_capability("disc_map") if s.disc_map is not None and s.configured(ctx.cfg))


class DiscMapPlacer:
    """Places titles from the disc map a provider holds for the disc."""

    id: ClassVar[str] = "disc_map"
    round: ClassVar[Round] = "scan"

    def __init__(self, lookup: Callable[[DiscFacts], Any] | None = None) -> None:
        """`lookup` replaces each disc map's own entry lookup."""
        self._lookup = lookup

    def applies_to(self, facts: DiscFacts, work: WorkVerdict | None, ctx: PlacementContext) -> str | None:
        maps = _disc_maps(ctx)
        if not maps:
            return "disabled"
        if all(m.fingerprint(facts) is None for m in maps):
            return "no fingerprint"
        return None

    async def run(
        self, facts: DiscFacts, work: WorkVerdict | None, ctx: PlacementContext
    ) -> tuple[PlacementResult, ...]:
        for disc_map in _disc_maps(ctx):
            entry = (self._lookup or disc_map.lookup)(facts)
            if entry is not None:
                tracks, job, evidence = disc_map.placements(entry, facts)
                return scan_result(self.id, tracks, job, evidence)
        return scan_result(self.id, {}, JobPlacement(), {}, "miss")
