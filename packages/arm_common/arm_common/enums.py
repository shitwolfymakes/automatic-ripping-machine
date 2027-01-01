from enum import StrEnum


class DiscType(StrEnum):
    DVD = "dvd"
    BLURAY = "bluray"
    CD = "cd"
    DATA = "data"
    UNKNOWN = "unknown"


class DeinterlaceBehaviour(StrEnum):
    AUTO = "auto"
    ALWAYS = "always"
    OFF = "off"


class HwDecodeBehaviour(StrEnum):
    AUTO = "auto"
    OFF = "off"


class TenBitBehaviour(StrEnum):
    ALLOW_8BIT = "allow_8bit"
    REQUIRE_10BIT = "require_10bit"


class LanguageListsBehaviour(StrEnum):
    FILL = "fill"
    LEAVE = "leave"


# Video discs: a miss parks in review with every title listed, and an
# unidentified rip of one finishes plain ripped, and a job's version policy
# applies only to them. Any other disc that misses keeps the plain miss path.
VIDEO_DISC_TYPES: frozenset[DiscType] = frozenset({DiscType.DVD, DiscType.BLURAY})


class ScanFailureReason(StrEnum):
    VOLUME_KEY_UNKNOWN = "volume_key_unknown"
    DISC_OPEN_FAILED = "disc_open_failed"
    # The drive reported read (medium) errors while MakeMKV scanned the disc.
    DRIVE_READ_ERROR = "drive_read_error"
    TIMED_OUT = "timed_out"
    # The disc probe as a whole (scan, rescans, 7-Zip and fingerprint reads) ran past its overall limit; the
    # detail carries the limit in seconds.
    PROBE_TIMEOUT = "probe_timeout"
    MAKEMKV_EXPIRED = "makemkv_expired"
    MAKEMKV_ERROR = "makemkv_error"
    # MakeMKV read the disc but listed no titles (the background title read of a structure scan).
    NO_TITLES = "no_titles"
    # A retried title read found the disc gone from the drive.
    NO_DISC = "no_disc"
    # A retried title read found the drive busy with another job's pipeline.
    DRIVE_BUSY = "drive_busy"


class DriveStatus(StrEnum):
    ONLINE = "online"
    OFFLINE = "offline"
    ERROR = "error"


class DriveMediaStatus(StrEnum):
    """What the drive thinks is in its tray. Reported by each ripper
    on a heartbeat so the backend can fail manual-trigger requests
    fast when the user clicks Start without loading a disc."""

    LOADED = "loaded"  # CDS_DISC_OK
    NO_DISC = "no_disc"  # CDS_NO_DISC
    TRAY_OPEN = "tray_open"  # CDS_TRAY_OPEN
    NOT_READY = "not_ready"  # CDS_DRIVE_NOT_READY (medium spinning up)
    # The device node exists but open() was refused (EPERM/EACCES — cgroup
    # rule not honoured, wrong group). Present-but-misconfigured; distinct
    # from DETACHED so the UI can say "fix permissions", not "plug it in".
    UNAVAILABLE = "unavailable"
    UNKNOWN = "unknown"  # CDS_NO_INFO, or ioctl unsupported on a probed device
    # No hardware behind this drive's identity right now (ENOENT/ENXIO/ENODEV):
    # unplugged, or not yet enumerated. The ripper keeps heartbeating so the
    # row stays visible; the backend derives DriveStatus.OFFLINE from this.
    DETACHED = "detached"


class DriveMode(StrEnum):
    AUTO = "auto"  # ripper auto-rips on disc insert
    MANUAL = "manual"  # ripper waits for an explicit manual.trigger


class DriveLifecycle(StrEnum):
    """Operator-owned state of a physical optical drive the backend has seen.
    Presence (plugged in right now) is a separate, orthogonal fact."""

    DETECTED = "detected"  # seen by the scanner, no decision yet
    IGNORED = "ignored"  # operator said "not ARM's" — never nag, never prune
    ENROLLED = "enrolled"  # operator said "ARM's" — a ripper serves it
    RETIRED = "retired"  # a virtual (ISO) drive whose one-shot rip has ended


