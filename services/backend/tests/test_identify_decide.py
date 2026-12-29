from __future__ import annotations

import pytest
from collections.abc import Sequence
from dataclasses import replace
from typing import Any

from arm_common import Config
from arm_common.schemas.identify import HoldReason, WorkDisposition
from arm_common.schemas.job_metadata import CONFIRM_HOLD_REASONS

from arm_backend.identify.decide import (
    WORK_HOLDS,
    IdentifyDecision,
    IdentifyDecisionKind,
    IdentifyDecisionInputs,
    decide,
    work_call,
)
from arm_backend.identify.place.model import JobPlacement, PlacementResult
from arm_backend.identify.profiles import IdentifyProfileId, auto_apply, auto_pick, episode_auto_apply
from arm_backend.identify.resolve.resolver import ResolvedIdentity, PlacementConflict, WinningClaim
from arm_backend.identify.work.model import WorkMatchKind, WorkVerdict

S = IdentifyDecisionKind
R = HoldReason
W = WorkDisposition


def cfg(**kw: bool) -> Config:
    base = {
        "movie_auto_apply": True,
        "tv_auto_apply": True,
        "episode_auto_apply": True,
        "music_auto_apply": True,
        "movie_auto_pick_best": False,
        "tv_auto_pick_best": False,
    }
    return Config(**{**base, **kw})  # type: ignore[arg-type]


def state(**kw: Any) -> IdentifyDecisionInputs:
    base = dict(
        ripping=False,
        title_map_pending=False,
        previously_ripped=False,
        on_previously_ripped="rip",
        hold_for_review=False,
        block_on_miss=False,
        paused=False,
    )
    return IdentifyDecisionInputs(**{**base, **kw})


def verdict(
    decision: WorkMatchKind = WorkMatchKind.ACCEPT,
    profile: IdentifyProfileId | None = IdentifyProfileId.MOVIE,
    pickable: bool = False,
) -> WorkVerdict:
    return WorkVerdict(decision, "weighted_search", profile, (), None, (), (), pickable)


def identity(title_source: str | None = "work:weighted_search", **kw: Any) -> ResolvedIdentity:
    job = {} if title_source is None else {"title": WinningClaim("X", title_source)}
    return ResolvedIdentity(job=job, **kw)


def placement(holds: tuple[str, ...] = ()) -> PlacementResult:
    return PlacementResult("m", "placement:m", "scan", "ok", {}, JobPlacement(), None, holds, {}, ())


def status_of(
    ident: ResolvedIdentity,
    v: WorkVerdict | None,
    c: Config,
    s: IdentifyDecisionInputs,
    placements: Sequence[PlacementResult] = (),
    work: WorkDisposition | None = None,
) -> IdentifyDecision:
    """The decision without the work call it records (pinned by the work-call tests)."""
    return replace(decide(ident, v, work, placements, c, s), work=None)


def run(
    v: WorkVerdict | None = None,
    ident: ResolvedIdentity | None = None,
    placements: Sequence[PlacementResult] = (),
    c: Config | None = None,
    s: IdentifyDecisionInputs | None = None,
) -> IdentifyDecision:
    return status_of(ident or identity(), v if v is not None else verdict(), c or cfg(), s or state(), placements)


def test_confident_match_applies() -> None:
    assert run() == IdentifyDecision(S.APPLY)


def test_wait_beats_everything() -> None:
    d = run(
        v=None,
        ident=identity(None, conflicts=(PlacementConflict("1", "a", "b"),)),
        s=state(title_map_pending=True, previously_ripped=True, on_previously_ripped="hold"),
    )
    assert d == IdentifyDecision(S.WAIT)


@pytest.mark.parametrize("block,mode", [(True, "block"), (False, "park")])
@pytest.mark.parametrize("v", [None, verdict(WorkMatchKind.NO_MATCH, None)])
def test_miss_without_work_or_manual_title(v: WorkVerdict | None, block: bool, mode: str) -> None:
    d = status_of(identity(None), v, cfg(), state(block_on_miss=block))
    assert d == IdentifyDecision(S.MISS, miss_mode=mode)


def test_verdict_without_profile_has_no_work_reason() -> None:
    assert run(v=verdict(profile=None)) == IdentifyDecision(S.APPLY)


@pytest.mark.parametrize(
    "v", [None, verdict(WorkMatchKind.NO_MATCH, None), verdict(WorkMatchKind.NO_MATCH, IdentifyProfileId.MUSIC)]
)
def test_cd_miss_never_parks(v: WorkVerdict | None) -> None:
    d = status_of(identity(None), v, cfg(), state(block_on_miss=True, hold_for_review=True, is_cd=True))
    assert d == IdentifyDecision(S.MISS, miss_mode=None)


def test_parked_video_miss_gets_review_countdown() -> None:
    d = status_of(identity(None), None, cfg(), state(hold_for_review=True))
    assert d == IdentifyDecision(S.MISS, miss_mode="park", review_countdown=True)
    d = status_of(identity(None), None, cfg(), state(hold_for_review=True, block_on_miss=True))
    assert d == IdentifyDecision(S.MISS, miss_mode="block")


