"""A work candidate (one title the providers returned, merged across providers) and its score."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Literal

from arm_common.schemas import ExternalIds

from arm_backend.identify.facts.model import TextSource
from arm_backend.identify.profiles import IdentifyProfileId, IdentifyThresholds
from arm_backend.metadata.base import ProviderRecord

QueryVariant = Literal["first_segment", "core", "core_no_year", "core_no_region"]
AttemptStatus = Literal["ok", "miss", "error", "timeout"]


@dataclass(frozen=True)
class SearchQuery:
    """One provider search text, read from one disc text."""

    text: str
    source: TextSource
    variant: QueryVariant


@dataclass(frozen=True)
class ProviderCall:
    """One provider call an identify made (or answered from the cache, with `ms` 0)."""

    provider: str
    capability: str
    # The search text or id the call was made with.
    query: str | None
    status: AttemptStatus
    # Results returned: rows of a list, 1 for a single record, names for akas.
    count: int
    ms: int
    error: str | None


@dataclass(frozen=True)
class CandidateMember:
    """One provider's record of the work; `rank` is its position in that provider's result list."""

    provider: str
    provider_ref: str
    title: str
    rank: int


@dataclass(frozen=True)
class WorkCandidate:
    kind: Literal["movie", "tv", "music"]
    title: str
    # Every other title and alias the providers gave.
    titles: tuple[str, ...]
    year: int | None
    end_year: int | None
    ids: ExternalIds
    # Runtimes in minutes as the providers report them (an episode's for TV).
    runtimes: tuple[float, ...]
    members: tuple[CandidateMember, ...]
    # ISO 3166 alpha-2 codes.
    origin_countries: tuple[str, ...]
    # The best member's record: what is applied to the job when this candidate wins.
    result: ProviderRecord


@dataclass(frozen=True)
class StrategyResult:
    """What one work strategy found: its candidates (best first), whether they are an exact match of the disc, the
    provider calls it made and the searches it ran."""

    strategy: str
    candidates: tuple[WorkCandidate, ...]
    exact: bool
    attempts: tuple[ProviderCall, ...]
    queries: tuple[SearchQuery, ...] = ()


@dataclass(frozen=True)
class ScoredFeature:
    name: str
    # The feature's raw value, before the profile's weight.
    value: float
    note: str


@dataclass(frozen=True)
class ScoredCandidate:
    candidate: WorkCandidate
    features: tuple[ScoredFeature, ...]
    score: float


class WorkMatchKind(StrEnum):
    # A strategy matched the disc by an exact id (content hash, fingerprint); never produced by `decide_work`.
    EXACT = "exact"
    ACCEPT = "accept"
    SHORTLIST = "shortlist"
    NO_MATCH = "no_match"


@dataclass(frozen=True)
class WorkVerdict:
    decision: WorkMatchKind
    # The strategy that produced the verdict; None when nothing matched.
    strategy: str | None
    profile: IdentifyProfileId | None
    # Best first.
    ranked: tuple[ScoredCandidate, ...]
    thresholds: IdentifyThresholds | None
    queries: tuple[SearchQuery, ...]
    attempts: tuple[ProviderCall, ...]
    # A shortlist whose top row may be applied without the operator.
    auto_pickable: bool
    # The disc's own runtime in minutes (see `DiscStructure.runtime_minutes`), for the report.
    disc_runtime_minutes: float | None = None

    @property
    def top(self) -> ScoredCandidate | None:
        return self.ranked[0] if self.ranked else None

    @property
    def runner_up(self) -> ScoredCandidate | None:
        return self.ranked[1] if len(self.ranked) > 1 else None

    @property
    def lead(self) -> float:
        """The top score minus the runner-up's (the runner-up counts 0 when alone); 0 when nothing was scored."""
        if self.top is None:
            return 0.0
        return self.top.score - (self.runner_up.score if self.runner_up else 0.0)
