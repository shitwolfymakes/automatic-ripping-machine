"""Placement of an audio CD's tracks from the release the work step matched: track titles and selection."""

from __future__ import annotations

from typing import ClassVar

from arm_backend.identify.facts.model import DiscFacts
from arm_backend.identify.place.model import (
    JobPlacement,
    PlacementContext,
    PlacementResult,
    Round,
    TrackPlacement,
    scan_result,
)
from arm_backend.identify.work.model import WorkVerdict
from arm_backend.metadata.base import music_extension
from arm_common.schemas.music_extension import MusicExtension


def _matched_release(work: WorkVerdict | None) -> MusicExtension | None:
    """The music part of the work's top candidate; None without one."""
    top = work.top if work is not None else None
    return music_extension(top.candidate.result) if top is not None else None


class TrackListingPlacer:
    """Names the CD's tracks, in disc order, from the matched release's track list."""

    id: ClassVar[str] = "track_listing"
    round: ClassVar[Round] = "scan"

    def applies_to(self, facts: DiscFacts, work: WorkVerdict | None, ctx: PlacementContext) -> str | None:
        release = _matched_release(work)
        if release is None or release.music is None:
            return "no track listing"
        return None

    async def run(
        self, facts: DiscFacts, work: WorkVerdict | None, ctx: PlacementContext
    ) -> tuple[PlacementResult, ...]:
        release = _matched_release(work)
        music = release.music if release is not None else None
        listing = music.tracks if music is not None else []
        ordered = sorted(ctx.tracks, key=lambda v: v.index)
        tracks = {
            view.ref: TrackPlacement(title=entry.title, selected=True)
            for view, entry in zip(ordered, listing, strict=False)
        }
        disc_number = release.disc_number if release is not None else None
        return scan_result(self.id, tracks, JobPlacement(disc_number=disc_number), {"tracks": len(tracks)})