@pytest.mark.parametrize("v", [None, verdict(WorkMatchKind.NO_MATCH, None)])
def test_previously_ripped_miss_holds(v: WorkVerdict | None) -> None:
    d = status_of(identity(None), v, cfg(), state(previously_ripped=True, on_previously_ripped="hold", is_cd=True))
    assert d == IdentifyDecision(S.HOLD, (R.PREVIOUSLY_RIPPED,))


def test_manual_title_without_work_applies() -> None:
    d = status_of(identity("manual"), None, cfg(), state())
    assert d == IdentifyDecision(S.APPLY)


def test_ambiguous_toc_holds_even_with_music_auto_apply_on() -> None:
    d = run(v=verdict(WorkMatchKind.SHORTLIST, IdentifyProfileId.MUSIC, pickable=True))
    assert d == IdentifyDecision(S.HOLD, (R.AMBIGUOUS_TOC,))


CLOSE_PARKED = IdentifyDecision(S.MISS, (R.CLOSE,), miss_mode="park")


def test_close_shortlist_is_routed_as_a_miss() -> None:
    assert run(v=verdict(WorkMatchKind.SHORTLIST)) == CLOSE_PARKED
    blocked = run(v=verdict(WorkMatchKind.SHORTLIST), s=state(block_on_miss=True))
    assert blocked == IdentifyDecision(S.MISS, (R.CLOSE,), miss_mode="block")
    counted = run(v=verdict(WorkMatchKind.SHORTLIST), s=state(hold_for_review=True))
    assert counted == IdentifyDecision(S.MISS, (R.CLOSE,), miss_mode="park", review_countdown=True)


def test_close_shortlist_keeps_placement_reasons() -> None:
    d = run(v=verdict(WorkMatchKind.SHORTLIST), placements=[placement(("x",))])
    assert d == IdentifyDecision(S.MISS, (R.CLOSE, R.EPISODE_HOLD), miss_mode="park")


def test_shortlist_not_pickable_misses_even_with_switch() -> None:
    d = run(v=verdict(WorkMatchKind.SHORTLIST), c=cfg(movie_auto_pick_best=True))
    assert d == CLOSE_PARKED


def test_shortlist_auto_pick() -> None:
    d = run(v=verdict(WorkMatchKind.SHORTLIST, pickable=True), c=cfg(movie_auto_pick_best=True))
    assert d == IdentifyDecision(S.APPLY, auto_pick=True)


def test_auto_pick_needs_auto_apply() -> None:
    d = run(v=verdict(WorkMatchKind.SHORTLIST, pickable=True), c=cfg(movie_auto_pick_best=True, movie_auto_apply=False))
    assert d == CLOSE_PARKED


@pytest.mark.parametrize("decision", [WorkMatchKind.ACCEPT, WorkMatchKind.EXACT])
def test_auto_apply_off_holds(decision: WorkMatchKind) -> None:
    assert run(v=verdict(decision), c=cfg(movie_auto_apply=False)) == IdentifyDecision(S.HOLD, (R.AUTO_APPLY_OFF,))


def test_tv_auto_apply_independent_of_episode_auto_apply() -> None:
    tv = verdict(profile=IdentifyProfileId.TV)
    assert run(v=tv, c=cfg(episode_auto_apply=False)) == IdentifyDecision(S.APPLY)
    assert run(v=tv, c=cfg(tv_auto_apply=False)) == IdentifyDecision(S.HOLD, (R.AUTO_APPLY_OFF,))


def test_music_confident_match_obeys_music_switch() -> None:
    v = verdict(profile=IdentifyProfileId.MUSIC)
    assert run(v=v) == IdentifyDecision(S.APPLY)
    assert run(v=v, c=cfg(music_auto_apply=False)) == IdentifyDecision(S.HOLD, (R.AUTO_APPLY_OFF,))


def test_placement_hold_is_episode_hold() -> None:
    assert run(placements=[placement(), placement(("low_margin",))]) == IdentifyDecision(S.HOLD, (R.EPISODE_HOLD,))


def test_placement_hold_with_episode_auto_apply_off_is_still_an_episode_hold() -> None:
    d = run(placements=[placement(("auto_apply_off",))], c=cfg(episode_auto_apply=False))
    assert d == IdentifyDecision(S.HOLD, (R.EPISODE_HOLD,))


def test_conflicts_hold() -> None:
    d = run(ident=identity(conflicts=(PlacementConflict("1", "a", "b"),)))
    assert d == IdentifyDecision(S.HOLD, (R.PLACEMENT_CONFLICT,))


def test_previously_ripped_hold() -> None:
    d = run(s=state(previously_ripped=True, on_previously_ripped="hold"))
    assert d == IdentifyDecision(S.HOLD, (R.PREVIOUSLY_RIPPED,))


@pytest.mark.parametrize("action", ["rip", "reject"])
def test_previously_ripped_other_actions_do_not_hold(action: str) -> None:
    assert run(s=state(previously_ripped=True, on_previously_ripped=action)) == IdentifyDecision(S.APPLY)


