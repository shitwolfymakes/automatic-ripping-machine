"""Result type and JSON helper every metadata provider client shares."""

from dataclasses import dataclass, field
from typing import Any, Literal

from arm_backend.external_http import LookupError
from arm_common import ExternalService


@dataclass(slots=True)
class MetadataResult:
    title: str
    year: int | None
    kind: Literal["movie", "tv", "music"]
    payload: dict[str, Any] = field(default_factory=dict)
    # Stamped by the dispatcher's _call wrapper (the one place that knows
    # which client produced the hit); None for results built outside it.
    provider: str | None = None


def object_body(body: Any, provider: ExternalService) -> dict[str, Any]:
    """A parsed JSON body as an object. A broken mirror can answer with a bare
    list; that raises `LookupError` (one provider's miss) instead of an
    AttributeError that would escape the dispatcher and fail identify."""
    if not isinstance(body, dict):
        raise LookupError(f"{provider} returned a non-object JSON response")
    return body
