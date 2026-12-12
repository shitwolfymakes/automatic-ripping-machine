"""Collect the work candidates a disc's queries find, merged across providers.

Each query is searched for each kind on each provider that serves it, through `ProviderCalls` (whose budget caps the
calls of one identify). Results merge into one candidate per work: on shared ids (IMDb's or any provider's own, all
that both state agreeing), else on the same folded title words, kind and a year within one. A group holds one record per provider; when a
second record of a provider shares an id with the group, the group keeps the record whose own id the other members
name. Then, in order: one year-filtered search (on the first provider whose
search takes a year for that kind) by a trusted disc year that no result carries; detail calls that fill the
runtime of the best-scoring candidates lacking one (when the disc has a runtime to compare); a re-merge of the
groups that share an id (some learnt from details); akas, from the first provider that answers them, for the best TV candidates.
Provider answers are cached for the process (errors never), so a re-identify costs no call.
"""

from __future__ import annotations

import asyncio
import copy
import re
from collections.abc import Coroutine, Sequence
from dataclasses import dataclass, field, replace
from typing import Any, Literal

from arm_common.schemas.external_ids import CROSS_REFERENCE_ID
from arm_common.countries import region_alias
from arm_common.schemas import ExternalIds
from arm_common.schemas.video_extension import VideoExtension

from arm_backend.identify.facts.model import DiscFacts, TextSource, fold_words
from arm_backend.identify.facts.parse import fold_tokens, region_suffix
from arm_backend.identify.profiles import RETRIEVAL, IdentifyProfile
from arm_backend.identify.work.model import CandidateMember, SearchQuery, WorkCandidate
from arm_backend.identify.work.provider_calls import ProviderCalls
from arm_backend.identify.work.score import score
from arm_backend.metadata.base import ProviderRecord, country_codes, other_titles, stamp_provider, video_extension
from arm_backend.metadata.details_cache import TtlCache
from arm_backend.metadata.providers.registry import ProviderSpec, kind_scoped_keys, spec, specs
from arm_backend.metadata.sources import Kind

_CACHE: TtlCache[tuple[Any, ...], Any] = TtlCache(RETRIEVAL.cache_seconds, RETRIEVAL.cache_entries)
_SEARCH = "search_candidates"
_AKAS = "akas"


def clear_cache() -> None:
    _CACHE.clear()


@dataclass
class _Hit:
    result: ProviderRecord
    # Position in the provider's result list.
    rank: int


@dataclass
class _Group:
    kind: Kind
    # Provider id -> its record of the work, in the order providers contributed.
    members: dict[str, _Hit] = field(default_factory=dict)

    def ids(self) -> ExternalIds:
        """Every member's ids; the first member stating a key wins."""
        merged: ExternalIds = {}
        for hit in self.members.values():
            merged = {**hit.result.ids, **merged}
        return merged


# --- cached calls -------------------------------------------------------------------------------------------------


async def _cached_call(
    providers: ProviderCalls,
    key: tuple[Any, ...],
    step: str,
    provider: str,
    name: str,
    *args: Any,
    query_text: str,
    **kwargs: Any,
) -> Any:
    """A copy of the cached answer, else a live call while `step` has budget left; None otherwise."""
    found = _CACHE.get(key)
    if found is not None:
        providers.record(provider, name, query_text, found)
        return copy.deepcopy(found)
    if not providers.budget.take(step):
        return None
    answer = await providers.call(provider, name, *args, query_text=query_text, **kwargs)
    if answer is not None:
        _CACHE.put(key, copy.deepcopy(answer))
    return answer


async def _search(
    providers: ProviderCalls, provider: str, kind: Kind, text: str, year: int | None = None
) -> list[ProviderRecord]:
    key = (_SEARCH, provider, kind, fold_words(text.casefold().split()), year, 1)
    extra: dict[str, Any] = {"year": year} if year is not None else {}
    step = "list" if year is None else "year_retry"
    found = await _cached_call(
        providers, key, step, provider, _SEARCH, kind, text, RETRIEVAL.list_rows, query_text=text, enrich=False, **extra
    )
    return found or []


