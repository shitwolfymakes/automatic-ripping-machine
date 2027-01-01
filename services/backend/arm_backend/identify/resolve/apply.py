"""Write a `ResolvedIdentity` onto a job and its tracks, recording in `identity_provenance` which source set each
field."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from typing import Any

from arm_common import Job, Track
from arm_common.enums import UNRIPPED_TRACK_STATUSES
from arm_common.schemas.identity import TRACK_CLAIM_FIELDS

from arm_backend.identify.resolve.fields import IDENTITY_JOB_FIELDS, comparable, current_value, is_column, set_value
from arm_backend.identify.resolve.precedence import MANUAL, ClaimTier, known_tier
from arm_backend.identify.resolve.resolver import ResolvedIdentity, WinningClaim
from arm_backend.metadata.base import ProviderRecord
from arm_backend.metadata.identity_payload import metadata_with_identity

# What a track field goes back to when its owner no longer claims it; every other field goes back to None.
_TRACK_DEFAULTS: Mapping[str, Any] = {"excluded": False}
# Timestamps that do not make a re-applied provider record a change.
_RECORD_STAMPS = ("identified_at", "facts_fetched_at")
# The provider an identity section names when no provider record says which; the shared payload's convention.
_UNKNOWN_PROVIDER = "unknown"
# Metadata sections only a provider record fills.
_RECORD_KEYS = ("provider_raw", "music")


def _settle(prov: dict[str, str], key: str, winner: WinningClaim | None, default: Any) -> Any:
    """Update `prov[key]` for `winner` and return the value the field takes: the winner's, or `default` (with no
    provenance) when no source claims it."""
    if winner is not None:
        prov[key] = winner.source
        return winner.value
    prov.pop(key, None)
    return default


def _ensure_identity_section(job: Job, provider: str) -> None:
    """Give the job an `identity` section naming `provider` when it has none, so an id or fact can land in it
    (`JobIdentity.provider` is required)."""
    md = job.metadata_json or {}
    if not isinstance(md.get("identity"), dict):
        job.metadata_json = {**md, "identity": {"provider": provider}}


def _record_held(job_prov: Mapping[str, str], field: str, winner: WinningClaim | None) -> bool:
    """A field inside the identity section that no source claims or owns: the filed provider record's value."""
    return winner is None and field not in job_prov and not is_column(field)


def _apply_job_field(job: Job, field: str, winner: WinningClaim | None, prov: dict[str, str], provider: str) -> int:
    if _record_held(prov, field, winner):
        return 0
    value = _settle(prov, field, winner, None)
    if comparable(current_value(job, field)) == comparable(value):
        return 0
    if value is not None and not is_column(field):
        _ensure_identity_section(job, provider)
    set_value(job, field, value)
    return 1


def _carries_record(source: str) -> bool:
    return source == MANUAL or known_tier(source) == ClaimTier.WORK


def _claimed_part(section: Mapping[str, Any], owned: Mapping[str, str]) -> dict[str, Any]:
    """What of an identity section outlives its provider record, under the unknown provider: the ids (the resolve
    then settles them by their claims) and an end year a source owns."""
    kept: dict[str, Any] = {"provider": _UNKNOWN_PROVIDER} if "provider" in section else {}
    if section.get("external_ids") is not None:
        kept["external_ids"] = section["external_ids"]
    facts = section.get("facts")
    end_year = facts.get("end_year") if isinstance(facts, dict) else None
    if "end_year" in owned and end_year is not None:
        kept["facts"] = {"end_year": end_year}
    return kept


def _clear_provider_record(job: Job) -> int:
    """Forget the provider record of a work that no longer names the job (identity section record fields,
    provider_raw, music); the fields a source owns stay for the resolve to settle. Returns 1 when anything was
    removed."""
    md = dict(job.metadata_json or {})
    section = md.get("identity")
    cleared = {key: md.pop(key) for key in _RECORD_KEYS if key in md}
    if isinstance(section, dict):
        claimed = _claimed_part(section, job.identity_provenance or {})
        if claimed != section:
            md["identity"] = claimed
            cleared["identity"] = section
    if not cleared:
        return 0
    job.metadata_json = md
    return 1


