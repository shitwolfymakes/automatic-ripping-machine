from datetime import datetime
from collections.abc import Callable
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, computed_field, field_validator

from arm_common.enums import (
    APPLY_OK_JOB_STATUSES,
    APPLY_PARK_JOB_STATUSES,
    NON_TERMINAL_JOB_STATUSES,
    RESOLVABLE_JOB_STATUSES,
    RESOLVABLE_PROMOTE_JOB_STATUSES,
    TERMINAL_JOB_STATUSES,
    DiscType,
    JobStatus,
    MediaType,
    RipInvocation,
    SessionApplicationStatus,
    StageStatus,
    TitleClass,
    TrackKind,
    TrackRole,
    TrackStatus,
    TranscodeTaskStatus,
)
from arm_common.disc_shape import looks_episodic as _looks_episodic
from arm_common.schemas.identity import IdentityClaims
from arm_common.schemas.job_metadata import ExternalIds, IdentityFacts, JobMetadata, MusicMeta


class ResolveMatch(BaseModel):
    """A search result the operator picked (from the match picker). Its
    presence makes `external_ids` replace the stored show ids wholesale."""

    model_config = ConfigDict(extra="forbid")

    provider: Literal["tmdb", "omdb", "tvmaze", "tvdb"]
    # The candidate's own poster, edited or not: it becomes the automatic one.
    poster_url: str | None = None
    # True when the operator edited the poster URL before using the match;
    # `poster_url_manual` is then the override (null clears it).
    poster_is_manual: bool = False
    poster_url_manual: str | None = None
    facts: IdentityFacts | None = None


class AcceptIdentityRequest(BaseModel):
    """POST /api/jobs/{id}/identity/accept body. `alternative` is the shortlist row to apply (an index into the
    suggestion's `alternatives`); a shortlist needs it, a single held match takes none."""

    model_config = ConfigDict(extra="forbid")

    alternative: int | None = Field(default=None, ge=0)


class ResolveRequest(BaseModel):
    """POST /api/jobs/{id}/resolve body.

    title/year are the full identity statement: every resolve restates them,
    so there is no "omitted" case for these two -- whatever value is sent
    (including null) is exactly what lands.

    media_type/season/disc_number/disc_total are classifications, not part of
    that statement, and follow different semantics: **omitted = keep** the
    stored value (a title-only fix -- e.g. picking a title in the identify
    dialog after a disc-hint source already filled disc_number/disc_total --
    must not wipe them), **explicit null = clear** it (the operator saying
    "this isn't a season" / "clear the kind" / "clear the disc position").
    The same omitted=keep / explicit-null=clears rule applies per-field
    inside `external_ids`: sending `external_ids` at all starts an identity
    edit, and each of its member fields (imdb/tmdb/tvdb/musicbrainz_release)
    that is explicitly present -- even as `null` -- clears that one id,
    while a member field left out of the payload keeps its previously
    stored value. Distinguishing "sent null" from "not sent" requires
    Pydantic's `model_fields_set`, not an `is not None` check, since both
    collapse to the same `None` once parsed.
    """

    # Unknown keys are a caller bug: there is no free-form metadata bag.
    model_config = ConfigDict(extra="forbid")

    title: str
    year: int | None = None
    disc_number: int | None = None
    disc_total: int | None = None
    media_type: MediaType | None = None
    season: int | None = None
    # Typed replacements for the last free-form uses.
    music: MusicMeta | None = None
    external_ids: ExternalIds | None = None
    match: ResolveMatch | None = None


class PreviousRipView(BaseModel):
    """The earlier rip a held disc matched (on_previously_ripped=hold), as the
    review card shows it. Filled on GET /api/jobs/{id} for a job whose
    metadata names one that still exists."""

    job_id: str
    title: str | None
    year: int | None
    status: JobStatus
    ripped_at: datetime | None
    # True when every finished transcode output recorded for it is still on
    # disk, False when any is gone, None when it has no finished outputs.
    outputs_present: bool | None


class RipAgainResponse(BaseModel):
    """POST /api/jobs/{id}/rip-again. `started_job_id` names a held copy of
    this disc that was started; otherwise `armed` means the next identify of
    the disc skips the previously-ripped check once."""

    started_job_id: str | None = None
    armed: bool = False