# --- merge --------------------------------------------------------------------------------------------------------


# `Thing, The (1982)` -> article, head, the rest.
_TRAILING_ARTICLE_RE = re.compile(r"^(?P<head>.+?),\s*(?P<article>the|a|an)\b(?P<rest>.*)$", re.IGNORECASE)
_PAREN_YEAR_RE = re.compile(r"\((\d{4})\)")


def _article_first(title: str) -> str:
    """A title with a trailing article moved to the front (`Thing, The` -> `The Thing`)."""
    m = _TRAILING_ARTICLE_RE.match(title)
    return f"{m['article']} {m['head']}{m['rest']}" if m else title


def _title_key(title: str) -> tuple[tuple[str, ...], str | None]:
    """A provider title's folded words and region code."""
    title = _article_first(title)
    region = region_suffix(title)
    return fold_tokens(title), region_alias(region) if region else None


def _same_title(a: str, b: str) -> bool:
    """The same folded words, and regions that agree or are missing on one side (`The Office` ~ `The Office (US)`,
    never `The Office (UK)` ~ `The Office (US)`)."""
    (words_a, region_a), (words_b, region_b) = _title_key(a), _title_key(b)
    return words_a == words_b and (region_a == region_b or region_a is None or region_b is None)


def _row_year(result: ProviderRecord) -> int | None:
    """The row's year, else a parenthesised year in its title (`Battlestar Galactica (2003)`)."""
    if result.year is not None:
        return result.year
    m = _PAREN_YEAR_RE.search(result.title)
    return int(m[1]) if m else None


def _years_compatible(a: int | None, b: int | None) -> bool:
    return a is None or b is None or abs(a - b) <= 1


def _same_entry(provider: str, result: ProviderRecord, group: _Group) -> bool | None:
    """True when the group's own record from `provider` is this entry, None when it holds another one."""
    held = group.members.get(provider)
    if held is None:
        return False
    ref = result.ref.ref
    return True if ref is not None and ref == held.result.ref.ref else None


def _id_keys() -> tuple[str, ...]:
    """Every key a work's id is stated under: the cross-reference key, then each provider's own."""
    return tuple(dict.fromkeys([CROSS_REFERENCE_ID, *(s.id_key for s in specs() if s.id_key)]))


def _same_id(a: ExternalIds, b: ExternalIds, key: str, tags: dict[str, str]) -> bool:
    """Whether `a` and `b` state the same `key` id; a kind-scoped key also needs kind tags that agree when both
    state one."""
    tag = tags.get(key)
    tags_agree = tag is None or not a.get(tag) or not b.get(tag) or a[tag] == b[tag]
    return str(a[key]) == str(b[key]) and tags_agree


def _id_match(a: ExternalIds, b: ExternalIds) -> bool | None:
    """True when every id `a` and `b` both state is alike, False when any differs (a bad cross-reference, or a TV
    movie listed with its series' id), None when they state no id under a common key."""
    tags = dict(kind_scoped_keys())
    verdicts = [_same_id(a, b, key, tags) for key in _id_keys() if a.get(key) and b.get(key)]
    return all(verdicts) if verdicts else None


def _belongs(result: ProviderRecord, group: _Group) -> bool:
    shared = _id_match(result.ids, group.ids())
    if shared is not None:
        return shared
    first = next(iter(group.members.values())).result
    return _same_title(result.title, first.title) and _years_compatible(_row_year(result), _row_year(first))


def _own_id(result: ProviderRecord, provider: str) -> str | None:
    """The record's id under its provider's own key, else its ref."""
    found = spec(provider)
    value = result.ids.get(found.id_key) if found is not None and found.id_key else None
    return str(value) if value else result.ref.ref


