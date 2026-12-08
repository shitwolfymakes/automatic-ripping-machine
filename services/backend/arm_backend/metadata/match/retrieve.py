"""Collect the provider candidates a disc's queries find, merged across providers (spec 3).

One identify spends at most `MAX_LIST_CALLS` list searches, `MAX_DETAIL_CALLS` detail calls and one year-filtered
TMDb retry (D63, D70). A list call is each query against each enabled source for a kind, through the providers'
own `search_candidates` capability; a detail call fills the runtime of a promising candidate that has none.
Calls run in parallel through each provider's shared `ExternalHttp` handler (its rate limit and retries), each
bounded by the provider call deadline, and a source that fails drops out of that step.
Answers are cached for an hour (errors never), so a re-identify of the same disc costs no provider call.

Providers' results are merged into one `Candidate` per title: on a shared IMDb id, else on the same content
tokens, kind and a year within one. Pure scoring lives in `score.py`; this module only fetches and merges.
"""

from __future__ import annotations

import asyncio
import copy
from collections.abc import Callable, Coroutine, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any, Literal

from arm_common import Config
from arm_common.enums import MediaType

from arm_backend.external_http import DEFAULT_TIMEOUT_S, LookupError, LookupMiss, LookupTimeout, call_deadline
from arm_backend.metadata.base import MetadataResult
from arm_backend.metadata.details_cache import TtlCache
from arm_backend.metadata.match.evidence import DiscEvidence
from arm_backend.metadata.match.queries import Query
from arm_backend.metadata.match.score import Candidate, rank_candidates, score_candidate
from arm_backend.metadata.match.tokens import candidate_tokens
from arm_backend.metadata.source_selection import sources_for
from arm_backend.metadata.sources import Kind, OnlineSource, capability

MAX_LIST_CALLS = 12
MAX_DETAIL_CALLS = 3
MAX_YEAR_RETRIES = 1
LIST_LIMIT = 10
# A candidate is worth a detail call only when its text, year and kind already score this much (spec 3.2).
DETAIL_PRESCORE_MIN = 25.0
# A year at least this reliable that no unfiltered result carries gets one year-filtered TMDb retry.
YEAR_RETRY_MIN_RELIABILITY = 0.8
# p_tv at or above (below) these searches TV (movies) only.
TV_ONLY_P_TV = 0.75
MOVIE_ONLY_P_TV = 0.25

# Each call's own deadline; the wait_for around it only fires for a provider that ignores it.
PROVIDER_TIMEOUT_SECONDS = DEFAULT_TIMEOUT_S
SAFETY_SLACK_S = 1.0
CACHE_TTL_SECONDS = 3600.0
CACHE_ENTRIES = 512

Step = Literal["list", "detail"]
Outcome = Literal["hit", "miss", "timeout", "error"]
# (source id, kind, step, outcome, detail text): one provider call the retriever made.
AttemptSink = Callable[[str, Kind, Step, Outcome, str], None]
# The ids a merged candidate carries, by `ExternalIds` field name.
_ID_NAMES = ("tmdb", "imdb", "tvdb", "tvmaze")


def plan_kinds(p_tv: float) -> tuple[Kind, ...]:
    """The kinds to search: TV only for a TV-looking disc, movies only for a movie-looking one, else both."""
    if p_tv >= TV_ONLY_P_TV:
        return ("tv",)
    if p_tv <= MOVIE_ONLY_P_TV:
        return ("movie",)
    return ("movie", "tv")


def other_kind(kinds: Sequence[Kind]) -> Kind | None:
    """The kind the second pass searches: the one the first pass skipped; None when it searched both."""
    if len(kinds) != 1:
        return None
    return "tv" if kinds[0] == "movie" else "movie"


@dataclass
class Budget:
    """What one identify may still spend, and what it spent. Shared by both passes."""

    list_left: int = MAX_LIST_CALLS
    detail_left: int = MAX_DETAIL_CALLS
    retry_left: int = MAX_YEAR_RETRIES
    list_calls: int = 0
    detail_calls: int = 0
    cached: int = 0

    def take_list(self) -> bool:
        if self.list_left <= 0:
            return False
        self.list_left -= 1
        self.list_calls += 1
        return True

    def spend_detail(self) -> None:
        """Count one detail call. The caller already capped the targets at `detail_left`."""
        self.detail_left -= 1
        self.detail_calls += 1

    def spend_retry(self) -> None:
        """Count the year retry. The caller already checked `retry_left`."""
        self.retry_left -= 1
        self.list_calls += 1


