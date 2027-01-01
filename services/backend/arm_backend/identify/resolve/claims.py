"""Load/store identity claims on a Job, plus the recorders for the two sources that live inside the backend
(manual edits, rip-preset selection)."""

from __future__ import annotations

import logging
from collections.abc import Collection, Iterable, Mapping
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ValidationError

from arm_common import Job, Track, TrackRole
from arm_common.schemas.identity import TRACK_CLAIM_FIELDS, IdentityClaims, JobClaim, SourceClaims, TrackClaim

from arm_backend.identify.resolve.fields import comparable, current_value
from arm_backend.identify.resolve.precedence import (
    DISC_MAP_PREFIX,
    FILL_PREFIX,
    HINT_PREFIX,
    MANUAL,
    PLACEMENT_PREFIX,
    PRESET,
    WORK_PREFIX,
    placement_method,
)

logger = logging.getLogger(__name__)

_TRACK_ATTR_TO_CLAIM = {attr: field for field, attr in TRACK_CLAIM_FIELDS.items()}
# The capability name the operator's placement pin is stored under.
PLACEMENT_PIN = "episode"


def claims_of(job: Job) -> IdentityClaims:
    raw = (job.metadata_json or {}).get("identity_claims")
    if raw is None:
        return IdentityClaims()
    try:
        return IdentityClaims.model_validate(raw)
    except ValidationError as e:
        logger.warning("identity_claims invalid job_id=%s; treating as empty: %s", job.id, e)
        return IdentityClaims()


def preferred_titles(job: Job) -> frozenset[str]:
    """Refs (`Track.source_ref`) of the titles the disc map calls the main movie in the job's stored claims; empty
    before the disc map has run."""
    source = claims_of(job).sources.get(DISC_MAP_PREFIX)
    if source is None:
        return frozenset()
    return frozenset(ref for ref, claim in source.tracks.items() if claim.role == TrackRole.MAIN)


def _store(job: Job, claims: IdentityClaims) -> None:
    # Reassign a NEW dict: SQLAlchemy's plain JSON column only notices
    # attribute assignment, not in-place mutation.
    job.metadata_json = {
        **(job.metadata_json or {}),
        "identity_claims": claims.model_dump(mode="json", exclude_unset=True),
    }


# The inputs that define what a source was asked; a stored result answers that request only.
REQUEST_KEYS = ("show_id", "season", "disc_number")


def _request(inputs: Mapping[str, Any]) -> tuple[Any, ...]:
    return tuple(inputs.get(key) for key in REQUEST_KEYS)


def _keeps_existing(new: SourceClaims, existing: SourceClaims) -> bool:
    """An error keeps a source's good claims when it answers the same request (show, season, disc); for any other
    request the claims are stale and the error replaces them."""
    return new.status == "error" and existing.status == "ok" and _request(new.inputs) == _request(existing.inputs)


def put_source(job: Job, source_id: str, source_claims: SourceClaims) -> None:
    claims = claims_of(job)
    existing = claims.sources.get(source_id)
    if existing is not None and _keeps_existing(source_claims, existing):
        # A provider outage must not wipe placements: the last good proposals for the same request stay and the
        # failure is recorded for the UI.
        at = source_claims.run_at.isoformat() if source_claims.run_at else None
        existing.extra = {**existing.extra, "last_error": {"at": at, "detail": source_claims.detail}}
        source_claims = existing
    claims.sources = {**claims.sources, source_id: source_claims}
    if source_id.startswith(PLACEMENT_PREFIX):
        claims.episodes_cleared = False
    _store(job, claims)


def _claim_value(attr: str, value: Any) -> tuple[str, Any]:
    field = _TRACK_ATTR_TO_CLAIM[attr]
    if field == "selected":
        return field, None if value is None else not value
    return field, value


def _manual(claims: IdentityClaims) -> SourceClaims:
    return claims.sources.get(MANUAL) or SourceClaims()


