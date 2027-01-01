"""Pick one value per identity field from the stored claims by precedence. Pure: no I/O, no session; it compares
what the sources stored and never matches anything itself."""

from __future__ import annotations

import logging
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from arm_common.schemas.identity import TRACK_CLAIM_FIELDS, IdentityClaims, SourceClaims, TrackClaim

from arm_backend.identify.profiles import IdentifyProfile
from arm_backend.identify.resolve.fields import IDENTITY_JOB_FIELDS
from arm_backend.identify.resolve.ids import same_work
from arm_backend.identify.resolve.claims import PLACEMENT_PIN
from arm_backend.identify.resolve.precedence import (
    DISC_MAP_PREFIX,
    MANUAL,
    POST_RIP,
    ClaimTier,
    effective_round,
    known_tier,
    override_ok,
    sort_key,
)

logger = logging.getLogger(__name__)

# The one job field settled per key rather than whole (`_settled_ids`).
_IDS = "external_ids"
# Track fields only the operator sets: a file name replaces the name the session template builds.
_MANUAL_ONLY_TRACK_FIELDS = frozenset({"filename"})
# The track fields that say what a track is; the rest (names, edition, tick) describe it.
_PLACED_AS_FIELDS = ("role", "season", "episode", "episode_end")


@dataclass(frozen=True)
class WinningClaim:
    value: Any
    source: str


@dataclass(frozen=True)
class PlacementConflict:
    """A post-rip placement disagreed with the scan placement on a track and did not lead by enough to replace it;
    the scan answer stays on the track."""

    track_ref: str
    scan_source: str
    post_rip_source: str


@dataclass(frozen=True)
class ResolvedIdentity:
    """The winning value and source of every claimed job field and track field (keyed by `Track.source_ref`).
    `unsure`: a placement guess (a `suggestion` result) is on at least one track. `held_work`: the job title comes
    from a held or shortlisted work verdict. `placements`: the placement sources (the disc map included) that took
    part, in precedence order."""

    job: Mapping[str, WinningClaim] = field(default_factory=dict)
    tracks: Mapping[str, Mapping[str, WinningClaim]] = field(default_factory=dict)
    unsure: bool = False
    conflicts: tuple[PlacementConflict, ...] = ()
    held_work: bool = False
    placements: tuple[str, ...] = ()


def _usable_sources(claims: IdentityClaims, pins: Collection[str], disabled: frozenset[str]) -> list[str]:
    """The ids of the sources that may contribute: a known tier, status ok, and not unchecked by the operator
    unless pinned, in claim order."""
    usable: list[str] = []
    for source_id, source in claims.sources.items():
        if known_tier(source_id) is None:
            logger.debug("identity resolver: ignoring unknown source %s", source_id)
        elif source.status == "ok" and (source_id not in disabled or source_id in pins):
            usable.append(source_id)
    return usable


def _is_runtime_placement(source_id: str) -> bool:
    """A placement other than the disc map: one that matched the disc against a provider's episodes."""
    return known_tier(source_id) == ClaimTier.PLACEMENT and source_id != DISC_MAP_PREFIX


def _placement_rounds(ordered: Sequence[str], claims: IdentityClaims) -> tuple[str | None, str | None]:
    """The first runtime placement of each round in `ordered`: (scan, post_rip). The disc map takes no part: it
    is an exact answer, so a post-rip result never displaces it by margin, only by ranking above it."""
    placements = [s for s in ordered if _is_runtime_placement(s)]
    scan = next((s for s in placements if effective_round(claims.sources[s]) != POST_RIP), None)
    post = next((s for s in placements if effective_round(claims.sources[s]) == POST_RIP), None)
    return scan, post


def _disagree(a: TrackClaim, b: TrackClaim) -> bool:
    """Whether two claims place a track differently; a field one leaves out counts as None."""
    return a.model_dump(exclude={"confidence"}) != b.model_dump(exclude={"confidence"})


def _without_tracks(source: SourceClaims, refs: Collection[str]) -> SourceClaims:
    return source.model_copy(update={"tracks": {r: c for r, c in source.tracks.items() if r not in refs}})


def _post_rip_wins(
    sources: Mapping[str, SourceClaims], scan: str, post: str, pinned: str | None, profile: IdentifyProfile
) -> bool:
    """Whether the post-rip placement takes the contested tracks: the operator's pinned placement wins outright,
    otherwise the post-rip result needs the profile's override margin."""
    if pinned in (scan, post):
        return pinned == post
    return override_ok(sources[post], sources[scan], profile)


