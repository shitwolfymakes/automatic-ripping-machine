"""The identify report: the stored explanation of one identification (match, held candidate, shortlist,
attempts, placements). Written at identify and replaced by the next one."""

from datetime import datetime
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from arm_common.schemas.external_ids import ExternalIds

REPORT_MAX_CANDIDATES = 5
REPORT_MAX_ATTEMPTS = 20


class HoldReason(StrEnum):
    """Why an identified job is held for the operator (or, for `close`, routed as a miss)."""

    AUTO_APPLY_OFF = "auto_apply_off"
    CLOSE = "close"
    AMBIGUOUS_TOC = "ambiguous_toc"
    PREVIOUSLY_RIPPED = "previously_ripped"
    PLACEMENT_CONFLICT = "placement_conflict"
    EPISODE_HOLD = "episode_hold"


class WorkDisposition(StrEnum):
    """What was done with the work verdict. It is decided once (at identify, once a structure scan's title map
    lands, or by the operator's accept or resolve) and every later settle reads it back."""

    APPLIED = "applied"
    HELD = "held"
    AUTO_PICKED = "auto_picked"
    CLOSE_MISS = "close_miss"
    MISS = "miss"


class ReportTocCandidate(BaseModel):
    """One release that fits a CD's track layout, shown when several do."""

    model_config = ConfigDict(extra="allow")

    id: str | None = None
    title: str | None = None
    date: str | None = None
    artist: str | None = None


class ReportFeature(BaseModel):
    """One scoring feature of a candidate: its raw value, the profile's weight for it and a short note."""

    name: str
    value: float
    weight: float
    note: str


class ReportCandidate(BaseModel):
    title: str
    year: int | None = None
    kind: Literal["movie", "tv", "music"]
    provider: str | None = None
    provider_ref: str | None = None
    ids: ExternalIds = Field(default_factory=dict)
    poster_url: str | None = None
    # The record's runtime in minutes (an episode's for TV); None when the provider gave none.
    runtime_minutes: float | None = None
    score: float
    features: list[ReportFeature] = Field(default_factory=list)


class ReportCall(BaseModel):
    """One provider call the identify made; `ms` is 0 for an answer from the cache."""

    provider: str
    capability: str
    query: str | None = None
    status: Literal["ok", "miss", "error", "timeout"]
    count: int
    ms: int
    error: str | None = None


class ReportPlacement(BaseModel):
    """What one placer settled on, without its per-track detail."""

    method: str
    round: Literal["scan", "post_rip"]
    status: Literal["ok", "miss", "skipped", "error"]
    margin: float | None = None
    hold_reasons: list[str] = Field(default_factory=list)
    tracks_placed: int


class IdentifyReport(BaseModel):
    """Why the disc was identified as it was. `candidates` are best first (at most 5) and `attempts` at most 20."""

    version: Literal[1] = 1
    decision: Literal["exact", "accept", "shortlist", "no_match"]
    strategy: str | None = None
    profile: str | None = None
    candidates: list[ReportCandidate] = Field(default_factory=list, max_length=REPORT_MAX_CANDIDATES)
    # How many leading candidates a shortlist offers the operator (0 for any other decision).
    shortlist: int = 0
    runner_up: ReportCandidate | None = None
    thresholds: dict[str, float] = Field(default_factory=dict)
    queries: list[str] = Field(default_factory=list)
    attempts: list[ReportCall] = Field(default_factory=list, max_length=REPORT_MAX_ATTEMPTS)
    # The top candidate when it was held for the operator instead of applied.
    held: ReportCandidate | None = None
    hold_reasons: list[HoldReason] = Field(default_factory=list)
    # What was done with the work; None while it waits for the disc's title map.
    outcome: WorkDisposition | None = None
    # The shortlist's top row may be applied without the operator (when the auto-pick switch is on).
    auto_pickable: bool = False
    auto_picked: bool = False
    # The candidate (an index into `candidates`) the operator accepted; None until an accept, and again after a
    # resolve names the work some other way.
    picked: int | None = None
    # An exact match the disc's own text scores too low to agree with: it applies, and the card says so.
    text_disagrees: bool = False
    # The disc's own runtime in minutes (its feature, or one episode); None when the disc gave none.
    disc_runtime_minutes: float | None = None
    toc_candidates: list[ReportTocCandidate] = Field(default_factory=list)
    placements: list[ReportPlacement] = Field(default_factory=list)
    identified_at: datetime
