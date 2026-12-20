from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, LargeBinary, String
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlmodel import Field, SQLModel

from arm_common.models._columns import enum_column, updated_at_column
from arm_common.enums import (
    DeinterlaceBehaviour,
    HwDecodeBehaviour,
    LanguageListsBehaviour,
    MissMediaType,
    MissTitlesKept,
    PreviouslyRippedAction,
    RipMethod,
    TenBitBehaviour,
)

# Days a settled event is kept before the message dispatcher prunes it.
DEFAULT_EVENT_RETENTION_DAYS = 30

# The CPU and audio transcode pool limits on a fresh install: the column
# defaults, and what the dispatcher uses while there is no config row.
DEFAULT_MAX_PARALLEL_CPU_TRANSCODES = 1
DEFAULT_MAX_PARALLEL_AUDIO_TRANSCODES = 8


class Config(SQLModel, table=True):
    __tablename__ = "config"

    id: int = Field(sa_column=Column(Integer, primary_key=True, autoincrement=False))
    # Operator's MakeMKV registration key (a purchased perma-key or a beta key
    # pasted in by hand). When set it is the authoritative source the ripper
    # writes into ~/.MakeMKV/settings.conf before each rip, overriding the
    # legacy MAKEMKV_KEY env var; when empty the ripper falls back to that env
    # var and then to the monthly forum beta-key scrape. See
    # services/ripper/arm_ripper/makemkv_key.py.
    makemkv_key: str | None = Field(default=None)
    # Disc-free makemkv key-validity, reported by the ripper's probe (see
    # services/ripper/arm_ripper/scan/makemkv_key_probe.py probe_makemkv_key + the
    # /api/ripper/makemkv-key-status endpoint). All null until a ripper reports.
    makemkv_key_valid: bool | None = Field(sa_column=Column(Boolean, nullable=True))
    makemkv_key_state: str | None = Field(sa_column=Column(String, nullable=True))
    makemkv_key_checked_at: datetime | None = Field(sa_column=Column(DateTime(timezone=True), nullable=True))
    # Community-keydb (FindVUK) auto-fetch: operator toggle + ripper-reported
    # status. The ripper downloads/filters/installs ~/.MakeMKV/keydb.cfg per rip
    # (fire-and-forget) when enabled; see services/ripper/arm_ripper/community_keydb.py.
    community_keydb_enabled: bool = Field(sa_column=Column(Boolean, nullable=False, server_default="true"))
    community_keydb_state: str | None = Field(sa_column=Column(String, nullable=True))
    community_keydb_vuk_count: int | None = Field(sa_column=Column(Integer, nullable=True))
    community_keydb_checked_at: datetime | None = Field(sa_column=Column(DateTime(timezone=True), nullable=True))
    # MakeMKV SDF (decryption data file) auto-fetch: operator toggle + ripper-
    # reported status. The ripper downloads/installs ~/.MakeMKV/sdf.bin per rip
    # (fire-and-forget) when enabled; see services/ripper/arm_ripper/makemkv_sdf.py.
    makemkv_sdf_enabled: bool = Field(sa_column=Column(Boolean, nullable=False, server_default="true"))
    makemkv_sdf_state: str | None = Field(sa_column=Column(String, nullable=True))
    makemkv_sdf_checked_at: datetime | None = Field(sa_column=Column(DateTime(timezone=True), nullable=True))
    # Each metadata provider's own settings, by provider id: the backend's provider packages define their shape
    # and read and write them through their typed settings models.
    provider_settings: dict[str, Any] = Field(
        default_factory=dict, sa_column=Column(JSONB, nullable=False, server_default="{}")
    )
    # Identity settings: ranked source lists for episode matching + disc
    # hints, the match-tolerance window, and the auto-apply gate. A provider
    # list (`*_sources`, `search_provider_*`) is NULL until the operator saves
    # one: the backend then uses its registered providers' order.
    episode_sources: list[str] | None = Field(default=None, sa_column=Column(ARRAY(String), nullable=True))
    disc_hint_sources: list[str] = Field(
        default_factory=lambda: ["bd_title", "iso_name", "label"],
        sa_column=Column(ARRAY(String), nullable=False, server_default="{bd_title,iso_name,label}"),
    )
    episode_match_tolerance_seconds: int = Field(
        default=300, sa_column=Column(Integer, nullable=False, server_default="300")
    )
    episode_auto_apply: bool = Field(default=True, sa_column=Column(Boolean, nullable=False, server_default="true"))
    tv_auto_apply: bool = Field(default=True, sa_column=Column(Boolean, nullable=False, server_default="true"))
    tv_auto_pick_best: bool = Field(default=False, sa_column=Column(Boolean, nullable=False, server_default="false"))
    # Identification settings: ranked online sources per media type, the job
    # page's search provider per type and per-type auto-apply gates. The TV
    # list is `episode_sources` above.
    movie_sources: list[str] | None = Field(default=None, sa_column=Column(ARRAY(String), nullable=True))
    music_sources: list[str] | None = Field(default=None, sa_column=Column(ARRAY(String), nullable=True))
    search_provider_movie: str | None = Field(default=None, sa_column=Column(String, nullable=True))
    search_provider_tv: str | None = Field(default=None, sa_column=Column(String, nullable=True))
    search_provider_music: str | None = Field(default=None, sa_column=Column(String, nullable=True))
    movie_auto_apply: bool = Field(default=True, sa_column=Column(Boolean, nullable=False, server_default="true"))
    movie_auto_pick_best: bool = Field(default=False, sa_column=Column(Boolean, nullable=False, server_default="false"))
    music_auto_apply: bool = Field(default=True, sa_column=Column(Boolean, nullable=False, server_default="true"))
    auto_transcode_on_idle: bool = Field(sa_column=Column(Boolean, nullable=False, server_default="false"))
    auto_rip_on_insert: bool = Field(sa_column=Column(Boolean, nullable=False, server_default="true"))
    block_on_miss: bool = Field(sa_column=Column(Boolean, nullable=False, server_default="true"))
    # Global default for ending a makemkvcon run once it reports the copy complete and its files are closed, instead of
    # at its exit. A drive's own value (Drive.rip_end_on_completion_message) overrides it; NULL there follows this.
    rip_end_on_completion_message: bool = Field(
        default=False, sa_column=Column(Boolean, nullable=False, server_default="false")
    )
    ripping_paused: bool = Field(sa_column=Column(Boolean, nullable=False, server_default="false"))
    # Timed pre-rip review gate: when on, an inserted disc scans + identifies then
    # parks in AWAITING_REVIEW for `manual_wait_seconds` before auto-starting the
    # rip (suppressed while `ripping_paused`). Off = today's auto-rip behavior.
    hold_for_review: bool = Field(sa_column=Column(Boolean, nullable=False, server_default="false"))
    manual_wait_seconds: int = Field(sa_column=Column(Integer, nullable=False, server_default="60"))
    # A disc whose fingerprint matches an earlier rip (on any drive): hold it
    # for the operator, reject (eject) it, or rip it again. VARCHAR, validated
    # app-side by PreviouslyRippedAction.
    on_previously_ripped: PreviouslyRippedAction = Field(
        default=PreviouslyRippedAction.HOLD,
        sa_column=enum_column(
            PreviouslyRippedAction,
            "on_previously_ripped",
            server_default=PreviouslyRippedAction.HOLD.value,
        ),
    )
    # How a DVD/Blu-ray is read: the whole disc in one pass by default; Auto picks per title or the whole disc at
    # Start from the ticks. A drive can have its own (Drive.rip_method, NULL follows this). Start records the
    # one it used on the job. VARCHAR, validated app-side by RipMethod.
    rip_method: RipMethod = Field(
        default=RipMethod.MKV_ALL,
        sa_column=enum_column(RipMethod, "rip_method", server_default=RipMethod.MKV_ALL.value),
    )
    # The least share of the disc (percent) the ticked titles must make up for the Auto method to rip the whole
    # disc in one pass; below it Auto rips only the ticked titles. Start records the one it used on the job.
    rip_auto_full_disc_percent: int = Field(default=50, sa_column=Column(Integer, nullable=False, server_default="50"))
    # What a DVD/Blu-ray that misses identification starts as, and which of its
    # titles it keeps. VARCHAR, validated app-side by MissMediaType / MissTitlesKept.
    miss_media_type: MissMediaType = Field(
        default=MissMediaType.MOVIE,
        sa_column=enum_column(MissMediaType, "miss_media_type", server_default=MissMediaType.MOVIE.value),
    )
    miss_titles_kept: MissTitlesKept = Field(
        default=MissTitlesKept.ALL,
        sa_column=enum_column(MissTitlesKept, "miss_titles_kept", server_default=MissTitlesKept.ALL.value),
    )
    # Global transcode behaviours; a profile can override either. VARCHAR,
    # validated app-side by DeinterlaceBehaviour / HwDecodeBehaviour.
    transcode_deinterlace: DeinterlaceBehaviour = Field(
        default=DeinterlaceBehaviour.AUTO,
        sa_column=enum_column(
            DeinterlaceBehaviour, "transcode_deinterlace", server_default=DeinterlaceBehaviour.AUTO.value
        ),
    )
    transcode_hw_decode: HwDecodeBehaviour = Field(
        default=HwDecodeBehaviour.AUTO,
        sa_column=enum_column(HwDecodeBehaviour, "transcode_hw_decode", server_default=HwDecodeBehaviour.AUTO.value),
    )
    # 10-bit handling and language lists; a profile can override the two
    # behaviours. The preferred languages are ISO 639-2 codes in order of
    # preference; empty means all languages.
    transcode_ten_bit: TenBitBehaviour = Field(
        default=TenBitBehaviour.ALLOW_8BIT,
        sa_column=enum_column(TenBitBehaviour, "transcode_ten_bit", server_default=TenBitBehaviour.ALLOW_8BIT.value),
    )
    transcode_language_lists: LanguageListsBehaviour = Field(
        default=LanguageListsBehaviour.FILL,
        sa_column=enum_column(
            LanguageListsBehaviour, "transcode_language_lists", server_default=LanguageListsBehaviour.FILL.value
        ),
    )
    audio_languages: list[str] = Field(
        default_factory=list,
        sa_column=Column(ARRAY(String), nullable=False, server_default="{}"),
    )
    subtitle_languages: list[str] = Field(
        default_factory=list,
        sa_column=Column(ARRAY(String), nullable=False, server_default="{}"),
    )
    # Drive scanner. Read on every tick, so edits apply live.
    drive_scan_interval_seconds: int = Field(sa_column=Column(Integer, nullable=False, server_default="30"))
    # Dispatcher parallelism cap - operator config (Settings > Transcoding).
    # NULL = not yet seeded; the backend's config seeder backfills it from
    # the MAX_PARALLEL_TRANSCODES env value once, then
    # this column is authoritative and the dispatcher reads it per tick.
    max_parallel_transcodes: int | None = Field(default=None, sa_column=Column(Integer, nullable=True))
    # Per-pool limits under that total: software (CPU) encodes and audio (abcde)
    # tasks that may run at once. GPU concurrency is per device (gpus.max_concurrent_tasks).
    max_parallel_cpu_transcodes: int = Field(
        default=DEFAULT_MAX_PARALLEL_CPU_TRANSCODES,
        sa_column=Column(Integer, nullable=False, server_default=str(DEFAULT_MAX_PARALLEL_CPU_TRANSCODES)),
    )
    max_parallel_audio_transcodes: int = Field(
        default=DEFAULT_MAX_PARALLEL_AUDIO_TRANSCODES,
        sa_column=Column(Integer, nullable=False, server_default=str(DEFAULT_MAX_PARALLEL_AUDIO_TRANSCODES)),
    )
    # ISO-source ripping (ephemeral per-ISO virtual drives, docs/developers/
    # architecture/10-iso-source-ripping.md): how many ISO rips may run at once.
    max_parallel_iso_rips: int = Field(default=1, sa_column=Column(Integer, nullable=False, server_default="1"))
    # How many stage copies (raw -> staging) the stager runs at once (Settings > Transcoding).
    max_parallel_stages: int = Field(default=1, sa_column=Column(Integer, nullable=False, server_default="1"))
    # Shortest title (seconds) the scan lists and the rip writes (Settings >
    # Ripping). A new row gets 120; NULL only on a row that predates the
    # column, which the config seeder fills once from the ripper min-length
    # env value. After that this column is authoritative.
    min_title_length_seconds: int | None = Field(
        default=120, sa_column=Column(Integer, nullable=True, server_default="120")
    )
    # Runtime transcode switch (Settings > Transcoding). NULL means the row
    # predates the column; every reader treats NULL as enabled and the config
    # seeder backfills it to true on the next boot. Encode-task creation and
    # container spawn honor it; passthrough (finalize) is never gated.
    transcode_enabled: bool | None = Field(
        default=None, sa_column=Column(Boolean, nullable=True, server_default="true")
    )
    drive_detected_prune_days: int = Field(sa_column=Column(Integer, nullable=False, server_default="7"))
    # Raw rip cleanup (Settings > Ripping > Raw files). Each removes the job's
    # /raw/<job_id>/ when the job is abandoned or deleted, unless the request
    # names its own `delete_raw`. Delete never touches library files here:
    # that is the separate, request-only `delete_media`.
    remove_raw_on_abandon: bool = Field(default=True, sa_column=Column(Boolean, nullable=False, server_default="true"))
    remove_raw_on_delete: bool = Field(default=True, sa_column=Column(Boolean, nullable=False, server_default="true"))
    notification_apprise_urls: list[str] = Field(
        default_factory=list,
        sa_column=Column(ARRAY(String), nullable=False, server_default="{}"),
    )
    notifications_enabled: bool = Field(
        default=False,
        sa_column=Column(Boolean, nullable=False, server_default="false"),
    )
    # Settled events (notified, or of a type no notification selects) older
    # than this many days are pruned by the message dispatcher; 0 keeps every
    # event forever.
    event_retention_days: int = Field(
        default=DEFAULT_EVENT_RETENTION_DAYS,
        sa_column=Column(Integer, nullable=False, server_default=str(DEFAULT_EVENT_RETENTION_DAYS)),
    )
    session_signing_key: bytes | None = Field(sa_column=Column(LargeBinary, nullable=True))
    # One-shot marker: built-in session_routes are seeded only when this
    # is false AND the table is empty; seeding then flips it true. Without
    # this, "seed when table empty" would silently resurrect a route a user
    # deliberately deleted on every backend restart. See migration
    # 0035_session_routes_seed_marker for why it is set true only on a
    # deployed Postgres DB whose session_routes table already has rows.
    session_routes_seeded: bool = Field(sa_column=Column(Boolean, nullable=False, server_default="false"))
    # First-run setup walkthrough: NULL completed_at
    # = the walkthrough is active; migration 0042 backfills it for installs in use.
    setup_completed_at: datetime | None = Field(default=None, sa_column=Column(DateTime(timezone=True), nullable=True))
    # {step_id: {"state": "done"|"skipped"|"attention", "at": iso}}; ids and
    # states are validated in the app (SetupStep / SetupStepState), never PG enums.
    setup_progress: dict[str, Any] = Field(
        default_factory=dict, sa_column=Column(JSONB, nullable=False, server_default="{}")
    )
    setup_checklist_dismissed_at: datetime | None = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )
    # "Finish later": the walkthrough stops redirecting, for every browser,
    # until Settings > "Run setup again" (restart) or completing it clears it.
    setup_deferred_at: datetime | None = Field(default=None, sa_column=Column(DateTime(timezone=True), nullable=True))
    # Which drive's ripper last reported the MakeMKV key status (setup "checked by").
    makemkv_key_checked_by_drive_id: str | None = Field(default=None, sa_column=Column(String, nullable=True))
    updated_by_user_id: str | None = Field(
        sa_column=Column(String, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    )
    updated_at: datetime | None = Field(sa_column=updated_at_column())
