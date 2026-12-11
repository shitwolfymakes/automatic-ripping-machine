"""The one status function: whether an identified job applies, is held for the operator, is a miss, or waits.
Pure: it reads the identity, the work verdict and what was decided about it, the placement results and the
settings, and changes nothing.

`IdentifyDecisionInputs.paused` is carried for the orchestrator; pause gating stays where it is and this function ignores it.
A manual title means the operator chose the work, so no work reason (close shortlist, auto-apply off, ambiguous
disc) holds the job; placement, conflict and previously-ripped holds still do.

The auto-apply and auto-pick switches judge a work verdict once (`work_call`); the call is stored with the report
and later settles read it back, so a switch changed afterwards governs only new verdicts.

A close shortlist the operator has not picked from is routed as a miss (the disc waits or rips unidentified, as
`block_on_miss` and `hold_for_review` say), with the `close` reason kept so its candidates are offered."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from enum import StrEnum
from typing import Literal

from arm_common import Config
from arm_common.schemas.identify import HoldReason, WorkDisposition

from arm_backend.identify.place.model import PlacementResult
from arm_backend.identify.profiles import IdentifyProfileId, auto_apply, auto_pick
from arm_backend.identify.resolve.precedence import ClaimTier, known_tier
from arm_backend.identify.resolve.resolver import ResolvedIdentity
from arm_backend.identify.work.model import WorkMatchKind, WorkVerdict


class IdentifyDecisionKind(StrEnum):
    APPLY = "apply"
    HOLD = "hold"
    MISS = "miss"
    WAIT = "wait"


# Hold reasons that come from the work verdict: the work itself waits for the operator. A placement or
# previously-ripped hold does not hold the work.
WORK_HOLDS = frozenset({HoldReason.CLOSE, HoldReason.AUTO_APPLY_OFF, HoldReason.AMBIGUOUS_TOC})


MissMode = Literal["park", "block"]


@dataclass(frozen=True)
class IdentifyDecisionInputs:
    # `ripping` and `paused` are carried for the caller (re-identify refusal, pause gating); decide ignores them.
    ripping: bool
    title_map_pending: bool
    previously_ripped: bool
    on_previously_ripped: str
    hold_for_review: bool
    block_on_miss: bool
    paused: bool
    # The disc is an audio CD, whatever the work verdict says (a timeout leaves no verdict).
    is_cd: bool = False


@dataclass(frozen=True)
class IdentifyDecision:
    status: IdentifyDecisionKind
    reasons: tuple[HoldReason, ...] = ()
    # How a MISS is handled: "block" waits for the operator, "park" lists the titles and rips unidentified;
    # None when nothing parks (a CD miss rips unidentified).
    miss_mode: MissMode | None = None
    # A close shortlist's top row is applied.
    auto_pick: bool = False
    # An applied job waits out the review countdown first.
    review_countdown: bool = False
    # What was decided about the work (stored with the report); None while the job waits for its title map.
    work: WorkDisposition | None = None
    # A job waiting for its title map whose work missed keeps the titles a miss keeps.
    miss_tracks: bool = False


def _has_manual_title(identity: ResolvedIdentity) -> bool:
    title = identity.job.get("title")
    return title is not None and known_tier(title.source) is ClaimTier.MANUAL


def _is_music(verdict: WorkVerdict | None) -> bool:
    return verdict is not None and verdict.profile is IdentifyProfileId.MUSIC


def _picks_best(verdict: WorkVerdict, cfg: Config) -> bool:
    return verdict.profile is not None and verdict.auto_pickable and auto_pick(cfg, verdict.profile)


def _shortlist_call(verdict: WorkVerdict, cfg: Config) -> WorkDisposition:
    """A CD shortlist is held for the operator; a video one is auto-picked when its switch allows, else routed as a
    close miss."""
    if _is_music(verdict):
        return WorkDisposition.HELD
    return WorkDisposition.AUTO_PICKED if _picks_best(verdict, cfg) else WorkDisposition.CLOSE_MISS


def work_call(verdict: WorkVerdict | None, cfg: Config) -> WorkDisposition:
    """What the auto-apply and auto-pick switches make of a fresh work verdict; no verdict or no match is a
    miss."""
    if verdict is None or verdict.decision is WorkMatchKind.NO_MATCH:
        return WorkDisposition.MISS
    if verdict.decision is WorkMatchKind.SHORTLIST:
        return _shortlist_call(verdict, cfg)
    if verdict.profile is not None and not auto_apply(cfg, verdict.profile):
        return WorkDisposition.HELD
    return WorkDisposition.APPLIED


def _work_reasons(work: WorkDisposition, verdict: WorkVerdict | None) -> tuple[HoldReason, ...]:
    """Why the work alone keeps the job from applying: a held CD shortlist has several releases fitting its
    layout, any other held work waits for auto-apply's confirmation."""
    if work is not WorkDisposition.HELD:
        return ()
    ambiguous = verdict is not None and _is_music(verdict) and verdict.decision is WorkMatchKind.SHORTLIST
    return (HoldReason.AMBIGUOUS_TOC,) if ambiguous else (HoldReason.AUTO_APPLY_OFF,)


