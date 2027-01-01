from pydantic import BaseModel

from arm_common.enums import MissMediaType, MissTitlesKept, PreviouslyRippedAction


# The choices of a field that lists metadata providers. The backend's provider registry
# (arm_backend.metadata.providers) is their one owner: these fields carry no values here, and
# arm_backend.provider_fields fills each one's values, labels and required keys from the
# registered providers before it validates a setting or serves the schema.
PROVIDER_CHOICES: list[str] = []


class ConfigFieldMeta(BaseModel):
    """Render + classification metadata for one configuration field. The single
    source of truth for the settings UI: tier (secret/operator/infra), grouping,
    help text, render-type, and editability. Lives in code (not a DB table — the
    field set is migration-gated; not a sidecar JSON — that drifts). The guard
    test (tests/test_config_metadata.py) keeps it in sync with the schemas."""

    key: str
    group: str
    tier: str  # "secret" | "operator" | "infra"
    label: str
    help: str
    type: str  # "string" | "bool" | "int" | "enum" | "string[]" | "ranked" | "provider_settings" | "languages"
    editable: bool
    # Enum-backed fields derive these from the enum (declaration order is the
    # order the UI offers them), so a new member can't go unoffered.
    enum_values: list[str] | None = None
    # Display names for enum / ranked values (value -> label).
    enum_labels: dict[str, str] | None = None
    # Ranked only: value -> the secret it needs before it can run (a provider's API key, as the path
    # `provider_settings.<provider id>.<field>`).
    enum_requires: dict[str, str] | None = None
    # First-run walkthrough: which step renders this field, and in what order
    # Settings and setup share this one registry.
    setup_step: str | None = None
    setup_order: int | None = None
    # "Get a free key" link for API key fields.
    signup_url: str | None = None
    # Custom renderer id for ConfigSchemaField ("makemkv_key", "disc_handling").
    widget: str | None = None
    # Key of the field whose widget renders this one; forms skip it on its own.
    part_of: str | None = None


