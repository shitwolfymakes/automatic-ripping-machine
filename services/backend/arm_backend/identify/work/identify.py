"""Identify the work on a disc: run its media profiles' strategies in order and return one verdict.

Each strategy runs once, even when several profiles name it. The first exact result ends identification. Search results
are pooled: each candidate is scored under the profile of its own kind and the pool is judged once, under the
profile of the best candidate. The work that will be applied then gets the ids it lacks (`ids.fill_ids`). Identification
stops at `deadline` and returns what finished strategies found, with the searches the cut strategy planned and a
timeout attempt naming it.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from types import MappingProxyType

from arm_common import Config

from arm_backend.identify.facts.model import DiscFacts
from arm_backend.identify.profiles import PROFILES, IdentifyProfile, IdentifyProfileId, candidate_profiles
from arm_backend.identify.work.decide import decide_work
from arm_backend.identify.work.ids import fill_ids
from arm_backend.identify.work.model import (
    ProviderCall,
    AttemptStatus,
    SearchQuery,
    ScoredCandidate,
    StrategyResult,
    WorkMatchKind,
    WorkVerdict,
)
from arm_backend.identify.work.provider_calls import ProviderCalls
from arm_backend.identify.work.score import score
from arm_backend.identify.work.strategies import STRATEGIES
from arm_backend.identify.work.strategy import WorkStrategy, attempts_since

logger = logging.getLogger(__name__)

Judge = Callable[[Sequence[ScoredCandidate], IdentifyProfile], tuple[WorkMatchKind, bool]]


def _toc_shortlist(ranked: Sequence[ScoredCandidate], profile: IdentifyProfile) -> tuple[WorkMatchKind, bool]:
    """Several releases fit a CD's track layout: the operator chooses, never automatically."""
    return WorkMatchKind.SHORTLIST, False


# How each profile judges a pool of search candidates; profiles not listed use the weighted decision.
_JUDGES: Mapping[IdentifyProfileId, Judge] = MappingProxyType({IdentifyProfileId.MUSIC: _toc_shortlist})


def _strategy_ids(profiles: Sequence[IdentifyProfileId]) -> tuple[str, ...]:
    """Every strategy of `profiles`, in run order, each once."""
    return tuple(dict.fromkeys(sid for p in profiles for sid in PROFILES[p].strategies))


def _scored(facts: DiscFacts, result: StrategyResult) -> list[tuple[ScoredCandidate, str]]:
    return [(score(facts, c, PROFILES[IdentifyProfileId(c.kind)]), result.strategy) for c in result.candidates]


@dataclass
class _Identification:
    """What the identifier has gathered so far."""

    facts: DiscFacts
    profiles: tuple[IdentifyProfileId, ...]
    pool: list[tuple[ScoredCandidate, str]] = field(default_factory=list)
    queries: list[SearchQuery] = field(default_factory=list)
    attempts: list[ProviderCall] = field(default_factory=list)

    def add(self, result: StrategyResult) -> None:
        """Pool what a search strategy found."""
        self.pool.extend(_scored(self.facts, result))
        self._record(result)

    def _record(self, result: StrategyResult) -> None:
        self.queries.extend(result.queries)
        self.attempts.extend(result.attempts)

    def cut(self, strategy: WorkStrategy, partial: Sequence[ProviderCall], started: float) -> None:
        """The deadline stopped `strategy`: keep the searches it planned, the calls it made and the timeout."""
        self.queries.extend(strategy.planned_queries(self.facts))
        self.attempts.extend(partial)
        self.attempts.append(_identifier_call(strategy.id, "timeout", started, "identify deadline reached"))

    def exact(self, result: StrategyResult) -> WorkVerdict:
        """The verdict of an exact result: its candidate, scored under its kind's profile for the report."""
        self._record(result)
        candidate = result.candidates[0]
        profile = PROFILES[IdentifyProfileId(candidate.kind)]
        top = score(self.facts, candidate, profile)
        return self._verdict(WorkMatchKind.EXACT, result.strategy, profile, (top,), auto_pickable=False)

    def judged(self) -> WorkVerdict:
        """The verdict on the pool: best first, judged under the profile of the best candidate's kind."""
        if not self.pool:
            return self._no_match()
        ordered = sorted(self.pool, key=lambda s: -s[0].score)
        ranked = tuple(s for s, _ in ordered)
        profile = PROFILES[IdentifyProfileId(ranked[0].candidate.kind)]
        decision, pickable = _JUDGES.get(profile.id, decide_work)(ranked, profile)
        strategy = None if decision is WorkMatchKind.NO_MATCH else ordered[0][1]
        return self._verdict(decision, strategy, profile, ranked, auto_pickable=pickable)

    def _no_match(self) -> WorkVerdict:
        profile = PROFILES[self.profiles[0]] if self.profiles else None
        return self._verdict(WorkMatchKind.NO_MATCH, None, profile, (), auto_pickable=False)

    def _verdict(
        self,
        decision: WorkMatchKind,
        strategy: str | None,
        profile: IdentifyProfile | None,
        ranked: tuple[ScoredCandidate, ...],
        *,
        auto_pickable: bool,
    ) -> WorkVerdict:
        return WorkVerdict(
            decision=decision,
            strategy=strategy,
            profile=profile.id if profile else None,
            ranked=ranked,
            thresholds=profile.thresholds if profile else None,
            queries=tuple(self.queries),
            attempts=tuple(self.attempts),
            auto_pickable=auto_pickable,
            disc_runtime_minutes=self.facts.structure.runtime_minutes,
        )