def _restated(owners: Mapping[str, str] | None, key: str, current: Any, value: Any) -> bool:
    """True when an edit only restates the current value and that value is not already the operator's. UIs
    re-send unchanged fields; turning those into manual claims would pin automatic values (and blanks) forever."""
    if (owners or {}).get(key) == MANUAL:
        return False
    return bool(comparable(current) == comparable(value))


def record_manual_track(job: Job, track: Track, edits: dict[str, Any]) -> bool:
    """Record the operator's track edits (keyed by Track attribute) as `manual` claims, skipping restated
    values. Returns whether any claim was recorded."""
    edits = {
        attr: value
        for attr, value in edits.items()
        if not _restated(track.identity_provenance, attr, getattr(track, attr), value)
    }
    if not edits:
        return False
    source_ref = track.source_ref
    claims = claims_of(job)
    manual = _manual(claims)
    current = manual.tracks.get(source_ref)
    merged = current.model_dump(exclude_unset=True) if current is not None else {}
    for attr, value in edits.items():
        field, claim_value = _claim_value(attr, value)
        merged[field] = claim_value
    manual.tracks = {**manual.tracks, source_ref: TrackClaim(**merged)}
    claims.sources = {**claims.sources, MANUAL: manual}
    _store(job, claims)
    return True


def revert_manual_track(job: Job, source_ref: str, attrs: Iterable[str]) -> None:
    claims = claims_of(job)
    manual = claims.sources.get(MANUAL)
    if manual is None or source_ref not in manual.tracks:
        return
    remaining = manual.tracks[source_ref].model_dump(exclude_unset=True)
    for attr in attrs:
        remaining.pop(_TRACK_ATTR_TO_CLAIM[attr], None)
    tracks = dict(manual.tracks)
    if remaining:
        tracks[source_ref] = TrackClaim(**remaining)
    else:
        del tracks[source_ref]
    manual.tracks = tracks
    claims.sources = {**claims.sources, MANUAL: manual}
    _store(job, claims)


def _merged_job_claim(before: dict[str, Any], sets: Mapping[str, Any], clears: Iterable[str]) -> dict[str, Any]:
    merged = dict(before)
    for field, value in sets.items():
        merged[field] = value.model_dump(exclude_unset=True) if isinstance(value, BaseModel) else value
    for field in clears:
        merged.pop(field, None)
    return merged


def record_manual_job(job: Job, edits: dict[str, Any], *, keep_restated: bool = False) -> bool:
    """Record the operator's job edits (keyed by claim field name) as `manual` claims, skipping restated values
    unless `keep_restated` (an explicit operator choice that must pin even a value an automatic source already
    set). A None value clears the field from the manual claim (never recorded as "unknown"), so the resolver
    falls back to the next claimant. Returns whether the stored claim changed."""
    clears = [field for field, value in edits.items() if value is None]
    sets = {field: value for field, value in edits.items() if value is not None}
    if not keep_restated:
        sets = {
            field: value
            for field, value in sets.items()
            if not _restated(job.identity_provenance, field, current_value(job, field), value)
        }
    claims = claims_of(job)
    manual = _manual(claims)
    before = manual.job.model_dump(exclude_unset=True)
    merged = _merged_job_claim(before, sets, clears)
    if merged == before:
        return False
    manual.job = JobClaim(**merged)
    claims.sources = {**claims.sources, MANUAL: manual}
    _store(job, claims)
    return True


def state_manual_job(job: Job, fields: Mapping[str, Any]) -> bool:
    """Store the operator's job fields (keyed by claim field name) as `manual` claims exactly as given: a None value
    is the operator stating the field empty, which outranks every other source. Returns whether the stored claim
    changed."""
    claims = claims_of(job)
    manual = _manual(claims)
    before = manual.job.model_dump(exclude_unset=True)
    merged = _merged_job_claim(before, fields, ())
    if merged == before:
        return False
    manual.job = JobClaim(**merged)
    claims.sources = {**claims.sources, MANUAL: manual}
    _store(job, claims)
    return True