class ManualTriggerRequest(BaseModel):
    """POST /api/jobs/manual — kick off a rip on a drive that already has a
    disc in the tray. The ripper picks it up via WS command and runs the
    normal scan→identify→rip flow; the optional `session_id` is stamped on
    the resulting Job's `pending_session_id` column so `rip-complete`
    auto-applies it.
    """

    drive_id: str
    session_id: str | None = None


class ManualTriggerResponse(BaseModel):
    drive_id: str
    session_id: str | None


class AbandonJobRequest(BaseModel):
    """POST /api/jobs/{id}/abandon body. `delete_raw=true` also wipes
    `/raw/{job_id}/` so the drive can be reused without leftover partial
    rips on disk. The DB row stays (status=abandoned) for audit."""

    delete_raw: bool = False


class WholeDiscRipRequest(BaseModel):
    """POST /api/jobs/{id}/rip-whole-disc body: how to copy a disc MakeMKV could not read. `data` rips it the way a
    data disc rips (the built-in Data: Copy session), `iso` as a full-disc image (the built-in ISO dump session);
    both read the disc with dd."""

    copy_as: Literal["data", "iso"]


class BulkDeleteJobsRequest(BaseModel):
    """DELETE /api/jobs body (optional). Filters which terminal jobs are
    deleted:
      - `job_ids` set  -> delete only those jobs (still terminal-guarded)
      - `status` set   -> delete only terminal jobs in that JobStatus
      - neither set    -> delete ALL terminal jobs (legacy behavior)
    `job_ids` takes precedence over `status` if both are sent.
    """

    job_ids: list[str] | None = None
    status: str | None = None


class BulkDeleteJobsResponse(BaseModel):
    """DELETE /api/jobs response. `deleted_ids` lists the jobs whose DB
    rows were removed; `skipped_non_terminal` lists job IDs that were
    refused because they were still in flight: ripping (abandon them
    first) or transcoding (cancel their transcodes first)."""

    deleted_ids: list[str]
    skipped_non_terminal: list[str]


class DiscFingerprintView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    algo: str
    value: str
    created_at: datetime | None = None


class RipProgressSummary(BaseModel):
    """Per-job rip-phase summary surfaced on `JobView` so the dashboard can
    render `Track 3 / 8` without an N+1 fetch against `/api/jobs/{id}`.

    Populated only for jobs in `JobStatus.RIPPING`. `current_track_index`
    is the 1-based ordinal among `tracks` sorted by `Track.index` of the
    row currently in `IN_PROGRESS` (None if the rip is between tracks
    or just got going). Live progress percent for that track flows on
    the `ripper.progress.{job_id}` WS topic — not stored here.
    """

    tracks_total: int
    tracks_done: int
    tracks_failed: int
    current_track_id: str | None
    current_track_index: int | None


class TranscodeProgressSummary(BaseModel):
    """Per-job transcode-phase summary surfaced on `JobView`, derived by
    aggregating ALL of a job's `SessionApplication` rows. `state` is the
    job-level rollup (see `_summarize_transcode_progress`): `transcoding`
    while any session is in-flight, `done`/`done_partial`/`failed` once all
    are terminal. `None` on `JobView` means no session was applied (the job
    is `ripped`/awaiting action). Live per-task percent flows on the
    `transcode.progress.{task_id}` WS topic; `percent` here is a poll-time
    mean of the job's task `progress_pct`. `tasks_cancellable` counts the tasks
    still in progress or queued (dispatcher-held included): while it is above 0
    the job offers cancel-transcodes and no delete.
    """

    state: Literal["transcoding", "done", "done_partial", "failed"]
    tasks_total: int
    tasks_done: int
    tasks_failed: int
    percent: float
    tasks_cancellable: int = 0


class JobActions(BaseModel):
    """Operator actions the backend will accept for a job in its current status.

    Derived from the same status groups the endpoints enforce, so a UI button
    gated on these flags cannot offer an action its endpoint rejects. Role
    (admin/guest) gating stays in the UI.
    """

    can_resolve: bool
    can_apply: bool
    can_abandon: bool
    can_cancel_transcode: bool
    can_delete: bool