@dataclass(frozen=True)
class Retrieved:
    """A merged candidate and the highest-ranked provider's own result, which an apply reads."""

    candidate: Candidate
    result: MetadataResult


@dataclass
class _Group:
    kind: Kind
    # Source id -> that source's result, in the order the sources first contributed.
    members: dict[str, MetadataResult] = field(default_factory=dict)

    def ids(self) -> dict[str, str]:
        merged: dict[str, str] = {}
        for source_id, result in self.members.items():
            for name, value in ids_of(result).items():
                merged.setdefault(name, value)
        return merged


def ids_of(result: MetadataResult) -> dict[str, str]:
    """The ids a provider's result carries, under the names `tmdb`, `imdb`, `tvdb`, `tvmaze`."""
    ids = result.external_ids
    return {name: value for name in _ID_NAMES if (value := getattr(ids, name))}


def _years_compatible(a: int | None, b: int | None) -> bool:
    return a is None or b is None or abs(a - b) <= 1


def _same_entry(source_id: str, result: MetadataResult, group: _Group) -> bool | None:
    """True when `result` is an entry the group's own source already holds, None when it cannot join the group."""
    held = group.members.get(source_id)
    if held is None:
        return False
    mine, theirs = result.provider_ref, held.provider_ref
    return True if mine is not None and mine == theirs else None


def _belongs(source_id: str, result: MetadataResult, group: _Group) -> bool:
    imdb = result.external_ids.imdb
    group_imdb = group.ids().get("imdb")
    if imdb and group_imdb:
        return imdb == group_imdb
    first = next(iter(group.members.values()))
    return _years_compatible(result.year, first.year) and candidate_tokens(result.title) == candidate_tokens(
        first.title
    )


def _add(groups: list[_Group], kind: Kind, source_id: str, result: MetadataResult) -> None:
    """Fold one provider result into the first group it belongs to, or start a new one."""
    result.provider = source_id
    for group in groups:
        if group.kind != kind:
            continue
        same = _same_entry(source_id, result, group)
        if same:
            return
        if same is False and _belongs(source_id, result, group):
            group.members[source_id] = result
            return
    groups.append(_Group(kind, {source_id: result}))


def _remerge(groups: list[_Group]) -> list[_Group]:
    """After details: groups that share an IMDb id are one title."""
    merged: list[_Group] = []
    for group in groups:
        imdb = group.ids().get("imdb")
        target = next(
            (
                m
                for m in merged
                if imdb
                and m.kind == group.kind
                and m.ids().get("imdb") == imdb
                and not set(m.members) & set(group.members)
            ),
            None,
        )
        if target is None:
            merged.append(group)
        else:
            target.members.update(group.members)
    return merged


