"""Wire schemas: session/preset CRUD + apply + collision detection.

Read views (`SessionView`, `RipPresetView`, `TranscodePresetView`) project the
SQLModel rows for the UI; create/update requests are deliberately split so
server-managed fields (`is_builtin`, `created_by_user_id`, timestamps) can't
be smuggled in.
"""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from arm_common.transcode_behaviours import PresetBehaviours
from arm_common.schemas.handbrake import HandbrakeSettings, SettingIssue
from arm_common.schemas.naming import TemplateScope
from arm_common.enums import (
    ContainerFormat,
    MediaType,
    MusicCoverMaxSize,
    MusicCoverSize,
    MusicGenreLimit,
    MusicTagField,
    OutputMode,
    ParkedReason,
    SessionApplicationStatus,
    TrackSelection,
    TranscodePool,
    TranscodeTaskStatus,
    TranscodeTool,
)


class TrackFilters(BaseModel):
    """Declarative custom-track-selection rules persisted as `rip_presets.track_filters_json`.

    All conditions ANDed. `title_indices` (when set) restricts the candidate
    pool first; duration filters and `title_indices_exclude` apply after.
    """

    min_duration_seconds: int | None = Field(default=None, ge=0)
    max_duration_seconds: int | None = Field(default=None, ge=0)
    title_indices: list[int] | None = None
    title_indices_exclude: list[int] | None = None


# --- RipPreset ---------------------------------------------------------------


class RipPresetView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    media_type: MediaType
    is_builtin: bool
    track_selection: TrackSelection
    output_mode: OutputMode
    track_filters_json: dict[str, Any] | None
    created_by_user_id: str | None
    created_at: datetime | None
    updated_at: datetime | None


class RipPresetCreateRequest(BaseModel):
    name: str = Field(min_length=1)
    media_type: MediaType
    track_selection: TrackSelection
    output_mode: OutputMode
    track_filters_json: dict[str, Any] | None = None


class RipPresetUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1)
    track_selection: TrackSelection | None = None
    output_mode: OutputMode | None = None
    track_filters_json: dict[str, Any] | None = None


# --- TranscodePreset ---------------------------------------------------------


class TranscodePresetView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    media_type: MediaType
    is_builtin: bool
    tool: TranscodeTool
    preset_ref: str | None
    handbrake_settings: HandbrakeSettings | None
    # Defaults so a transcoder registering with an older backend's response still parses it.
    family_bases: dict[str, str] | None = None
    behaviours: PresetBehaviours | None = None
    imported: bool = False
    issues: list[SettingIssue] = Field(default_factory=list)
    host_notes: list[Literal["encodes_on_cpu_here"]] = Field(default_factory=list)
    container: ContainerFormat
    encoder: str
    extra_args: str | None
    created_by_user_id: str | None
    created_at: datetime | None
    updated_at: datetime | None


class TranscodePresetCreateRequest(BaseModel):
    name: str = Field(min_length=1)
    media_type: MediaType
    tool: TranscodeTool
    preset_ref: str | None = None
    handbrake_settings: HandbrakeSettings | None = None
    family_bases: dict[str, str] | None = None
    behaviours: PresetBehaviours | None = None
    imported: bool = False
    container: ContainerFormat
    encoder: str = Field(default="preset", min_length=1)
    extra_args: str | None = None


class TranscodePresetUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1)
    tool: TranscodeTool | None = None
    preset_ref: str | None = None
    handbrake_settings: HandbrakeSettings | None = None
    family_bases: dict[str, str] | None = None
    behaviours: PresetBehaviours | None = None
    container: ContainerFormat | None = None
    encoder: str | None = Field(default=None, min_length=1)
    extra_args: str | None = None


# --- Session -----------------------------------------------------------------


class SessionView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    media_type: MediaType
    is_builtin: bool
    rip_preset_id: str
    transcode_preset_id: str | None
    output_path_template: str
    # Path template per extra role (trailer, featurette, ...); movie and TV sessions, null for other media types.
    extras_templates: dict[str, str] | None
    # One per film (true) or every version (false) of a film a video disc holds more than once.
    tick_one_version: bool
    overrides_json: dict[str, Any] | None
    # Music sessions: the tags, and whether the cover, written into each encoded track.
    music_tag_fields: list[MusicTagField]
    # Music sessions: the Cover Art Archive size embedded as the cover.
    music_cover_size: MusicCoverSize
    # Music sessions: the largest cover file embedded.
    music_cover_max_size: MusicCoverMaxSize
    # Music sessions: how many genres the genre tag holds, most votes first.
    music_genre_limit: MusicGenreLimit
    # Music sessions: the percent of the top genre's votes a genre needs to be written.
    music_genre_min_usage: int
    remove_raw_on_complete: bool
    created_by_user_id: str | None
    created_at: datetime | None
    updated_at: datetime | None