def _settle_override(
    sources: dict[str, SourceClaims], scan: str, post: str, pinned: str | None, profile: IdentifyProfile
) -> tuple[dict[str, SourceClaims], tuple[PlacementConflict, ...]]:
    """Give each track both rounds claim to one of them, whole (see `_post_rip_wins`). When the scan result keeps
    them by margin, every such track where the two disagree is a conflict; a pinned scan result has none. A track
    only one round claims keeps that claim."""
    old, new = sources[scan], sources[post]
    contested = sorted(old.tracks.keys() & new.tracks.keys())
    if _post_rip_wins(sources, scan, post, pinned, profile):
        return {**sources, scan: _without_tracks(old, contested)}, ()
    conflicts = tuple(
        PlacementConflict(ref, scan, post)
        for ref in contested
        if pinned != scan and _disagree(old.tracks[ref], new.tracks[ref])
    )
    return {**sources, post: _without_tracks(new, contested)}, conflicts


def _placed_as(claim: TrackClaim) -> tuple[object, ...]:
    """What `claim` says its track is: the role, the season and the episode numbers."""
    return tuple(getattr(claim, name) for name in _PLACED_AS_FIELDS)


def _differ(claim: TrackClaim, above: TrackClaim) -> bool:
    """Whether two claims on one track say it is different things: a field both state, with different values. A
    field either leaves out is no difference, so a claim that only ticks a track differs from nothing."""
    pairs = zip(_placed_as(claim), _placed_as(above), strict=True)
    return any(mine is not None and theirs is not None and mine != theirs for mine, theirs in pairs)


def _episodes(claim: TrackClaim) -> frozenset[tuple[int | None, int]]:
    """The (season, number) of every episode `claim` puts on its track: a range when it names an end."""
    if claim.episode is None:
        return frozenset()
    last = max(claim.episode, claim.episode_end or claim.episode)
    return frozenset((claim.season, number) for number in range(claim.episode, last + 1))


def _episode_tracks(tracks: Mapping[str, TrackClaim]) -> dict[tuple[int | None, int], set[str]]:
    """The refs of the tracks each episode is placed on."""
    placed: dict[tuple[int | None, int], set[str]] = {}
    for ref, claim in tracks.items():
        for episode in _episodes(claim):
            placed.setdefault(episode, set()).add(ref)
    return placed


def _standing_beside(lower: SourceClaims, upper: Mapping[str, TrackClaim]) -> SourceClaims:
    """`lower` without the track claims that contradict `upper`, the track claims of the placement ranked above
    it: a claim that says its track is something else (`_differ`), or that names an episode `upper` put on another
    track. Each goes whole, its tick included: two answers for one track are alternatives, never parts to merge."""
    placed = _episode_tracks(upper)
    contradicted = [
        ref
        for ref, claim in lower.tracks.items()
        if (ref in upper and _differ(claim, upper[ref]))
        or any(placed.get(episode, set()) - {ref} for episode in _episodes(claim))
    ]
    return _without_tracks(lower, contradicted)


def _settle_disc_map(sources: dict[str, SourceClaims], ordered: Sequence[str]) -> dict[str, SourceClaims]:
    """`sources` with the disc map and the runtime placements in `ordered` made one answer per track
    (`_standing_beside`): the disc map loses the track claims that contradict the runtime placements ranked above
    it, and each runtime placement ranked below it loses those that contradict what is left of the disc map."""
    if DISC_MAP_PREFIX not in ordered:
        return sources
    rank = ordered.index(DISC_MAP_PREFIX)
    above = {ref: claim for s in ordered[:rank] if _is_runtime_placement(s) for ref, claim in sources[s].tracks.items()}
    disc_map = _standing_beside(sources[DISC_MAP_PREFIX], above)
    below = {s: _standing_beside(sources[s], disc_map.tracks) for s in ordered[rank + 1 :] if _is_runtime_placement(s)}
    return {**sources, DISC_MAP_PREFIX: disc_map, **below}


def _claimable_track_fields(source_id: str) -> frozenset[str]:
    """The track fields `source_id` may win: every claim field for the operator, the rest without the manual-only
    ones (a file name)."""
    fields = frozenset(TRACK_CLAIM_FIELDS)
    return fields if source_id == MANUAL else fields - _MANUAL_ONLY_TRACK_FIELDS


