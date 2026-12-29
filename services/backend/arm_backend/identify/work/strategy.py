"""The work strategy interface, and the lookups the exact strategies share.

A strategy says whether it applies to a disc (None, or the reason it is skipped) and, when run, returns what it
found as a `StrategyResult` carrying the provider calls it made.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import replace
from typing import Any, Protocol

from arm_common.schemas.external_ids import CROSS_REFERENCE_ID
from arm_common import Config

from arm_backend.identify.facts.model import DiscFacts
from arm_backend.identify.work.model import ProviderCall, SearchQuery, StrategyResult, WorkCandidate
from arm_backend.identify.work.provider_calls import ProviderCalls
from arm_backend.identify.work.retrieve import build_candidate
from arm_backend.metadata.base import ProviderRecord, stamp_provider

_LOOKUP_IMDB = "lookup_imdb"


class WorkStrategy(Protocol):
    id: str

    def applies_to(self, facts: DiscFacts, cfg: Config) -> str | None:
        """None when the strategy applies to the disc; else why it is skipped."""
        ...

    def planned_queries(self, facts: DiscFacts) -> tuple[SearchQuery, ...]:
        """The searches `run` makes for the disc; empty for a strategy that searches no text."""
        ...

    async def run(self, facts: DiscFacts, providers: ProviderCalls) -> StrategyResult: ...


class NoQueriesStrategy:
    """`planned_queries` for a strategy that searches no disc text."""

    def planned_queries(self, facts: DiscFacts) -> tuple[SearchQuery, ...]:
        return ()


def attempts_since(providers: ProviderCalls, mark: int) -> tuple[ProviderCall, ...]:
    """The provider calls made after `mark` (a length of `providers.attempts`)."""
    return tuple(providers.attempts[mark:])


def found(strategy: str, providers: ProviderCalls, mark: int, *candidates: WorkCandidate) -> StrategyResult:
    """An exact result of `candidates`; not exact when there are none."""
    return StrategyResult(strategy, candidates, bool(candidates), attempts_since(providers, mark))


def record_candidate(result: ProviderRecord) -> WorkCandidate:
    """The candidate one provider record names."""
    return build_candidate(result.kind, [(result.ref.provider or "", result, 0)], result.ids)


async def first_hit(
    providers: ProviderCalls, candidates: Iterable[str], name: str, *args: Any, query_text: str
) -> ProviderRecord | None:
    """The first answer of capability `name` from the `candidates` providers that offer it, stamped with its
    provider; None when every one misses or fails."""
    for provider in candidates:
        if not providers.supports(provider, name):
            continue
        hit: ProviderRecord | None = await providers.call(provider, name, *args, query_text=query_text)
        if hit is not None:
            return stamp_provider(hit, provider)
    return None


async def lookup_imdb(providers: ProviderCalls, kind: str, imdb: str) -> ProviderRecord | None:
    """The work with IMDb id `imdb` from the providers of `kind`, in order, with the id kept on its record."""
    hit = await first_hit(providers, providers.ordered(kind), _LOOKUP_IMDB, imdb, query_text=imdb)
    if hit is None or hit.ids.get(CROSS_REFERENCE_ID):
        return hit
    return replace(hit, ids={**hit.ids, CROSS_REFERENCE_ID: imdb})