def job_actions_for(status: JobStatus, *, transcode_cancellable: bool = False) -> JobActions:
    """`transcode_cancellable`: a transcode task in progress or queued. The
    operator cancels it instead of deleting the job, which the backend refuses
    while a task runs."""
    return JobActions(
        can_resolve=status in RESOLVABLE_JOB_STATUSES,
        can_apply=status in APPLY_OK_JOB_STATUSES or status in APPLY_PARK_JOB_STATUSES,
        can_abandon=status in NON_TERMINAL_JOB_STATUSES,
        can_cancel_transcode=transcode_cancellable,
        can_delete=status in TERMINAL_JOB_STATUSES and not transcode_cancellable,
    )


def _mkv_all() -> RipInvocation:
    return RipInvocation.MKV_ALL


_rip_invocation_source: Callable[[], RipInvocation] = _mkv_all


def set_rip_invocation_source(source: Callable[[], RipInvocation]) -> None:
    """Install where every `JobView` reads the install's rip invocation. The backend sets it once, to its
    `ARM_RIP_INVOCATION` setting, so each JobView it builds (a response, a WebSocket payload) carries the real value."""
    global _rip_invocation_source
    _rip_invocation_source = source


def _current_rip_invocation() -> RipInvocation:
    return _rip_invocation_source()


class CdIdentityGaps(BaseModel):
    """What a CD not yet identified still lacks before it counts as
    identified: a blank album or artist. Track titles are not required."""

    album: bool
    artist: bool


def _cd_identity_gaps(metadata: JobMetadata) -> CdIdentityGaps | None:
    """The CD identity's gaps, or None when it has an album and an artist."""
    music = metadata.music or MusicMeta()
    album = not (music.album or "").strip()
    artist = not (music.artist or "").strip()
    if not (album or artist):
        return None
    return CdIdentityGaps(album=album, artist=artist)


def pending_cd_identity(disc_type: DiscType, status: JobStatus, metadata: JobMetadata) -> CdIdentityGaps | None:
    """What a CD not yet identified (an identify-gate status, or flagged
    unidentified) still lacks, or None: not a CD, already identified, or
    complete. A resolve leaves such a CD unidentified until this is None, so
    the operator can enter its identity a field at a time."""
    if disc_type != DiscType.CD:
        return None
    if status not in RESOLVABLE_PROMOTE_JOB_STATUSES and not metadata.flags.unidentified:
        return None
    return _cd_identity_gaps(metadata)


