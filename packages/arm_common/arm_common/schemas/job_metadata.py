"""Typed core for `jobs.metadata_json`.

The bag holds four kinds of content, and this module gives each a home:

- `scan_result` — the full ScanResult dump from identify time (load-bearing:
  rip-start's track selection reads it). Already typed by `ScanResult`.
- `identity` — what identification concluded: which provider, the external
  ids, the synopsis. Written at identify; never merged from raw payloads.
- `music` — provider-shaped section with a real reader (the music naming tokens).
- `identity_claims` — per-source identity claims (arm_backend.identify.resolve).
- `flags` — booleans that steer behaviour (`unidentified` parks placeholder
  rips at ripped_awaiting_identify; `dispatch_timeout` is diagnostic;
  `rerip_allowed` lets a ripped disc through the previously-ripped check once).
- `previously_ripped` — the earlier rip a held disc matched (the review hold's
  reason; no countdown runs while it is set).
- `identify_report` — why the disc was identified as it was (arm_backend.identify.report); a work held for the
  operator's confirmation runs no countdown.
- `provider_raw` — everything a provider returned, keyed by provider name.
  Data for the raw viewer and future backfills, never read for behaviour.
  Rows migrated from the old top-level merge keep theirs under `"legacy"`.

`extra="allow"` everywhere, so a validate/dump round-trip on rows written
before migration 0032 doesn't drop whatever was there; tighten to `forbid`
once those rows are confirmed gone. The pending session lives in the
`pending_session_id` job column, not in this bag.
"""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from arm_common.schemas.external_ids import ExternalIds
from arm_common.schemas.identify import HoldReason, IdentifyReport
from arm_common.schemas.identity import IdentityClaims
from arm_common.schemas.ripper import ScanFailure, ScanResult, stored_scan_failure


class IdentityFacts(BaseModel):
    """What a person uses to tell titles apart: run, plot, rating, people.
    Each provider client fills it from its own payload (shared parsers live in
    `arm_backend.metadata.facts`); shown in the match picker and snapshotted on
    the job when a match is used."""

    model_config = ConfigDict(extra="ignore")

    end_year: int | None = None
    # Read the record's own `overview` instead; this copy is filled only when the job's snapshot is stored.
    overview: str | None = None
    rating: float | None = None  # 0-10
    rating_source: Literal["imdb", "tmdb", "tvmaze"] | None = None
    votes: int | None = None
    genres: list[str] = Field(default_factory=list)
    creators: list[str] = Field(default_factory=list)  # series creators, or a movie's directors
    cast: list[str] = Field(default_factory=list)  # top billed, at most three
    episode_count: int | None = None


class JobIdentity(BaseModel):
    """What identification concluded. Title/year/media_type/poster live on
    the Job row itself — this records where they came from and the ids that
    let a UI link out or re-query."""

    model_config = ConfigDict(extra="allow")

    provider: str
    external_ids: ExternalIds = Field(default_factory=dict)
    overview: str | None = None
    identified_at: datetime | None = None
    # Snapshot of the picked match's facts. Not refreshed; a later identify or accept replaces the whole identity.
    facts: IdentityFacts | None = None
    facts_fetched_at: datetime | None = None


class GenreVote(BaseModel):
    """A genre and the MusicBrainz votes it has."""

    name: str
    votes: int | None = None


class MusicTrackMeta(BaseModel):
    model_config = ConfigDict(extra="allow")

    title: str
    position: int | None = None
    length_ms: int | None = None
    disc_number: int | None = None
    # The track's genres, most votes first: its recording's votes and the album's, counted together.
    genres: list[GenreVote] = Field(default_factory=list)


class MusicMeta(BaseModel):
    model_config = ConfigDict(extra="allow")

    artist: str | None = None
    album: str | None = None
    tracks: list[MusicTrackMeta] = Field(default_factory=list)
    # The release's genres, most votes first (MusicBrainz: the release's and its release group's).
    genres: list[GenreVote] = Field(default_factory=list)


class JobFlags(BaseModel):
    model_config = ConfigDict(extra="allow")

    unidentified: bool = False
    dispatch_timeout: bool = False
    # On a ripped job: the operator chose "Rip again", so the next identify of
    # this disc skips the previously-ripped check once (and clears the flag).
    rerip_allowed: bool = False
    # A missed video disc parked under block_on_miss: it has no review
    # countdown and only the operator's Start releases it.
    blocked_miss: bool = False
    # The operator set this job's "one version / every version" choice on the card, so a change of
    # session no longer re-derives it from the session's default.
    versions_overridden: bool = False
    # A missed video disc stored with every film kept (`MissTitlesKept.ALL`):
    # its ticks are every film-level title under the job's version policy,
    # not the rip preset's rule.
    keeps_every_title: bool = False
    # The operator set how this disc rips (`Job.rip_method`), so it no longer follows the settings until Start.
    rip_method_overridden: bool = False


class PreviouslyRipped(BaseModel):
    """Why a held job sits in AWAITING_REVIEW without a countdown: its disc
    matched the fingerprint of an earlier rip (on_previously_ripped=hold)."""

    model_config = ConfigDict(extra="allow")

    job_id: str