def _named_ids(group: _Group, provider: str) -> set[str]:
    """The ids the group's members other than `provider`'s state under `provider`'s own key."""
    found = spec(provider)
    key = found.id_key if found is not None else None
    if not key:
        return set()
    return {str(h.result.ids[key]) for p, h in group.members.items() if p != provider and h.result.ids.get(key)}


def _offer(group: _Group, provider: str, hit: _Hit) -> None:
    """Fill `provider`'s slot of `group` with `hit`; a held record stays unless only `hit`'s own id is the one the
    group's other members name."""
    held = group.members.get(provider)
    if held is not None:
        named = _named_ids(group, provider)
        if _own_id(held.result, provider) in named or _own_id(hit.result, provider) not in named:
            return
    group.members[provider] = hit


def _add(groups: list[_Group], kind: Kind, provider: str, hit: _Hit) -> None:
    """Fold one provider record into the first group it belongs to, or start a new group."""
    hit = _Hit(stamp_provider(hit.result, provider), hit.rank)
    for group in groups:
        if group.kind != kind:
            continue
        same = _same_entry(provider, hit.result, group)
        if same:
            return
        if (same is None and _id_match(hit.result.ids, group.ids())) or (same is False and _belongs(hit.result, group)):
            _offer(group, provider, hit)
            return
    groups.append(_Group(kind, {provider: hit}))


def _add_rows(groups: list[_Group], kind: Kind, provider: str, rows: Sequence[ProviderRecord]) -> None:
    for rank, result in enumerate(rows):
        _add(groups, kind, provider, _Hit(result, rank))


def _shares_id(target: _Group, group: _Group) -> bool:
    return target.kind == group.kind and bool(_id_match(target.ids(), group.ids()))


def _remerge(groups: list[_Group]) -> list[_Group]:
    """Groups that share an id (some learnt from details) are one work; where both hold a record of one provider, the
    slot rule of `_offer` picks the one kept."""
    merged: list[_Group] = []
    for group in groups:
        target = next((m for m in merged if _shares_id(m, group)), None)
        if target is None:
            merged.append(group)
            continue
        for provider, hit in group.members.items():
            _offer(target, provider, hit)
    return merged


# --- candidates ---------------------------------------------------------------------------------------------------


def _states_full_runtime(result: ProviderRecord) -> bool:
    provider = spec(result.ref.provider) if result.ref.provider else None
    return provider is not None and provider.states_full_runtime


def _videos(results: Sequence[ProviderRecord]) -> list[VideoExtension]:
    """The video extensions of `results`, in order; a record without one is left out."""
    return [v for v in map(video_extension, results) if v is not None]


def _runtimes(results: Sequence[ProviderRecord]) -> tuple[float, ...]:
    """Every stated runtime, those of providers that state a film's full run (where others may round) first."""
    full_first = sorted(results, key=lambda r: not _states_full_runtime(r))
    return tuple(dict.fromkeys(float(v.runtime_minutes) for v in _videos(full_first) if v.runtime_minutes))


def _end_year(results: Sequence[ProviderRecord]) -> int | None:
    return next((v.facts.end_year for v in _videos(results) if v.facts is not None and v.facts.end_year), None)


def _titles(title: str, results: Sequence[ProviderRecord]) -> tuple[str, ...]:
    names = [r.title for r in results]
    aliases = [t for r in results for t in r.titles]
    return other_titles(title, *names, *aliases)


def build_candidate(
    kind: Literal["movie", "tv", "music"], hits: Sequence[tuple[str, ProviderRecord, int]], ids: ExternalIds
) -> WorkCandidate:
    """One work from its providers' records, best first: (provider id, record, rank in that provider's list)."""
    results = [result for _, result, _ in hits]
    best = results[0]
    return WorkCandidate(
        kind=kind,
        title=best.title,
        titles=_titles(best.title, results),
        year=best.year,
        end_year=_end_year(results),
        ids=ids,
        runtimes=_runtimes(results),
        members=tuple(CandidateMember(p, r.ref.ref or "", r.title, rank) for p, r, rank in hits),
        origin_countries=country_codes(*(c for v in _videos(results) for c in v.origin_countries)),
        result=best,
    )


