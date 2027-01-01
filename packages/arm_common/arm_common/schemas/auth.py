"""Auth and UI-side response schemas.

Login / logout / change-password live here. Read-side `JobDetailView` and
`ConfigView` / `ConfigUpdateRequest` are also UI-shaped projections — kept
in this module rather than `jobs.py` / a new `config.py` so the UI types
land in one place.
"""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from arm_common.enums import (
    AutoApplyHold,
    ContainerFormat,
    DeinterlaceBehaviour,
    DiscType,
    HwDecodeBehaviour,
    LanguageListsBehaviour,
    MediaType,
    MissMediaType,
    MissTitlesKept,
    OutputMode,
    PreviouslyRippedAction,
    RipMethod,
    RipPresetReason,
    SessionNote,
    SessionReason,
    TenBitBehaviour,
    TrackSelection,
    TranscodePresetReason,
    TranscodeTool,
    UserRole,
)
from arm_common.schemas.jobs import DiscFingerprintView, JobView, PreviousRipView, TrackView
from arm_common.schemas.ripper import ScanFailure


class LoginRequest(BaseModel):
    username: str
    password: str


class LoginResponse(BaseModel):
    access_token: str
    expires_at: datetime
    password_must_change: bool
    role: UserRole


class PasswordChangeRequest(BaseModel):
    current_password: str
    new_password: str = Field(min_length=8)


class TitlesReadView(BaseModel):
    """Where MakeMKV's title list stands for a job: `pending` while it reads the disc, `failed` with its typed
    reason when it could not (Start stays off until a retry reads it), else `ready`. Only a structure scan waits
    for the list, and a whole-disc dump never does (the rule of `title_map_service.start_blocker`)."""

    state: Literal["ready", "pending", "failed"]
    failure: ScanFailure | None = None
    # The sentence that tells the operator why MakeMKV failed and what to try; set with `failure`.
    message: str | None = None


class SessionDecisionView(BaseModel):
    """The session routing chose for a job, the rung that chose it and the rungs it passed over."""

    id: str
    name: str
    media_type: MediaType
    reason: SessionReason
    notes: list[SessionNote]
    is_builtin: bool


class AutomaticDecisionView(BaseModel):
    """What routing alone gives (the pick ignored): the session panel's Automatic row."""

    id: str | None
    name: str | None
    reason: SessionReason
    notes: list[SessionNote]


class RipPresetDecisionView(BaseModel):
    id: str
    name: str
    reason: RipPresetReason
    track_selection: TrackSelection
    output_mode: OutputMode
    # The session's own override; None when the scan's minimum applies.
    min_length_seconds: int | None


class TranscodePresetDecisionView(BaseModel):
    """The transcode preset of the session that will process the job: the parked one, else the routed one."""

    id: str
    name: str
    tool: TranscodeTool
    container: ContainerFormat
    # No encode: the files are moved as ripped.
    passthrough: bool
    reason: TranscodePresetReason


class AfterRipView(BaseModel):
    """Whether the after-rip pass may still queue the routed session unattended; `held_back` says why not."""

    auto: bool
    held_back: AutoApplyHold | None


class DecisionWarning(BaseModel):
    code: Literal["needs_bluray", "no_session"]


class JobDecisionView(BaseModel):
    """What governs the job's rip (its routed session) and what follows it (the parked session when one
    waits, else the routed one)."""

    session: SessionDecisionView | None
    # Equals `session` when the job has no pick.
    automatic: AutomaticDecisionView
    routing_media_type: MediaType | None
    disc_type: DiscType
    # None when no rip preset resolves (an unknown disc type with no session, or a dangling preset id).
    rip_preset: RipPresetDecisionView | None
    # From the parked session when one waits on the job, else the routed one; None when neither has one.
    transcode_preset: TranscodePresetDecisionView | None
    after_rip: AfterRipView
    # `no_session`: nothing routes and nothing is parked, so nothing will process the rip.
    warnings: list[DecisionWarning]


class JobDetailView(BaseModel):
    job: JobView
    tracks: list[TrackView]
    titles_read: TitlesReadView
    fingerprints: list[DiscFingerprintView] = Field(default_factory=list)
    # The earlier rip this held disc matched (metadata previously_ripped);
    # None when there is none or it has since been deleted.
    previous_rip: PreviousRipView | None = None
    decision: JobDecisionView