def _identifier_call(strategy: str, status: AttemptStatus, started: float, error: str) -> ProviderCall:
    """The identifier's own record of how a strategy run ended early."""
    ms = round((time.monotonic() - started) * 1000)
    return ProviderCall("identify", "walk", strategy, status, 0, ms, error)


async def _run(
    strategy: WorkStrategy, facts: DiscFacts, providers: ProviderCalls, progress: _Identification, deadline: float
) -> StrategyResult | None:
    """What `strategy` found within the deadline; None when the deadline cut it (recorded on `progress`). A timeout of
    the strategy's own, or any other failure of it (a broken snapshot, a provider adapter bug), is an error result:
    identification goes on with the next strategy. A cancel is never caught."""
    mark, started = len(providers.attempts), time.monotonic()
    if started >= deadline:
        progress.cut(strategy, (), started)
        return None
    scope = asyncio.timeout(deadline - started)
    try:
        async with scope:
            return await strategy.run(facts, providers)
    except TimeoutError as exc:
        if scope.expired():
            progress.cut(strategy, attempts_since(providers, mark), started)
            return None
        return _failed(strategy, providers, mark, started, exc)
    except Exception as exc:
        logger.exception("identify: strategy %s failed", strategy.id)
        return _failed(strategy, providers, mark, started, exc)


def _failed(
    strategy: WorkStrategy, providers: ProviderCalls, mark: int, started: float, exc: Exception
) -> StrategyResult:
    """A strategy that failed: no candidates, its calls so far and the failure as an error attempt."""
    failed = _identifier_call(strategy.id, "error", started, str(exc) or type(exc).__name__)
    return StrategyResult(strategy.id, (), False, (*attempts_since(providers, mark), failed))


async def _with_ids(verdict: WorkVerdict, providers: ProviderCalls, deadline: float) -> WorkVerdict:
    """`fill_ids` within what is left of the deadline; the verdict unchanged, with the cut call, when it runs out."""
    mark = len(providers.attempts)
    try:
        async with asyncio.timeout(deadline - time.monotonic()):
            return await fill_ids(verdict, providers)
    except TimeoutError:
        return replace(verdict, attempts=verdict.attempts + attempts_since(providers, mark))


def _applicable(
    ids: Sequence[str], strategies: Mapping[str, WorkStrategy], facts: DiscFacts, cfg: Config
) -> Iterator[WorkStrategy]:
    """The strategies of `ids` that apply to the disc, in order; each skipped one is logged with its reason."""
    for sid in ids:
        strategy = strategies[sid]
        reason = strategy.applies_to(facts, cfg)
        if reason is None:
            yield strategy
        else:
            logger.info("identify: strategy %s skipped: %s", sid, reason)


async def identify_work(
    facts: DiscFacts,
    providers: ProviderCalls,
    cfg: Config,
    *,
    deadline: float,
    strategies: Mapping[str, WorkStrategy] = STRATEGIES,
) -> WorkVerdict:
    """The work verdict for `facts`. `deadline` is a `time.monotonic()` time; an identification still running then returns the
    verdict so far with a timeout attempt."""
    profiles = candidate_profiles(facts)
    progress = _Identification(facts, profiles)
    for strategy in _applicable(_strategy_ids(profiles), strategies, facts, cfg):
        result = await _run(strategy, facts, providers, progress, deadline)
        if result is None:
            break
        if result.exact:
            return await _with_ids(progress.exact(result), providers, deadline)
        progress.add(result)
    return await _with_ids(progress.judged(), providers, deadline)
