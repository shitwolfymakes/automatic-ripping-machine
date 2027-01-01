"""The `thediscdb` strategy: the disc's fingerprint names a release in a provider's disc map, and the release names
the work.

On an install with a provider that looks works up by IMDb id, the release's IMDb id is asked for the provider's
record. When nothing answers (or nothing can be asked) the release's own title, year and kind are the work: an exact
match is never handed on to a title search.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

from arm_common import Config

from arm_backend.identify.facts.model import DiscFacts
from arm_backend.identify.work.model import StrategyResult, WorkCandidate
from arm_backend.identify.work.provider_calls import ProviderCalls
from arm_backend.identify.work.strategy import NoQueriesStrategy, found, lookup_imdb, record_candidate
from arm_backend.metadata.providers.registry import DiscMapSource, with_capability


def _disc_maps(cfg: Config) -> tuple[DiscMapSource, ...]:
    """The disc maps of the providers `cfg` enables."""
    return tuple(s.disc_map for s in with_capability("disc_map") if s.disc_map is not None and s.configured(cfg))


class DiscMapStrategy(NoQueriesStrategy):
    id = "thediscdb"

    def __init__(self, lookup: Callable[[DiscFacts], Any] | None = None) -> None:
        """`lookup` replaces each disc map's own entry lookup."""
        self._lookup = lookup

    def applies_to(self, facts: DiscFacts, cfg: Config) -> str | None:
        return None if _disc_maps(cfg) else "disabled"

    async def run(self, facts: DiscFacts, providers: ProviderCalls) -> StrategyResult:
        mark = len(providers.attempts)
        for disc_map in _disc_maps(providers.cfg):
            entry = await asyncio.to_thread(self._lookup or disc_map.lookup, facts)
            if entry is not None:
                candidate = await self._refetched(disc_map, entry, providers) or self._named(disc_map, entry)
                return found(self.id, providers, mark, *([candidate] if candidate else []))
        return found(self.id, providers, mark)

    @staticmethod
    async def _refetched(disc_map: DiscMapSource, entry: Any, providers: ProviderCalls) -> WorkCandidate | None:
        imdb = disc_map.imdb_id(entry)
        hit = await lookup_imdb(providers, disc_map.kind(entry), imdb) if imdb else None
        return record_candidate(hit) if hit else None

    @staticmethod
    def _named(disc_map: DiscMapSource, entry: Any) -> WorkCandidate | None:
        """The work as the release names it; None when the release has no usable title."""
        record = disc_map.record(entry)
        return record_candidate(record) if record is not None else None
