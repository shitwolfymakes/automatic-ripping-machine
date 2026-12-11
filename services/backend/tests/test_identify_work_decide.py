from __future__ import annotations

from _identify_work import cand, disc, text

from arm_backend.identify.profiles import PROFILES, IdentifyProfileId
from arm_backend.identify.work.decide import decide_work, shortlist_rows, title_fit_of
from arm_backend.identify.work.model import (
    ScoredFeature,
    ScoredCandidate,
    WorkMatchKind,
    WorkVerdict,
)
from arm_backend.identify.work.score import score

MOVIE = PROFILES[IdentifyProfileId.MOVIE]
TV = PROFILES[IdentifyProfileId.TV]


def sc(total: float, fit: float = 1.0, title: str = "X", year: int | None = None) -> ScoredCandidate:
    return ScoredCandidate(cand(title, year=year), (ScoredFeature("title_fit", fit, ""),), total)


def ranked(*totals: float, fit: float = 1.0) -> list[ScoredCandidate]:
    return [sc(t, fit, title=f"T{i}") for i, t in enumerate(totals)]


def test_accept_rule():
    assert decide_work(ranked(80, 60), MOVIE) == (WorkMatchKind.ACCEPT, False)
    assert decide_work(ranked(80), MOVIE) == (WorkMatchKind.ACCEPT, False)
    # Score below accept, lead under margin, or weak title: no accept.
    assert decide_work(ranked(64, 10), MOVIE)[0] is WorkMatchKind.SHORTLIST
    assert decide_work(ranked(80, 71), MOVIE)[0] is WorkMatchKind.SHORTLIST
    assert decide_work(ranked(80, 10, fit=0.6), MOVIE)[0] is WorkMatchKind.SHORTLIST


def test_shortlist_window_and_cap():
    t = MOVIE.thresholds
    rows = ranked(70, 69, 60, 50, 47, 46, 45)
    assert [s.score for s in shortlist_rows(rows, t)] == [70, 69, 60, 50, 47]
    assert [s.score for s in shortlist_rows(rows[:4], t)] == [70, 69, 60, 50]
    # Window edge: 45 is within 25 of 70; 44 is not.
    assert [s.score for s in shortlist_rows(ranked(70, 45, 44), t)] == [70, 45]
    assert shortlist_rows([], t) == ()


def test_floor():
    assert decide_work(ranked(39.9), MOVIE) == (WorkMatchKind.NO_MATCH, False)
    assert decide_work(ranked(40), MOVIE)[0] is WorkMatchKind.SHORTLIST
    assert decide_work([], MOVIE) == (WorkMatchKind.NO_MATCH, False)
    # Floor also cuts window members.
    assert [s.score for s in shortlist_rows(ranked(50, 39), MOVIE.thresholds)] == [50]


def test_auto_pick_needs_margin_10():
    assert decide_work(ranked(60, 57), MOVIE) == (WorkMatchKind.SHORTLIST, False)
    assert decide_work(ranked(60, 48), MOVIE) == (WorkMatchKind.SHORTLIST, True)
    assert decide_work(ranked(60, 50), MOVIE) == (WorkMatchKind.SHORTLIST, True)
    # A weak title never auto-picks, and a lone shortlist leads by its own score.
    assert decide_work(ranked(60, 40, fit=0.5), MOVIE) == (WorkMatchKind.SHORTLIST, False)
    assert decide_work(ranked(60), MOVIE) == (WorkMatchKind.SHORTLIST, True)


def test_bsg_reboot_pair_shortlists():
    facts = disc(text("BATTLESTAR_GALACTICA"), p_tv=0.9)
    pair = [
        score(facts, cand("Battlestar Galactica", kind="tv", year=1978, providers=("tmdb", "tvdb")), TV),
        score(facts, cand("Battlestar Galactica", kind="tv", year=2004, providers=("tmdb", "tvdb")), TV),
    ]
    pair.sort(key=lambda s: s.candidate.year or 0)
    assert pair[0].score == pair[1].score
    decision, auto = decide_work(pair, TV)
    assert decision is WorkMatchKind.SHORTLIST
    assert auto is False


def test_label_only_tv_accepts():
    # A clean series label with season/disc markers; the runner-up is another show sharing one word, as a
    # provider search for the label returns.
    facts = disc(text("THE_OFFICE_SEASON_2_DISC_1"), p_tv=0.9)
    rows = [
        score(facts, cand("The Office", kind="tv", year=2005, providers=("tmdb", "tvdb")), TV),
        score(facts, cand("Office Girls", kind="tv", year=2011, providers=("tmdb",)), TV),
        score(facts, cand("Office Space", kind="movie", year=1999), MOVIE),
    ]
    rows.sort(key=lambda s: -s.score)
    assert rows[0].candidate.title == "The Office"
    assert decide_work(rows, TV) == (WorkMatchKind.ACCEPT, False)


def test_title_fit_of_missing_feature_is_zero():
    assert title_fit_of(ScoredCandidate(cand("X"), (), 50.0)) == 0.0
    assert title_fit_of(sc(50, 0.8)) == 0.8


def test_verdict_accessors():
    a, b = sc(80, title="A"), sc(55, title="B")
    kw = dict(
        strategy="weighted_search",
        profile=IdentifyProfileId.MOVIE,
        thresholds=MOVIE.thresholds,
        queries=(),
        attempts=(),
    )
    v = WorkVerdict(WorkMatchKind.ACCEPT, ranked=(a, b), auto_pickable=False, **kw)
    assert (v.top, v.runner_up, v.lead) == (a, b, 25.0)
    alone = WorkVerdict(WorkMatchKind.ACCEPT, ranked=(a,), auto_pickable=False, **kw)
    assert (alone.runner_up, alone.lead) == (None, 80.0)
    empty = WorkVerdict(WorkMatchKind.NO_MATCH, ranked=(), auto_pickable=False, **kw)
    assert (empty.top, empty.runner_up, empty.lead) == (None, None, 0.0)
