"""Wire schemas: transcoder ↔ Backend.

The transcode container is short-lived and single-purpose; its API surface is
five endpoints (register / claim / heartbeat / complete / fail). The Backend
spawns one container per `transcode_tasks` row, the container runs the
encoder, and these schemas carry the state-machine transitions.
"""

from datetime import datetime
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from arm_common.enums import GpuVendor, TranscodePool
from arm_common.schemas.jobs import TrackView
from arm_common.transcode_behaviours import ResolvedBehaviours
from arm_common.schemas.sessions import (
    SessionView,
    TranscodePresetView,
    TranscodeTaskView,
)


class HardwareCaps(BaseModel):
    """Self-reported transcoder capabilities. The Backend does not dispatch on
    these; GPU eligibility comes from the probed `gpus` rows.
    """

    cpu_count: int = Field(ge=1)
    has_vaapi: bool = False
    has_nvenc: bool = False
    has_qsv: bool = False


class RegisterTranscoderRequest(BaseModel):
    task_id: str
    hostname: str
    hw_caps: HardwareCaps
    schema_hash: str | None = None  # content hash of the image's HandBrake schema; None before this feature


class MusicTags(BaseModel):
    """The tags a music track's encoded file carries, from the job's stored
    MusicBrainz identity. Every field is optional: an unknown one is left
    out of the file rather than written empty."""

    artist: str | None = None
    album_artist: str | None = None
    album: str | None = None
    title: str | None = None
    year: int | None = None
    # The release's genres, most votes first; the transcoder writes them as one value.
    genre: list[str] | None = None
    disc_number: int | None = None
    track_number: int | None = None
    track_total: int | None = None
    musicbrainz_release_id: str | None = None


class RegisterTranscoderResponse(BaseModel):
    """Bootstrap bundle the transcoder needs before it can claim + run.

    `source_path` is the absolute path of the staged copy the transcoder should read from
    (`/staging/<job>/title_tNN.mkv` for video, `/staging/<job>/track_NN.wav` for
    audio, `/staging/<job>/dump.iso` for data). `media_root` plus the task's
    `output_path` is where the final file lands. `music_tags` is set for a
    music job's track only. `behaviours` are the choices resolved
    for this task's profile, disc and claimed device, including `eight_bit_only`
    and the language lists; None without a transcode preset.
    """

    task: TranscodeTaskView
    session: SessionView
    transcode_preset: TranscodePresetView | None
    behaviours: ResolvedBehaviours | None = None
    source_track: TrackView
    source_path: str
    media_root: str
    music_tags: MusicTags | None = None


class ClaimTaskResponse(BaseModel):
    task: TranscodeTaskView


class HeartbeatRequest(BaseModel):
    progress_pct: int = Field(ge=0, le=100)
    current_pass: str | None = None
    eta_seconds: int | None = Field(default=None, ge=0)
    # Encoder frame rate: the instantaneous and the running average, as the
    # engine reports them. Null when the engine has not surfaced one yet.
    fps: float | None = Field(default=None, ge=0)
    avg_fps: float | None = Field(default=None, ge=0)


class TranscodeLogBatch(BaseModel):
    """A run of a transcoder's log lines; `seq_start` numbers the first line within `instance`."""

    instance: str = Field(min_length=8, max_length=64)
    seq_start: int = Field(ge=0)
    lines: list[str]


class TranscodeLogAck(BaseModel):
    """The next line number the backend expects from this instance."""

    accepted_through: int


class CompleteTaskRequest(BaseModel):
    output_path: str
    size_bytes: int | None = Field(default=None, ge=0)
    duration_seconds: int | None = Field(default=None, ge=0)


class FailTaskRequest(BaseModel):
    last_error: str = Field(min_length=1)


class TranscodeStatsView(BaseModel):
    """Task counts plus slot usage per pool. A usable device is enabled, probed
    and has a verified encoder; `gpus_available` counts the usable devices with
    at least one free slot, and `gpu_slots_total` sums their
    `max_concurrent_tasks`. `gpu_slots_in_use` counts every live GPU-pool task,
    so it can exceed `gpu_slots_total`: a disabled device still running work,
    or a limit lowered under running work."""

    tasks_by_status: dict[str, int]
    total_tasks: int
    gpus_total: int
    gpus_available: int
    gpu_slots_in_use: int
    gpu_slots_total: int
    cpu_in_use: int
    max_parallel_cpu: int
    audio_in_use: int
    max_parallel_audio: int
    max_parallel: int
    # QUEUED tasks that need an encoder, as opposed to a passthrough move.
    # On a ripper-only deployment these are held until transcoding returns.
    queued_encode_tasks: int = 0


class GpuView(BaseModel):
    """One row of the DB-authoritative GPU inventory (Settings > Transcoding >
    Transcode GPUs), with the live tasks holding a slot on it (at most
    `max_concurrent_tasks`, unless the limit was lowered under running work)."""

    id: str
    vendor: GpuVendor
    device_path: str
    encoder_kinds: list[str]
    enabled: bool
    max_concurrent_tasks: int
    active_task_ids: list[str] = []
    last_seen_at: datetime | None = None
    probed_at: datetime | None = None
    probe_error: str | None = None
    probe_encoder_errors: dict[str, str] = {}


class GpuUpdateRequest(BaseModel):
    """PATCH body for a GPU row: the enable switch and the per-device task
    limit, at least one of them. Vendor, path and encoder kinds describe
    hardware; they are re-seeded, not edited."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool | None = None
    max_concurrent_tasks: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def _requires_a_field(self) -> Self:
        if self.enabled is None and self.max_concurrent_tasks is None:
            raise ValueError("set enabled or max_concurrent_tasks")
        return self


class GpuProbeScheduled(BaseModel):
    """202 body for a single-row re-probe: the probe runs in the background
    and the row updates when `gpu.probed` arrives on `transcode.events`."""

    scheduled: bool


class GpuProbeAllScheduled(BaseModel):
    """202 body for a re-probe of every enabled, idle row: the ids whose
    background probe was scheduled."""

    scheduled: list[str]


class EncoderAvailabilityView(BaseModel):
    """One `arm_common.encoders.ENCODERS` catalog entry, with availability
    computed server-side from the live `gpus` inventory (GET /api/encoders).

    `group` buckets `preset`/`cpu`/`any` kinds by themselves and `gpu` kinds
    by vendor, so the transcode preset picker can render sections without
    re-deriving the grouping client-side. `available` is always true for
    `preset`/`cpu`/`any` (an `any_*` encoder falls back to CPU at dispatch
    time); for a vendor-pinned `gpu` encoder it reflects whether any enabled
    device's probe currently verifies that vendor/codec. `reason` explains
    an unavailable `gpu` entry, or an `any_*` entry that would currently run
    on the CPU for lack of a verified GPU; it is `None` otherwise.
    """

    id: str
    label: str
    group: Literal["preset", "cpu", "any", "qsv", "nvenc", "vaapi"]
    engine: str
    kind: str
    vendor: GpuVendor | None
    codec: str | None
    available: bool
    reason: str | None


class TranscodeWorkerView(BaseModel):
    task_id: str
    claimed_by: str | None = None
    progress_pct: int
    claim_heartbeat_at: datetime | None = None
    gpu_id: str | None = None
    pool: TranscodePool | None = None
    source_track_id: str
    output_path: str | None = None
