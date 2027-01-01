"""Filling the ids of the work an identify will apply."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import httpx
import pytest
from arm_common.schemas import ExternalIds

from arm_backend.identify.profiles import IdentifyProfileId
from arm_backend.identify.work.ids import fill_ids
from arm_backend.identify.work.model import ScoredCandidate, WorkMatchKind, WorkVerdict
from arm_backend.identify.work.provider_calls import ProviderCalls
from arm_backend.identify.work.strategy import record_candidate
from tests._provider_fakes import fake_sources
from tests._strategy_fakes import FakeSource, cfg, providers, result, returning
from arm_backend.metadata.base import ProviderRef

TV_IDS = {"imdb": "tt0071003", "tvdb": "77170", "tmdb": "5084", "tmdb_kind": "tv"}


def verdict(
    ids: ExternalIds,
    *,
    kind: str = "tv",
    decision: WorkMatchKind = WorkMatchKind.ACCEPT,
    auto_pickable: bool = False,
) -> WorkVerdict:
    cand = record_candidate(result("Kolchak", kind, 1974, ids=ids, ref=ProviderRef(provider="tmdb")))
    return WorkVerdict(
        decision,
        "weighted_search",
        IdentifyProfileId.TV,
        (ScoredCandidate(cand, (), 70.0),),
        None,
        (),
        (),
        auto_pickable,
    )


def _tmdb(calls: list[tuple[object, ...]] | None = None, **answers: Any) -> FakeSource:
    return FakeSource("tmdb", {"movie", "tv"}, **{name: returning(a, calls) for name, a in answers.items()})


def _ids(v: WorkVerdict) -> ExternalIds:
    assert v.top is not None
    assert v.top.candidate.ids == v.top.candidate.result.ids
    return v.top.candidate.ids


async def test_a_tmdb_id_asks_tmdb_for_the_rest_over_the_real_source() -> None:
    asked: list[str] = []

    def tmdb(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.path)
        return httpx.Response(200, json={"imdb_id": "tt0071003", "tvdb_id": 77170})

    prov = ProviderCalls.for_config(cfg(provider_settings={"tmdb": {"api_key": "k"}}), fake_sources(tmdb))
    filled = await fill_ids(verdict({"tmdb": "5084", "tmdb_kind": "tv"}), prov)
    assert _ids(filled) == TV_IDS
    assert asked == ["/3/tv/5084/external_ids"]
    assert [(a.provider, a.capability, a.status) for a in filled.attempts] == [("tmdb", "external_ids", "ok")]
    assert prov.budget.left["detail"] == 2


async def test_an_imdb_id_alone_asks_tmdb_by_imdb_id() -> None:
    calls: list[tuple[object, ...]] = []
    found = result("Kolchak", "tv", ids={"tmdb": "5084", "tmdb_kind": "tv"})
    filled = await fill_ids(verdict({"imdb": "tt0071003"}), providers(_tmdb(calls, lookup_imdb=found)))
    assert calls == [("tt0071003",)]
    assert _ids(filled) == {"imdb": "tt0071003", "tmdb": "5084", "tmdb_kind": "tv"}


async def test_a_tmdb_id_of_another_kind_is_not_asked_by() -> None:
    calls: list[tuple[object, ...]] = []
    prov = providers(_tmdb(calls, external_ids=TV_IDS, lookup_imdb=None))
    await fill_ids(verdict({"imdb": "tt1", "tmdb": "603", "tmdb_kind": "movie"}), prov)
    assert calls == [("tt1",)]


async def test_ids_already_held_win() -> None:
    held = {"imdb": "tt9", "tmdb": "5084", "tmdb_kind": "tv"}
    filled = await fill_ids(verdict(held), providers(_tmdb(external_ids=TV_IDS)))
    assert _ids(filled) == {"imdb": "tt9", "tvdb": "77170", "tmdb": "5084", "tmdb_kind": "tv"}


async def test_an_auto_pickable_shortlist_top_is_filled() -> None:
    v = verdict({"tmdb": "5084"}, decision=WorkMatchKind.SHORTLIST, auto_pickable=True)
    filled = await fill_ids(v, providers(_tmdb(external_ids=TV_IDS)))
    assert _ids(filled).get("tvdb") == "77170"


@pytest.mark.parametrize(
    "unfilled",
    [
        verdict({"tmdb": "5084"}, decision=WorkMatchKind.SHORTLIST),  # the operator chooses
        verdict({"tmdb": "5084"}, decision=WorkMatchKind.NO_MATCH),
        replace(verdict({}), ranked=()),
        verdict({"tmdb": "5084"}, kind="music"),
        verdict(TV_IDS),  # nothing missing
        verdict({"imdb": "tt1", "tmdb": "603"}, kind="movie"),  # a film has no TVDB id to miss
    ],
)
async def test_nothing_is_asked_when_nothing_will_be_applied_or_missing(unfilled: WorkVerdict) -> None:
    calls: list[tuple[object, ...]] = []
    filled = await fill_ids(unfilled, providers(_tmdb(calls, external_ids=TV_IDS)))
    assert filled is unfilled and calls == []


@pytest.mark.parametrize(
    ("ids", "tmdb", "budget"),
    [
        ({}, _tmdb(external_ids=TV_IDS), 3),  # nothing to ask by
        ({"tmdb": "5084"}, FakeSource("tmdb", {"movie", "tv"}), 3),  # TMDb lacks the capability
        ({"tmdb": "5084"}, _tmdb(external_ids=TV_IDS), 0),  # the detail budget is spent
    ],
)
async def test_no_call_without_an_id_a_capability_or_budget(ids: ExternalIds, tmdb: FakeSource, budget: int) -> None:
    prov = providers(tmdb)
    prov.budget.left["detail"] = budget
    unfilled = verdict(ids)
    filled = await fill_ids(unfilled, prov)
    assert _ids(filled) == ids and prov.attempts == []


@pytest.mark.parametrize(
    "answer",
    [None, result("Kolchak", "movie", ids={"tmdb": "1"}), "not ids"],
)
async def test_an_unusable_answer_keeps_the_ids_and_records_the_call(answer: object) -> None:
    filled = await fill_ids(verdict({"imdb": "tt1"}), providers(_tmdb(lookup_imdb=answer)))
    assert _ids(filled) == {"imdb": "tt1"}
    assert [a.capability for a in filled.attempts] == ["lookup_imdb"]