class Retriever:
    """Fetches and merges candidates for one disc at a time; one instance (and cache) per dispatcher."""

    def __init__(
        self,
        sources: Mapping[str, OnlineSource],
        *,
        cache: TtlCache[Any, Any] | None = None,
        timeout: float = PROVIDER_TIMEOUT_SECONDS,
        on_attempt: AttemptSink | None = None,
    ) -> None:
        self._sources = sources
        self._cache: TtlCache[Any, Any] = cache if cache is not None else TtlCache(CACHE_TTL_SECONDS, CACHE_ENTRIES)
        self._timeout = timeout
        self._sink = on_attempt

    # -- public --------------------------------------------------------------------------------------------------

    async def search(
        self,
        cfg: Config,
        ev: DiscEvidence,
        queries: Sequence[Query],
        kinds: Sequence[Kind],
        budget: Budget,
    ) -> list[Retrieved]:
        """The merged candidates of `queries` over `kinds`, one pass. `budget` carries across passes."""
        groups: list[_Group] = []
        ranks = {kind: {str(s.id): i for i, s in enumerate(sources_for(cfg, kind, self._sources))} for kind in kinds}
        await self._list_step(cfg, queries, kinds, budget, groups)
        await self._year_retry(cfg, ev, queries, kinds, budget, groups)
        groups = await self._detail_step(cfg, ev, budget, groups)
        return [self._retrieved(g, ranks[g.kind]) for g in groups]

    # -- calls ---------------------------------------------------------------------------------------------------

    def _note(self, source_id: str, kind: Kind, step: Step, outcome: Outcome, detail: str) -> None:
        if self._sink is not None:
            self._sink(source_id, kind, step, outcome, detail)

    async def _guarded(self, source_id: str, kind: Kind, step: Step, detail: str, coro: Any) -> Any:
        """Await one provider call within its deadline. None on a miss, a timeout or an error."""
        try:
            # The handler reads the deadline from the context when the call runs.
            with call_deadline(self._timeout):
                result = await asyncio.wait_for(coro, timeout=self._timeout + SAFETY_SLACK_S)
        except asyncio.TimeoutError, LookupTimeout:
            self._note(source_id, kind, step, "timeout", detail)
            return None
        except LookupMiss:
            # The provider searched and found nothing: an answer, not a fault.
            self._note(source_id, kind, step, "miss", detail)
            return None
        except LookupError:
            self._note(source_id, kind, step, "error", detail)
            return None
        self._note(source_id, kind, step, "hit" if result else "miss", detail)
        return result

    @staticmethod
    def _list_key(source_id: str, kind: Kind, text: str, year: int | None) -> tuple[Any, ...]:
        return ("list", source_id, kind, tuple(sorted(candidate_tokens(text))), year)

    def _cached(self, key: tuple[Any, ...], budget: Budget, call: tuple[str, Kind, Step, str]) -> Any:
        """A copy of the cached answer to `call` (source, kind, step, detail), or None. A cached answer is reported
        to the attempt sink like a live one, so a re-identify of a missed disc still says why it missed."""
        found = self._cache.get(key)
        if found is None:
            return None
        budget.cached += 1
        self._note(*call[:3], "hit" if found else "miss", call[3])
        return copy.deepcopy(found)

    def _remember(self, key: tuple[Any, ...], value: Any) -> None:
        self._cache.put(key, copy.deepcopy(value))

    async def _list_call(
        self, source: OnlineSource, cfg: Config, kind: Kind, text: str, year: int | None
    ) -> list[MetadataResult] | None:
        search = capability(source, "search_candidates")
        if search is None:
            return None
        extra: dict[str, Any] = {"year": year} if year is not None else {}
        found: list[MetadataResult] | None = await self._guarded(
            source.id, kind, "list", text, search(cfg, kind, text, LIST_LIMIT, enrich=False, **extra)
        )
        # A successful empty answer is cacheable; a failure is not, and says so by returning None.
        return found

    async def _list_step(
        self, cfg: Config, queries: Sequence[Query], kinds: Sequence[Kind], budget: Budget, groups: list[_Group]
    ) -> None:
        slots: list[tuple[Kind, str, list[MetadataResult] | None, Any]] = []
        for query in queries:
            for kind in kinds:
                for source in sources_for(cfg, kind, self._sources):
                    key = self._list_key(source.id, kind, query.text, None)
                    cached = self._cached(key, budget, (source.id, kind, "list", query.text))
                    if cached is not None:
                        slots.append((kind, source.id, cached, None))
                    elif budget.take_list():
                        slots.append(
                            (kind, source.id, None, (key, self._list_call(source, cfg, kind, query.text, None)))
                        )
        await self._fill(slots, groups)

    async def _fill(
        self, slots: list[tuple[Kind, str, list[MetadataResult] | None, Any]], groups: list[_Group]
    ) -> None:
        pending = [slot[3][1] for slot in slots if slot[3] is not None]
        answers = iter(await asyncio.gather(*pending))
        for kind, source_id, cached, pending_call in slots:
            found = cached
            if pending_call is not None:
                found = next(answers)
                if found is not None:
                    self._remember(pending_call[0], found)
            for result in found or []:
                _add(groups, kind, source_id, result)

    async def _year_retry(
        self,
        cfg: Config,
        ev: DiscEvidence,
        queries: Sequence[Query],
        kinds: Sequence[Kind],
        budget: Budget,
        groups: list[_Group],
    ) -> None:
        """D70: one TMDb movie search filtered by a trusted year, when no unfiltered result carries that year."""
        strong = [y for y in ev.years if y.reliability >= YEAR_RETRY_MIN_RELIABILITY]
        tmdb = next((s for s in sources_for(cfg, "movie", self._sources) if s.id == "tmdb"), None)
        if not strong or not queries or tmdb is None or "movie" not in kinds or budget.retry_left <= 0:
            return
        year = strong[0].year
        if any(m.year == year for g in groups if g.kind == "movie" for m in g.members.values()):
            return
        key = self._list_key("tmdb", "movie", queries[0].text, year)
        found = self._cached(key, budget, ("tmdb", "movie", "list", queries[0].text))
        if found is None:
            budget.spend_retry()
            found = await self._list_call(tmdb, cfg, "movie", queries[0].text, year)
            if found is not None:
                self._remember(key, found)
        for result in found or []:
            _add(groups, "movie", "tmdb", result)

    # -- details -------------------------------------------------------------------------------------------------

    @staticmethod
    def _has_runtime_evidence(ev: DiscEvidence) -> bool:
        return ev.runtime is not None and bool(ev.runtime.feature_minutes or ev.runtime.episode_minutes)

    def _detail_target(self, cfg: Config, group: _Group) -> tuple[OnlineSource, str] | None:
        """Where to ask for a group's runtime: TMDb by its id, else OMDb by IMDb id, else TVDB. TVmaze needs none."""
        enabled = {s.id for s in sources_for(cfg, group.kind, self._sources)}
        ids = group.ids()
        for source_id, key in (("tmdb", "tmdb"), ("omdb", "imdb"), ("tvdb", "tvdb")):
            source = self._sources.get(source_id)
            if source is not None and source_id in enabled and source_id in group.members and key in ids:
                return source, ids[key]
        return None

    def _group_candidate(self, group: _Group, ranks: Mapping[str, int]) -> Candidate:
        ordered = sorted(group.members.items(), key=lambda m: ranks.get(m[0], len(ranks)))
        best_id, best = ordered[0]
        tmdb = group.members.get("tmdb")
        # TMDb's runtime first: it states a film's full run where others may round.
        runtime = next(
            (m.runtime_minutes for m in ([tmdb] if tmdb else []) + [m for _, m in ordered] if m.runtime_minutes),
            None,
        )
        original = tmdb.original_title if tmdb is not None and tmdb.original_title != best.title else None
        return Candidate(
            title=best.title,
            kind=MediaType(group.kind),
            year=best.year,
            original_title=original,
            runtime_minutes=runtime,
            providers=tuple(sid for sid, _ in ordered),
            provider_rank=ranks.get(best_id, len(ranks)),
            ids=group.ids(),
        )

    def _retrieved(self, group: _Group, ranks: Mapping[str, int]) -> Retrieved:
        candidate = self._group_candidate(group, ranks)
        best = min(group.members, key=lambda sid: ranks.get(sid, len(ranks)))
        return Retrieved(candidate, group.members[best])

    def _to_enrich(self, cfg: Config, ev: DiscEvidence, budget: Budget, groups: list[_Group]) -> list[_Group]:
        """The top groups, best pre-score first, that lack a runtime and are worth a detail call."""
        if not self._has_runtime_evidence(ev) or budget.detail_left <= 0:
            return []
        scored = []
        for group in groups:
            ranks = {str(s.id): i for i, s in enumerate(sources_for(cfg, group.kind, self._sources))}
            candidate = self._group_candidate(group, ranks)
            if candidate.runtime_minutes is not None or self._detail_target(cfg, group) is None:
                continue
            scored.append((score_candidate(ev, replace(candidate, runtime_minutes=None)), group))
        keep = [(s, g) for s, g in scored if s.score >= DETAIL_PRESCORE_MIN]
        order = {id(s.candidate): i for i, s in enumerate(rank_candidates(ev, [s.candidate for s, _ in keep]))}
        keep.sort(key=lambda sg: order[id(sg[0].candidate)])
        return [g for _, g in keep[: budget.detail_left]]

    async def _detail_call(
        self, source: OnlineSource, cfg: Config, kind: Kind, provider_id: str
    ) -> MetadataResult | None:
        key = ("detail", source.id, kind, provider_id)
        details = capability(source, "details")
        if details is None:
            return None
        found: MetadataResult | None = await self._guarded(
            source.id, kind, "detail", provider_id, details(cfg, kind, provider_id)
        )
        if found is not None:
            self._remember(key, found)
        return found

    async def _detail_step(self, cfg: Config, ev: DiscEvidence, budget: Budget, groups: list[_Group]) -> list[_Group]:
        targets = self._to_enrich(cfg, ev, budget, groups)
        calls: list[tuple[_Group, str, MetadataResult | None, Coroutine[Any, Any, MetadataResult | None] | None]] = []
        for group in targets:
            target = self._detail_target(cfg, group)
            assert target is not None
            source, provider_id = target
            cached = self._cached(
                ("detail", source.id, group.kind, provider_id), budget, (source.id, group.kind, "detail", provider_id)
            )
            if cached is not None:
                calls.append((group, source.id, cached, None))
            else:
                budget.spend_detail()
                calls.append((group, source.id, None, self._detail_call(source, cfg, group.kind, provider_id)))
        answers = iter(await asyncio.gather(*(c[3] for c in calls if c[3] is not None)))
        for group, source_id, cached, pending in calls:
            found = next(answers) if pending is not None else cached
            if found is not None:
                found.provider = source_id
                group.members[source_id] = found
        return _remerge(groups)