class DriveKind(StrEnum):
    """What a Drive row represents. OPTICAL is a physical drive the scanner
    found; VIRTUAL is an ephemeral per-ISO-rip drive row (source_kind /
    source_path identify the ISO), created enrolled and retired when its one
    rip ends."""

    OPTICAL = "optical"
    VIRTUAL = "virtual"


class DriveSourceKind(StrEnum):
    """What a virtual drive's source is: an .iso image, or a disc folder (a
    BDMV / VIDEO_TS tree MakeMKV reads directly)."""

    ISO = "iso"
    FOLDER = "folder"


class IsoPreparePhase(StrEnum):
    """What an ISO ripper is doing before its job exists: scanning the image
    (or its extracted folder) or unpacking it for MakeMKV."""

    SCANNING = "scanning"
    EXTRACTING = "extracting"


class DriveIdentityKind(StrEnum):
    """What a Drive row's identity is keyed on. BY_ID is the udev
    /dev/disk/by-id link name (stable across replug and renumbering); PORT
    is the sysfs device path — the degraded fallback for drives that expose
    no serial, and the UI says so."""

    BY_ID = "by_id"
    PORT = "port"


class JobStatus(StrEnum):
    CREATED = "created"
    AWAITING_USER_ID = "awaiting_user_id"
    IDENTIFIED = "identified"
    RIPPING = "ripping"
    RIPPED = "ripped"
    RIPPED_PARTIAL = "ripped_partial"
    # A scanned + identified disc held for operator review (timed review gate).
    # The rip pipeline parks here, counting down `manual_wait_seconds`; on expiry
    # it auto-starts (unless globally paused), or the operator Starts/Cancels.
    # Distinct from AWAITING_USER_ID ("could not identify — needs operator ID").
    # Resolvable (PRESERVE) for identity edits; non-terminal. Review Track rows
    # may already exist (identify persists them for the review card), but the
    # disc is not ripped: an applied session always parks and fans out at
    # rip-complete.
    AWAITING_REVIEW = "awaiting_review"
    # Set by rip-complete when a placeholder disc rips successfully but
    # identification never landed (metadata_json["unidentified"]): transcode
    # is gated on identity, so the after-rip hooks wait for resolve, which
    # promotes this to RIPPED (not IDENTIFIED). Resolvable via the
    # /resolve endpoint just like AWAITING_USER_ID.
    RIPPED_AWAITING_IDENTIFY = "ripped_awaiting_identify"
    ABANDONED = "abandoned"
    FAILED = "failed"


# Canonical JobStatus groupings. Single source of truth — routers/services must
# import these rather than re-defining local copies.
TERMINAL_JOB_STATUSES: frozenset[JobStatus] = frozenset(
    {
        JobStatus.RIPPED,
        JobStatus.RIPPED_PARTIAL,
        JobStatus.RIPPED_AWAITING_IDENTIFY,
        JobStatus.ABANDONED,
        JobStatus.FAILED,
    }
)
# Pre-rip = disc present, not yet committed to a rip (reusable on re-identify).
PRE_RIP_JOB_STATUSES: frozenset[JobStatus] = frozenset(
    {
        JobStatus.CREATED,
        JobStatus.AWAITING_USER_ID,
        JobStatus.IDENTIFIED,
        JobStatus.AWAITING_REVIEW,
    }
)
NON_TERMINAL_JOB_STATUSES: frozenset[JobStatus] = PRE_RIP_JOB_STATUSES | frozenset({JobStatus.RIPPING})

