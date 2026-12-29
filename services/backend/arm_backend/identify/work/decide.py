"""Judge ranked work candidates: accept one, shortlist several, or find no match.

    accept     S1 >= accept and S1 - S2 >= margin and title fit >= title_min  (S2 = 0 when alone)
    shortlist  not accept and S1 >= floor
    no match   S1 < floor

A shortlist is auto-pickable when its top row leads by `auto_pick_margin` and its title fits, so runtime and
year alone never pick a title. IdentifyThresholds come from the media profile.
"""

from __future__ import annotations

from collections.abc import Sequence

from arm_backend.identify.profiles import IdentifyProfile, IdentifyThresholds
from arm_backend.identify.work.model import ScoredCandidate, WorkMatchKind


def title_fit_of(scored: ScoredCandidate) -> float:
    """The candidate's raw title fit; 0 when its profile does not score titles."""
    return next((f.value for f in scored.features if f.name == "title_fit"), 0.0)


def _lead(ranked: Sequence[ScoredCandidate]) -> float:
    return ranked[0].score - (ranked[1].score if len(ranked) > 1 else 0.0)


def shortlist_rows(ranked: Sequence[ScoredCandidate], t: IdentifyThresholds) -> tuple[ScoredCandidate, ...]:
    """The rows an operator chooses from: within the window of the best and over the floor, capped."""
    if not ranked:
        return ()
    cut = max(t.floor, ranked[0].score - t.shortlist_window)
    return tuple(s for s in ranked if s.score >= cut)[: t.shortlist_max]


def decide_work(ranked: Sequence[ScoredCandidate], profile: IdentifyProfile) -> tuple[WorkMatchKind, bool]:
    """The decision for candidates ranked best first, and whether a shortlist may be auto-picked."""
    t = profile.thresholds
    if not ranked or ranked[0].score < t.floor:
        return WorkMatchKind.NO_MATCH, False
    top = ranked[0]
    lead = _lead(ranked)
    title_ok = title_fit_of(top) >= t.title_min
    if top.score >= t.accept and lead >= t.margin and title_ok:
        return WorkMatchKind.ACCEPT, False
    return WorkMatchKind.SHORTLIST, lead >= t.auto_pick_margin and title_ok