def mark_suggestion(job: Job, source_id: str, suggestion: bool) -> None:
    """Mark one source's claims as held for the operator (or not); nothing changes when the job holds none from
    it."""
    claims = claims_of(job)
    source = claims.sources.get(source_id)
    if source is not None and source.suggestion != suggestion:
        claims.sources = {**claims.sources, source_id: source.model_copy(update={"suggestion": suggestion})}
        _store(job, claims)


def drop_source(job: Job, source_id: str) -> None:
    """Forget one source's claims; nothing changes when the job holds none from it."""
    claims = claims_of(job)
    if source_id in claims.sources:
        claims.sources = {sid: src for sid, src in claims.sources.items() if sid != source_id}
        _store(job, claims)


def forget_placements(job: Job, prefix: str) -> bool:
    """Forget the placement results whose source id starts with `prefix` (one method's, e.g. the episode matcher's),
    with the placement pin and the unsure flag; every other source, manual claims (hand-placed tracks, the operator's
    season) included, stays. Returns whether anything was removed. The caller settles again, which takes the
    forgotten placements off the tracks."""
    claims = claims_of(job)
    gone = [sid for sid in claims.sources if sid.startswith(prefix)]
    changed = bool(gone) or PLACEMENT_PIN in claims.pin or claims.unsure or not claims.episodes_cleared
    for sid in gone:
        del claims.sources[sid]
    claims.pin.pop(PLACEMENT_PIN, None)
    claims.unsure = False
    claims.episodes_cleared = True
    if changed:
        _store(job, claims)
    return changed


def forget_placements_outside(job: Job, methods: Collection[str]) -> bool:
    """Forget the placement results of every method not in `methods`; the pin, the unsure flag and the operator's
    clearing of episodes stay as they are. Returns whether anything was removed."""
    claims = claims_of(job)
    kept = {
        sid: source
        for sid, source in claims.sources.items()
        if not sid.startswith(PLACEMENT_PREFIX) or placement_method(sid) in methods
    }
    if len(kept) == len(claims.sources):
        return False
    claims.sources = kept
    _store(job, claims)
    return True


def clear_for_reidentify(claims: IdentityClaims, *, discard_manual: bool) -> IdentityClaims:
    """`claims` ready for a fresh identify: the `work:`, `fill:`, `hint:` and `placement:` sources are dropped; `manual`
    and `preset` stay unless `discard_manual` drops `manual` too."""
    dropped = (WORK_PREFIX, FILL_PREFIX, HINT_PREFIX, PLACEMENT_PREFIX)
    kept = {
        sid: src
        for sid, src in claims.sources.items()
        if not sid.startswith(dropped) and not (discard_manual and sid == MANUAL)
    }
    return claims.model_copy(update={"sources": kept})


def reset_for_reidentify(job: Job, *, discard_manual: bool) -> None:
    """Store the job's claims as `clear_for_reidentify` leaves them."""
    _store(job, clear_for_reidentify(claims_of(job), discard_manual=discard_manual))


def forget_show_ids(job: Job) -> None:
    """Set `inputs["show_id"]` to None in every stored placement entry: once the job names a different show, a
    stored entry must never again look like "the same request", so an error or backoff re-run cannot keep claims
    made for the previous show."""
    claims = claims_of(job)
    stale = [
        entry
        for source_id, entry in claims.sources.items()
        if source_id.startswith(PLACEMENT_PREFIX) and entry.inputs.get("show_id") is not None
    ]
    for entry in stale:
        entry.inputs = {**entry.inputs, "show_id": None}
    if stale:
        _store(job, claims)


def forget_work_ids(job: Job) -> None:
    """Forget the ids of the claims that described the job's previous work, once the operator names another show:
    the `external_ids` of every `work:` claim, and the id fill (`fill:` claims) whole. Nothing changes when the job
    holds none of them."""
    claims = claims_of(job)
    sources = {sid: src for sid, src in claims.sources.items() if not sid.startswith(FILL_PREFIX)}
    for sid, src in sources.items():
        if sid.startswith(WORK_PREFIX) and "external_ids" in src.job.model_fields_set:
            kept = src.job.model_dump(exclude_unset=True, exclude={"external_ids"})
            sources[sid] = src.model_copy(update={"job": JobClaim(**kept)})
    if sources != claims.sources:
        claims.sources = sources
        _store(job, claims)