class JobView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    # Nullable: SET NULL when the drive that ran this job is later deleted
    # (a Drive row is disposable operational state). `drive_serial` is the
    # permanent record of which physical drive this was.
    drive_id: str | None
    drive_serial: str | None = None
    disc_type: DiscType
    status: JobStatus
    title: str | None
    year: int | None
    # Identity columns: the identified kind, the user-supplied TV
    # season, and the explicit per-rip session choice.
    media_type: MediaType | None = None
    season: int | None = None
    pending_session_id: str | None = None
    # One version of the film per set (True) or every version (False); None for a job that is not
    # a video disc. Snapshotted from the global default at creation.
    tick_one_version: bool | None = None
    # Sessions applied to this job that are parked (waiting_identify): pre-rip
    # they fan out at rip-complete; post-rip something else holds them (e.g.
    # transcoding disabled). Filled by GET /api/jobs and GET /api/jobs/{id}
    # only; other endpoints returning a JobView leave it empty.
    parked_session_ids: list[str] = []
    disc_number: int | None = None
    disc_total: int | None = None
    # {attribute: source_id} for resolver-managed fields (display-only).
    identity_provenance: dict[str, str] | None = None
    # Computed at identify; UI prefers `poster_url_manual` if set.
    poster_url: str | None = None
    poster_url_manual: str | None = None
    metadata_json: JobMetadata
    resumed_from_crash: bool
    # Timed review gate: when the countdown started (AWAITING_REVIEW). Drives the
    # ripper's remaining-delay calc + the UI's cosmetic countdown. Null otherwise.
    wait_start_time: datetime | None = None
    # Per-job review-gate pause: freezes this disc's countdown (UI shows paused).
    manual_pause: bool = False
    # Why a FAILED job failed, in a sentence for the operator; None otherwise.
    failure_reason: str | None = None
    # Populated only by the list endpoint for ripping jobs; None on
    # detail responses and on terminal/early-state jobs.
    rip_progress: RipProgressSummary | None = None
    # Populated by the jobs list + detail endpoints by aggregating the job's
    # session_applications. None when no session has been applied.
    transcode_progress: TranscodeProgressSummary | None = None
    # How this install reads a DVD/BD (the ARM_RIP_INVOCATION experiment): per_title rips only the ticked titles,
    # mkv_all writes every title. Read from the backend's setting when the view is built.
    rip_invocation: RipInvocation = Field(default_factory=_current_rip_invocation)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def actions(self) -> JobActions:
        progress = self.transcode_progress
        return job_actions_for(
            self.status, transcode_cancellable=progress is not None and progress.tasks_cancellable > 0
        )

    @computed_field  # type: ignore[prop-decorator]
    @property
    def looks_episodic(self) -> bool:
        """The stored scan looks like a TV disc (several same-length episode
        titles, no feature): the title search defaults to TV."""
        scan = self.metadata_json.scan_result
        return bool(scan and _looks_episodic(scan.titles))

    @computed_field  # type: ignore[prop-decorator]
    @property
    def has_series(self) -> bool:
        """A TV show is known: a TMDb id of kind tv, a TVDB or TVmaze id, or a
        show id some episode source resolved. False means the
        Match Episodes tab asks for the series first."""
        identity = self.metadata_json.identity
        ids = identity.external_ids if identity else None
        if ids and ((ids.tmdb and ids.tmdb_kind == "tv") or ids.tvdb or ids.tvmaze):
            return True
        claims = self.metadata_json.identity_claims
        if isinstance(claims, IdentityClaims):
            return any(src.inputs.get("show_id") for src in claims.sources.values())
        return False

    @computed_field  # type: ignore[prop-decorator]
    @property
    def cd_identity_gaps(self) -> CdIdentityGaps | None:
        """What a CD not yet identified still lacks (see pending_cd_identity):
        the job page lists it, since the rip waits until it is complete."""
        return pending_cd_identity(self.disc_type, self.status, self.metadata_json)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def episodes_unsure(self) -> bool:
        """The episode placement on the tracks came from a held result (a
        guess): the card shows it amber and the review countdown holds."""
        if self.media_type != MediaType.TV:
            return False
        claims = self.metadata_json.identity_claims
        return isinstance(claims, IdentityClaims) and claims.unsure


class HeldJobView(BaseModel):
    """Boot-probe payload for a disc held in AWAITING_REVIEW (timed review gate).

    `paused` is true when the held disc should survive a ripper reboot as a hold
    (global `ripping_paused`, or the per-job `manual_pause` set by review-pause).
    The ripper uses it to choose re-park (paused) vs. abandon-and-self-heal
    (counting down) on restart.
    """

    job: JobView
    paused: bool


TrackRevertField = Literal[
    "role",
    "title",
    "season",
    "episode_number",
    "episode_number_end",
    "episode_name",
    "custom_filename",
    "excluded",
    "edition",
]


class TrackEditRequest(BaseModel):
    """One entry in JobUpdateRequest.tracks. `track_id` selects the row; every
    other field is an optional operator edit (omitted=untouched, null=clear).
    Identity fields become `manual` identity proposals; `revert_fields` drops
    the operator's value for those fields and hands them back to the
    automatic sources."""

    model_config = ConfigDict(extra="forbid")

    track_id: str
    title: str | None = None
    year: int | None = None
    imdb_id: str | None = None
    poster_url: str | None = None
    role: TrackRole | None = None
    season: int | None = None
    episode_number: int | None = None
    episode_number_end: int | None = None
    episode_name: str | None = None
    excluded: bool | None = None
    custom_filename: str | None = None
    # The name of this version of the film (`{edition?}` in the output path); null or a revert clears it.
    edition: str | None = None
    revert_fields: list[TrackRevertField] = Field(default_factory=list)


