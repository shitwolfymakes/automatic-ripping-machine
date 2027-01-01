"""Fill the ids a matched work lacks (the cross-reference id and the ids its kind's providers declare fillable), so
every episode source can find it.

One call per identify, to the first enabled provider that fills ids, on the work that will be applied:
its external ids by that provider's own id when the work has one, else its record by IMDb id. The call is a
detail call of the identify budget; a failure leaves the ids as they are. Ids the work already has always win.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from arm_common.schemas.external_ids import CROSS_REFERENCE_ID
from arm_common.schemas import ExternalIds

from arm_backend.identify.work.model import WorkCandidate, WorkMatchKind, WorkVerdict
from arm_backend.identify.work.provider_calls import ProviderCalls
from arm_backend.identify.work.strategy import attempts_since
from arm_backend.metadata.base import ProviderRecord
from arm_backend.metadata.providers.registry import for_kind, with_capability

_BUDGET_STEP = "detail"
_EXTERNAL_IDS = "external_ids"
_APPLIED = frozenset({WorkMatchKind.EXACT, WorkMatchKind.ACCEPT})


def _applied_top(verdict: WorkVerdict) -> WorkCandidate | None:
    """The movie or TV candidate the verdict will apply: an exact or accepted match, or an auto-pickable top."""
    pickable = verdict.decision is WorkMatchKind.SHORTLIST and verdict.auto_pickable
    if verdict.top is None or not (verdict.decision in _APPLIED or pickable):
        return None
    return verdict.top.candidate if verdict.top.candidate.kind in ("movie", "tv") else None


def _wanted(kind: str) -> tuple[str, ...]:
    """The ids worth filling on a work of `kind`: the cross-reference id and its providers' fillable ids."""
    return (CROSS_REFERENCE_ID, *(s.id_key for s in for_kind(kind) if s.id_key and s.fillable))


def _missing(cand: WorkCandidate) -> bool:
    return any(not cand.ids.get(key) for key in _wanted(cand.kind))


def _request(cand: WorkCandidate, id_key: str, id_kind_key: str | None) -> tuple[str, tuple[str, ...]] | None:
    """The capability to ask a provider whose refs use `id_key` and its arguments: by its own id when that names a
    work of this kind, else by IMDb id."""
    ids = cand.ids
    own = ids.get(id_key)
    kind = ids.get(id_kind_key) if id_kind_key else None
    if own and kind in (None, cand.kind):
        return _EXTERNAL_IDS, (cand.kind, own)
    cross = ids.get(CROSS_REFERENCE_ID)
    return ("lookup_imdb", (cross,)) if cross else None


def _filler(providers: ProviderCalls, cand: WorkCandidate) -> tuple[str, str, tuple[str, ...]] | None:
    """(provider, capability, arguments) of the first enabled provider that fills ids and can be asked about
    `cand`."""
    for provider in with_capability("fills_ids"):
        if provider.id_key is None:
            continue
        request = _request(cand, provider.id_key, provider.id_kind_key)
        if request is not None and providers.supports(provider.id, request[0]):
            return provider.id, *request
    return None


def _ids_of(answer: Any, kind: str) -> ExternalIds | None:
    """The ids in an answer: an id set, or a record of the same kind of work."""
    if isinstance(answer, ProviderRecord):
        return answer.ids if answer.kind == kind else None
    return answer if isinstance(answer, dict) else None


async def _ask(providers: ProviderCalls, cand: WorkCandidate) -> ExternalIds | None:
    found = _filler(providers, cand)
    if found is None or not providers.budget.take(_BUDGET_STEP):
        return None
    provider, name, args = found
    return _ids_of(await providers.call(provider, name, *args, query_text=args[-1]), cand.kind)


def _with_ids(verdict: WorkVerdict, cand: WorkCandidate, ids: ExternalIds) -> WorkVerdict:
    filled = replace(cand, ids=ids, result=replace(cand.result, ids=ids))
    top = replace(verdict.ranked[0], candidate=filled)
    return replace(verdict, ranked=(top, *verdict.ranked[1:]))


async def fill_ids(verdict: WorkVerdict, providers: ProviderCalls) -> WorkVerdict:
    """`verdict` with the ids its applied work lacks filled in, and the call that asked for them."""
    cand = _applied_top(verdict)
    if cand is None or not _missing(cand):
        return verdict
    mark = len(providers.attempts)
    found = await _ask(providers, cand)
    asked = replace(verdict, attempts=verdict.attempts + attempts_since(providers, mark))
    return _with_ids(asked, cand, {**found, **cand.ids}) if found is not None else asked