def test_hold_collects_reasons_in_order() -> None:
    d = run(
        v=verdict(WorkMatchKind.SHORTLIST),
        placements=[placement(("x",))],
        s=state(previously_ripped=True, on_previously_ripped="hold"),
    )
    assert d.reasons == (R.CLOSE, R.EPISODE_HOLD, R.PREVIOUSLY_RIPPED)


def test_manual_title_overrides_close_hold() -> None:
    d = run(
        v=verdict(WorkMatchKind.SHORTLIST, pickable=True),
        ident=identity("manual"),
        c=cfg(movie_auto_apply=False, movie_auto_pick_best=True),
    )
    assert d == IdentifyDecision(S.APPLY)


def test_manual_title_still_holds_for_placement_and_previous() -> None:
    d = run(
        ident=identity("manual"),
        placements=[placement(("x",))],
        s=state(previously_ripped=True, on_previously_ripped="hold"),
    )
    assert d.reasons == (R.EPISODE_HOLD, R.PREVIOUSLY_RIPPED)


def test_review_countdown_only_on_apply() -> None:
    assert run(s=state(hold_for_review=True)) == IdentifyDecision(S.APPLY, review_countdown=True)
    held = run(v=verdict(), c=cfg(movie_auto_apply=False), s=state(hold_for_review=True))
    assert held.status is S.HOLD and not held.review_countdown


def test_switch_accessors() -> None:
    c = cfg(tv_auto_pick_best=True, episode_auto_apply=False, tv_auto_apply=False)
    assert not auto_apply(c, IdentifyProfileId.TV)
    assert not auto_pick(c, IdentifyProfileId.TV)
    assert not auto_pick(cfg(), IdentifyProfileId.MUSIC)
    assert auto_pick(cfg(tv_auto_pick_best=True), IdentifyProfileId.TV)
    assert not episode_auto_apply(c)


def test_confirm_holds_are_the_work_holds_that_hold_the_job() -> None:
    """The reasons that wait for confirmation with no countdown are the work holds a HOLD decision carries; a close
    shortlist is routed as a miss instead."""
    assert CONFIRM_HOLD_REASONS == {r.value for r in WORK_HOLDS - {HoldReason.CLOSE}}


# --- the work call -------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("v", "c", "call"),
    [
        (None, cfg(), W.MISS),
        (verdict(WorkMatchKind.NO_MATCH), cfg(), W.MISS),
        (verdict(), cfg(), W.APPLIED),
        (verdict(profile=None), cfg(movie_auto_apply=False), W.APPLIED),
        (verdict(), cfg(movie_auto_apply=False), W.HELD),
        (verdict(WorkMatchKind.SHORTLIST, IdentifyProfileId.MUSIC), cfg(), W.HELD),
        (verdict(WorkMatchKind.SHORTLIST), cfg(), W.CLOSE_MISS),
        (verdict(WorkMatchKind.SHORTLIST, pickable=True), cfg(movie_auto_pick_best=True), W.AUTO_PICKED),
    ],
)
def test_work_call_judges_a_verdict_by_the_switches(v: WorkVerdict | None, c: Config, call: WorkDisposition) -> None:
    assert work_call(v, c) is call
    assert decide(identity(), v, None, [], c, state()).work is call


@pytest.mark.parametrize(
    ("v", "work", "expected"),
    [
        # An auto-picked shortlist stays applied after the pick switch is turned off.
        (verdict(WorkMatchKind.SHORTLIST, pickable=True), W.AUTO_PICKED, IdentifyDecision(S.APPLY, auto_pick=True)),
        # An applied work stays applied after auto-apply is turned off.
        (verdict(), W.APPLIED, IdentifyDecision(S.APPLY)),
        # A held work stays held after auto-apply is turned back on.
        (verdict(), W.HELD, IdentifyDecision(S.HOLD, (R.AUTO_APPLY_OFF,))),
    ],
)
def test_a_stored_call_is_not_judged_again(v: WorkVerdict, work: WorkDisposition, expected: IdentifyDecision) -> None:
    switched = cfg(movie_auto_apply=work is W.HELD, movie_auto_pick_best=False)
    decision = decide(identity(), v, work, [], switched, state())
    assert decision == replace(expected, work=work)


def test_a_wait_keeps_the_stored_call_and_takes_the_miss_titles_only_for_a_missed_work() -> None:
    waiting = state(title_map_pending=True)
    assert decide(identity(), verdict(), W.APPLIED, [], cfg(), waiting) == IdentifyDecision(S.WAIT, work=W.APPLIED)
    assert decide(identity(), verdict(WorkMatchKind.SHORTLIST), None, [], cfg(), waiting) == IdentifyDecision(
        S.WAIT, miss_tracks=True
    )
    manual = decide(identity("manual"), verdict(WorkMatchKind.NO_MATCH), None, [], cfg(), waiting)
    assert manual == IdentifyDecision(S.WAIT)