class ConfigView(BaseModel):
    """`Config` row projected for the UI. `session_signing_key` is intentionally absent.

    `provider_settings` holds each metadata provider's settings by provider id; the backend serves this view with
    the field narrowed to the typed settings its registered providers define."""

    makemkv_key: str | None
    provider_settings: dict[str, Any]
    auto_transcode_on_idle: bool
    auto_rip_on_insert: bool
    block_on_miss: bool
    rip_method: RipMethod
    rip_auto_full_disc_percent: int
    rip_end_on_completion_message: bool
    community_keydb_enabled: bool
    # Drive scanner tunables — operator-editable, read every tick.
    drive_scan_interval_seconds: int
    drive_detected_prune_days: int
    # Transcode dispatcher parallelism cap — operator-editable, read every
    # tick (the MAX_PARALLEL_TRANSCODES env var only seeds it on first boot).
    max_parallel_transcodes: int
    max_parallel_cpu_transcodes: int
    max_parallel_audio_transcodes: int
    # ISO-source ripping: concurrent ISO rips, 1 to 8 (default 1).
    max_parallel_iso_rips: int
    # Stage copies the stager runs at once (default 1).
    max_parallel_stages: int
    # Whether a stage is a real copy (staging on its own mount), so the limit
    # above applies; False while staging sits inside raw and a stage is a hard
    # link (read-only, derived from env Settings, not a Config column).
    stages_copy: bool
    # Shortest title the scan lists and the rip writes, in seconds.
    min_title_length_seconds: int
    # The MakeMKV scan timeout a drive uses unless it sets its own (read-only).
    default_scan_timeout_seconds: int
    # The scan idle limit a drive uses unless it sets its own (read-only).
    default_scan_idle_timeout_seconds: int
    # transcode_enabled: the runtime switch (a Config DB column, editable).
    # transcode_capable: the deployment capability (read-only, derived from env
    # Settings, not a Config column). capable=False renders the toggle locked.
    transcode_enabled: bool
    transcode_capable: bool
    makemkv_sdf_enabled: bool
    episode_sources: list[str]
    disc_hint_sources: list[str]
    episode_match_tolerance_seconds: int
    episode_auto_apply: bool
    tv_auto_apply: bool
    tv_auto_pick_best: bool
    ripping_paused: bool
    hold_for_review: bool
    manual_wait_seconds: int
    on_previously_ripped: PreviouslyRippedAction
    miss_media_type: MissMediaType
    miss_titles_kept: MissTitlesKept
    remove_raw_on_abandon: bool
    remove_raw_on_delete: bool
    transcode_deinterlace: DeinterlaceBehaviour
    transcode_hw_decode: HwDecodeBehaviour
    transcode_ten_bit: TenBitBehaviour
    transcode_language_lists: LanguageListsBehaviour
    audio_languages: list[str]
    subtitle_languages: list[str]
    notification_apprise_urls: list[str]
    notifications_enabled: bool
    # Days settled events are kept before the dispatcher prunes them; 0 = forever.
    event_retention_days: int
    movie_sources: list[str]
    music_sources: list[str]
    search_provider_movie: str
    search_provider_tv: str
    search_provider_music: str
    movie_auto_apply: bool
    movie_auto_pick_best: bool
    music_auto_apply: bool
    makemkv_key_valid: bool | None = None
    makemkv_key_state: str | None = None
    makemkv_key_checked_at: datetime | None = None
    # Drive whose ripper last reported the key status (the setup walkthrough's "checked by").
    makemkv_key_checked_by_drive_id: str | None = None
    updated_by_user_id: str | None
    updated_at: datetime | None


class ConfigUpdateRequest(BaseModel):
    """A config PATCH body: only the fields sent change. `provider_settings` is narrowed by the backend, like
    `ConfigView`'s."""

    makemkv_key: str | None = None
    provider_settings: dict[str, Any] | None = None
    auto_transcode_on_idle: bool | None = None
    auto_rip_on_insert: bool | None = None
    block_on_miss: bool | None = None
    rip_method: RipMethod | None = None
    rip_auto_full_disc_percent: int | None = None
    rip_end_on_completion_message: bool | None = None
    community_keydb_enabled: bool | None = None
    drive_scan_interval_seconds: int | None = None
    drive_detected_prune_days: int | None = None
    max_parallel_transcodes: int | None = None
    max_parallel_cpu_transcodes: int | None = None
    max_parallel_audio_transcodes: int | None = None
    max_parallel_iso_rips: int | None = None
    max_parallel_stages: int | None = None
    min_title_length_seconds: int | None = None
    transcode_enabled: bool | None = None
    makemkv_sdf_enabled: bool | None = None
    episode_sources: list[str] | None = None
    disc_hint_sources: list[str] | None = None
    episode_match_tolerance_seconds: int | None = None
    episode_auto_apply: bool | None = None
    tv_auto_apply: bool | None = None
    tv_auto_pick_best: bool | None = None
    ripping_paused: bool | None = None
    hold_for_review: bool | None = None
    manual_wait_seconds: int | None = None
    on_previously_ripped: PreviouslyRippedAction | None = None
    miss_media_type: MissMediaType | None = None
    miss_titles_kept: MissTitlesKept | None = None
    remove_raw_on_abandon: bool | None = None
    remove_raw_on_delete: bool | None = None
    transcode_deinterlace: DeinterlaceBehaviour | None = None
    transcode_hw_decode: HwDecodeBehaviour | None = None
    transcode_ten_bit: TenBitBehaviour | None = None
    transcode_language_lists: LanguageListsBehaviour | None = None
    audio_languages: list[str] | None = None
    subtitle_languages: list[str] | None = None
    notifications_enabled: bool | None = None
    event_retention_days: int | None = None
    movie_sources: list[str] | None = None
    music_sources: list[str] | None = None
    search_provider_movie: str | None = None
    search_provider_tv: str | None = None
    search_provider_music: str | None = None
    movie_auto_apply: bool | None = None
    movie_auto_pick_best: bool | None = None
    music_auto_apply: bool | None = None


class KeyCheckRequest(BaseModel):
    """Body for POST /api/config/keys/{name}/check. `value` is an unsaved
    candidate key to probe; when omitted (None), the stored key is used."""

    value: str | None = None


class KeyCheckResponse(BaseModel):
    name: str
    status: Literal["ok", "invalid", "missing", "error", "unknown"]
    detail: str | None = None
    checked_at: datetime | None = None


class DiagnosticsServiceView(BaseModel):
    name: str
    log_level: str


class DiagnosticsResponse(BaseModel):
    services: list[DiagnosticsServiceView]


class UserView(BaseModel):
    id: str
    username: str
    role: UserRole
    disabled: bool
    last_login_at: datetime | None = None


class UserDisabledRequest(BaseModel):
    disabled: bool


class UserPasswordSetRequest(BaseModel):
    new_password: str = Field(min_length=8)