def set_unsure(job: Job, unsure: bool) -> bool:
    """Store whether the winning placement is a guess (`ResolvedIdentity.unsure`). Returns whether the stored value
    changed."""
    claims = claims_of(job)
    if claims.unsure == unsure:
        return False
    claims.unsure = unsure
    _store(job, claims)
    return True


def set_pin(job: Job, capability: str, source_id: str) -> None:
    """Pin `source_id` as the operator's chosen source for `capability` -- it then outranks its tier-mates in the
    resolver."""
    claims = claims_of(job)
    claims.pin = {**claims.pin, capability: source_id}
    _store(job, claims)


def clear_pin(job: Job, capability: str) -> None:
    """Remove any pin for `capability`. A no-op when nothing is pinned."""
    claims = claims_of(job)
    if capability not in claims.pin:
        return
    claims.pin = {k: v for k, v in claims.pin.items() if k != capability}
    _store(job, claims)


def record_preset_selection(job: Job, selected: Mapping[str, bool], *, now: datetime) -> None:
    """The rip preset's keep/drop decision (`source_ref` -> ticked) is the lowest-tier proposal for `excluded`,
    so a disc map (or the operator) can override it by rule."""
    claims = claims_of(job)
    preset = claims.sources.get(PRESET) or SourceClaims()
    preset.tracks = {**preset.tracks, **{ref: TrackClaim(selected=ticked) for ref, ticked in selected.items()}}
    preset.run_at = now
    claims.sources = {**claims.sources, PRESET: preset}
    _store(job, claims)


def record_preset_job(job: Job, fields: Mapping[str, Any], *, now: datetime) -> None:
    """The preset's job fields (the media type a missed disc routes by): the lowest-tier proposal for them."""
    claims = claims_of(job)
    preset = claims.sources.get(PRESET) or SourceClaims()
    preset.job = JobClaim(**_merged_job_claim(preset.job.model_dump(exclude_unset=True), fields, ()))
    preset.run_at = now
    claims.sources = {**claims.sources, PRESET: preset}
    _store(job, claims)


def record_preset(job: Job, tracks: Iterable[Track], *, now: datetime) -> None:
    """Record the tracks' current ticks as the preset's decision."""
    record_preset_selection(job, {t.source_ref: not t.excluded for t in tracks}, now=now)


def _without_selected(source: SourceClaims, refs: set[str]) -> SourceClaims:
    """`source` with the `selected` proposal removed from the claims it makes for `refs`."""
    tracks = dict(source.tracks)
    for ref in refs.intersection(tracks):
        kept = tracks[ref].model_dump(exclude_unset=True)
        kept.pop("selected", None)
        tracks[ref] = TrackClaim(**kept)
    source.tracks = tracks
    return source


def withdraw_source_ticks(job: Job, refs: Iterable[str]) -> None:
    """Withdraw the `selected` proposals the metadata sources make for `refs`, so only the rip preset and the
    operator decide whether they are ticked."""
    withdrawn = set(refs)
    claims = claims_of(job)
    claims.sources = {
        sid: src if sid in (MANUAL, PRESET) else _without_selected(src, withdrawn)
        for sid, src in claims.sources.items()
    }
    _store(job, claims)


def record_preset_drop(job: Job, refs: Iterable[str], *, now: datetime) -> None:
    """Drop `refs` (titles MakeMKV cannot rip) through the preset's `excluded` proposal. No other source may keep
    them ticked, so the metadata sources' `selected` proposals are withdrawn for these refs; the caller reverts
    the operator's own ticks."""
    dropped = set(refs)
    withdraw_source_ticks(job, dropped)
    record_preset_selection(job, dict.fromkeys(dropped, False), now=now)
