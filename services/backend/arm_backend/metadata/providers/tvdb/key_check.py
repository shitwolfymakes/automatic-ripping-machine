"""Whether TVDB accepts an API key."""

import httpx

from arm_backend.metadata.providers.tvdb.settings import api_base_url
from arm_backend.metadata.providers.registry import KEY_CHECK_TIMEOUT_SECONDS, KeyCheckOutcome, status_outcome


async def check_key(http: httpx.AsyncClient, key: str) -> KeyCheckOutcome:
    try:
        r = await http.post(
            f"{api_base_url()}/login",
            json={"apikey": key},
            timeout=KEY_CHECK_TIMEOUT_SECONDS,
        )
    except httpx.HTTPError as exc:
        return "error", str(exc)
    return status_outcome(r.status_code, "TVDB")
