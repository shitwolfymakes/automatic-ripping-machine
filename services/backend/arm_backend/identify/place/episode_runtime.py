"""The `episode_runtime` placement: match a TV disc's titles against each ranked provider's episode list by runtime.

Titles are taken in disc play order (each title's main m2ts clip) when every eligible title has a clip number, else in
MakeMKV title order. With no known season, every season the provider lists is fetched in `season_scan_order`; only the
disc text's season or a sibling's can stop the scan early, and only when its fit would apply on its own. A fit the
placer is not sure of carries `hold_reasons`; Decide chooses whether a held result is applied.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any, Literal, NamedTuple

from arm_common.enums import MediaType, TrackRole
from arm_common.schemas import ExternalIds

from arm_backend.external_http import LookupError, LookupMiss
from arm_backend.identify.facts.model import TEXT_ORDER, DiscFacts
from arm_backend.identify.profiles import EPISODE_HOLDS
from arm_backend.identify.place.model import (
    JobPlacement,
    PlacementContext,
    PlacementResult,
    PlacementStatus,
    Round,
    TrackPlacement,
    PlacementTrack,
)
from arm_backend.identify.work.model import WorkVerdict
from arm_backend.identity.episodes.continuity import SiblingDisc, align_runs, rank_seasons, start_anchor
from arm_backend.identity.episodes.matcher import effective_tolerance, margin
from arm_backend.identity.episodes.model import Episode, MatchResult, TitleIn
from arm_backend.identity.episodes.source import EpisodeSource
from arm_backend.identify.settings import episode_sources_setting, episode_tolerance
from arm_backend.metadata.providers.registry import ProviderSpec, movie_scoped_keys, spec, tagged_kind

logger = logging.getLogger(__name__)

METHOD_ID = "episode_runtime"
TitleOrder = Literal["clip", "index"]

_EPISODE_ROLES = (None, TrackRole.EPISODE)
SOURCE_PREFIX = f"placement:{METHOD_ID}:"


def _role_open(track: PlacementTrack) -> bool:
    """The role is unknown or episode, or this placer set it on an earlier run (so a re-run can place the title)."""
    return track.role in _EPISODE_ROLES or (track.role_source or "").startswith(SOURCE_PREFIX)


def _eligible(track: PlacementTrack) -> bool:
    """A title with a length and an open role, neither excluded nor placed by the operator."""
    return bool(track.seconds) and not track.excluded and not track.placed_by_operator and _role_open(track)


def _ordered_eligible(tracks: Sequence[PlacementTrack]) -> tuple[TitleOrder, list[TitleIn]]:
    """The title order (`clip` when every eligible track has a main clip number, else `index`) and the eligible
    tracks as matcher titles in that order."""
    eligible = [t for t in tracks if _eligible(t)]
    order: TitleOrder = "clip" if eligible and all(t.main_clip is not None for t in eligible) else "index"
    key = _clip_key if order == "clip" else _index_key
    return order, [TitleIn(ref=t.ref, seconds=t.seconds or 0) for t in sorted(eligible, key=key)]


def _clip_key(track: PlacementTrack) -> tuple[int, int]:
    return (track.main_clip or 0, track.index)


def _index_key(track: PlacementTrack) -> tuple[int, int]:
    return (track.index, 0)


def order_titles(tracks: Sequence[PlacementTrack]) -> list[TitleIn]:
    """The eligible tracks as matcher titles, in disc play order (main clip when every one has it, else index)."""
    return _ordered_eligible(tracks)[1]


def hint_season(facts: DiscFacts) -> int | None:
    """The season read from the disc's own texts, in `TEXT_ORDER`; None when no text names one. The facts hold
    only the texts the `disc_hint_sources` setting enables."""
    found = (facts.text(source) for source in TEXT_ORDER)
    return next((t.season for t in found if t is not None and t.season is not None), None)


def season_scan_order(
    seasons: Sequence[int], *, hint: int | None, sibling_seasons: Sequence[int]
) -> list[tuple[int, bool]]:
    """The listed `seasons` as `(season, from_hint)` pairs in scan order: the
    hint's season, then the listed sibling seasons nearest the hint first
    (ties and a missing hint ascending), then the rest ascending. `from_hint`
    marks the first two groups, the only seasons that may stop a scan."""
    listed = set(seasons)
    proposed = [hint] if hint is not None and hint in listed else []
    siblings = {s for s in sibling_seasons if s in listed and s not in proposed}
    proposed += sorted(siblings, key=lambda s: (abs(s - hint) if hint is not None else 0, s))
    rest = sorted(listed.difference(proposed))
    return [(s, True) for s in proposed] + [(s, False) for s in rest]


def episode_shaped(titles: Sequence[TitleIn], episodes: Sequence[Episode], tolerance: int) -> list[TitleIn]:
    """Titles whose length could be an episode of this season, so menus, trailers
    and extras are left out. With no known runtime every title counts."""
    runtimes = [e.runtime_s for e in episodes if e.runtime_s]
    if not runtimes:
        return list(titles)
    low, high = min(runtimes) - tolerance, max(runtimes) + tolerance
    return [t for t in titles if low <= t.seconds <= high]


def _nominal(remaining: Sequence[Episode], titles: Sequence[TitleIn], tolerance: int) -> bool:
    """Every known runtime is a whole number of broadcast slots, and fewer than
    half the episode-shaped titles fit any of them. A disc with nothing
    episode-shaped is judged on all its titles (a list of round runtimes no title
    comes near)."""
    known = {e.runtime_s for e in remaining if e.runtime_s}
    if not known or any(rt % EPISODE_HOLDS.nominal_slot_s for rt in known):
        return False
    shaped = episode_shaped(titles, remaining, tolerance) or list(titles)
    fitting = sum(1 for t in shaped if any(abs(t.seconds - rt) <= effective_tolerance(rt, tolerance) for rt in known))
    return fitting < len(shaped) / 2


@dataclass(frozen=True)
class SeasonFit:
    result: MatchResult
    nominal: bool
    sibling_conflict: bool


def _mean_cost(result: MatchResult) -> float:
    return result.cost / max(1, len(result.matches))


def _near_tie(first: MatchResult, second: MatchResult) -> bool:
    if first.coverage != second.coverage or len(first.matches) != len(second.matches):
        return False
    a, b = _mean_cost(first), _mean_cost(second)
    return abs(a - b) <= EPISODE_HOLDS.near_tie_cost_ratio * max(a, b)


def _thin_win(best: MatchResult, runner_up: MatchResult) -> bool:
    gap = _mean_cost(runner_up) - _mean_cost(best)
    return gap < max(EPISODE_HOLDS.thin_win_ratio * _mean_cost(runner_up), EPISODE_HOLDS.thin_win_min_s)


def _margin_gap(result: MatchResult) -> float | None:
    """How many seconds the runner-up alignment costs over `result`; None when there is no runner-up."""
    return None if result.runner_up_cost is None else result.runner_up_cost - result.cost


def _thin_alignment(result: MatchResult) -> bool:
    gap = _margin_gap(result)
    return gap is not None and gap < EPISODE_HOLDS.alignment_margin_s


def _margin_capped(result: MatchResult) -> MatchResult:
    """`result` with each match's confidence capped by the cost margin: the share of `alignment_margin_s` the
    runner-up alignment costs more (no cap without a runner-up)."""
    gap = _margin_gap(result)
    if gap is None:
        return result
    cap = min(1.0, max(0.0, gap / EPISODE_HOLDS.alignment_margin_s))
    matches = tuple(replace(m, confidence=round(min(m.confidence, cap), 3)) for m in result.matches)
    return replace(result, matches=matches)


def hold_reasons(fit: SeasonFit, ranked: Sequence[tuple[int, MatchResult]], *, scanned: bool) -> tuple[str, ...]:
    """Why `fit` (the best-ranked season's) is held, in a fixed order; empty when
    it can apply on its own. `near_tie` and `thin_win` compare against the
    runner-up in `ranked`; `thin_win` only for a scanned season."""
    result = fit.result
    runner_up = ranked[1][1] if len(ranked) > 1 else None
    mean_conf = sum(m.confidence for m in result.matches) / max(1, len(result.matches))
    checks = (
        ("ambiguous", result.ambiguous or _thin_alignment(result)),
        ("low_coverage", result.coverage < EPISODE_HOLDS.min_coverage),
        ("low_confidence", mean_conf < EPISODE_HOLDS.min_mean_confidence),
        ("near_tie", runner_up is not None and _near_tie(result, runner_up)),
        ("thin_win", scanned and runner_up is not None and _thin_win(result, runner_up)),
        ("nominal_runtimes", fit.nominal),
        ("sibling_conflict", fit.sibling_conflict),
    )
    return tuple(code for code, held in checks if held)


def _other_disc(sibling: SiblingDisc, disc_number: int | None) -> bool:
    """The sibling is provably a different disc: both disc numbers known and different."""
    return disc_number is not None and sibling.disc_number is not None and sibling.disc_number != disc_number


def _season_siblings(ctx: PlacementContext, season: int) -> tuple[list[SiblingDisc], bool]:
    """The sibling discs that claim their episodes in `season`, and whether a
    sibling holding episodes there may be this same disc (a conflict)."""
    holding = [s for s in ctx.siblings.get(season, ()) if s.episodes]
    claims = [s for s in holding if _other_disc(s, ctx.disc_number)]
    return claims, len(claims) < len(holding)


@dataclass(frozen=True)
class _Request:
    """One provider's matching inputs."""

    provider: EpisodeSource
    show_id: str
    titles: Sequence[TitleIn]
    ctx: PlacementContext
    tolerance: int


async def _fit_season(req: _Request, season: int) -> SeasonFit | None:
    """The season's best alignment; None when the provider has no such season."""
    try:
        episodes = await req.provider.season(req.show_id, season)
    except LookupMiss:
        return None
    siblings, conflict = _season_siblings(req.ctx, season)
    if held := req.ctx.operator_placed.get(season):
        # Claims the operator's numbers without anchoring on a disc.
        siblings.append(SiblingDisc(None, held))
    remaining, anchor = start_anchor(
        episodes,
        disc_number=req.ctx.disc_number,
        disc_total=req.ctx.disc_total,
        n_titles=len(episode_shaped(req.titles, episodes, req.tolerance)),
        siblings=siblings,
    )
    nominal = _nominal(remaining, req.titles, req.tolerance)
    if nominal:
        remaining = [replace(e, runtime_s=None) for e in remaining]
    claimed = frozenset[int]().union(*(s.episodes for s in siblings))
    result = align_runs(req.titles, remaining, claimed=claimed, tolerance=req.tolerance, anchor=anchor)
    return SeasonFit(_margin_capped(result), nominal, conflict)


class _SeasonPick(NamedTuple):
    """The chosen season: its fit, the ranking of the seasons tried, and whether
    the scan stopped early (seasons were left untried)."""

    season: int
    fit: SeasonFit
    ranked: list[tuple[int, MatchResult]]
    stopped_early: bool


async def _pick_season(req: _Request, order: Sequence[tuple[int, bool]]) -> _SeasonPick | None:
    """The chosen season; None when no season could be fetched. A season with
    `from_hint` set stops the scan when it ranks first and nothing holds its fit."""
    fits: dict[int, SeasonFit] = {}
    ranked: list[tuple[int, MatchResult]] = []
    for i, (season, from_hint) in enumerate(order):
        fit = await _fit_season(req, season)
        if fit is None:
            continue
        fits[season] = fit
        ranked = rank_seasons({s: f.result for s, f in fits.items()})
        if from_hint and ranked[0][0] == season and not hold_reasons(fit, ranked, scanned=True):
            return _SeasonPick(season, fit, ranked, i < len(order) - 1)
    if not ranked:
        return None
    season = ranked[0][0]
    return _SeasonPick(season, fits[season], ranked, False)


def _track_placements(season: int, result: MatchResult) -> dict[str, TrackPlacement]:
    """Matched titles as episodes of `season`; skipped and play-all titles as extras."""
    tracks = {
        m.ref: TrackPlacement(
            role=TrackRole.EPISODE,
            season=season,
            episode=m.episode,
            episode_end=m.episode_end,
            episode_name=m.name or f"Episode {m.episode}",
            confidence=m.confidence,
        )
        for m in result.matches
    }
    for ref in (*result.skipped, *result.play_all):
        tracks[ref] = TrackPlacement(role=TrackRole.EXTRA)
    return tracks


@dataclass(frozen=True)
class _Asked:
    """One provider asked for episodes: its spec, the id key its show ids use, and its lister."""

    provider: ProviderSpec
    id_key: str
    lister: EpisodeSource

    @property
    def id(self) -> str:
        return self.provider.id


def source_id(provider_id: str) -> str:
    """The claim source id of a provider's results (`placement:episode_runtime:<provider id>`)."""
    return f"{SOURCE_PREFIX}{provider_id}"


def provider_of(source: str) -> str | None:
    """The provider id a claim source id names; None for any other source."""
    provider = source.removeprefix(SOURCE_PREFIX)
    return provider if provider != source and provider else None


def _bare(
    asked: _Asked,
    status: PlacementStatus,
    evidence: Mapping[str, Any],
    result: MatchResult | None = None,
) -> PlacementResult:
    """A result that places nothing: skipped, error or miss."""
    match_evidence = {"coverage": result.coverage, "cost": result.cost} if result is not None else {}
    return PlacementResult(
        method=METHOD_ID,
        source=source_id(asked.id),
        round="scan",
        status=status,
        tracks={},
        job=JobPlacement(),
        margin=None,
        hold_reasons=(),
        evidence={**evidence, **match_evidence},
        alternatives=(),
    )


def _ok(asked: _Asked, pick: _SeasonPick, *, scanned: bool, evidence: Mapping[str, Any]) -> PlacementResult:
    result = pick.fit.result
    return PlacementResult(
        method=METHOD_ID,
        source=source_id(asked.id),
        round="scan",
        status="ok",
        tracks=_track_placements(pick.season, result),
        job=JobPlacement(season=pick.season) if scanned else JobPlacement(),
        margin=margin(result),
        hold_reasons=hold_reasons(pick.fit, pick.ranked, scanned=scanned),
        evidence={
            **evidence,
            "coverage": result.coverage,
            "cost": result.cost,
            "nominal_runtimes": pick.fit.nominal,
            "ambiguous": result.ambiguous,
            "sibling_conflict": pick.fit.sibling_conflict,
            "play_all": list(result.play_all),
            "skipped": list(result.skipped),
            **({"scan_stopped_early": pick.stopped_early} if scanned else {}),
        },
        alternatives=tuple(
            {"season": s, "coverage": r.coverage, "matches": len(r.matches)} for s, r in pick.ranked[1:] if r.matches
        ),
    )


def _show_id(ids: ExternalIds, asked: _Asked) -> str | None:
    """The provider's show id from the context; a kind-scoped id tagged as a movie's names no show."""
    if asked.id_key in movie_scoped_keys(ids):
        return None
    return ids.get(asked.id_key)


def _show_id_or_block(asked: _Asked, ctx: PlacementContext, evidence: Mapping[str, Any]) -> str | PlacementResult:
    """The provider's show id; instead, the result for a provider that cannot be asked (switched off, no key, no
    show id, backing off)."""
    reason = asked.provider.unusable_reason(ctx.cfg)
    if reason is not None:
        return _bare(asked, "skipped", {**evidence, "detail": reason})
    show_id = _show_id(ctx.show_ids, asked)
    if show_id is None:
        return _bare(asked, "skipped", {**evidence, "detail": "no show id"})
    http = asked.lister.http
    if http.backing_off():
        return _bare(asked, "error", {**evidence, "detail": http.backing_off_detail()})
    return show_id


async def _season_order(req: _Request, hint: int | None) -> list[tuple[int, bool]] | str:
    """The seasons to try: the known season alone, else every listed season in
    `season_scan_order`; the miss detail instead when the provider no longer
    knows the show or lists no seasons."""
    if req.ctx.season is not None:
        return [(req.ctx.season, False)]
    try:
        listed = await req.provider.seasons(req.show_id)
    except LookupMiss:
        return "show not found"
    if not listed:
        return "no seasons listed"
    return season_scan_order(listed, hint=hint, sibling_seasons=list(req.ctx.siblings))


class _Outcome(NamedTuple):
    """One provider's result and the alignment it placed from (None when nothing was placed)."""

    result: PlacementResult
    placed_from: MatchResult | None = None


async def _match(
    asked: _Asked,
    ctx: PlacementContext,
    titles: Sequence[TitleIn],
    facts: DiscFacts,
    base: Mapping[str, Any],
) -> _Outcome:
    """One provider's outcome; `base` is the evidence every result of this run carries."""
    show_id = _show_id_or_block(asked, ctx, base)
    if isinstance(show_id, PlacementResult):
        return _Outcome(show_id)
    evidence = {**base, "show_id": show_id, "season": ctx.season, "disc_number": ctx.disc_number}
    req = _Request(asked.lister, show_id, titles, ctx, base["tolerance"])
    seasons = await _season_order(req, hint_season(facts))
    if isinstance(seasons, str):
        return _Outcome(_bare(asked, "miss", {**evidence, "detail": seasons}))
    picked = await _pick_season(req, seasons)
    if picked is None or not picked.fit.result.matches:
        detail = {**evidence, "detail": "no episodes matched"}
        return _Outcome(_bare(asked, "miss", detail, picked.fit.result if picked else None))
    return _Outcome(_ok(asked, picked, scanned=ctx.season is None, evidence=evidence), picked.fit.result)


def _request_inputs(asked: _Asked, ctx: PlacementContext) -> dict[str, Any]:
    """What a provider is asked: the show, season and disc (the request a stored result answers) and the match
    tolerance."""
    return {
        "show_id": _show_id(ctx.show_ids, asked),
        "season": ctx.season,
        "disc_number": ctx.disc_number,
        "tolerance": _tolerance(ctx),
    }


def _base_evidence(order: TitleOrder, ctx: PlacementContext) -> dict[str, Any]:
    return {"order": order, "season_scanned": ctx.season is None, "tolerance": _tolerance(ctx)}


def _tolerance(ctx: PlacementContext) -> int:
    """The pinned source's stored match tolerance when the context carries one, else the configured tolerance."""
    return ctx.tolerance_override if ctx.tolerance_override is not None else episode_tolerance(ctx.cfg)


def _ordered_ids(ctx: PlacementContext) -> list[str]:
    """The ids of the operator's enabled providers in rank order. The pinned provider runs first even when
    unchecked, and an explicit `only_source` runs regardless of the settings."""
    known = ctx.episode_providers
    if ctx.only_source is not None:
        return [ctx.only_source] if ctx.only_source in known else []
    order = list(episode_sources_setting(ctx.cfg))
    pinned = ctx.pinned
    if pinned is not None and pinned in known:
        order = [pinned, *[s for s in order if s != pinned]]
    return [s for s in order if s in known]


def _asked(provider_id: str, ctx: PlacementContext) -> _Asked | None:
    """The registered provider `provider_id` with its show-id key and lister; None for one with no show ids."""
    provider = spec(provider_id)
    if provider is None or provider.id_key is None:
        return None
    return _Asked(provider, provider.id_key, ctx.episode_providers[provider_id])


def _ordered_providers(ctx: PlacementContext) -> list[_Asked]:
    """The providers to ask, in `_ordered_ids` order."""
    return [asked for pid in _ordered_ids(ctx) if (asked := _asked(pid, ctx)) is not None]


def _stops(outcome: _Outcome) -> bool:
    """A confident, well-covered result: later providers are not asked."""
    placed = outcome.placed_from
    return placed is not None and not outcome.result.hold_reasons and placed.coverage >= EPISODE_HOLDS.coverage_stop


def _error(asked: _Asked, base: Mapping[str, Any], e: Exception) -> _Outcome:
    return _Outcome(_bare(asked, "error", {**base, "detail": f"{type(e).__name__}: {e}"}))


def _is_tv(work: WorkVerdict | None, ctx: PlacementContext) -> bool:
    """The job is TV by the operator's media type, the work verdict's top candidate, or a show id tagged TV."""
    top = work.top if work is not None else None
    return (
        ctx.media_type == MediaType.TV
        or (top is not None and top.candidate.kind == "tv")
        or tagged_kind(ctx.show_ids, "tv")
    )


class EpisodeRuntimePlacer:
    """Places a TV disc's titles as episodes by runtime, one result per provider tried."""

    id: str = METHOD_ID
    round: Round = "scan"

    def applies_to(self, facts: DiscFacts, work: WorkVerdict | None, ctx: PlacementContext) -> str | None:
        if _is_tv(work, ctx) or any(t.role == TrackRole.EPISODE for t in ctx.tracks):
            return None
        return "not a tv disc"

    async def run(
        self, facts: DiscFacts, work: WorkVerdict | None, ctx: PlacementContext
    ) -> tuple[PlacementResult, ...]:
        """Every tried provider's result, in the order tried; none when no title is
        eligible. Stops after the first confident, well-covered result. One
        provider failing never fails the placer."""
        order, titles = _ordered_eligible(ctx.tracks)
        if not titles:
            return ()
        base = _base_evidence(order, ctx)
        results: list[PlacementResult] = []
        for provider in _ordered_providers(ctx):
            try:
                outcome = await _match(provider, ctx, titles, facts, base)
            except LookupError as e:
                logger.warning("episode_runtime: source %s failed job_id=%s: %s", provider.id, ctx.job_id, e)
                outcome = _error(provider, base, e)
            except Exception as e:
                logger.exception("episode_runtime: source %s raised job_id=%s", provider.id, ctx.job_id)
                outcome = _error(provider, base, e)
            results.append(replace(outcome.result, inputs=_request_inputs(provider, ctx)))
            if _stops(outcome):
                break
        return tuple(results)
