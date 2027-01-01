# 04 — Data Model

Postgres 18 is the source of truth. All durable state lives here. No SQLite fallback, no sidecar state stores.

This document sketches the logical data model. Exact column types, indexes, and constraints land in the first Alembic migration — this is the shape, not the DDL.

## Conventions

- Primary keys are ULIDs (text, lexicographically sortable) prefixed with the entity name: `job_01HXYZ…`, `track_01HXYZ…`. This makes log lines and URLs legible.
- Every table has `created_at` and `updated_at` (`TIMESTAMPTZ NOT NULL DEFAULT now()`).
- Soft-delete is avoided. If a row needs to hide, a status column handles it.
- Foreign keys are enforced at the DB layer; no ORM-only relationships.
- Enums are stored as plain `VARCHAR` columns; the `StrEnum` class in [packages/arm_common/arm_common/enums.py](../../../packages/arm_common/arm_common/enums.py) is the source of truth and validation runs at write time in the `enum_column()` type ([packages/arm_common/arm_common/models/_columns.py](../../../packages/arm_common/arm_common/models/_columns.py)), whose bind processor rejects any value that is not a member of the column's enum. Reads are tolerant: an unknown value written by a newer build loads as a raw string instead of raising. No native Postgres `CREATE TYPE` enums. Rationale: adding/removing/renaming values via `ALTER TYPE` is awkward in transactional migrations, and several schema-diff tools (Atlas, Bytebase) gate enum-diff features behind paid tiers — `VARCHAR` keeps the door open to those tools on their free tiers. The tradeoff we accept: a bad value inserted by raw `psql` or a rogue migration is not caught by the DB; the app is the only guardrail. This is acceptable for a single-admin homelab system.

## Core entities

### `users`
One row per admin account. v3.0 has exactly one default user (`admin`) seeded on first boot, forced to change password on first login. Table exists to allow trivial multi-user later without a migration.