class JobUpdateRequest(BaseModel):
    """PATCH /api/jobs/{id} body. `poster_url_manual` + disc fields edit the job;
    `tracks` applies per-track operator edits in the same atomic save. The JOB's
    title/year still live behind identify/resolve."""

    model_config = ConfigDict(extra="forbid")

    poster_url_manual: str | None = None
    disc_number: int | None = None
    disc_total: int | None = None
    # The header Movie | TV switch: the type alone, ids untouched. The episode
    # stage re-runs on the change (routers/jobs.py identity snapshot).
    media_type: MediaType | None = None
    # The card's "one version / every version" switch; only a video job that has not started takes it.
    tick_one_version: bool | None = None
    tracks: list[TrackEditRequest] | None = None

    @field_validator("tick_one_version")
    @classmethod
    def _tick_one_version_is_set(cls, value: bool | None) -> bool | None:
        if value is None:
            raise ValueError("tick_one_version cannot be cleared")
        return value


class TrackStageView(BaseModel):
    """A track's staging copy (raw to /staging): the state the job page shows beside the track."""

    model_config = ConfigDict(from_attributes=True)

    status: StageStatus
    bytes_durable: int
    source_size: int | None = None
    linked: bool | None = None
    attempts: int
    last_error: str | None = None
    staged_at: datetime | None = None


class TrackView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    job_id: str
    kind: TrackKind
    index: int
    source_ref: str
    status: TrackStatus
    # Status of the track's MOST-RECENT transcode_task (queued | in_progress |
    # done | failed). None when no transcode task exists yet (pre-session,
    # music, data tracks). NOT the rip status (`status` above) — this is the
    # transcode phase. Display-only; set by get_job_detail, not a Track column.
    transcode_status: TranscodeTaskStatus | None = None
    # Encoder frame rate from that task's latest heartbeat, so the job page
    # can show it beside an in-progress transcode. Same provenance as
    # transcode_status: display-only, set by get_job_detail.
    transcode_fps: float | None = None
    transcode_avg_fps: float | None = None
    output_path: str | None
    size_bytes: int | None
    # `expected_size_bytes` is the scan-time MakeMKV estimate (TINFO:t,11);
    # `size_bytes` is the post-rip actual from disk. UI prefers the actual
    # when present, falls back to the estimate (prefixed `~`) before the
    # rip starts so the tracks table isn't all em-dashes pre-rip.
    expected_size_bytes: int | None = None
    # `duration_seconds` is the post-rip actual; `expected_duration_seconds`
    # is the scan-time estimate (set by `select_tracks` at rip-start).
    # Until the ripper measures real durations from the produced files,
    # the dispatcher copies expected → actual at PATCH-DONE time so the
    # UI / transcoder don't see null durations on completed tracks.
    duration_seconds: int | None
    expected_duration_seconds: int | None = None
    attempts: int
    last_error: str | None
    label: str | None = None
    role: TrackRole | None = None
    edition: str | None = None
    source_file: str | None = None
    playlist_name: str | None = None
    title_class: TitleClass | None = None
    title_class_ref: str | None = None
    title: str | None = None
    year: int | None = None
    imdb_id: str | None = None
    poster_url: str | None = None
    episode_number: int | None = None
    episode_name: str | None = None
    episode_number_end: int | None = None
    season: int | None = None
    excluded: bool = False
    custom_filename: str | None = None
    # {attribute: source_id} for resolver-managed fields (display-only).
    identity_provenance: dict[str, str] | None = None
    # Review-card facts of a Blu-ray structure scan, display-only, set by get_job_detail: the title plays
    # a 3D (MVC) view, and MakeMKV's title list does not include it (it cannot be ripped).
    stereo_3d: bool = False
    unrippable: bool = False
    # The track's staging copy; None when it has no stage row (passthrough, pre-apply).
    # Display-only, set by get_job_detail.
    stage: TrackStageView | None = None
    # What the track's output is (the film, an episode, one kind of extra): its role, else the length rule of
    # `arm_backend.output_category`. Display-only, set by get_job_detail; None elsewhere.
    category: TrackRole | None = None
    # The name the track's output takes among the kept versions of one film ("Director's Cut", "3D"); None for a
    # title that is no named version. Display-only, set by get_job_detail.
    version_name: str | None = None


