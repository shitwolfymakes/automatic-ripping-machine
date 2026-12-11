"""Identification for router tests: the real orchestrator over a fake work identifier, with placement recorded (or run
for real), installed on a test app the way the backend's lifespan installs it."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from fastapi import FastAPI

from arm_common import Config
from arm_backend.identify.facts.model import DiscFacts
from arm_backend.identify.orchestrator import IdentifyOrchestrator
from arm_backend.identify.place.model import Placer
from arm_backend.identify.place.runner import PlacementRunner
from arm_backend.identify.profiles import PROFILES, IdentifyProfileId
from arm_backend.identify.stored import load_verdict
from arm_backend.identify.work.model import ProviderCall, ScoredCandidate, WorkMatchKind, WorkVerdict
from arm_backend.identify.work.provider_calls import ProviderCalls
from arm_backend.identify.work.strategy import record_candidate
from arm_backend.metadata.base import ProviderRecord, music_extension
from tests._fakes import FakeSession

# The score a fake verdict gives its rows: well over every profile's accept line.
HIT_SCORE = 90.0
TIMEOUT_ATTEMPT = ProviderCall("identify", "walk", None, "timeout", 0, 25000, "lookup took longer than 25 s")


class RecordingPlacement:
    """Records what the orchestrator asks of placement; nothing is placed."""

    def __init__(self) -> None:
        self.scheduled: list[tuple[str, str]] = []

    def schedule(self, job_id: str, *, reason: str) -> None:
        self.scheduled.append((job_id, reason))

    def invalidate(self, job_id: str) -> None:
        return None

    def release(self, job_id: str, rerun: bool = True) -> None:
        return None


def scored(result: ProviderRecord, score: float = HIT_SCORE) -> ScoredCandidate:
    return ScoredCandidate(record_candidate(result), (), score)


def verdict(
    decision: WorkMatchKind,
    rows: Sequence[ProviderRecord] = (),
    *,
    strategy: str | None = None,
    attempts: Sequence[ProviderCall] = (),
    scores: Sequence[float] = (),
    auto_pickable: bool = False,
) -> WorkVerdict:
    """A work verdict over `rows`, best first, scored `scores` (each `HIT_SCORE` when not given)."""
    profile = PROFILES[IdentifyProfileId(rows[0].kind)] if rows else None
    ranked = tuple(scored(r, scores[i] if i < len(scores) else HIT_SCORE) for i, r in enumerate(rows))
    return WorkVerdict(
        decision=decision,
        strategy=strategy if rows else None,
        profile=profile.id if profile else None,
        ranked=ranked,
        thresholds=profile.thresholds if profile else None,
        queries=(),
        attempts=tuple(attempts),
        auto_pickable=auto_pickable,
    )


def _hit_verdict(result: ProviderRecord, attempts: Sequence[ProviderCall]) -> WorkVerdict:
    """A found work: a CD's disc-id release (a layout match fitting several releases is a shortlist), else an
    accepted title search."""
    if result.kind != "music":
        return verdict(WorkMatchKind.ACCEPT, [result], strategy="weighted_search", attempts=attempts)
    release = music_extension(result)
    if release is not None and len(release.toc_candidates) > 1:
        return verdict(WorkMatchKind.SHORTLIST, [result], strategy="music_track_layout", attempts=attempts)
    return verdict(WorkMatchKind.EXACT, [result], strategy="music_disc_id", attempts=attempts)


@dataclass
class FakeWork:
    """Stands in for the work identifier: each identify gets the verdict its fields describe. `result` is a found
    work, `fingerprint_result` an exact fingerprint match (it wins), `shortlist` several close titles,
    `raise_timeout` an identification the identify deadline cut; nothing found is a miss with `attempts`."""

    result: ProviderRecord | None = None
    raise_timeout: bool = False
    attempts: Sequence[ProviderCall] = ()
    fingerprint_result: ProviderRecord | None = None
    shortlist: Sequence[ProviderRecord] = ()
    pickable: bool = False
    seen: list[DiscFacts] = field(default_factory=list)

    async def identify(
        self, facts: DiscFacts, providers: ProviderCalls, cfg: Config, *, deadline: float
    ) -> WorkVerdict:
        self.seen.append(facts)
        if self.raise_timeout:
            return verdict(WorkMatchKind.NO_MATCH, attempts=(*self.attempts, TIMEOUT_ATTEMPT))
        if self.fingerprint_result is not None:
            return verdict(WorkMatchKind.EXACT, [self.fingerprint_result], strategy="fingerprint")
        if self.result is not None:
            return _hit_verdict(self.result, self.attempts)
        if self.shortlist:
            scores = [HIT_SCORE - 30 - i for i in range(len(self.shortlist))]
            return verdict(
                WorkMatchKind.SHORTLIST,
                self.shortlist,
                strategy="weighted_search",
                attempts=self.attempts,
                scores=scores,
                auto_pickable=self.pickable,
            )
        return verdict(WorkMatchKind.NO_MATCH, attempts=self.attempts)


def _no_providers(cfg: Config) -> ProviderCalls:
    return ProviderCalls(cfg, {})


def orchestrator(
    hub: Any, placement: Any, *, work: FakeWork | None = None, providers: Any = _no_providers, identifier: Any = None
) -> IdentifyOrchestrator:
    """The orchestrator identifying with `identifier` when given, else with `work`'s fake identifier."""
    return IdentifyOrchestrator(hub, placement, providers, identifier=identifier or (work or FakeWork()).identify)


def install(
    app: FastAPI,
    *,
    work: FakeWork | None = None,
    placement: Any = None,
    providers: Any = _no_providers,
    identifier: Any = None,
) -> IdentifyOrchestrator:
    """Put identification on `app` over its WS hub: the orchestrator identifies with `identifier`, else `work`'s fake identifier;
    `placement` is recorded unless a runner is given."""
    runner = placement if placement is not None else RecordingPlacement()
    built = orchestrator(app.state.ws_hub, runner, work=work, providers=providers, identifier=identifier)
    app.state.identify, app.state.placement = built, runner
    return built


def placement_runner(
    db: FakeSession, holder: list[IdentifyOrchestrator], methods: dict[str, Placer] | None = None
) -> PlacementRunner:
    """A real runner over `db` that settles through `holder[0]` (set once the orchestrator is built); no episode
    providers."""

    async def settle(session: Any, job: Any, trigger: str) -> Any:
        return await holder[0].settle(session, job, trigger)

    return PlacementRunner(
        lambda: db,  # type: ignore[arg-type,return-value]
        settle=settle,
        verdict_loader=load_verdict,
        episode_providers=lambda cfg: {},
        placers=methods,
    )


def install_with_runner(
    app: FastAPI, db: FakeSession, *, work: FakeWork | None = None, methods: dict[str, Placer] | None = None
) -> PlacementRunner:
    """Put identification on `app` with a real placement runner over `db`; tests drain it."""
    holder: list[IdentifyOrchestrator] = []
    runner = placement_runner(db, holder, methods)
    holder.append(install(app, work=work, placement=runner))
    return runner
