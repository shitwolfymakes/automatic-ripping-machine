"""The `fingerprint` strategy: each of the disc's fingerprints looked up in the providers that declare its
algorithm; the first exact hit wins."""

from __future__ import annotations

from arm_common import Config

from arm_backend.identify.facts.model import DiscFacts
from arm_backend.identify.work.model import StrategyResult
from arm_backend.identify.work.provider_calls import ProviderCalls
from arm_backend.identify.work.strategy import NoQueriesStrategy, first_hit, found, record_candidate
from arm_backend.metadata.providers.registry import for_algo


def _lookups(facts: DiscFacts) -> tuple[tuple[str, str], ...]:
    """(algo, value) of each fingerprint on the disc that some provider looks up."""
    return tuple((algo, value) for algo, value in facts.ids.fingerprints.items() if value and for_algo(algo))


def _enabled(algo: str, cfg: Config) -> bool:
    return any(provider.configured(cfg) for provider in for_algo(algo))


def _no_lookup_reason(facts: DiscFacts) -> str:
    """Why there is nothing to look up: no fingerprint at all, or only ones no provider looks up (named)."""
    have = sorted(algo for algo, value in facts.ids.fingerprints.items() if value)
    if not have:
        return "no fingerprint"
    return f"no fingerprint for any provider's algorithm (have: {', '.join(have)})"


class FingerprintStrategy(NoQueriesStrategy):
    id = "fingerprint"

    def applies_to(self, facts: DiscFacts, cfg: Config) -> str | None:
        lookups = _lookups(facts)
        if not lookups:
            return _no_lookup_reason(facts)
        return None if any(_enabled(algo, cfg) for algo, _ in lookups) else "disabled"

    async def run(self, facts: DiscFacts, providers: ProviderCalls) -> StrategyResult:
        mark = len(providers.attempts)
        for algo, value in _lookups(facts):
            hit = await first_hit(
                providers, providers.fingerprinters(algo), "lookup_fingerprint", algo, value, query_text=value
            )
            if hit is not None:
                return found(self.id, providers, mark, record_candidate(hit))
        return found(self.id, providers, mark)
