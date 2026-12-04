"""Test helper: an ExternalHttp for one service with no real waiting."""

import httpx
from arm_backend.external_http import SERVICE_POLICIES, ExternalHttp


async def _no_sleep(_seconds: float) -> None:
    return None


def svc(name: str, http: httpx.AsyncClient) -> ExternalHttp:
    """The service's handler over `http`, with no rate-limit or retry pauses."""
    policy = SERVICE_POLICIES[name]
    return ExternalHttp(http, type(policy)(name=name, min_interval_s=0.0), sleep=_no_sleep)