# Identity edits (POST /jobs/{id}/resolve). PROMOTE flips status (to IDENTIFIED,
# or RIPPED for a ripped placeholder); PRESERVE edits identity in place.
RESOLVABLE_PROMOTE_JOB_STATUSES: frozenset[JobStatus] = frozenset(
    {JobStatus.AWAITING_USER_ID, JobStatus.RIPPED_AWAITING_IDENTIFY}
)
RESOLVABLE_PRESERVE_JOB_STATUSES: frozenset[JobStatus] = frozenset(
    {
        JobStatus.IDENTIFIED,
        JobStatus.RIPPED,
        JobStatus.RIPPED_PARTIAL,
        # A held review-gate disc accepts identity edits WITHOUT flipping status —
        # resolve = "I've identified it"; the separate Start = "begin ripping".
        # PRESERVE (not PROMOTE) keeps it in AWAITING_REVIEW after an edit.
        JobStatus.AWAITING_REVIEW,
    }
)
RESOLVABLE_JOB_STATUSES: frozenset[JobStatus] = RESOLVABLE_PROMOTE_JOB_STATUSES | RESOLVABLE_PRESERVE_JOB_STATUSES
# Session apply (POST /jobs/{id}/transcode). OK = resolve outputs now (or park
# as no_tracks pre-rip); PARK = park as waiting_identify until the job is identified.
APPLY_OK_JOB_STATUSES: frozenset[JobStatus] = frozenset(
    {JobStatus.IDENTIFIED, JobStatus.AWAITING_REVIEW, JobStatus.RIPPED, JobStatus.RIPPED_PARTIAL}
)
APPLY_PARK_JOB_STATUSES: frozenset[JobStatus] = frozenset(
    {JobStatus.AWAITING_USER_ID, JobStatus.RIPPED_AWAITING_IDENTIFY}
)
# Rip finished (successfully or as a placeholder); Track rows exist.
POST_RIP_JOB_STATUSES: frozenset[JobStatus] = frozenset(
    {JobStatus.RIPPED, JobStatus.RIPPED_PARTIAL, JobStatus.RIPPED_AWAITING_IDENTIFY}
)
# Jobs whose parked applications are re-drained when transcoding is re-enabled:
# the rip is done and identity is known, so the only thing that held an encode
# application parked was the toggle. Pre-rip jobs (identified, awaiting review)
# are left out: their applications stay parked until rip-complete drains them.
REDRAIN_JOB_STATUSES: frozenset[JobStatus] = frozenset({JobStatus.RIPPED, JobStatus.RIPPED_PARTIAL})


class TrackStatus(StrEnum):
    QUEUED = "queued"
    IN_PROGRESS = "in_progress"
    DONE = "done"
    FAILED = "failed"
    # Unticked before a per-title rip reached it: never read, so no file will exist.
    SKIPPED = "skipped"
    # Cancelled by the operator mid-rip: its run was killed, or its output discarded. Neither a rip nor a
    # failure; the title is excluded from the rip's outcome and gets no transcode.
    CANCELLED = "cancelled"


# Titles a rip no longer reads: unticked before a per-title rip reached them, or cancelled by the operator
# mid-rip. No file, no rip work, no transcode; crash recovery leaves them as they are.
UNRIPPED_TRACK_STATUSES: frozenset[TrackStatus] = frozenset({TrackStatus.SKIPPED, TrackStatus.CANCELLED})


class TrackKind(StrEnum):
    VIDEO_TITLE = "video_title"
    AUDIO_TRACK = "audio_track"
    DATA_DUMP = "data_dump"
    DISC_BACKUP = "disc_backup"


class RipMethod(StrEnum):
    """How a DVD/BD job picks its rip invocation: by the ticks at Start, or always one way."""

    # Per title when Start leaves an eligible title unticked, else one pass over the whole disc.
    AUTO = "auto"
    # Always one `makemkvcon mkv … all`.
    MKV_ALL = "mkv_all"
    # Always one `makemkvcon mkv … <title>` per ticked title.
    PER_TITLE = "per_title"


class RipInvocation(StrEnum):
    """How a DVD/BD rip, fresh or resumed, reads the disc: one invocation over every title, or one per title. The
    one the job's `RipMethod` chose at Start."""

    # One `makemkvcon mkv … all` over the whole disc; a resume deletes the new files of the settled titles.
    MKV_ALL = "mkv_all"
    # One `makemkvcon mkv … <title>` per selected, unsettled title.
    PER_TITLE = "per_title"


