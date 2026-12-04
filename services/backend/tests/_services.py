"""Test helper: an ExternalHttp for one service with no real waiting."""

from dataclasses import replace

import httpx
from arm_common import ExternalService
from arm_backend.external_http import SERVICE_POLICIES, ExternalHttp


async def _no_sleep(_seconds: float) -> None:
    return None


def svc(name: ExternalService, http: httpx.AsyncClient) -> ExternalHttp:
    """The service's handler over `http`, with no rate-limit or retry pauses."""
    policy = SERVICE_POLICIES[name]
    return ExternalHttp(http, name, replace(policy, min_interval_s=0.0), sleep=_no_sleep)
