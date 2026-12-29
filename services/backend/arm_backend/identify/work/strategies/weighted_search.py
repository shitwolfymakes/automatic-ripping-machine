"""The `weighted_search` strategy: the disc's texts searched for every video kind it may be, merged into candidates.

The identifier scores and judges what it finds; one search pass covers both kinds of a disc that may be either.
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType

from arm_common import Config

from arm_backend.identify.facts.model import DiscFacts
from arm_backend.identify.profiles import PROFILES, IdentifyProfileId, candidate_profiles
from arm_backend.identify.work.model import SearchQuery, StrategyResult
from arm_backend.identify.work.provider_calls import ProviderCalls
from arm_backend.identify.work.queries import build_queries
from arm_backend.identify.work.retrieve import retrieve
from arm_backend.identify.work.strategy import attempts_since
from arm_backend.metadata.sources import Kind

_SEARCH_KIND: Mapping[IdentifyProfileId, Kind] = MappingProxyType(
    {IdentifyProfileId.MOVIE: "movie", IdentifyProfileId.TV: "tv"}
)


class WeightedSearchStrategy:
    id = "weighted_search"

    def applies_to(self, facts: DiscFacts, cfg: Config) -> str | None:
        return None if self.planned_queries(facts) else "no searchable title"

    def planned_queries(self, facts: DiscFacts) -> tuple[SearchQuery, ...]:
        return build_queries(facts)

    async def run(self, facts: DiscFacts, providers: ProviderCalls) -> StrategyResult:
        mark = len(providers.attempts)
        profiles = [p for p in candidate_profiles(facts) if p in _SEARCH_KIND]
        queries = self.planned_queries(facts)
        kinds = tuple(_SEARCH_KIND[p] for p in profiles)
        # The most likely profile pre-scores which candidates are worth detail and aka calls.
        found = await retrieve(facts, queries, kinds, providers, profile=PROFILES[profiles[0]])
        return StrategyResult(self.id, found, False, attempts_since(providers, mark), queries)
