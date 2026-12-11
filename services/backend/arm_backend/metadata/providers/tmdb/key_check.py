"""Whether TMDb accepts an API read access token."""

import httpx

from arm_backend.metadata.providers.tmdb.settings import api_base_url
from arm_backend.metadata.providers.registry import KEY_CHECK_TIMEOUT_SECONDS, KeyCheckOutcome, status_outcome


async def check_key(http: httpx.AsyncClient, key: str) -> KeyCheckOutcome:
    headers = {"Authorization": f"Bearer {key}", "Accept": "application/json"}
    try:
        r = await http.get(f"{api_base_url()}/configuration", headers=headers, timeout=KEY_CHECK_TIMEOUT_SECONDS)
    except httpx.HTTPError as exc:
        return "error", str(exc)
    return status_outcome(r.status_code, "TMDb")
