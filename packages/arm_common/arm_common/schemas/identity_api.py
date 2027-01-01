"""Request/response schemas for the identity, match, pin and episode-browse
endpoints.

`IdentityView` is a read-shaped projection of `IdentityClaims` (stored
`identity_claims`) plus each track's currently-resolved values -- not the
stored claims themselves, which stay internal to the backend (`arm_common.
schemas.identity`).
"""

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

from arm_common.enums import TrackRole
from arm_common.schemas.identify import IdentifyReport, ReportPlacement
from arm_common.schemas.identity import ClaimStatus, TrackClaim


class SourceSummary(BaseModel):
    """One source's claims for a job, display-shaped."""

    status: ClaimStatus = "ok"
    detail: str | None = None
    run_at: datetime | None = None
    suggestion: bool = False
    inputs: dict[str, Any] = Field(default_factory=dict)
    alternatives: list[dict[str, Any]] = Field(default_factory=list)
    extra: dict[str, Any] = Field(default_factory=dict)
    # Why the provider behind an episode source cannot be asked under the current settings (switched off, no
    # key); None when it can, and for every other source.
    unusable_reason: str | None = None


class TrackIdentityView(BaseModel):
    """One track's currently-resolved identity values plus every source's
    competing proposal for it (`proposals`, keyed by source id)."""

    model_config = ConfigDict(from_attributes=True)

    track_id: str
    source_ref: str
    role: TrackRole | None = None
    title: str | None = None
    season: int | None = None
    episode_number: int | None = None
    episode_number_end: int | None = None
    episode_name: str | None = None
    custom_filename: str | None = None
    excluded: bool = False
    identity_provenance: dict[str, str] | None = None
    proposals: dict[str, TrackClaim] = Field(default_factory=dict)


class FieldProvenance(BaseModel):
    """One job identity field's current value and the source id that set it (None when nothing did)."""

    value: Any = None
    source: str | None = None


class PlacementConflictView(BaseModel):
    """A track the disc-scan and after-rip placements place differently; the disc-scan answer stays on it."""

    track_ref: str
    scan_source: str
    post_rip_source: str


class IdentityView(BaseModel):
    """`GET /api/jobs/{id}/identity` response: the job's identity fields with their provenance, the identify
    report and its placement summaries, every source's claims, each track's identity and the placement
    conflicts the resolver found."""

    fields: dict[str, FieldProvenance] = Field(default_factory=dict)
    report: IdentifyReport | None = None
    placements: list[ReportPlacement] = Field(default_factory=list)
    sources: dict[str, SourceSummary] = Field(default_factory=dict)
    pin: dict[str, str] = Field(default_factory=dict)
    tracks: list[TrackIdentityView] = Field(default_factory=list)
    conflicts: list[PlacementConflictView] = Field(default_factory=list)


class ReidentifyRequest(BaseModel):
    """`POST /api/jobs/{id}/identity/reidentify` body: `discard_manual` also drops the operator's own claims."""

    model_config = ConfigDict(extra="forbid")

    discard_manual: bool = False


class MatchRequest(BaseModel):
    """`POST /api/jobs/{id}/identity/match` body."""

    model_config = ConfigDict(extra="forbid")

    # The provider id of an episode source, or of the disc-map provider (its stored placement, no lookup; season,
    # disc and tolerance do not apply to it); none asks every episode source.
    source: str | None = None
    season: int | None = Field(default=None, ge=0)
    disc_number: int | None = Field(default=None, ge=1)
    tolerance: int | None = Field(default=None, ge=1, le=1800)
    apply: bool = False
    # Scan every season even when the job has one (the season picker's "all").
    scan_seasons: bool = False

    @model_validator(mode="after")
    def _season_xor_scan(self) -> "MatchRequest":
        if self.season is not None and self.scan_seasons:
            raise ValueError("season and scan_seasons are exclusive")
        return self


class MatchEntryView(BaseModel):
    """One title's episode match within a `MatchOutcomeView`."""

    source_ref: str
    season: int | None = None
    episode: int | None = None
    episode_end: int | None = None
    episode_name: str | None = None
    confidence: float | None = None


class MatchOutcomeView(BaseModel):
    """One provider's outcome from a `/identity/match` call."""

    source_id: str
    status: ClaimStatus = "ok"
    detail: str | None = None
    suggestion: bool = False
    coverage: float | None = None
    # Mean match confidence across this outcome's matched tracks; `None` when
    # none matched (a miss/skipped/error outcome, or "ok" with zero matches).
    score: float | None = None
    matches: list[MatchEntryView] = Field(default_factory=list)
    alternatives: list[dict[str, Any]] = Field(default_factory=list)


class PlacedTrackView(BaseModel):
    """One track's placement as a previewed apply would leave it."""

    role: TrackRole | None = None
    season: int | None = None
    episode_number: int | None = None
    episode_number_end: int | None = None
    episode_name: str | None = None


class MatchPreview(BaseModel):
    """`POST /api/jobs/{id}/identity/match` response, for both
    `apply=False` (a preview, nothing written) and `apply=True` (reflects the
    stored outcomes)."""

    outcomes: list[MatchOutcomeView] = Field(default_factory=list)
    # A preview's output path per track id as the apply would leave it, from the job's routed session; empty when
    # no session is routed, and on an apply.
    names: dict[str, str] = Field(default_factory=dict)
    # A preview's placement per track id as the apply would leave it: every track of the job, whichever source
    # ends up placing it. Empty on an apply.
    placements: dict[str, PlacedTrackView] = Field(default_factory=dict)


class EpisodeSummary(BaseModel):
    """One episode in an `EpisodeListView`."""

    number: int
    name: str | None = None
    runtime_s: int | None = None
    special: bool = False


class EpisodeListView(BaseModel):
    """`GET /api/jobs/{id}/identity/episodes` response."""

    source_id: str
    show_id: str
    season: int
    episodes: list[EpisodeSummary] = Field(default_factory=list)


class SeasonListView(BaseModel):
    """`GET /api/jobs/{id}/identity/seasons` response."""

    source_id: str
    show_id: str
    seasons: list[int]