class SessionCreateRequest(BaseModel):
    name: str = Field(min_length=1)
    media_type: MediaType
    rip_preset_id: str
    transcode_preset_id: str | None = None
    output_path_template: str = Field(min_length=1)
    # A movie session starts from the folder defaults when this is omitted; any other media type takes none.
    extras_templates: dict[str, str] | None = None
    tick_one_version: bool = True
    overrides_json: dict[str, Any] | None = None
    # Music sessions only; every choice when left out.
    music_tag_fields: list[MusicTagField] | None = None
    # Music sessions only; 500 px when left out.
    music_cover_size: MusicCoverSize | None = None
    # Music sessions only; 2 MB when left out.
    music_cover_max_size: MusicCoverMaxSize | None = None
    # Music sessions only; 5 when left out.
    music_genre_limit: MusicGenreLimit | None = None
    # Music sessions only; 90 (Picard's default) when left out.
    music_genre_min_usage: int | None = Field(default=None, ge=0, le=100)
    remove_raw_on_complete: bool = True


class SessionUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1)
    rip_preset_id: str | None = None
    transcode_preset_id: str | None = None
    output_path_template: str | None = Field(default=None, min_length=1)
    extras_templates: dict[str, str] | None = None
    tick_one_version: bool | None = None
    overrides_json: dict[str, Any] | None = None
    # Music sessions only.
    music_tag_fields: list[MusicTagField] | None = None
    music_cover_size: MusicCoverSize | None = None
    music_cover_max_size: MusicCoverMaxSize | None = None
    music_genre_limit: MusicGenreLimit | None = None
    music_genre_min_usage: int | None = Field(default=None, ge=0, le=100)
    remove_raw_on_complete: bool | None = None

    @field_validator("tick_one_version")
    @classmethod
    def _tick_one_version_is_set(cls, value: bool | None) -> bool | None:
        if value is None:
            raise ValueError("tick_one_version cannot be cleared")
        return value


class SessionCloneRequest(BaseModel):
    name: str = Field(min_length=1)


# --- SessionApplication / TranscodeTask --------------------------------------


class SessionApplicationView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    session_id: str
    job_id: str
    status: SessionApplicationStatus
    overrides_json: dict[str, Any] | None
    overwrite: bool
    created_by_user_id: str | None
    created_at: datetime | None
    completed_at: datetime | None


class TranscodeTaskView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    session_application_id: str
    # Resolved from the task's SessionApplication.job_id; populated by
    # GET /api/transcodes so the transcode card can link to the job detail.
    # None at other build sites (the card list is the only consumer).
    job_id: str | None = None
    source_track_id: str
    status: TranscodeTaskStatus
    # The pool the task occupies once spawned; a queued task with one has a
    # transcoder starting up, so it can be stopped like a running one.
    pool: TranscodePool | None = None
    # The latest spawn's claim outcome: the catalog encoder it ran, the device
    # path (null on the CPU), and why a GPU-capable profile fell back to the CPU.
    encoder: str | None = None
    encoder_device: str | None = None
    cpu_fallback_reason: str | None = None
    output_path: str | None
    progress_pct: int
    attempts: int
    claimed_by: str | None
    claim_heartbeat_at: datetime | None
    # When the current attempt was claimed (null while queued, and on rows
    # claimed before it existed). Encode time runs from here, not created_at.
    started_at: datetime | None = None
    # Encoder telemetry from the latest heartbeat (null before the first one,
    # and for engines that do not report the value).
    current_pass: str | None = None
    eta_seconds: int | None = None
    fps: float | None = None
    avg_fps: float | None = None
    last_error: str | None
    created_at: datetime | None
    updated_at: datetime | None


# --- Apply -------------------------------------------------------------------


class ApplySessionRequest(BaseModel):
    session_id: str
    overwrite: bool = False
    # Earlier rips of this disc whose finished output this apply replaces: their
    # tasks at the colliding paths are deleted. Needs `overwrite`.
    replace_job_ids: list[str] = []

    @model_validator(mode="after")
    def _replace_needs_overwrite(self) -> "ApplySessionRequest":
        if self.replace_job_ids and not self.overwrite:
            raise ValueError("replace_job_ids needs overwrite")
        return self


