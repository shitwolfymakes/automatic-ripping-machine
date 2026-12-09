"""Result type and JSON helper every metadata provider client shares."""

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Literal

from arm_backend.external_http import LookupError, LookupMiss
from arm_common import ExternalService
from arm_common.schemas import ExternalIds, MusicMeta
from arm_common.schemas.job_metadata import IdentityFacts, TocCandidate


class MatchKind(StrEnum):
    """How a result was matched to the disc."""

    EXACT = "exact"
    TRACK_LAYOUT = "track_layout"  # a fuzzy match on the disc's track count and lengths


class LookupNoMatch(LookupMiss):
    """The provider searched and nothing fits: an answer, recorded as a miss."""


@dataclass(slots=True, frozen=True)
class MusicRelease:
    """The MusicBrainz release facts a candidate shows, each None when the
    provider did not send a value of the right type."""

    release_type: str | None = None
    format: str | None = None
    country: str | None = None
    status: str | None = None
    track_count: int | None = None
    disc_count: int | None = None
    catalog_number: str | None = None
    barcode: str | None = None


@dataclass(slots=True)
class MetadataResult:
    title: str
    year: int | None
    kind: Literal["movie", "tv", "music"]
    raw: dict[str, Any] = field(default_factory=dict)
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
    # The provider's own id for this hit, set once by the client.
    provider_ref: str | None = None
    release: MusicRelease | None = None
    music: MusicMeta | None = None
    disc_number: int | None = None
    toc_candidates: list[TocCandidate] = field(default_factory=list)
    # The length the provider states, in minutes: a film's run, or a show's episode length. None when it states none.
    runtime_minutes: float | None = None
    # The title in its original language when the provider sends one that differs from `title` (TMDb).
    original_title: str | None = None

    @property
    def provider_id(self) -> str | None:
        """The id a candidate is looked up by: IMDb first, else the provider's own."""
        return self.external_ids.imdb or self.provider_ref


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