def _collect_winners(
    sources: Mapping[str, SourceClaims], ordered: Sequence[str]
) -> tuple[dict[str, WinningClaim], dict[str, dict[str, WinningClaim]]]:
    """Each job and track field's value from the first source in `ordered` that claims it (a manual-only field from
    the operator alone); tracks with no field are dropped."""
    job: dict[str, WinningClaim] = {}
    tracks: dict[str, dict[str, WinningClaim]] = {}
    for source_id in ordered:
        source = sources[source_id]
        for name in source.job.model_fields_set & IDENTITY_JOB_FIELDS.keys():
            job.setdefault(name, WinningClaim(getattr(source.job, name), source_id))
        track_fields = _claimable_track_fields(source_id)
        for ref, claim in source.tracks.items():
            slot = tracks.setdefault(ref, {})
            for name in claim.model_fields_set & track_fields:
                slot.setdefault(name, WinningClaim(getattr(claim, name), source_id))
    ids = _settled_ids(sources, ordered)
    if ids is not None:
        job[_IDS] = ids
    return job, {ref: slot for ref, slot in tracks.items() if slot}


def _settled_ids(sources: Mapping[str, SourceClaims], ordered: Sequence[str]) -> WinningClaim | None:
    """The job's external ids, settled per id key: each key from the first source in `ordered` whose ids have it, so
    a lower source's ids show through on the keys the sources above it do not state, when they name the same work
    (`same_work`). The operator's claim of ids anchors them even with no ids: a lower source then adds nothing
    unless it agrees with the operator's ids, so an operator who cleared every id takes none from below. A key a
    source cleared (`cleared_ids`) is settled absent: no lower source's id for it shows. Its source (the provenance)
    is the first source that claims ids at all; None when none does."""
    claiming = [sid for sid in ordered if _IDS in sources[sid].job.model_fields_set]
    if not claiming:
        return None
    merged: dict[str, str] = {}
    settled: set[str] = set()
    anchored = False
    for sid in claiming:
        claim = sources[sid].job
        ids = claim.external_ids or {}
        if anchored and not same_work(merged, ids):
            continue
        merged.update({key: value for key, value in ids.items() if key not in settled})
        settled |= ids.keys() | set(claim.cleared_ids or ())
        anchored = bool(merged) or sid == MANUAL
    return WinningClaim(merged, claiming[0])


def _is_suggestion(claims: IdentityClaims, source_id: str, tier: ClaimTier) -> bool:
    return known_tier(source_id) == tier and claims.sources[source_id].suggestion


def _unsure(claims: IdentityClaims, tracks: Mapping[str, Mapping[str, WinningClaim]]) -> bool:
    """Whether a placement guess owns a field on any track. A guess the operator overrode on every track is no
    guess any more: the flag follows what is actually on the tracks."""
    owners = {w.source for slot in tracks.values() for w in slot.values()}
    return any(_is_suggestion(claims, s, ClaimTier.PLACEMENT) for s in owners)


def _held_work(claims: IdentityClaims, job: Mapping[str, WinningClaim]) -> bool:
    title = job.get("title")
    return title is not None and _is_suggestion(claims, title.source, ClaimTier.WORK)


def resolve(
    claims: IdentityClaims,
    *,
    profile: IdentifyProfile,
    ranks: Mapping[str, int] | None = None,
    disabled: frozenset[str] = frozenset(),
) -> ResolvedIdentity:
    """The winners over `claims`: tier, then within a tier pinned first, clean before suggestion, operator rank.
    Besides the disc map, only the first usable runtime placement of each round contributes (two matches of the
    same disc are alternatives, never parts to merge). A post-rip placement takes a contested track from the scan
    one when the operator pinned it, or by the profile's override margin unless the scan one is pinned. The disc
    map ranks among them: on a track the higher-ranked of the two places, the lower one only fills the fields it
    leaves empty when both say the track is the same thing, and is dropped from the track otherwise
    (`_settle_disc_map`)."""
    ranks = ranks or {}
    pins = set(claims.pin.values())
    ordered = _usable_sources(claims, pins, disabled)
    ordered.sort(key=lambda s: sort_key(s, claims, pins, ranks))
    scan, post = _placement_rounds(ordered, claims)
    ordered = [s for s in ordered if not _is_runtime_placement(s) or s in (scan, post)]
    sources = dict(claims.sources)
    conflicts: tuple[PlacementConflict, ...] = ()
    if scan is not None and post is not None:
        sources, conflicts = _settle_override(sources, scan, post, claims.pin.get(PLACEMENT_PIN), profile)
    sources = _settle_disc_map(sources, ordered)
    job, tracks = _collect_winners(sources, ordered)
    return ResolvedIdentity(
        job=job,
        tracks=tracks,
        unsure=_unsure(claims, tracks),
        conflicts=conflicts,
        held_work=_held_work(claims, job),
        placements=tuple(s for s in ordered if known_tier(s) == ClaimTier.PLACEMENT),
    )