def _candidate(group: _Group, providers: ProviderCalls) -> WorkCandidate:
    order = providers.ordered(group.kind)
    hits = sorted(group.members.items(), key=lambda m: order.index(m[0]))
    return build_candidate(group.kind, [(p, h.result, h.rank) for p, h in hits], group.ids())


def _by_prescore(
    facts: DiscFacts, profile: IdentifyProfile, pairs: list[tuple[Any, WorkCandidate]]
) -> list[tuple[float, Any]]:
    """(score, item) for each (item, candidate) of `pairs`, best score first."""
    scored = [(score(facts, cand, profile).score, item) for item, cand in pairs]
    return sorted(scored, key=lambda s: -s[0])


# --- steps --------------------------------------------------------------------------------------------------------


async def _list_step(
    queries: Sequence[SearchQuery], kinds: Sequence[Kind], providers: ProviderCalls, groups: list[_Group]
) -> None:
    calls = [
        (kind, provider, _search(providers, provider, kind, query.text))
        for query in queries
        for kind in kinds
        for provider in providers.ordered(kind)
        if providers.supports(provider, _SEARCH)
    ]
    answers = await asyncio.gather(*(call for _, _, call in calls))
    for (kind, provider, _), rows in zip(calls, answers, strict=True):
        _add_rows(groups, kind, provider, rows)


_RETRY_PREFERENCE = {"core_no_year": 0, "core_no_region": 1, "core": 2}


def _trusted_year(facts: DiscFacts) -> tuple[int, TextSource] | None:
    reliable = (t for t in facts.texts if t.years and t.year_reliability >= RETRIEVAL.year_retry_min_reliability)
    return next(((t.years[0], t.source) for t in reliable), None)


def _retry_query(queries: Sequence[SearchQuery], source: TextSource) -> SearchQuery:
    """The year's own text's query (else any query), preferring one without the year: the search filters on it."""
    own = [q for q in queries if q.source == source] or list(queries)
    return min(own, key=lambda q: _RETRY_PREFERENCE.get(q.variant, len(_RETRY_PREFERENCE)))


def _searches_by_year(provider: str, kind: Kind) -> bool:
    found = spec(provider)
    return found is not None and kind in found.year_search_kinds


def _year_search(kinds: Sequence[Kind], providers: ProviderCalls) -> tuple[Kind, str] | None:
    """The first (kind, provider) whose title search takes a year filter."""
    pairs = ((kind, provider) for kind in kinds for provider in providers.ordered(kind))
    return next(((kind, provider) for kind, provider in pairs if _searches_by_year(provider, kind)), None)


async def _year_retry(
    facts: DiscFacts,
    queries: Sequence[SearchQuery],
    kinds: Sequence[Kind],
    providers: ProviderCalls,
    groups: list[_Group],
) -> None:
    trusted = _trusted_year(facts)
    target = _year_search(kinds, providers) if trusted is not None and queries else None
    if trusted is None or target is None:
        return
    (year, source), (kind, provider) = trusted, target
    if any(h.result.year == year for g in groups if g.kind == kind for h in g.members.values()):
        return
    rows = await _search(providers, provider, kind, _retry_query(queries, source).text, year)
    _add_rows(groups, kind, provider, rows)


def _detail_routes() -> tuple[ProviderSpec, ...]:
    """Where a candidate's runtime is asked for: providers with refs of their own that answer details by an id key,
    in registration order."""
    return tuple(s for s in specs() if s.id_key and s.detail_key)


def _detail_target(group: _Group, providers: ProviderCalls) -> tuple[str, str] | None:
    ids = group.ids()
    enabled = providers.ordered(group.kind)
    routes = (
        (s.id, s.detail_key)
        for s in _detail_routes()
        if s.id in group.members and s.id in enabled and s.detail_key in ids
    )
    return next(((p, str(ids[key])) for p, key in routes if providers.supports(p, "details")), None)