class TrackRole(StrEnum):
    """What one title on a disc is. Set by identity sources via the resolver
    (arm_backend.identity) or by the operator."""

    MAIN = "main"
    EPISODE = "episode"
    TRAILER = "trailer"
    FEATURETTE = "featurette"
    DELETED_SCENE = "deleted_scene"
    BEHIND_THE_SCENES = "behind_the_scenes"
    INTERVIEW = "interview"
    SHORT = "short"
    # The generic extra: TheDiscDB `Extra` and any type it adds later.
    EXTRA = "extra"


# The roles whose output is an extra: every role but MAIN and EPISODE. A movie or TV session names each with its own
# template (`sessions.extras_templates`).
EXTRA_ROLES: tuple[TrackRole, ...] = (
    TrackRole.TRAILER,
    TrackRole.FEATURETTE,
    TrackRole.DELETED_SCENE,
    TrackRole.BEHIND_THE_SCENES,
    TrackRole.INTERVIEW,
    TrackRole.SHORT,
    TrackRole.EXTRA,
)


class TitleClass(StrEnum):
    """What the classifier (arm_common.title_classes) decides about one scanned
    Blu-ray title."""

    # Kept; unique, or the representative of a group.
    PRIMARY = "primary"
    # Kept; one of >= 2 distinct cuts of the feature.
    EDITION = "edition"
    # Same clip sequence as the kept title, or a raw .m2ts a playlist covers.
    DUPLICATE = "duplicate"
    # Same clip set as the kept title, different order.
    DECOY = "decoy"
    # The kept title's clips plus one or two short extras (disclaimer, intro).
    VARIANT = "variant"
    # Another angle of the kept title's playlist.
    ANGLE = "angle"
    # The kept title's clips minus one or two short ones (a copy without chapters).
    SUBSET = "subset"
    # The kept title's clips in the other dimension (the 2D twin of a 3D title, or the reverse).
    VIEW = "view"
    # One or two short clips played over and over.
    LOOP = "loop"
    # A title MakeMKV leaves out whose clips a kept title already plays.
    REPEAT = "repeat"


class KeptBy(StrEnum):
    """Why a kept title won its group of titles that play the same feature."""

    # It is the only one with a playlist name.
    PLAYLIST_NAME = "playlist_name"
    # TheDiscDB calls it the main movie.
    THEDISCDB = "thediscdb"
    # Nothing set it apart: the lowest-numbered title.
    FIRST_LISTED = "first_listed"
    # The operator made it the kept title.
    OPERATOR = "operator"


class MediaType(StrEnum):
    MOVIE = "movie"
    TV = "tv"
    MUSIC = "music"
    DATA = "data"
    ISO = "iso"


class MusicTagField(StrEnum):
    """What a music session writes into each encoded track: one value per
    `MusicTags` field, then the embedded cover. Settings order."""

    ARTIST = "artist"
    ALBUM_ARTIST = "album_artist"
    ALBUM = "album"
    TITLE = "title"
    TRACK_NUMBER = "track_number"
    TRACK_TOTAL = "track_total"
    DISC_NUMBER = "disc_number"
    YEAR = "year"
    GENRE = "genre"
    MUSICBRAINZ_RELEASE_ID = "musicbrainz_release_id"
    COVER = "cover"


class MusicCoverSize(StrEnum):
    """The Cover Art Archive front cover a music session embeds: a thumbnail
    whose longest side is this many pixels, or the image as uploaded. The
    archive sends the original when it is smaller than the size asked for."""

    PX_250 = "250"
    PX_500 = "500"
    PX_1200 = "1200"
    SOURCE = "source"


class MusicCoverMaxSize(StrEnum):
    """The largest cover file a music session embeds. A Cover Art Archive cover
    over it gives way to the next smaller size; UNLIMITED embeds any size."""

    KB_500 = "500kb"
    MB_1 = "1mb"
    MB_2 = "2mb"
    MB_5 = "5mb"
    MB_10 = "10mb"
    UNLIMITED = "unlimited"