def _placement_reasons(identity: ResolvedIdentity, placements: Sequence[PlacementResult]) -> tuple[HoldReason, ...]:
    """A held placement (a guess, or any placement while `episode_auto_apply` is off) and a placement conflict."""
    reasons: list[HoldReason] = []
    if any(p.hold_reasons for p in placements):
        reasons.append(HoldReason.EPISODE_HOLD)
    if identity.conflicts:
        reasons.append(HoldReason.PLACEMENT_CONFLICT)
    return tuple(reasons)


def _holds_for_previous(state: IdentifyDecisionInputs) -> bool:
    return state.previously_ripped and state.on_previously_ripped == "hold"


def _miss(state: IdentifyDecisionInputs) -> IdentifyDecision:
    # An audio CD never parks, whatever block_on_miss says: it rips flagged unidentified.
    if state.is_cd:
        return IdentifyDecision(IdentifyDecisionKind.MISS)
    if state.block_on_miss:
        return IdentifyDecision(IdentifyDecisionKind.MISS, miss_mode="block")
    return IdentifyDecision(IdentifyDecisionKind.MISS, miss_mode="park", review_countdown=state.hold_for_review)


def _close_miss(state: IdentifyDecisionInputs, placement: tuple[HoldReason, ...]) -> IdentifyDecision:
    """A close shortlist: routed as a miss, unless the disc was ripped before and is held for that."""
    if _holds_for_previous(state):
        return IdentifyDecision(IdentifyDecisionKind.HOLD, (HoldReason.CLOSE, *placement, HoldReason.PREVIOUSLY_RIPPED))
    return replace(_miss(state), reasons=(HoldReason.CLOSE, *placement))


def _waits(identity: ResolvedIdentity, work: WorkDisposition | None, call: WorkDisposition) -> IdentifyDecision:
    """Waiting for the title map, keeping what was decided about the work (`work`, usually nothing yet). A work
    the switches would call a miss (`call`; no operator title) keeps the miss titles meanwhile."""
    missed = call in (WorkDisposition.MISS, WorkDisposition.CLOSE_MISS) and not _has_manual_title(identity)
    return IdentifyDecision(IdentifyDecisionKind.WAIT, work=work, miss_tracks=missed)


def decide(
    identity: ResolvedIdentity,
    verdict: WorkVerdict | None,
    work: WorkDisposition | None,
    placements: Sequence[PlacementResult],
    cfg: Config,
    state: IdentifyDecisionInputs,
) -> IdentifyDecision:
    """The job's status, from first matching rule: wait for a pending title map; miss when no work was found and
    the operator named none; a close shortlist routed as a miss (reason `close`); otherwise hold for any work,
    placement, conflict or previously-ripped reason; else apply (with the review countdown when `hold_for_review`
    is on). `work` is what was decided about the verdict; None has the switches judge it now (`work_call`)."""
    call = work or work_call(verdict, cfg)
    if state.title_map_pending:
        return _waits(identity, work, call)
    manual = _has_manual_title(identity)
    if call is WorkDisposition.MISS and not manual:
        if _holds_for_previous(state):
            return IdentifyDecision(IdentifyDecisionKind.HOLD, (HoldReason.PREVIOUSLY_RIPPED,), work=call)
        return replace(_miss(state), work=call)
    placement = _placement_reasons(identity, placements)
    if call is WorkDisposition.CLOSE_MISS and not manual:
        return replace(_close_miss(state, placement), work=call)
    reasons = (() if manual else _work_reasons(call, verdict)) + placement
    if _holds_for_previous(state):
        reasons += (HoldReason.PREVIOUSLY_RIPPED,)
    if reasons:
        return IdentifyDecision(IdentifyDecisionKind.HOLD, reasons, work=call)
    return IdentifyDecision(
        IdentifyDecisionKind.APPLY,
        auto_pick=not manual and call is WorkDisposition.AUTO_PICKED,
        review_countdown=state.hold_for_review,
        work=call,
    )