async def _detail(providers: ProviderCalls, group: _Group, provider: str, provider_id: str) -> None:
    key = ("details", provider, group.kind, provider_id, None, 1)
    found = await _cached_call(
        providers, key, "detail", provider, "details", group.kind, provider_id, query_text=provider_id
    )
    if found is not None:
        group.members[provider] = _Hit(stamp_provider(found, provider), group.members[provider].rank)


def _detail_wanted(
    facts: DiscFacts, profile: IdentifyProfile, groups: list[_Group], providers: ProviderCalls
) -> list[Any]:
    """(group, provider, id) for each group lacking a runtime that scores enough without one, best first."""
    pairs = []
    for group in groups:
        cand = _candidate(group, providers)
        target = _detail_target(group, providers)
        if target is not None and not cand.runtimes:
            pairs.append(((group, *target), cand))
    ranked = _by_prescore(facts, profile, pairs)
    return [item for prescore, item in ranked if prescore >= RETRIEVAL.detail_prescore_min]


async def _detail_step(
    facts: DiscFacts, profile: IdentifyProfile, providers: ProviderCalls, groups: list[_Group]
) -> None:
    structure = facts.structure
    if not (structure.feature_seconds or structure.episode_seconds):
        return
    wanted = _detail_wanted(facts, profile, groups, providers)
    await asyncio.gather(*(_detail(providers, *item) for item in wanted))


def _aka_source(providers: ProviderCalls) -> str | None:
    """The first enabled TV provider that answers akas."""
    return next((p for p in providers.ordered("tv") if providers.supports(p, _AKAS)), None)


def _member_ref(cand: WorkCandidate, provider: str) -> str | None:
    return next((m.provider_ref for m in cand.members if m.provider == provider and m.provider_ref), None)


async def _akas(providers: ProviderCalls, provider: str, ref: str) -> tuple[str, ...]:
    key = (_AKAS, provider, "tv", ref, None, 1)
    found = await _cached_call(providers, key, _AKAS, provider, _AKAS, ref, query_text=ref)
    return tuple(found or ())


async def _with_akas(
    facts: DiscFacts, profile: IdentifyProfile, providers: ProviderCalls, cands: list[WorkCandidate]
) -> list[WorkCandidate]:
    """`cands` with the akas of the best-scoring TV candidates added to their titles."""
    provider = _aka_source(providers)
    if provider is None:
        return cands
    pairs = [(i, c) for i, c in enumerate(cands) if c.kind == "tv" and _member_ref(c, provider)]
    top = [i for _, i in _by_prescore(facts, profile, pairs)[: RETRIEVAL.aka_groups]]
    calls: list[Coroutine[Any, Any, tuple[str, ...]]] = [
        _akas(providers, provider, str(_member_ref(cands[i], provider))) for i in top
    ]
    found = dict(zip(top, await asyncio.gather(*calls), strict=True))
    return [_add_titles(c, found.get(i, ())) for i, c in enumerate(cands)]


def _add_titles(cand: WorkCandidate, extra: tuple[str, ...]) -> WorkCandidate:
    if not extra:
        return cand
    titles = other_titles(cand.title, *cand.titles, *extra)
    return replace(cand, titles=titles)


async def retrieve(
    facts: DiscFacts,
    queries: Sequence[SearchQuery],
    kinds: Sequence[Kind],
    providers: ProviderCalls,
    *,
    profile: IdentifyProfile,
) -> tuple[WorkCandidate, ...]:
    """The merged candidates `queries` find for `kinds`. `profile` pre-scores candidates for detail and aka calls."""
    groups: list[_Group] = []
    await _list_step(queries, kinds, providers, groups)
    await _year_retry(facts, queries, kinds, providers, groups)
    await _detail_step(facts, profile, providers, groups)
    cands = [_candidate(g, providers) for g in _remerge(groups)]
    return tuple(await _with_akas(facts, profile, providers, cands))
