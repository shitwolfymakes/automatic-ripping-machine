"""Whether OMDb accepts an API key."""

import httpx

from arm_backend.metadata.providers.omdb.settings import api_base_url
from arm_backend.metadata.providers.registry import KEY_CHECK_TIMEOUT_SECONDS, KeyCheckOutcome, status_outcome


async def check_key(http: httpx.AsyncClient, key: str) -> KeyCheckOutcome:
    try:
        r = await http.get(
            api_base_url(),
            params={"apikey": key, "i": "tt0111161"},
            timeout=KEY_CHECK_TIMEOUT_SECONDS,
        )
    except httpx.HTTPError as exc:
        return "error", str(exc)
    if r.status_code != 200:
        return status_outcome(r.status_code, "OMDb")
    try:
        body = r.json()
    except ValueError as exc:
        return "error", f"omdb returned a non-JSON response: {exc}"
    if body.get("Response") == "True":
        return "ok", None
    if body.get("Response") == "False":
        return "invalid", body.get("Error", "omdb rejected the key")
    return "error", "omdb returned an unexpected response"