- `id` (ULID)
- `username` (unique, citext)
- `password_hash` (argon2id — see [05-cross-cutting.md § Authentication model](05-cross-cutting.md#authentication-model) for rationale)
- `password_must_change` (bool, default true for seeded admin)
- `last_login_at`

### `config`
Single row. Runtime configuration that the UI writes to — third-party API keys, auto-transcode flag, default retention, etc. Values stored in plaintext.

- `id` (always 1 — sentinel)
- `tmdb_api_key` (text, nullable)
- `omdb_api_key` (text, nullable)
- `musicbrainz_user_agent` (text, nullable)
- `auto_transcode_on_idle` (bool)
- `transcode_deinterlace` (text: `auto` | `always` | `off`, nullable; `auto` when NULL) and `transcode_hw_decode` (text: `auto` | `off`, nullable; `auto` when NULL) — the automatic changes a HandBrake run gets (see [Hardware-Transcoding](../../user/Hardware-Transcoding.md)); each transcode preset's `behaviours` can override either. Added by `0092_transcode_bases_behaviours`; checked in Python, no Postgres enum.
- `transcode_ten_bit` (text: `allow_8bit` | `require_10bit`, default `allow_8bit`) and `transcode_language_lists` (text: `fill` | `leave`, default `fill`) — the other two automatic changes; each preset's `behaviours` can override either. `audio_languages` and `subtitle_languages` (text[], default `{}`: ISO 639-2 codes in order of preference) are what `fill` fills in. Added by `0093_languages_ten_bit`; checked in Python, no Postgres enum.
- `default_retention_policy` (enum: keep_forever | prune_after_session | custom)
- `notification_apprise_urls` (text[] — list of Apprise-native URLs; UI is a textarea, validated on save)
- `session_signing_key` (bytea — auto-generated on first Backend boot; HS256 signing secret for user-auth JWTs; rotating this value invalidates all outstanding tokens)
- `updated_by_user_id`
- `updated_at`

### `drives`
One row per optical drive detected on the host; enrolling one creates its ripper container.

- `id` (ULID)
- `hostname` (the ripper container's hostname, e.g. `arm-ripper-<serial>-<id>`, created by the backend on enroll)
- `device_path` (`/dev/sr0`)
- `display_name` (user-editable)
- `status` (enum: online | offline | ripping | error)
- `last_seen_at`
- `rip_params_json` (jsonb: MakeMKV flags, DVD decrypt, etc.)
- `default_session_id` (nullable FK → `sessions.id` — if set and config's auto-transcode is on, queues this session after each successful rip)

Rippers register themselves at startup; Backend upserts this row by hostname. The UI lets the user rename, set `default_session_id`, and tweak rip params.

### `jobs`
One row per disc insertion the ripper detected (via its `ioctl(CDROM_DRIVE_STATUS)` poll loop).

- `id` (ULID)
- `drive_id` (FK → `drives.id`)
- `disc_type` (enum: dvd | bluray | cd | data | unknown)
- `disc_fingerprint` (text, nullable — lowercase-hex structural hash of the disc: matrix256 for DVD/BD, MusicBrainz Disc ID for CD. Pressing-level identifier, distinct from lookup-derived title/year. Unpopulated on v3.0; forward-compat for community-DB integration.)
- `disc_fingerprint_algo` (text, nullable — e.g. `matrix256-v1`, `musicbrainz-discid`. matrix256 has no in-band version field — future revisions are separate algorithms, not modifications — so the algorithm name travels alongside the hash.)
- `aacs_disc_id` (text, nullable — 40-hex-char AACS Disc ID from libaacs. Blu-ray only, populated only when `AACS/` is present and libaacs can read it. Identifies the licensing master, not the structural pressing — coexists with `disc_fingerprint`.)
- `title` (text, nullable — from metadata lookup, editable in UI)
- `year` (int, nullable)
- `metadata_json` (jsonb — full lookup result: artwork URLs, cast, synopsis, plus a load-bearing `scan_result` key holding the full `ScanResult` Pydantic dump from identify time. The rip-start handler in Phase 3+ reads `metadata_json["scan_result"]` to drive track selection; consumers must treat unknown keys as opaque.) Note: `0001_initial` created this column as `JSONB` and it has stayed `JSONB`; the comment in `0031_job_identity_columns` calling it "JSON (not JSONB)" is wrong (its `::jsonb` casts are harmless no-ops).
- `status` (enum: created | awaiting_user_id | awaiting_review | identified | ripping | ripped | ripped_partial | ripped_awaiting_identify | abandoned | failed)
- `identity_provenance` (jsonb, nullable — `{attribute: source_id}` for the `season`, `disc_number` and `disc_total` values the identity resolver set)
- `resumed_from_crash` (bool, default false — set by Backend-startup sweep or by `POST /api/ripper/jobs/{job_id}/resume`; cleared when the job next reaches a terminal state)
- `started_at`, `ripped_at`

Indexes:
- `(status)` is the only one needed for the rip side — the Backend-startup sweep finds every job with `status='ripping'` and resets it (see [02-job-lifecycle.md § Crash recovery](02-job-lifecycle.md#crash-recovery-restart-the-rip-from-scratch)).

No heartbeat columns and no track-level claim. With one ripper per drive, the ripper that creates the tracks is the only writer; tracks transition `queued → in_progress → done` directly with no contention. Crash detection happens at container-restart time, not via timeout — interrupted rips restart from scratch (the entire `/raw/<job_id>/` folder is wiped and every track requeued), so there is nothing to track-and-time-out at runtime.

### `tracks`
The **checkpoint unit**. Every title on a DVD/BD or every song on a CD is a track row.

- `id` (ULID)
- `job_id` (FK)
- `kind` (enum: video_title | audio_track | data_dump)
- `index` (int — zero-based position on the disc)
- `source_ref` (text — MakeMKV title id / CD track number / etc.)
- `label` (text, nullable — human-readable title name, e.g. "Theatrical Cut", "Sing-Along Version". Unpopulated on v3.0; forward-compat for community-DB lookup keyed on the job's `disc_fingerprint`.)
- `role` (enum `TrackRole`, nullable: `main` | `episode` | `trailer` | `featurette` | `deleted_scene` | `behind_the_scenes` | `interview` | `short` | `extra`. What the title is on the disc; `extra` is the generic extra. Set by identity sources through the resolver (`arm_backend.identity`) or by the operator; stored as VARCHAR and validated in the app layer.)
- `edition` (text, nullable — per-track edition tag: `theatrical`, `directors_cut`, `final_cut`, etc. Per-track rather than per-job because one disc can carry multiple editions as distinct tracks — Blade Runner Ultimate Collector's Edition, or Hancock's theatrical+extended on a single disc.)
- `title`, `year`, `imdb_id`, `poster_url` (nullable — per-track identity for multi-title discs such as TV box sets; null means inherit the job's value)
- `season`, `episode_number`, `episode_number_end`, `episode_name` (nullable — per-track season and episode; `episode_number_end` is the last episode for a title spanning two consecutive episodes)
- `identity_provenance` (jsonb, nullable — `{attribute: source_id}` for the fields the identity resolver set)
- `excluded` (bool, default false — omits the title from transcode output; the disc still rips whole)
- `custom_filename` (text, nullable — overrides the template-rendered name for this track. Only the operator sets it: the resolver takes a track's `filename` claim from the `manual` source alone, so no provider or disc map can give every track one name.)
- `expected_duration_seconds` (int, nullable)
- `status` (enum: queued | in_progress | done | failed)
- `attempts` (int, default 0)
- `output_path` (text, nullable — `/raw/<job_id>/<file>` once done)
- `size_bytes` (bigint, nullable)
- `sha256` (text, nullable)
- `duration_seconds` (int, nullable — actual, measured post-rip)
- `last_error` (text, nullable)

Indexes:
- `(job_id)` for job detail views.

No `claimed_by` / `claim_heartbeat_at` columns and no per-track recovery state. Interrupted rips restart from scratch — every track for the affected job is reset to `queued` and `/raw/<job_id>/` is wiped, triggered at container-restart time (see `jobs.resumed_from_crash` above and [02-job-lifecycle.md § Crash recovery](02-job-lifecycle.md#crash-recovery-restart-the-rip-from-scratch)). The transcoder side, in contrast, keeps explicit per-task claims (`transcode_tasks.claimed_by`, `transcode_tasks.claim_heartbeat_at`) because multiple ephemeral transcoder containers really do compete for queued tasks.

### `rip_presets`
Controls ripper behavior: which tracks to rip, whether to identify, and what output form they take. Built-ins are seeded on first boot and are `is_builtin=true` (locked). Users create editable copies by cloning a built-in in the UI wizard (which pre-fills the form; no parent FK is stored).

- `id` (ULID)
- `name` (text)
- `media_type` (enum: `movie` | `tv` | `music` | `data` | `iso`)
- `is_builtin` (bool — `true` rows are ARM-shipped and not editable through the API)
- `track_selection` (enum: `main_feature` | `all_tracks` | `archive` | `custom`) — `archive` = all tracks + chapters + subtitle tracks + metadata preserved. `custom` relies entirely on `track_filters_json`.
- `identification_mode` (enum: `required` | `skip` | `deferred_placeholder`) — `required` = block ripping until identity is known. `skip` = home-movie style (no metadata lookup; the job is marked identified with a user-supplied or generic title). `deferred_placeholder` = rip immediately on an identify miss; raw output goes to `/raw/<job_id>/` (identity-independent); any queued session applications sit in `session_applications.status = waiting_identify` until the user resolves identity, at which point transcode fans out against the resolved title. No files are ever renamed or moved after identity resolves — see [02-job-lifecycle.md § Unidentified and placeholder rips](02-job-lifecycle.md#unidentified-and-placeholder-rips).
- `output_mode` (enum: `tracks` | `iso` | `data_copy`) — `tracks` = per-title extraction (MakeMKV). `iso` = full-disc ISO image. `data_copy` = `cp -r` of disc contents.
- `track_filters_json` (jsonb, nullable) — declarative rules: min/max duration, "skip Play All heuristic flag," "flag multi-feature-length tracks for user review," etc. Shape evolves as features land; no hard schema.
- `created_by_user_id` (nullable FK — null for built-ins)
- `created_at`, `updated_at`

### `transcode_presets`
Controls encoding: which tool, which preset, which container. Built-ins wrap HandBrake's native preset catalog by name plus a curated set of ARM-specific presets; same `is_builtin` + clone-to-edit pattern.

- `id` (ULID)
- `name` (text)
- `media_type` (enum: `movie` | `tv` | `music` | `data` | `iso`)
- `is_builtin` (bool)
- `tool` (enum: `handbrake` | `abcde` | `none`) — `none` for ISO / data-copy passthrough sessions; no transcode runs.
- `preset_ref` (text, nullable — HandBrake built-in preset name (e.g. `"H.265 MKV 1080p30"`, `"Apple 2160p60 4K HEVC Surround"`) or an abcde config profile key. Null for `tool=none`.)
- `handbrake_settings` (jsonb, nullable — `{common, encoders}` HandBrake settings for this preset; replaces the former `preset_json`)
- `family_bases` (jsonb, nullable — `{<encoder family>: <HandBrake built-in preset name>}`: the base a run on that family starts from in place of `preset_ref`. Filled with the matching NVENC and QSV presets for the stock H.265 CPU bases on create, and on update while they were stock-filled or unset; bases set by hand are kept. `0092_transcode_bases_behaviours` backfills HandBrake rows.)
- `behaviours` (jsonb, nullable — `{deinterlace, hw_decode, ten_bit, language_lists}` overrides of the config's `transcode_deinterlace` / `transcode_hw_decode` / `transcode_ten_bit` / `transcode_language_lists`; a null field inherits. Imported profiles start with `language_lists: leave`, which `0093_languages_ten_bit` backfills.)
- `imported` (bool, default false — a profile imported from a HandBrake export: pinned to its exported encoder, shown with a badge, and its behaviours start as Off)
- `container` (enum: mkv | mp4 | webm | flac | mp3 | ogg | iso | none)
- `encoder` (text, not null, default `"preset"`: a catalog id from `arm_common.encoders`, validated in the app layer, not a Postgres enum. Replaces the old `codec` + `hw_preference` columns (migration `0038_encoder_first`). `preset` means "HandBrake's own preset encoder, as-is"; `cpu_<codec>` forces software encode; `any_<codec>` prefers a verified GPU, queues if all are busy, and falls back to CPU only if this host has no eligible device for that codec at all; `qsv_<codec>` / `nvenc_<codec>` / `vaapi_<codec>` pin to that vendor and are refused at apply, or fail the task, when no device of that vendor has verified the codec. `NONE` and `ABCDE` presets must carry `encoder = "preset"`. See [02-job-lifecycle.md § Encoder claim and apply-time refusal](02-job-lifecycle.md#encoder-claim-and-apply-time-refusal).)
- `extra_args` (text, nullable — raw CLI args appended to the tool invocation; escape hatch)
- `created_by_user_id` (nullable FK — null for built-ins)
- `created_at`, `updated_at`

### `sessions`
The user-facing composition: a named bundle of (rip preset, transcode preset, output path convention) that can be applied to rips of matching media type. Sessions are the thing a user picks in the UI; rip presets and transcode presets are the parts a session is built from.

- `id` (ULID)
- `name` (text) — user-facing label. Unique within the user's sessions for the picker UI. Not used in output filenames — the transcode preset name (slugified as `{transcode_slug}`) handles that.
- `media_type` (enum: `movie` | `tv` | `music` | `data` | `iso`) — sessions are media-type-scoped; a session only targets rips of the matching type. UI filters the session picker at apply-time. Must equal `rip_presets.media_type` and (if `transcode_preset_id` is set) `transcode_presets.media_type`.
- `is_builtin` (bool)
- `rip_preset_id` (FK → `rip_presets.id`)
- `transcode_preset_id` (FK → `transcode_presets.id`, **nullable**) — null for ISO / data-copy sessions where no transcode stage runs.
- `output_path_template` (text — tokenized path, **relative to the media-type library root**. Example for `media_type=movie`: `{title} ({year?})/{title} ({year?}) - {transcode_slug}.{ext}`. See [02-job-lifecycle.md § Output paths and naming](02-job-lifecycle.md#output-paths-and-naming) for defaults and token list.)
- `extras_templates` (jsonb, nullable — one path template per extra role (`trailer`, `featurette`, `deleted_scene`, `behind_the_scenes`, `interview`, `short`, `extra`), keyed by role. Movie sessions carry the full map and other media types NULL. The defaults are the Plex folder layout (`{title} ({year?})/Trailers/{extra_title} - {transcode_slug}.{ext}` and so on, ending in `{extra_title}.mkv` for a rip-only session, which has no `{transcode_slug}` or `{ext}`); create fills them when the map is omitted, and each template that is still a Folders or Suffix preset follows the transcode preset when a save adds or clears it. A track whose output category is an extra role is named by its role's template; see the `{extra_title}` token.)
- `overrides_json` (jsonb, nullable — per-session tweaks applied on top of the referenced presets, e.g. "use this preset but force CRF 22 instead of 20." Keeps users from having to clone a whole preset for one-field changes.)
- `created_by_user_id` (nullable FK — null for built-ins)
- `created_at`, `updated_at`

**Why the three-table split.** v2 bundled rip strategy + transcode settings + output convention into one "session" concept. v3 decomposes them so they're independently reusable — the same "Plex 1080p H.265" transcode preset applies whether the source was ripped as `main_feature` or `archive`; the same `home_movie` rip preset can be paired with any transcode preset the user likes. Sessions recompose these pieces into a named, picker-friendly bundle.

### `transcode_tasks`
One row per "one raw track → one output file" operation. Fans out from a session.

- `id` (ULID)
- `session_application_id` (FK — see below)
- `source_track_id` (FK → `tracks.id`)
- `status` (enum: queued | in_progress | done | failed)
- `claimed_by` (text, nullable — transcode container hostname)
- `claim_heartbeat_at` (timestamptz, nullable)
- `attempts` (int, default 0)
- `output_path` (text, nullable — resolved at fan-out time from the session's `output_path_template`)
- `progress_pct` (int, default 0)
- `last_error` (text, nullable)

Indexes:
- `(status, claim_heartbeat_at)` for the stale-claim sweep.
- `(session_application_id)` for progress rollup.
- **Partial unique index** on `(output_path) WHERE status IN ('queued', 'in_progress', 'done')`. Prevents two live tasks from claiming the same output path. Failed tasks can share paths — their file is presumed absent. See [02-job-lifecycle.md § Concurrent write safety](02-job-lifecycle.md#concurrent-write-safety) for the full collision model.

### `session_applications`
A user (or auto-transcode) says "apply session S to job J." This is the durable record of that intent. It owns the fan-out of tasks.

- `id` (ULID)
- `session_id` (FK)
- `job_id` (FK)
- `status` (enum: waiting_identify | queued | running | done | done_partial | failed | cancelled) — `waiting_identify` is used when the session is applied (or auto-queued from `drives.default_session_id`) against a job that is still `awaiting_user_id` under a `deferred_placeholder` rip preset. No `transcode_tasks` rows are fanned out until identity resolves; the transition is `waiting_identify → queued` at that point. See [02-job-lifecycle.md § Unidentified and placeholder rips](02-job-lifecycle.md#unidentified-and-placeholder-rips).
- `overrides_json` (jsonb, nullable — per-application tweaks to the session template)
- `overwrite` (bool, default `false`) — set by the collision dialog when the user chooses to replace an existing output file. Transcoder's atomic-rename step overwrites the target instead of failing the uniqueness check.
- `created_by_user_id` (nullable — null if auto-queued from drive default)
- `created_at`, `completed_at`

### `gpus`
DB-authoritative GPU inventory, editable in Settings > GPUs. The `ARM_GPUS` env descriptor only **seeds an empty table** at Backend boot (each seeded row starts `encoder_kinds: []`, `probed_at: NULL`); once rows exist, the table is never truncated or re-derived from the env var, so an operator's `enabled` toggle and probe history survive a restart. The Backend container gets full host HW access in compose to run the per-device probe (below), not to detect devices itself: device discovery still happens host-side at install time (`armctl install` / `devtools/setup-dev.sh`).

- `id` (ULID)
- `vendor` (enum: vaapi | nvenc | qsv)
- `device_path` (text: e.g. `/dev/dri/renderD128` for VAAPI/QSV, `nvidia://0` for NVENC)
- `encoder_kinds` (text[]: codecs the last probe actually verified with a real test encode, e.g. `['h264','h265']`, plus a `<codec>_10` kind for each one that also passed at 10-bit (`h265_10`, `av1_10`), which only the 10-bit behaviour reads; empty until the first probe, or if the probe verified nothing)
- `status` (enum: available | busy)
- `enabled` (bool, default true: operator switch; the dispatcher's claim and the probe both skip a disabled row, but it stays in the inventory)
- `claimed_by_task_id` (FK → `transcode_tasks.id`, nullable)
- `probed_at` (timestamptz, nullable: set by every probe attempt, success or failure; `NULL` means "never probed," which alone makes the row ineligible for any GPU work regardless of `encoder_kinds`)
- `probe_error` (text, nullable: set when the probe process itself failed, or when it ran but verified nothing; `NULL` when the last probe verified at least one codec. A probe that never reached the device (container could not start, docker error, timeout) writes only this column and leaves `encoder_kinds` as it was)
- `probe_encoder_errors` (jsonb, default `{}`: the last probe's error per catalog encoder id, the 10-bit run under `<id>_10bit`; `{}` when every run passed. Kept, like `encoder_kinds`, when a probe never reached the device. Added by `0093_languages_ten_bit`, which also sets every row's `probed_at` to NULL so it re-probes on the next boot.)
- `last_seen_at`

**Eligibility** (`arm_common.encoders.gpu_is_eligible`): a row can serve a codec iff `enabled AND probed_at IS NOT NULL AND codec IN encoder_kinds`. Transcode task spawn takes an eligible row via `SELECT … FOR UPDATE SKIP LOCKED`, flips `status` to `busy`, and passes the device path to the spawned container (`ARM_GPU_DEVICE` plus the matching vendor image, see [06-deployment.md](06-deployment.md)). Release on container exit. See [02-job-lifecycle.md § Encoder claim and apply-time refusal](02-job-lifecycle.md#encoder-claim-and-apply-time-refusal) for what happens with no eligible row, and [Hardware Transcoding § The per-device probe](../../user/Hardware-Transcoding.md#the-per-device-probe) for what runs the probe and when.

### `events`
Append-only event log. Every typed event the system emits lands here. The `NotificationDispatcher` (Apprise-backed) and the UI's activity feed both read from this.

- `id` (ULID)
- `event_type` (text — e.g. `rip.completed`)
- `emitted_at` (timestamptz)
- `job_id` (FK, nullable)
- `track_id` (FK, nullable)
- `session_application_id` (FK, nullable)
- `payload_json` (jsonb)

Retention: 90 days by default, trimmed by a Backend background task.

## Entity relationship summary

```
users ──────┐
            │ (created_by, updated_by)
            ▼
         config
         drives ──┐
                  │  (drive_id)
                  ▼
                jobs ──────── tracks (N)
                  │
                  │  (job_id)
                  ▼
         session_applications ──────── transcode_tasks (N)
                  │                           │
                  │  (session_id)             │  (source_track_id)
                  ▼                           │
               sessions                       │
                                              ▼
                                         tracks (same table, reverse FK)

events (sparse FKs to jobs / tracks / session_applications)
```

## Schema definition and migrations

**ORM: SQLModel (Pydantic + SQLAlchemy 2.0).** Tables are defined as SQLModel classes in `packages/arm_common/models/` — one class per entity, doubling as the request/response Pydantic schema where the wire shape matches the row shape. SQLAlchemy 2.0 typed mappings + mypy give static checking on column access; query construction is runtime-introspected (no entgo-style codegen — Python's ecosystem doesn't have an equivalent, and the FastAPI/SQLModel stack is the closest practical match).

**Migrations: Alembic with `--autogenerate`.** Lives at `services/backend/migrations/`. Workflow:

- Edit a SQLModel class.
- `alembic revision --autogenerate -m "…"` diffs models against the live DB and emits a revision file.
- **Review the generated revision before committing.** Autogenerate handles column add/drop/type changes well; it misses constraint renames, server defaults on existing columns, and partial-index changes — patch those by hand. Treat the generated file as a draft, not the final.
- Hand-edited revisions for data migrations (backfills, enum value renames, etc.).

**Runtime:** Backend runs `alembic upgrade head` on startup before serving requests. No sidecar migration container. No online schema changes planned for v3.0 — downtime during `docker compose up` after a migration is acceptable for a homelab.

**Why this stack.** SQLModel is the FastAPI-native default (same author), so model classes flow into route signatures without a second Pydantic layer. Alembic is the de-facto Python migration tool — v2 already uses it under Flask-Migrate, so the operational playbook (rollback, dry-run, manual revision authoring) carries over. Tortoise+Aerich and Piccolo were considered for a more entgo-shaped single-source-of-truth feel; both have smaller ecosystems and weaker Postgres-specific feature support (partial indexes, JSONB ops, enum management), and the tradeoff didn't justify diverging from the FastAPI default.

## What the data model deliberately does NOT have

- **A queue table.** Queue mechanism is deferred. For now, "queue" is just `tracks WHERE status='queued'` and `transcode_tasks WHERE status='queued'`. This keeps the door open to swap in Redis/RQ/NATS without reshaping the model.
- **Per-user libraries.** One library, one user.
- **Download history / play tracking.** ARM is a rip-and-transcode system, not a media server.
- **Disc rental / sharing.** Out of scope.