class MusicGenreLimit(StrEnum):
    """How many genres a music session writes into the genre tag, the most
    voted first. UNLIMITED writes every genre the release has."""

    G_1 = "1"
    G_2 = "2"
    G_3 = "3"
    G_4 = "4"
    G_5 = "5"
    G_6 = "6"
    G_7 = "7"
    G_8 = "8"
    G_9 = "9"
    G_10 = "10"
    UNLIMITED = "unlimited"


# Encoding settings do not depend on whether a video is a film or an episode,
# so a movie and a TV transcode preset are interchangeable.
VIDEO_MEDIA_TYPES: frozenset[MediaType] = frozenset({MediaType.MOVIE, MediaType.TV})


def transcode_preset_media_types(session_media_type: MediaType) -> frozenset[MediaType]:
    """The transcode preset media types that fit a session of this media type: both video types for a movie or TV
    session, else its own."""
    if session_media_type in VIDEO_MEDIA_TYPES:
        return VIDEO_MEDIA_TYPES
    return frozenset({session_media_type})


class SessionReason(StrEnum):
    """The routing rung that produced a job's session."""

    PICKED = "picked"  # pending_session_id (card, manual trigger, whole-disc copy)
    DRIVE_DEFAULT = "drive_default"
    ROUTE = "route"  # session_routes (media_type, disc_type)
    ROUTE_ANY_DISC = "route_any_disc"  # session_routes (media_type, NULL)
    NONE = "none"


class SessionNote(StrEnum):
    """Why a routing rung was passed over."""

    NO_DRIVE_DEFAULT = "no_drive_default"
    VIRTUAL_DRIVE = "virtual_drive"  # an ISO rip's drive has no default
    DRIVE_DEFAULT_INCOMPATIBLE = "drive_default_incompatible"
    DRIVE_DEFAULT_MISSING = "drive_default_missing"
    MEDIA_TYPE_UNKNOWN = "media_type_unknown"  # routes not consulted
    NO_ROUTE = "no_route"


class RipPresetReason(StrEnum):
    """Where a job's rip preset comes from: its routed session, else the disc type's default."""

    SESSION = "session"
    DISC_TYPE_DEFAULT = "disc_type_default"


class AutoApplyHold(StrEnum):
    """Why rip-complete may not queue the routed session unattended."""

    SESSION_APPLIED = "session_applied"  # a live application already carries the operator's choice
    UNIDENTIFIED = "unidentified"  # a non-CD disc, or a rip that finished first, still waiting to be identified
    AUTO_APPLY_OFF = "auto_apply_off"  # Config.auto_transcode_on_idle is off
    NO_SESSION = "no_session"  # nothing routes (the decision view only)
    RIP_FINISHED = "rip_finished"  # the after-rip pass has already run (the decision view only)


class TranscodePresetReason(StrEnum):
    """Whose transcode preset the decision shows: the session parked on the job before its rip (the one
    rip-complete fans out), else the routed one. The same rule as `effective_session`."""

    PARKED = "parked"
    ROUTED = "routed"


class TrackSelection(StrEnum):
    MAIN_FEATURE = "main_feature"
    ALL_TRACKS = "all_tracks"
    ARCHIVE = "archive"
    CUSTOM = "custom"


class OutputMode(StrEnum):
    TRACKS = "tracks"
    ISO = "iso"
    DATA_COPY = "data_copy"
    FOLDER = "folder"


class TranscodeTool(StrEnum):
    HANDBRAKE = "handbrake"
    ABCDE = "abcde"
    NONE = "none"


class ContainerFormat(StrEnum):
    MKV = "mkv"
    MP4 = "mp4"
    WEBM = "webm"
    FLAC = "flac"
    MP3 = "mp3"
    OGG = "ogg"
    ISO = "iso"
    NONE = "none"


