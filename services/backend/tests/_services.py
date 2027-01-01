"""Test helper: an ExternalHttp for one service with no real waiting."""

from dataclasses import replace

import httpx

from arm_backend.external_http import ExternalHttp
from arm_backend.metadata.providers.registry import build_online_sources, build_service_http, build_sessions, specs
from arm_backend.metadata.sources import OnlineSource


async def _no_sleep(_seconds: float) -> None:
    return None


def svc(name: str, http: httpx.AsyncClient) -> ExternalHttp:
    """The provider service's handler over `http`, with no rate-limit or retry pauses."""
    policy = next(s.http_policy for s in specs() if s.service == name and s.http_policy is not None)
    return ExternalHttp(http, name, replace(policy, min_interval_s=0.0), sleep=_no_sleep)


def no_wait_services(http: httpx.AsyncClient) -> dict[str, ExternalHttp]:
    """One no-wait handler per registered provider service, over `http`."""
    return {s.service: svc(s.service, http) for s in specs() if s.service is not None}


def online_sources(http: httpx.AsyncClient, services: dict[str, ExternalHttp] | None = None) -> dict[str, OnlineSource]:
    """Every online source over `services` (fresh handlers by default) and fresh provider sessions."""
    services = services if services is not None else build_service_http(http)
    return build_online_sources(services, build_sessions(services))
