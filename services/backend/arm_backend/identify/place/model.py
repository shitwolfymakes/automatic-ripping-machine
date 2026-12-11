"""Shared types for placers: what a placer receives and what it returns."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

from arm_common import Config
from arm_common.enums import MediaType, TrackRole
from arm_common.schemas import ExternalIds

from arm_backend.identify.facts.model import DiscFacts
from arm_backend.identify.work.model import WorkVerdict
from arm_backend.identity.episodes.continuity import SiblingDisc
from arm_backend.identity.episodes.source import EpisodeSource

Round = Literal["scan", "post_rip"]
PlacementStatus = Literal["ok", "miss", "skipped", "error"]


@dataclass(frozen=True)
class TrackPlacement:
    """What a placer decided for one track; `None` fields are left undecided."""

    role: TrackRole | None = None
    season: int | None = None
    episode: int | None = None
    episode_end: int | None = None
    episode_name: str | None = None
    title: str | None = None
    edition: str | None = None
    filename: str | None = None
    selected: bool | None = None
    confidence: float | None = None


@dataclass(frozen=True)
class JobPlacement:
    """Job-level outcome of a placer: the season and disc number it settled on."""

    season: int | None = None
    disc_number: int | None = None


@dataclass(frozen=True)
class PlacementResult:
    """One placer's (one provider's) answer. `source` is the claim source id,
    e.g. `placement:disc_map` or `placement:episode_runtime:tmdb`; `tracks` is
    keyed by track ref."""

    method: str
    source: str
    round: Round
    status: PlacementStatus
    tracks: Mapping[str, TrackPlacement]
    job: JobPlacement
    margin: float | None
    hold_reasons: tuple[str, ...]
    evidence: Mapping[str, Any]
    alternatives: tuple[Mapping[str, Any], ...]
    # The request the result answers (show id, season, disc number, ...), stored as the claim set's inputs: an
    # error keeps the stored claims only for the same request.
    inputs: Mapping[str, Any] = field(default_factory=dict)

    @property
    def placed_refs(self) -> frozenset[str]:
        """Refs of the tracks this result gave a role."""
        return frozenset(ref for ref, placement in self.tracks.items() if placement.role is not None)


@dataclass(frozen=True)
class PlacementTrack:
    """A track as a placer sees it."""

    ref: str
    index: int
    seconds: int | None
    role: TrackRole | None
    placed_by_operator: bool
    excluded: bool
    first_clip: int | None
    # The claim source that set `role`; None when no source has (or the operator did).
    role_source: str | None = None


@dataclass(frozen=True)
class PlacementContext:
    """Snapshot of the job a placer works from; holds no session."""

    cfg: Config
    job_id: str
    tracks: tuple[PlacementTrack, ...]
    season: int | None
    disc_number: int | None
    disc_total: int | None
    show_ids: ExternalIds
    # Season -> the sibling discs of the same show in that season (a sibling job's season is a key even when it
    # holds no episodes yet: it still orders the season scan).
    siblings: Mapping[int, tuple[SiblingDisc, ...]]
    operator_placed: Mapping[int, frozenset[int]]
    # Provider ids (`tmdb`, `tvmaze`, `tvdb`): the operator's pinned episode provider, and the only one to ask
    # (`episode_runtime.provider_of` reads one from a claim source id).
    pinned: str | None
    only_source: str | None
    episode_providers: Mapping[str, EpisodeSource]
    # The pinned episode source's stored match tolerance (seconds); None uses the configured tolerance.
    tolerance_override: int | None = None
    # The job's current media type (an operator's choice included); None when unset.
    media_type: MediaType | None = None


class Placer(Protocol):
    """A way of placing tracks. `applies_to` returns None when the placer can
    run, else the reason it is skipped; `run` returns one result per provider."""

    @property
    def id(self) -> str: ...

    @property
    def round(self) -> Round: ...

    def applies_to(self, facts: DiscFacts, work: WorkVerdict | None, ctx: PlacementContext) -> str | None: ...

    async def run(
        self, facts: DiscFacts, work: WorkVerdict | None, ctx: PlacementContext
    ) -> tuple[PlacementResult, ...]: ...


def scan_result(
    method: str,
    tracks: dict[str, TrackPlacement],
    job: JobPlacement,
    evidence: dict[str, Any],
    status: PlacementStatus = "ok",
) -> tuple[PlacementResult, ...]:
    """The one result a scan-round placer returns."""
    return (
        PlacementResult(
            method=method,
            source=f"placement:{method}",
            round="scan",
            status=status,
            tracks=tracks,
            job=job,
            margin=None,
            hold_reasons=(),
            evidence=evidence,
            alternatives=(),
        ),
    )