class MissMediaType(StrEnum):
    """The media type a DVD or Blu-ray that misses identification starts with."""

    MOVIE = "movie"
    TV = "tv"


class MissTitlesKept(StrEnum):
    """Which titles an unidentified disc keeps: every film, or what the routed
    session's rip preset would keep."""

    ALL = "all"
    PRESET = "preset"


class PreviouslyRippedAction(StrEnum):
    """What identify does with a disc whose fingerprint matches an earlier rip
    (a job in POST_RIP_JOB_STATUSES, on any drive)."""

    # Park the new job in AWAITING_REVIEW with no countdown until the operator
    # chooses Rip again or Discard.
    HOLD = "hold"
    # Create no job; record a rip.duplicate_rejected event and eject the disc.
    REJECT = "reject"
    # Rip it again without asking.
    RIP = "rip"


class SessionApplicationStatus(StrEnum):
    WAITING_IDENTIFY = "waiting_identify"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    DONE_PARTIAL = "done_partial"
    FAILED = "failed"
    CANCELLED = "cancelled"


class ParkedReason(StrEnum):
    """What holds a parked (WAITING_IDENTIFY) session application, and so what releases it."""

    # Transcoding is switched off in Settings; switching it on redrains the application.
    TRANSCODE_DISABLED = "transcode_disabled"
    # No usable device verifies the session's pinned encoder; enabling or probing one redrains it.
    ENCODER_UNAVAILABLE = "encoder_unavailable"
    # Its HandBrake settings wait for a schema to check them against; storing one redrains it.
    SCHEMA_PENDING = "schema_pending"
    # Its profile requires 10-bit and no usable device verifies it; enabling or probing one redrains it.
    TEN_BIT_UNAVAILABLE = "ten_bit_unavailable"
    # Its output paths are already on disk or claimed by another live task; overwrite or remove them.
    COLLISIONS = "collisions"
    # The job is ripped but no track gives it an output: each is excluded or does not fit the session.
    NO_OUTPUTS = "no_outputs"
    # Its output path template cannot be filled for this job (a token with no value, say).
    TEMPLATE = "template"
    # The session's media type does not fit the job's.
    MEDIA_MISMATCH = "media_mismatch"
    # Its session, or the session's rip or transcode preset, was deleted.
    SESSION_MISSING = "session_missing"
    # It files a disc backup, and the job was ripped as titles: there is no backup track to file.
    NO_BACKUP_TRACK = "no_backup_track"


class TranscodeTaskStatus(StrEnum):
    QUEUED = "queued"
    IN_PROGRESS = "in_progress"
    DONE = "done"
    FAILED = "failed"
    # Stopped by a user: terminal like FAILED, but intentional, so it never
    # counts as a failure. `last_error` says who stopped it.
    CANCELLED = "cancelled"


def transcode_task_blocks_job_delete(status: TranscodeTaskStatus, *, spawned: bool) -> bool:
    """Whether this task keeps its job from being deleted: in progress, or
    queued and `spawned` (its pool set: the dispatcher sets it when it spawns
    the transcoder, before the transcoder's /claim). The cascade would pull
    such a task out from under its transcoder. A queued task that is not
    spawned has no transcoder working on it: the dispatcher holds it or has
    yet to reach it."""
    if status == TranscodeTaskStatus.IN_PROGRESS:
        return True
    return status == TranscodeTaskStatus.QUEUED and spawned


class StageStatus(StrEnum):
    """Where one track's copy from /raw to staging stands."""

    PENDING = "pending"  # waiting for the worker (new, resumed after restart, or retried)
    COPYING = "copying"  # claimed by the worker
    STAGED = "staged"  # final file at dest_path, committed
    FAILED = "failed"  # attempts exhausted or unrecoverable (source gone); last_error says why
    STALLED = "stalled"  # no bytes for ARM_STAGE_STALL_SECONDS; the worker re-queues or fails it


class GpuVendor(StrEnum):
    VAAPI = "vaapi"
    NVENC = "nvenc"
    QSV = "qsv"