class RipStartResponse(BaseModel):
    job_id: str
    rip_preset_id: str
    tracks: list[TrackView]
    # Per-rip `--minlength` override resolved from the Session's
    # `overrides_json["min_length_seconds"]`. None means no override.
    # Surfaced here so the ripper doesn't have to read Session state itself.
    min_length_seconds: int | None = None
    # How this rip reads the disc, on a fresh rip and on every resume (after a
    # restart, or when the drive drops off the bus and comes back). From backend settings.
    rip_invocation: RipInvocation = RipInvocation.MKV_ALL
    # Whether each makemkvcon run of this rip may be ended once it reports the copy complete and its files are closed.
    # Resolved per request (the drive's override, else the global setting), so a resume sees the current answer.
    end_on_completion_message: bool
    # `Track.source_ref` -> the title number MakeMKV rips it as (`mkv title N`, and the `_tNN` output pairing).
    # Structure-keyed tracks (`00334.mpls:2`) get theirs from the job's title map; every other track's ref is
    # its title number already.
    title_numbers: dict[str, int] = Field(default_factory=dict)
    # The `source_ref`s of the ticked 3D titles whose MVC dependent view this rip must keep (D60: the job does not
    # transcode). MakeMKV's default selection drops that view, so the ripper adds it for these titles; every other
    # title rips under MakeMKV's own default.
    keep_3d_refs: list[str] = Field(default_factory=list)
    # The minimum title length the disc's scan listed titles with (the
    # configured setting for an older scan). The rip never goes below it, so
    # it writes no title the scan did not list. None from an older backend.
    min_title_length_seconds: int | None = None


# The one definition of apply/fan-out skip reasons — the backend engine
# (arm_backend.auto_session) imports this rather than re-declaring it, so the
# wire schema and the engine can never drift.
#
# "no_tracks" — no Track rows exist yet (pre-rip-start apply); fans out once
# rip-complete/resolve drains it. "no_outputs" — Track rows DO
# exist but none qualify for this session's media_type/exclusion, so
# compute_outputs legitimately resolves zero paths; re-applying after the
# rip won't change that outcome the way "no_tracks" implies it will.
# "media_mismatch" — the session's media_type is incompatible with the
# job's drive/disc-type routing (see `_media_types_compatible`); fanning
# out would apply the wrong session to the wrong kind of disc.
# "transcode_disabled" — the session resolves an encode (non-passthrough)
# preset but the deployment's runtime transcode switch is off (or the
# deployment isn't transcode-capable); passthrough sessions are never
# gated this way.
# "encoder_unavailable": the session resolves an encode preset whose
# catalog encoder is vendor-pinned (`arm_common.encoders.EncoderSpec.kind
# == "gpu"`) and no enabled `Gpu` row's probe currently verifies that
# vendor/codec; checked after the `transcode_disabled` gate, so a deployment
# with transcoding off reports "transcode_disabled" even when the encoder
# would also be unavailable.
ApplySkippedReason = Literal[
    "collisions",
    "template",
    "session_missing",
    "no_tracks",
    "no_outputs",
    "media_mismatch",
    "transcode_disabled",
    "encoder_unavailable",
]


class ResolveFanOutOutcomeView(BaseModel):
    """One waiting_identify application's post-resolve outcome.

    `status='queued'` + `skipped_reason=None` → the application was
    promoted and `task_count` newly-created transcode tasks are queued.
    Anything else → the application stays parked in `waiting_identify`
    and `error_detail` carries the reason for the UI to surface.
    `skipped_reason='no_tracks'` is the benign case: the rip has not started
    yet (no Track rows exist), so the application fans out at rip-complete.
    """

    session_application_id: str
    session_id: str
    status: SessionApplicationStatus
    task_count: int
    skipped_reason: ApplySkippedReason | None = None
    error_detail: str | None = None


class ResolveResponse(BaseModel):
    """POST /api/jobs/{id}/resolve response. The job always reflects the
    just-applied identity (status flipped to `identified`); `fan_out` lists
    the per-application outcomes from the parked-applications promotion
    pass — empty when no session was applied to the job before resolve.
    """

    job: JobView
    fan_out: list[ResolveFanOutOutcomeView]


class JobStatsResponse(BaseModel):
    """Dashboard aggregates. `by_type` counts `Job.disc_type` (the only type
    fact on the Job row itself; media_type lives on the applied Session)."""

    total: int
    by_status: dict[str, int]
    by_type: dict[str, int]
