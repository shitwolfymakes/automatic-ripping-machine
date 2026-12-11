"""Auto-pick: the top row of a close shortlist, asked of its provider again before it is applied. The same one
`details` call refetches a candidate the operator accepts."""

from __future__ import annotations

from dataclasses import replace
from typing import Literal

from arm_common.schemas import ExternalIds

from arm_backend.identify.work.model import WorkVerdict
from arm_backend.identify.work.provider_calls import ProviderCalls
from arm_backend.metadata.base import ProviderRecord, stamp_provider

DETAILS = "details"


async def refetch_record(
    providers: ProviderCalls,
    kind: Literal["movie", "tv", "music"],
    provider: str | None,
    ref: str | None,
    ids: ExternalIds,
) -> ProviderRecord | None:
    """The provider's full record of `ref` (one `details` call), filed under `provider` and `kind`; ids the record
    lacks keep `ids`. None when no provider record is named or the provider does not answer."""
    if not provider or not ref or not providers.supports(provider, DETAILS):
        return None
    found = await providers.call(provider, DETAILS, kind, ref, query_text=ref)
    if not isinstance(found, ProviderRecord):
        return None
    merged = {**ids, **found.ids}
    return replace(stamp_provider(found, provider), kind=kind, ids=merged)


async def refetch_top(providers: ProviderCalls, verdict: WorkVerdict) -> WorkVerdict | None:
    """`verdict` with its top row replaced by the provider's `details` record of it; None when the row names no
    provider record or the provider does not answer."""
    top = verdict.top
    if top is None:
        return None
    candidate, result = top.candidate, top.candidate.result
    found = await refetch_record(providers, candidate.kind, result.ref.provider, result.ref.ref, candidate.ids)
    if found is None:
        return None
    picked = replace(candidate, title=found.title, year=found.year, ids=found.ids, result=found)
    return replace(verdict, ranked=(replace(top, candidate=picked), *verdict.ranked[1:]))