CONFIG_FIELD_META: list[ConfigFieldMeta] = [
    # --- Metadata ---
    # Every metadata provider's own settings (API keys, switches, refresh intervals): one typed object per provider,
    # whose fields the backend's provider list describes. The settings page and the setup walkthrough render them
    # from that list, in place of this entry.
    ConfigFieldMeta(
        key="provider_settings",
        group="Keys",
        tier="operator",
        label="Metadata providers",
        help="Each metadata provider's own settings: its API key and service options.",
        type="provider_settings",
        editable=True,
        # The setup walkthrough asks for the providers' API keys here, before the movie search provider.
        setup_step="metadata",
        setup_order=1,
    ),
    ConfigFieldMeta(
        key="makemkv_key",
        group="Keys",
        tier="secret",
        label="MakeMKV key",
        help="MakeMKV registration key (purchased perma-key or beta key).",
        type="string",
        editable=True,
        setup_step="makemkv",
        setup_order=1,
        widget="makemkv_key",
    ),
    ConfigFieldMeta(
        key="episode_sources",
        group="Identification",
        tier="operator",
        label="Episode sources",
        help=(
            "This ranking decides who places a TV disc's episodes, and online lookup tries the shows top to bottom. "
            "With TheDiscDB first, an exact disc match wins. Unticking TheDiscDB here stops only its episode "
            "placements; the TheDiscDB checkbox under Disc database switches it off entirely. TVmaze needs no key."
        ),
        type="ranked",
        editable=True,
        enum_values=PROVIDER_CHOICES,
    ),
    ConfigFieldMeta(
        key="disc_hint_sources",
        group="Identification",
        tier="operator",
        label="Read season and disc number from",
        help="Read from the disc in this order, before ARM identifies it.",
        type="ranked",
        editable=True,
        enum_values=["bd_title", "iso_name", "label"],
        enum_labels={"bd_title": "Blu-ray disc title", "iso_name": "ISO file name", "label": "Disc volume label"},
    ),
    ConfigFieldMeta(
        key="episode_match_tolerance_seconds",
        group="Identification",
        tier="operator",
        label="Match tolerance (seconds)",
        help=(
            "The most a track's runtime may differ from an episode's and still match. "
            "ARM narrows this to a tenth of the episode's runtime, at least 60 seconds. "
            "1 to 1800, default 300."
        ),
        type="int",
        editable=True,
    ),
    ConfigFieldMeta(
        key="episode_auto_apply",
        group="Identification",
        tier="operator",
        label="Apply confident matches",
        help=(
            "When off, a TV show match waits on the job page for you to confirm it and the disc is held with no "
            "countdown; every episode placement is then a guess too: still placed, shown amber, and it holds the "
            "countdown. Ripping › Review first still holds every disc."
        ),
        type="bool",
        editable=True,
    ),
    ConfigFieldMeta(
        key="tv_auto_apply",
        group="Identification",
        tier="operator",
        label="Apply confident TV show matches",
        help=(
            "When off, a TV show match waits on the job page for you to confirm it and the disc is held with no "
            "countdown. Ripping › Review first still holds every disc."
        ),
        type="bool",
        editable=True,
    ),
    ConfigFieldMeta(
        key="tv_auto_pick_best",
        group="Identification",
        tier="operator",
        label="Pick the best close TV match",
        help=(
            "When several TV titles fit a disc closely, apply the top one instead of waiting for you to choose. "
            "ARM still holds the disc when the top two score the same or the top title does not fit the disc's "
            "name well. Needs Apply confident matches on."
        ),
        type="bool",
        editable=True,
    ),
    ConfigFieldMeta(
        key="movie_sources",
        group="Identification",
        tier="operator",
        label="Movie sources",
        help="Tried top to bottom when a disc looks like a movie. ARM stops at the first confident match.",
        type="ranked",
        editable=True,
        enum_values=PROVIDER_CHOICES,
    ),
    ConfigFieldMeta(
        key="movie_auto_apply",
        group="Identification",
        tier="operator",
        label="Apply confident movie matches",
        help=(
            "When off, a movie match waits on the job page for you to confirm it and the disc is held with no "
            "countdown. Ripping › Review first still holds every disc."
        ),
        type="bool",
        editable=True,
    ),
    ConfigFieldMeta(
        key="movie_auto_pick_best",
        group="Identification",
        tier="operator",
        label="Pick the best close movie match",
        help=(
            "When several movie titles fit a disc closely, apply the top one instead of waiting for you to choose. "
            "ARM still holds the disc when the top two score the same or the top title does not fit the disc's "
            "name well. Needs Apply confident movie matches on."
        ),
        type="bool",
        editable=True,
    ),
    ConfigFieldMeta(
        key="music_sources",
        group="Identification",
        tier="operator",
        label="Music sources",
        help="Tried top to bottom for audio CDs, matched by the disc's track layout. MusicBrainz needs no key.",
        type="ranked",
        editable=True,
        enum_values=PROVIDER_CHOICES,
    ),
    ConfigFieldMeta(
        key="music_auto_apply",
        group="Identification",
        tier="operator",
        label="Apply confident music matches",
        help=(
            "When off, an audio CD match waits on the job page for you to confirm it and the disc is held with no "
            "countdown. Ripping › Review first still holds every disc."
        ),
        type="bool",
        editable=True,
    ),
    ConfigFieldMeta(
        key="search_provider_movie",
        group="Identification",
        tier="operator",
        label="Search movies with",
        help="The service behind the job page's search box for movies.",
        type="enum",
        editable=True,
        # The provider choice the wizard offers. Without it an operator
        # who saves only an OMDb key leaves the seeded `tmdb` default in place
        # and the Finish step reports a provider they were never shown.
        setup_step="metadata",
        setup_order=4,
        enum_values=PROVIDER_CHOICES,
    ),
    ConfigFieldMeta(
        key="search_provider_tv",
        group="Identification",
        tier="operator",
        label="Search TV with",
        help="The service behind the job page's search box for TV. TVmaze needs no key.",
        type="enum",
        editable=True,
        enum_values=PROVIDER_CHOICES,
    ),
    ConfigFieldMeta(
        key="search_provider_music",
        group="Identification",
        tier="operator",
        label="Search music with",
        help="The service behind the job page's search box for audio CDs.",
        type="enum",
        editable=True,
        enum_values=PROVIDER_CHOICES,
    ),
    # --- Ripping ---
    ConfigFieldMeta(
        key="auto_rip_on_insert",
        group="Ripping",
        tier="operator",
        label="Auto-rip on insert",
        help="Start ripping automatically when a disc is detected.",
        type="bool",
        editable=True,
        setup_step="discs",
        setup_order=1,
        widget="disc_handling",
    ),
    ConfigFieldMeta(
        key="on_previously_ripped",
        group="Ripping",
        tier="operator",
        label="When a disc was ripped before",
        help="What ARM does with a disc it has already ripped (on any drive). Hold waits for you to choose "
        "Rip again or Discard; Reject ejects it; Rip again rips it without asking.",
        type="enum",
        editable=True,
        enum_values=[m.value for m in PreviouslyRippedAction],
        enum_labels={"hold": "Hold for me", "reject": "Reject and eject", "rip": "Rip again"},
        setup_step="discs",
        setup_order=2,
    ),
    ConfigFieldMeta(
        key="rip_method",
        group="Ripping",
        tier="operator",
        label="Rip method",
        help="Always full disc, the default, rips every title in one pass: unticked titles are ripped too, and only "
        "the ticked ones are transcoded. Auto rips only the ticked titles when enough of the disc is unticked, by "
        "you or the preset, and the whole disc in one pass otherwise. Always per title rips each ticked title in "
        "its own pass. Disc images and folders use Auto in place of Always full disc, unless their drive has its "
        "own method. A disc waiting for Start follows a change here, unless its method was set on its own page.",
        type="enum",
        editable=True,
        enum_values=["auto", "mkv_all", "per_title"],
        enum_labels={"auto": "Auto", "mkv_all": "Always full disc", "per_title": "Always per title"},
    ),
    ConfigFieldMeta(
        key="rip_auto_full_disc_percent",
        group="Ripping",
        tier="operator",
        label="Single vs Rip All Threshold",
        help="When the ticked titles make up at least this share of the disc, by size, Auto rips the whole disc in "
        "one pass and leaves the unticked titles out of the transcode. Below it, Auto rips only the ticked titles, "
        "one at a time. 0 always rips the whole disc; 100 rips the whole disc only when every title is ticked. "
        "A disc waiting for Start follows a change here. Default 50%.",
        type="int",
        editable=True,
    ),
    ConfigFieldMeta(
        key="rip_end_on_completion_message",
        group="Ripping",
        tier="operator",
        label="End each title on MakeMKV's completion message",
        help="Finish each title as soon as MakeMKV reports the copy complete and the file is closed, instead of "
        "waiting for MakeMKV to exit. Off until validated.",
        type="bool",
        editable=True,
    ),
    ConfigFieldMeta(
        key="block_on_miss",
        group="Ripping",
        tier="operator",
        label="Block on metadata miss",
        help="Hold a disc for manual ID when no metadata match is found. Applies to every disc "
        "except an audio CD: a CD MusicBrainz doesn't know always rips, unidentified.",
        type="bool",
        editable=True,
    ),
    ConfigFieldMeta(
        key="community_keydb_enabled",
        group="Ripping",
        tier="operator",
        label="Download community decryption keys (KEYDB)",
        help="Opens Blu-rays MakeMKV can't decrypt on its own, using keys shared by other users (FindVUK).",
        type="bool",
        editable=True,
        setup_step="makemkv",
        setup_order=2,
    ),
    ConfigFieldMeta(
        key="makemkv_sdf_enabled",
        group="Ripping",
        tier="operator",
        label="Use MakeMKV's disc format updates (SDF)",
        help="Keeps MakeMKV able to read disc formats released after this version. "
        "A baseline ships in the image; this keeps it current.",
        type="bool",
        editable=True,
        setup_step="makemkv",
        setup_order=3,
    ),
    ConfigFieldMeta(
        key="ripping_paused",
        group="Ripping",
        tier="operator",
        label="Pause new rips",
        help="Reject new rip jobs (in-flight rips continue).",
        type="bool",
        editable=True,
    ),
    ConfigFieldMeta(
        key="hold_for_review",
        group="Ripping",
        tier="operator",
        label="Hold discs for review",
        help="Hold each inserted disc in a timed review state after scan + "
        "identify, so you can correct it before the rip starts. The rip "
        "auto-starts when the countdown ends (unless rips are paused).",
        type="bool",
        editable=True,
        part_of="auto_rip_on_insert",
    ),
    ConfigFieldMeta(
        key="manual_wait_seconds",
        group="Ripping",
        tier="operator",
        label="Review countdown (seconds)",
        help="How long a held disc waits for review before the rip auto-starts.",
        type="int",
        editable=True,
    ),
    ConfigFieldMeta(
        key="min_title_length_seconds",
        group="Ripping",
        tier="operator",
        label="Minimum title length (seconds)",
        help="Titles shorter than this are not listed or ripped. The scan and the rip both use it, so a disc's "
        "title list and its files always match. A session can raise it but not lower it. 0 to 3600 seconds.",
        type="int",
        editable=True,
    ),
    ConfigFieldMeta(
        key="max_parallel_iso_rips",
        group="Ripping",
        tier="operator",
        label="Max parallel ISO rips",
        help="How many ISO files can rip at the same time, 1 to 8. Each runs its own ripper.",
        type="int",
        editable=True,
    ),
    ConfigFieldMeta(
        key="remove_raw_on_abandon",
        group="Ripping",
        tier="operator",
        label="Remove raw files when a job is abandoned",
        help="Abandoning a job also deletes its raw rip folder. Off: the partial rip stays on disk.",
        type="bool",
        editable=True,
    ),
    ConfigFieldMeta(
        key="remove_raw_on_delete",
        group="Ripping",
        tier="operator",
        label="Remove raw files when a job is deleted",
        help="Deleting a job also deletes its raw rip folder. Files already in your library are never removed. "
        "Off: the raw files stay on disk.",
        type="bool",
        editable=True,
    ),
    # --- Transcoding ---
    ConfigFieldMeta(
        key="transcode_enabled",
        group="Transcoding",
        tier="operator",
        label="Enable transcoding",
        help="Master switch for encode work. Off: no new encode tasks are created or "
        "spawned; queued ones are held and resume when re-enabled. Passthrough "
        "sessions (plain file moves into the library) keep working either way.",
        type="bool",
        editable=True,
        setup_step="transcoding",
        setup_order=1,
    ),
    ConfigFieldMeta(
        key="transcode_capable",
        group="Transcoding",
        tier="infra",
        label="Transcode capable",
        help="Whether this deployment can run transcode containers at all "
        "(set at install time; a ripper-only install is not capable).",
        type="bool",
        editable=False,
    ),
    ConfigFieldMeta(
        key="auto_transcode_on_idle",
        group="Defaults",
        tier="operator",
        label="Apply these defaults automatically after each rip",
        help="When a rip completes, apply its default session (the drive's default when it fits the disc, "
        "else the media-type route) and queue its transcodes. A session chosen for one rip always applies.",
        type="bool",
        editable=True,
    ),
    ConfigFieldMeta(
        key="miss_media_type",
        group="Defaults",
        tier="operator",
        label="Treat unidentified video discs as",
        help="The media type a DVD or Blu-ray that misses identification starts with. "
        "Flip it on the review screen before you start the rip.",
        type="enum",
        enum_values=[m.value for m in MissMediaType],
        enum_labels={"movie": "Movie", "tv": "TV"},
        editable=True,
    ),
    ConfigFieldMeta(
        key="miss_titles_kept",
        group="Defaults",
        tier="operator",
        label="Titles kept on an unidentified disc",
        help="All keeps every film for you to review (every edition, no duplicate or partial copies). "
        "Preset keeps what the routed session's rip preset would (for example only the main feature).",
        type="enum",
        enum_values=[m.value for m in MissTitlesKept],
        enum_labels={"all": "Every film", "preset": "Same as the rip preset"},
        editable=True,
    ),
    # --- Notifications ---
    ConfigFieldMeta(
        key="notifications_enabled",
        group="Notifications",
        tier="operator",
        label="Enable notifications",
        help="Master toggle for outbound notification dispatch.",
        type="bool",
        editable=True,
    ),
    ConfigFieldMeta(
        key="event_retention_days",
        group="Notifications",
        tier="operator",
        label="Keep event history (days)",
        help=(
            "Rip, transcode and system events older than this are deleted once no notification still needs "
            "them. Inbox entries are kept. 0 keeps every event forever."
        ),
        type="int",
        editable=True,
    ),
    # NOTE: notification_apprise_urls (legacy flat list) is hidden — dispatch is
    # driven by NotificationChannel rows (/api/notifications), not this field. It
    # still round-trips in ConfigView for back-compat.
    # --- System (read-only infra, values from env Settings) ---
    ConfigFieldMeta(
        key="MEDIA_ROOT",
        group="System",
        tier="infra",
        label="Media root",
        help="Container path where finished media is written.",
        type="string",
        editable=False,
    ),
    ConfigFieldMeta(
        key="RAW_ROOT",
        group="System",
        tier="infra",
        label="Raw root",
        help="Container path for per-job raw rips.",
        type="string",
        editable=False,
    ),
    ConfigFieldMeta(
        key="ISO_INGRESS_ROOT",
        group="System",
        tier="infra",
        label="ISO ingress root",
        help="Sandbox path for ISO-import scanning.",
        type="string",
        editable=False,
    ),
    ConfigFieldMeta(
        key="BIND_PORT",
        group="System",
        tier="infra",
        label="Bind port",
        help="Backend HTTPS listen port.",
        type="string",
        editable=False,
    ),
    ConfigFieldMeta(
        key="transcode_deinterlace",
        group="Transcoding",
        tier="operator",
        label="Deinterlacing",
        help="Auto deinterlaces every disc except Blu-ray. Always deinterlaces every encode. "
        "Off leaves it to the profile's own filters. Each transcode profile can override this.",
        type="enum",
        enum_values=["auto", "always", "off"],
        enum_labels={
            "auto": "Auto (Blu-ray off, other discs on)",
            "always": "Always",
            "off": "Off (the profile decides)",
        },
        editable=True,
    ),
    ConfigFieldMeta(
        key="transcode_hw_decode",
        group="Transcoding",
        tier="operator",
        label="Hardware decoding",
        help="Auto decodes on the GPU when the encoder runs on one. Off adds no decoding flag, so an imported "
        "profile's own VideoHWDecode setting still applies. Each transcode profile can override this.",
        type="enum",
        enum_values=["auto", "off"],
        enum_labels={"auto": "Auto (use the GPU's decoder)", "off": "Off"},
        editable=True,
    ),
    ConfigFieldMeta(
        key="transcode_ten_bit",
        group="Transcoding",
        tier="operator",
        label="10-bit on a GPU without 10-bit",
        help="Allow 8-bit encodes at 8-bit on a GPU that cannot do 10-bit and says so in the job log. "
        "Require 10-bit waits for a GPU that can; a profile pinned to a GPU type with none is held. "
        "Both apply where the profile would encode at 10 bits: HandBrake's stock GPU presets are 8-bit, so a "
        "profile on one encodes at 8-bit either way unless it sets a bit depth. "
        "Each transcode profile can override this.",
        type="enum",
        enum_values=["allow_8bit", "require_10bit"],
        enum_labels={"allow_8bit": "Allow 8-bit (logged)", "require_10bit": "Require 10-bit"},
        editable=True,
    ),
    ConfigFieldMeta(
        key="transcode_language_lists",
        group="Transcoding",
        tier="operator",
        label="Language lists",
        help="Fill gives a profile that sets no audio or subtitle language list the preferred languages below. "
        "Each transcode profile can override this.",
        type="enum",
        enum_values=["fill", "leave"],
        enum_labels={"fill": "Fill empty lists from preferences", "leave": "Leave as the profile sets them"},
        editable=True,
    ),
    ConfigFieldMeta(
        key="audio_languages",
        group="Transcoding",
        tier="operator",
        label="Preferred audio languages",
        help="In order of preference; codes such as ger are stored as deu. Empty keeps every language; listing "
        "languages keeps only those. The built-in profiles keep every audio track in this list, pass AC-3, E-AC-3, "
        "DTS, DTS-HD and TrueHD through and add a stereo AAC track beside each.",
        type="languages",
        editable=True,
        setup_step="transcoding",
        setup_order=3,
    ),
    ConfigFieldMeta(
        key="subtitle_languages",
        group="Transcoding",
        tier="operator",
        label="Preferred subtitle languages",
        help="In order of preference; codes such as fre are stored as fra. Empty keeps every language; listing "
        "languages keeps only those. The built-in profiles keep every subtitle track in this list; HandBrake also "
        "uses the first language here for its foreign-audio scan, which runs only when the main audio track is in "
        "that language.",
        type="languages",
        editable=True,
        setup_step="transcoding",
        setup_order=4,
    ),
    ConfigFieldMeta(
        key="max_parallel_transcodes",
        group="Transcoding",
        tier="operator",
        label="Max parallel transcodes",
        help="This is the max that all encodes count against before queuing.",
        type="int",
        editable=True,
        setup_step="transcoding",
        setup_order=2,
    ),
    ConfigFieldMeta(
        key="max_parallel_cpu_transcodes",
        group="Transcoding",
        tier="operator",
        label="Max parallel CPU encodes",
        help="Only applies to CPU only sessions or systems without GPUs.",
        type="int",
        editable=True,
    ),
    ConfigFieldMeta(
        key="max_parallel_audio_transcodes",
        group="Transcoding",
        tier="operator",
        label="Max parallel audio encodes",
        help="Maximum audio encodes.",
        type="int",
        editable=True,
    ),
    ConfigFieldMeta(
        key="max_parallel_stages",
        group="Transcoding",
        tier="operator",
        label="Max parallel stage copies",
        help="For deployments with network storage and transcoding, staging allows for file transfers to happen before the transcode jobs are started so that jobs don't need to wait on transfers. Set to a smaller number depending on your network speed. Up to 8 copies can run at once.",
        type="int",
        editable=True,
    ),
    # Drive-lifecycle scanner tunables — exposed while the
    # cadence is being dialled in on real hardware.
    ConfigFieldMeta(
        key="drive_scan_interval_seconds",
        group="Drives",
        tier="operator",
        label="Drive scan interval (seconds)",
        help="How often the backend re-enumerates optical drives from sysfs.",
        type="int",
        editable=True,
    ),
    ConfigFieldMeta(
        key="drive_detected_prune_days",
        group="Drives",
        tier="operator",
        label="Forget unseen drives after (days)",
        help="Detected-but-never-enrolled drives absent this long are dropped from the list.",
        type="int",
        editable=True,
    ),
    ConfigFieldMeta(
        key="ARM_DOCKER_NETWORK",
        group="System",
        tier="infra",
        label="Docker network",
        help="Network the spawned transcoders join.",
        type="string",
        editable=False,
    ),
    ConfigFieldMeta(
        key="ARM_GPUS",
        group="System",
        tier="infra",
        label="GPU inventory",
        help="GPUs detected host-side at install (empty = CPU-only).",
        type="string",
        editable=False,
    ),
]
