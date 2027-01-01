"""Placement from the Blu-ray classifier's verdicts on a movie disc: a kept title as long as a feature is the
main film, any other kept title is an extra; the editions of a disc with several cuts are named."""

from __future__ import annotations

from typing import ClassVar

from arm_common.enums import TitleClass, TrackKind, TrackRole
from arm_common.models import Track
from arm_common.title_classes import KEPT_CLASSES, MAIN_FEATURE_MIN_SECONDS

from arm_backend.identify.facts.model import DiscFacts, StructureTitle
from arm_backend.identify.place.model import (
    JobPlacement,
    PlacementContext,
    PlacementResult,
    Round,
    TrackPlacement,
    scan_result,
)
from arm_backend.identify.work.model import WorkVerdict
from arm_backend.version_naming import version_names


def _kept_class(title: StructureTitle) -> TitleClass | None:
    """The title's class when it is a kept one."""
    if title.title_class is None:
        return None
    try:
        title_class = TitleClass(title.title_class)
    except ValueError:
        return None
    return title_class if title_class in KEPT_CLASSES else None


def _version_track(title: StructureTitle, title_class: TitleClass, excluded: bool, job_id: str) -> Track:
    return Track(
        id=title.ref,
        job_id=job_id,
        kind=TrackKind.VIDEO_TITLE,
        index=title.index,
        source_ref=title.ref,
        title_class=title_class,
        excluded=excluded,
    )


def _role(title: StructureTitle) -> TrackRole:
    return TrackRole.MAIN if title.seconds >= MAIN_FEATURE_MIN_SECONDS else TrackRole.EXTRA


class FeatureClassesPlacer:
    """Places the kept titles of a movie disc by length."""

    id: ClassVar[str] = "feature_classes"
    round: ClassVar[Round] = "scan"

    def applies_to(self, facts: DiscFacts, work: WorkVerdict | None, ctx: PlacementContext) -> str | None:
        top = work.top if work is not None else None
        if top is not None and top.candidate.kind != "movie":
            return "not a movie"
        if facts.structure.episodic:
            return "episodic disc"
        if not any(t.title_class for t in facts.structure.titles):
            return "no title classes"
        return None

    async def run(
        self, facts: DiscFacts, work: WorkVerdict | None, ctx: PlacementContext
    ) -> tuple[PlacementResult, ...]:
        by_ref = {t.ref: t for t in facts.structure.titles}
        kept: list[tuple[StructureTitle, Track]] = []
        for view in ctx.tracks:
            title = by_ref.get(view.ref)
            title_class = _kept_class(title) if title is not None else None
            if title is not None and title_class is not None:
                kept.append((title, _version_track(title, title_class, view.excluded, ctx.job_id)))
        editions = version_names([track for _, track in kept])
        tracks = {title.ref: TrackPlacement(role=_role(title), edition=editions.get(track.id)) for title, track in kept}
        return scan_result(self.id, tracks, JobPlacement(), {"kept": len(kept)})