# Identify-report hold reasons that hold the work itself for the operator to confirm, with no review countdown
# (a held match with auto-apply off, several releases fitting a CD).
CONFIRM_HOLD_REASONS = frozenset({HoldReason.AUTO_APPLY_OFF, HoldReason.AMBIGUOUS_TOC})


class JobMetadata(BaseModel):
    model_config = ConfigDict(extra="allow")

    scan_result: ScanResult | None = None
    identity: JobIdentity | None = None
    music: MusicMeta | None = None
    # What every identity source proposed (typed; see arm_common.schemas.identity).
    # Left-to-right union: a valid section parses as IdentityClaims; a corrupt
    # or future-version one passes through raw, so one bad row never fails a
    # bulk read and a validate/dump round-trip (resolve) never wipes it. The
    # backend's claims_of() warns and treats an invalid section as empty.
    identity_claims: IdentityClaims | dict[str, Any] | None = Field(default=None, union_mode="left_to_right")
    flags: JobFlags = Field(default_factory=JobFlags)
    # Set when on_previously_ripped=hold parked this job; names the earlier rip.
    previously_ripped: PreviouslyRipped | None = None
    # Why MakeMKV could not read a Blu-ray whose card was posted from the
    # playlist structure (arm_common.disc_titles.MAKEMKV_FAILURE_KEY). Set by
    # the titles report; absent while the read is pending and once MakeMKV's
    # titles are in. The card offers the retry, whole-disc and eject outcomes
    # while it is set.
    makemkv_failure: ScanFailure | None = None

    @field_validator("makemkv_failure", mode="before")
    @classmethod
    def _typed_failure(cls, stored: object) -> ScanFailure | None:
        """A failure stored as its text alone (before it was typed) reads as a MakeMKV error."""
        return stored_scan_failure(stored)

    # A CD named with a default artist or album: for each album folder it was
    # applied under, the numbered one it claimed (0 = the plain folder,
    # n = "<folder> (n)"), so later sessions and retries for that folder land
    # in the same one and a renamed folder is numbered afresh.
    default_album_indexes: dict[str, int] = Field(default_factory=dict)
    # Why the disc was identified as it was (arm_backend.identify.report).
    identify_report: IdentifyReport | None = None
    # The ISO file name (without `.iso`) identify read the disc texts with; None for a physical drive. Re-reads of
    # the stored scan (placement, re-identify) use it.
    identify_source_name: str | None = None
    # The shortest title a DVD/BD rip writes, recorded at Start: the routed session's minimum, never below the scan's.
    # A title shorter than it is not ripped. None before Start and for a rip that reads no titles.
    rip_min_length_seconds: int | None = None
    provider_raw: dict[str, dict[str, Any]] = Field(default_factory=dict)


def flag_is_set(metadata_json: dict[str, Any] | None, name: str) -> bool:
    """Read a job flag: the `flags` section is authoritative, the old
    top-level key is the fallback for rows from before migration 0032."""
    md = metadata_json or {}
    flags = md.get("flags")
    if isinstance(flags, dict) and name in flags:
        return bool(flags[name])
    return bool(md.get(name))


def with_flags(metadata_json: dict[str, Any] | None, **flags: bool) -> dict[str, Any]:
    """Return a copy of the bag with the given flags set in the `flags`
    section (and any same-named legacy top-level keys removed)."""
    md = dict(metadata_json or {})
    section = dict(md.get("flags") or {})
    for name, value in flags.items():
        section[name] = value
        md.pop(name, None)
    md["flags"] = section
    return md


def without_flags(metadata_json: dict[str, Any] | None, *names: str) -> dict[str, Any]:
    """Return a copy of the bag with the named flags removed from the `flags`
    section (when it has one) and from the legacy top-level keys."""
    md = dict(metadata_json or {})
    for name in names:
        md.pop(name, None)
    if isinstance(md.get("flags"), dict):
        md["flags"] = {k: v for k, v in md["flags"].items() if k not in names}
    return md


def previously_ripped_job_id(metadata_json: dict[str, Any] | None) -> str | None:
    """The earlier rip a held job matched (see PreviouslyRipped), or None."""
    section = (metadata_json or {}).get("previously_ripped")
    if isinstance(section, dict) and isinstance(section.get("job_id"), str):
        return str(section["job_id"])
    return None


def awaits_confirmation(metadata_json: dict[str, Any] | None) -> bool:
    """Whether the stored identify report holds the work for the operator to confirm (see CONFIRM_HOLD_REASONS)."""
    report = (metadata_json or {}).get("identify_report")
    reasons = report.get("hold_reasons") if isinstance(report, dict) else None
    return isinstance(reasons, list) and not CONFIRM_HOLD_REASONS.isdisjoint(reasons)


def no_countdown_reason(metadata_json: dict[str, Any] | None) -> str | None:
    """Why a held job waits with no review countdown, or None when it has one:
    a previously-ripped hold, a work held for confirmation, or a blocked miss."""
    if previously_ripped_job_id(metadata_json) is not None:
        return "this disc was ripped before"
    if awaits_confirmation(metadata_json):
        return "this disc is waiting for you to confirm its identity"
    if flag_is_set(metadata_json, "blocked_miss"):
        return "this disc is waiting for you to start it"
    return None
