"""Builds the identify orchestrator and its placement runner for the app: each needs the other (placement settles
through the orchestrator, the orchestrator schedules placement)."""

from __future__ import annotations

from collections.abc import Mapping
from functools import partial

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from arm_common import Config, Job

from arm_backend.external_http import ExternalHttp
from arm_backend.identify.decide import IdentifyDecision
from arm_backend.identify.orchestrator import IdentifyOrchestrator
from arm_backend.identify.place.runner import PlacementRunner
from arm_backend.identify.stored import load_verdict
from arm_backend.identify.work.provider_calls import ProviderCalls
from arm_backend.metadata.providers.registry import ProviderSessions, build_episode_providers
from arm_backend.metadata.sources import OnlineSource
from arm_backend.ws import WSHub


def build_identification(
    session_factory: async_sessionmaker[AsyncSession],
    hub: WSHub,
    services: Mapping[str, ExternalHttp],
    sessions: ProviderSessions,
    registry: Mapping[str, OnlineSource],
) -> tuple[IdentifyOrchestrator, PlacementRunner]:
    """The orchestrator over the online sources of `registry`, and the runner that places its jobs with the
    episode providers over `services` and the providers' shared `sessions`."""

    async def settle(session: AsyncSession, job: Job, trigger: str) -> IdentifyDecision:
        return await orchestrator.settle(session, job, trigger)

    runner = PlacementRunner(
        session_factory,
        settle=settle,
        verdict_loader=load_verdict,
        episode_providers=partial(build_episode_providers, services, sessions=sessions),
    )

    def providers(cfg: Config) -> ProviderCalls:
        return ProviderCalls.for_config(cfg, registry)

    orchestrator = IdentifyOrchestrator(hub, runner, providers)
    return orchestrator, runner