def _record_view(md: Mapping[str, Any]) -> tuple[Any, ...]:
    """What a provider record writes into `md`, without its timestamps."""
    section = md.get("identity")
    identity = {k: v for k, v in section.items() if k not in _RECORD_STAMPS} if isinstance(section, dict) else section
    return identity, md.get("provider_raw"), md.get("music")


def _apply_provider_record(job: Job, title: WinningClaim | None, record: ProviderRecord | None) -> int:
    """File `record` (identity section with provider, ids, overview, facts; provider_raw; music) when the winning
    title came from a work or manual claim; with no such title any filed record is forgotten. A record that changes
    nothing beyond the timestamps is not written again. Returns 1 when the job's record changed."""
    if title is None or not _carries_record(title.source):
        return _clear_provider_record(job)
    if record is None:
        return 0
    md = job.metadata_json or {}
    updated = metadata_with_identity(md, record, identified_at=datetime.now(timezone.utc))
    if _record_view(updated) == _record_view(md):
        return 0
    job.metadata_json = updated
    return 1


def _to_attr_value(claim_field: str, value: Any) -> Any:
    if claim_field == "selected":
        return False if value is None else not value
    return value


def _apply_attr(track: Track, attr: str, winner: WinningClaim | None, prov: dict[str, str]) -> int:
    value = _settle(prov, attr, winner, _TRACK_DEFAULTS.get(attr))
    if getattr(track, attr) == value:
        return 0
    setattr(track, attr, value)
    return 1


def _never_reticked(track: Track, attr: str, winner: WinningClaim | None) -> bool:
    """A title skipped or cancelled was never ripped: nothing may tick it again (a manual tick is refused too),
    since there is no file to transcode. Unticking still applies."""
    return attr == "excluded" and track.status in UNRIPPED_TRACK_STATUSES and (winner is None or winner.value is False)


def _apply_track(track: Track, winners: Mapping[str, WinningClaim]) -> int:
    """Apply one track's winners to it and its provenance; returns how many fields changed."""
    prov = dict(track.identity_provenance or {})
    changed = 0
    for claim_field, attr in TRACK_CLAIM_FIELDS.items():
        w = winners.get(claim_field)
        if w is not None:
            w = WinningClaim(_to_attr_value(claim_field, w.value), w.source)
        if not _never_reticked(track, attr, w):
            changed += _apply_attr(track, attr, w, prov)
    track.identity_provenance = prov or None
    return changed


def apply_job_winner(job: Job, field: str, winner: WinningClaim) -> int:
    """Write one job field a claim just stored wins, with its provenance, for a caller that needs it on the job
    before the next resolve. Returns 1 when the field changed."""
    prov = dict(job.identity_provenance or {})
    changed = _apply_job_field(job, field, winner, prov, _UNKNOWN_PROVIDER)
    job.identity_provenance = prov or None
    return changed


def apply_identity(
    job: Job,
    tracks: Sequence[Track],
    identity: ResolvedIdentity,
    *,
    provider_record: ProviderRecord | None,
    changed_track_ids: set[str] | None = None,
) -> int:
    """Write every resolved job and track field with its provenance, and `provider_record` (the provider hit the
    winning work or manual title came from) as the job's `identity` section. Idempotent; returns how many fields
    changed and adds the ids of changed tracks to `changed_track_ids`."""
    changed = _apply_provider_record(job, identity.job.get("title"), provider_record)
    provider = (provider_record.ref.provider if provider_record is not None else None) or _UNKNOWN_PROVIDER
    job_prov = dict(job.identity_provenance or {})
    for name in IDENTITY_JOB_FIELDS:
        changed += _apply_job_field(job, name, identity.job.get(name), job_prov, provider)
    job.identity_provenance = job_prov or None
    for track in tracks:
        track_changed = _apply_track(track, identity.tracks.get(track.source_ref, {}))
        changed += track_changed
        if track_changed and changed_track_ids is not None:
            changed_track_ids.add(track.id)
    return changed
