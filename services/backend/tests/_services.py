"""Test helper: an ExternalHttp for one service with no real waiting."""

from collections.abc import Mapping
from dataclasses import replace

import httpx
from arm_common import ExternalService
from arm_backend.external_http import SERVICE_POLICIES, ExternalHttp, build_service_http
from arm_backend.metadata.dispatcher import MetadataDispatcher
from arm_backend.metadata.sources import OnlineSource, build_online_sources
from arm_backend.metadata.tvdb_session import TvdbSessions


async def _no_sleep(_seconds: float) -> None:
    return None


def svc(name: ExternalService, http: httpx.AsyncClient) -> ExternalHttp:
    """The service's handler over `http`, with no rate-limit or retry pauses."""
    policy = SERVICE_POLICIES[name]
    return ExternalHttp(http, name, replace(policy, min_interval_s=0.0), sleep=_no_sleep)


def online_sources(http: httpx.AsyncClient) -> dict[str, OnlineSource]:
    """Every online source over fresh handlers and a fresh TVDB session holder."""
    services = build_service_http(http)
    return build_online_sources(services, TvdbSessions(services[ExternalService.TVDB]))


def make_dispatcher(
    http: httpx.AsyncClient,
    *,
    sources: Mapping[str, OnlineSource] | None = None,
    services: dict[ExternalService, ExternalHttp] | None = None,
) -> MetadataDispatcher:
    """A dispatcher over `services` (fresh handlers by default); `sources`
    defaults to every online source."""
    services = services if services is not None else build_service_http(http)
    if sources is None:
        sources = build_online_sources(services, TvdbSessions(services[ExternalService.TVDB]))
    return MetadataDispatcher(http, services, sources)
