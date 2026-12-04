"""Result type and JSON helper every metadata provider client shares."""

from dataclasses import dataclass, field
from typing import Any, Literal

import httpx

from arm_backend.external_http import LookupError


@dataclass(slots=True)
class MetadataResult:
    title: str
    year: int | None
    kind: Literal["movie", "tv", "music"]
    payload: dict[str, Any] = field(default_factory=dict)
    # Stamped by the dispatcher's _call wrapper (the one place that knows
    # which client produced the hit); None for results built outside it.
    provider: str | None = None


def object_body(body: Any, provider: str) -> dict[str, Any]:
    """A parsed JSON body as an object. A broken mirror can answer with a bare
    list; that raises `LookupError` (one provider's miss) instead of an
    AttributeError that would escape the dispatcher and fail identify."""
    if not isinstance(body, dict):
        raise LookupError(f"{provider} returned a non-object JSON response")
    return body


def json_object(r: httpx.Response, provider: str) -> dict[str, Any]:
    """The body of a 200 as a JSON object.

    A proxy error page or captive portal answers 200 with HTML, and a broken
    mirror can answer with a bare list. Either raises `LookupError` (one
    provider's miss, which the dispatcher records and moves past) instead of a
    ValueError or AttributeError that would escape it and fail identify.
    """
    try:
        body = r.json()
    except ValueError as e:
        raise LookupError(f"{provider} returned a non-JSON response") from e
    if not isinstance(body, dict):
        raise LookupError(f"{provider} returned a non-object JSON response")
    return body
