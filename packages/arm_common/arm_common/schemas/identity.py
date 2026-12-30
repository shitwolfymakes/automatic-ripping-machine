"""Typed `jobs.metadata_json["identity_claims"]`: what each identity source
proposed for a job.

Field PRESENCE is meaningful in TrackClaim / JobClaim: an absent field means
"no opinion"; a field present with value null means "propose empty" (only the
`manual` source does this, when the operator clears a value). Always dump
with `exclude_unset=True` so presence survives storage.
"""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from arm_common.enums import TrackRole

ClaimStatus = Literal["ok", "miss", "skipped", "error"]

# claim field -> Track attribute. `selected` is stored inverted as `excluded`.
TRACK_CLAIM_FIELDS: dict[str, str] = {
    "role": "role",
    "title": "title",
    "edition": "edition",
    "season": "season",
    "episode": "episode_number",
    "episode_end": "episode_number_end",
    "episode_name": "episode_name",
    "filename": "custom_filename",
    "selected": "excluded",
}

# claim field -> Job attribute. JobClaim.title and JobClaim.year are search
# hints only and are deliberately NOT applied (job.title / job.year belong to
# identify / resolve).
JOB_CLAIM_FIELDS: dict[str, str] = {
    "season": "season",
    "disc_number": "disc_number",
    "disc_total": "disc_total",
}


class TrackClaim(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: TrackRole | None = None
    title: str | None = None
    edition: str | None = None
    season: int | None = None
    episode: int | None = None
    episode_end: int | None = None
    episode_name: str | None = None
    filename: str | None = None
    selected: bool | None = None
    confidence: float | None = None

    @field_validator("role", mode="before")
    @classmethod
    def _other_is_extra(cls, role: object) -> object:
        """`other` was folded into `extra` when the roles were widened (migration 0073 moved the track rows); a
        claim stored before then still reads."""
        return TrackRole.EXTRA if role == "other" else role


class JobClaim(BaseModel):
    model_config = ConfigDict(extra="forbid")

    season: int | None = None
    disc_number: int | None = None
    disc_total: int | None = None
    title: str | None = None
    # A release year a disc hint read (a bracketed year in the BDMT name or the
    # ISO file name). Hint only, like title: not in JOB_CLAIM_FIELDS.
    year: int | None = None


class SourceClaims(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run_at: datetime | None = None
    status: ClaimStatus = "ok"
    # True: stored for the operator to accept, never applied by the resolver.
    suggestion: bool = False
    detail: str | None = None
    inputs: dict[str, Any] = Field(default_factory=dict)
    job: JobClaim = Field(default_factory=JobClaim)
    tracks: dict[str, TrackClaim] = Field(default_factory=dict)
    alternatives: list[dict[str, Any]] = Field(default_factory=list)
    extra: dict[str, Any] = Field(default_factory=dict)


class IdentityClaims(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sources: dict[str, SourceClaims] = Field(default_factory=dict)
    # capability name -> source id the operator pinned for this job (e.g.
    # "episode"); a pinned source outranks its tier-mates in the resolver.
    pin: dict[str, str] = Field(default_factory=dict)
    # The winning episode source's result was held (a guess). Written by the
    # resolver on every run; the UI shows it amber and the ripper holds the
    # review countdown while it is true.
    unsure: bool = False
    # The operator cleared the episode match: the startup sweep must not
    # match the job again on its own. Any new episode result lifts it.
    episodes_cleared: bool = False
