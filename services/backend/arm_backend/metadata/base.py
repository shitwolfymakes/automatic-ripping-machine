"""Result type and JSON helper every metadata provider client shares."""

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Literal

from arm_backend.external_http import LookupError, LookupMiss
from arm_common import ExternalService
from arm_common.schemas import ExternalIds
from arm_common.schemas.job_metadata import IdentityFacts


class MatchKind(StrEnum):
    """How a result was matched to the disc."""

    EXACT = "exact"
    TRACK_LAYOUT = "track_layout"  # a fuzzy match on the disc's track count and lengths


class LookupNoMatch(LookupMiss):
    """The provider searched and nothing fits: an answer, recorded as a miss."""


@dataclass(slots=True)
class MetadataResult:
    title: str
    year: int | None
    kind: Literal["movie", "tv", "music"]
    payload: dict[str, Any] = field(default_factory=dict)
    # Stamped by the dispatcher's _call wrapper (the one place that knows
    # which client produced the hit); None for results built outside it.
    provider: str | None = None
    match: MatchKind = MatchKind.EXACT
    external_ids: ExternalIds = field(default_factory=ExternalIds)
    # Each client computes its own renderable poster URL; None when it has none.
    poster_url: str | None = None
    overview: str | None = None
    # What the match picker shows; computed by the client that parsed the payload.
    facts: IdentityFacts | None = None


def first_str(*candidates: Any) -> str | None:
    for c in candidates:
        if isinstance(c, str) and c and c != "N/A":
            return c
        if isinstance(c, int):
            return str(c)
    return None


def object_body(body: Any, provider: ExternalService) -> dict[str, Any]:
    """A parsed JSON body as an object. A broken mirror can answer with a bare
    list; that raises `LookupError` (one provider's miss) instead of an
    AttributeError that would escape the dispatcher and fail identify."""
    if not isinstance(body, dict):
        raise LookupError(f"{provider} returned a non-object JSON response")
    return body