class CollisionCause(BaseModel):
    """What made two or more tracks of one apply resolve to the same path.

    `field` is the first that holds: every track carries the same filename
    override (`custom_filename`), else every track sits on the same episode
    (`placement`), else a filename override on some of the tracks writes the name
    the template gives the rest (`override_and_template`), else the session
    template names them alike (`template`).
    """

    field: Literal["custom_filename", "placement", "override_and_template", "template"]
    # Who set that field on the tracks (their `identity_provenance`): "manual"
    # or a claim source id. For `override_and_template`, who set the override.
    # None for `template`.
    source: str | None = None
    # The shared value: the override, the episode code ("S04E01"), or for
    # `override_and_template` and `template` the file name the tracks share.
    value: str | None = None
    # Whether the template the tracks are named with has the per-track `{track}` token.
    template_has_track_token: bool = False
    # For `custom_filename`: the path the first track gets with the overrides cleared, when clearing them frees
    # the path. Overrides set by hand are cleared together across every path of the apply, as the dialog's Clear
    # overrides does. None when the cleared names would still collide (the template has no per-track token, the
    # tracks share a placement, or another track takes the name), so there is nothing to offer.
    cleared_example: str | None = None


class CollisionJob(BaseModel):
    """The other job whose task holds a colliding path, as it stood when the collision was found.

    `replaceable` is `earlier_rip_of_this_disc and finished`: the apply may then
    take the path over by naming the job in `replace_job_ids`.
    """

    id: str
    title: str | None = None
    created_at: datetime | None = None
    # When its rip finished; None for a job that did not rip.
    ripped_at: datetime | None = None
    # Shares a disc fingerprint with the applying job.
    same_disc: bool = False
    # Of the same disc, and created before the applying job.
    earlier_rip_of_this_disc: bool = False
    # Ripped, and every one of its tasks at the colliding paths is done.
    finished: bool = False
    # One of its tasks at the colliding paths is queued or running (so not finished, and not for want of a rip).
    transcoding: bool = False
    replaceable: bool = False


class CollisionInfo(BaseModel):
    output_path: str
    existing_task_id: str | None
    # Whether a file sits at the path under MEDIA_ROOT (checked for existing_task too).
    on_filesystem: bool
    # Why the path was flagged: an existing live task in the DB, an existing
    # file on disk under MEDIA_ROOT, or two tracks in the same apply request
    # resolving to the same path.
    reason: Literal["existing_task", "on_disk", "duplicate_in_request"]
    # The job that owns the colliding task (via task -> session_application ->
    # job_id), populated only for reason="existing_task". Lets the UI say
    # "this path is claimed by job <X>" instead of a bare path string.
    existing_job_id: str | None = None
    # That job, when it is not the applying one. None on collisions stored before it was recorded.
    existing_job: CollisionJob | None = None
    # The applying job's tracks that resolve to this path, in apply order.
    track_ids: list[str] = []
    # Why the tracks share the path; set when two or more tracks resolve to it, whatever the reason.
    cause: CollisionCause | None = None


ParkedMissing = Literal["session", "rip_preset", "transcode_preset"]


class ParkedDetail(BaseModel):
    """The facts behind a parked application's `parked_reason`, stored in
    `SessionApplication.parked_detail`. Facts only: the UI words them.

    * encoder_unavailable: `encoder`, the encoder no device can run.
    * ten_bit_unavailable: `encoder`, the encoder no device has verified at 10 bits.
    * schema_pending: no facts.
    * collisions: `collisions`, the colliding output paths.
    * no_outputs: `excluded_count` (tracks excluded) and `unrouted_count`
      (tracks whose kind the session does not take), with `session_media_type`.
    * template: `template_error`, the naming error's message.
    * media_mismatch: `job_media_type` and `session_media_type`.
    * session_missing: `missing`, what was deleted.
    """

    encoder: str | None = None
    collisions: list[CollisionInfo] = []
    excluded_count: int | None = None
    unrouted_count: int | None = None
    template_error: str | None = None
    job_media_type: MediaType | None = None
    session_media_type: MediaType | None = None
    missing: ParkedMissing | None = None


class ParkedApplicationView(ParkedDetail):
    """A session application parked on a job (waiting_identify), why it is held (`reason`: None on a row stored
    before a reason was recorded, parked only until the rip finishes, or holding a reason this backend does not
    know), and the facts behind it (the `ParkedDetail` fields)."""

    id: str
    session_id: str
    reason: ParkedReason | None = None


class ApplySessionResponse(BaseModel):
    session_application: SessionApplicationView
    tasks: list[TranscodeTaskView]
    # Set when the apply parked (before the rip, or before identify): the
    # paths its outputs would collide with if they were filed now. A warning;
    # the rip-complete fan-out runs the real check. A blocking collision is a
    # 409 instead.
    collisions: list[CollisionInfo]
    idempotent: bool


# --- Template preview --------------------------------------------------------


class TemplatePreviewRequest(BaseModel):
    template: str = Field(min_length=1)
    media_type: MediaType
    has_transcode_preset: bool = True
    scope: TemplateScope = "main"


class TemplatePreviewResponse(BaseModel):
    expansion: str
    # The same synthetic expansion with every optional ({token?}) token empty;
    # None when the template has no optional tokens.
    expansion_without_optional: str | None = None