class TranscodePool(StrEnum):
    """The resource pool a spawned transcode task occupies: a GPU device, a
    CPU (software) encode slot, or an audio (abcde) slot."""

    GPU = "gpu"
    CPU = "cpu"
    AUDIO = "audio"


class VideoCodec(StrEnum):
    H264 = "h264"
    H265 = "h265"
    AV1 = "av1"


class MakemkvKeyState(StrEnum):
    """Outcome of the ripper's disc-free `makemkvcon info disc:9999` probe.
    Stored on the Config singleton and read by the key check, preflight and config view.

    VALID                   — clean probe, key accepted.
    UNREGISTERED_OR_EXPIRED — MSG:5052/5055 (evaluation expired / no valid key).
    BINARY_EXPIRED          — MSG:5021 (60-day kill-switch; no key overrides it).
    FORMAT_INVALID          — configured key fails the M-/T- serial regex (pre-probe).
    PROBE_FAILED            — binary missing / timeout / undeterminable (→ valid=null).
    """

    VALID = "valid"
    UNREGISTERED_OR_EXPIRED = "unregistered_or_expired"
    BINARY_EXPIRED = "binary_expired"
    FORMAT_INVALID = "format_invalid"
    PROBE_FAILED = "probe_failed"


class KeydbState(StrEnum):
    """Outcome of the ripper's community-keydb fetch (`update_keydb.sh`),
    stored on the Config singleton and surfaced by /api/system/preflight.

    OK              — downloaded, filtered, installed; vuk_count set.
    DISABLED        — community keydb gated off via config.
    FRESH_KEPT      — age-gated skip; existing keydb retained (age_days set).
    DOWNLOAD_FAILED — all download retries failed; existing keydb retained.
    EMPTY           — fetched file not a ZIP / no keydb.cfg / no VUK entries.
    PROBE_FAILED    — wrapper could not run or parse the script.
    """

    OK = "ok"
    DISABLED = "disabled"
    FRESH_KEPT = "fresh_kept"
    DOWNLOAD_FAILED = "download_failed"
    EMPTY = "empty"
    PROBE_FAILED = "probe_failed"


class MakemkvSdfState(StrEnum):
    """Outcome of the ripper's MakeMKV SDF fetch (`update_sdf.sh`), stored on
    the Config singleton and surfaced by /api/system/preflight.

    UPDATED         — downloaded (official or mirror) and installed.
    FRESH_KEPT      — age-gated skip; existing SDF retained (age_days set).
    DISABLED        — SDF refresh gated off via config.
    DOWNLOAD_FAILED — all sources failed; baked/existing SDF retained.
    PROBE_FAILED    — wrapper could not run or parse the script.
    """

    UPDATED = "updated"
    FRESH_KEPT = "fresh_kept"
    DISABLED = "disabled"
    DOWNLOAD_FAILED = "download_failed"
    PROBE_FAILED = "probe_failed"


class UserRole(StrEnum):
    """Fixed two-account model.

    ADMIN — the single writer; the only account that can hold a session.
    GUEST — read-everything/write-nothing; acquired by having no token at all
            rather than by logging in, and gated by the `disabled` flag on its
            row.

    Stored as VARCHAR via `enum_column`, never a Postgres CREATE TYPE.
    """

    ADMIN = "admin"
    GUEST = "guest"


class SetupStep(StrEnum):
    """First-run setup walkthrough steps, in walkthrough order.

    Stored as VARCHAR keys inside Config.setup_progress JSON, validated in the app.
    """

    ACCOUNT = "account"
    SYSTEM = "system"
    DRIVES = "drives"
    MAKEMKV = "makemkv"
    METADATA = "metadata"
    DISCS = "discs"
    TRANSCODING = "transcoding"
    NOTIFICATIONS = "notifications"
    FINISH = "finish"


SETUP_STEP_ORDER: tuple[SetupStep, ...] = tuple(SetupStep)


class SetupStepState(StrEnum):
    DONE = "done"
    SKIPPED = "skipped"
    ATTENTION = "attention"
