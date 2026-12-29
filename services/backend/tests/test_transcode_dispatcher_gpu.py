"""Tests for the encoder-first GPU claim, keyed on the preset's catalog encoder.

A GPU row is eligible for a codec only when it is enabled, has been probed,
and its probe verified that codec; rows currently being re-probed are never
claimed.

| encoder kind  | eligible GPU free | eligible GPUs busy | no eligible GPU      |
|---------------|-------------------|--------------------|----------------------|
| preset / cpu  | CPU               | CPU                | CPU                  |
| any_<codec>   | best-ranked GPU   | queue              | CPU (cpu_<codec>)    |
| <vendor>_<c>  | that vendor's GPU | queue              | task fails           |

"No eligible GPU" queues instead while a never-probed row that could serve
the encoder is awaiting its probe (reserved, running, or the boot pass is
still listing rows).

Plus: stale-claim sweep releases the GPU it held; a spawn failure releases
the claim; the worker env carries the resolved catalog encoder id.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import MagicMock


import pytest

from arm_backend.config import Settings
from arm_backend.gpu_claim import GpuAssignment
from arm_backend.live_slots import claims_per_gpu
from arm_backend.transcode_queue import live_slots
from arm_backend.transcode_dispatcher import (
    TranscodeDispatcher,
    active_handbrake_schema,
    gpu_awaiting_probe,
    set_active_dispatcher,
)
from arm_backend.ws import WSHub
from arm_common import (
    Config,
    DiscType,
    Job,
    JobStatus,
    Track,
    TrackKind,
    Gpu,
    GpuVendor,
    Session,
    SessionApplication,
    SessionApplicationStatus,
    TranscodePreset,
    TranscodePool,
    TranscodeTask,
    TranscodeTaskStatus,
)
from arm_common.enums import ContainerFormat, MediaType, TenBitBehaviour, TranscodeTool
from arm_common.handbrake_schema.family_bases import STOCK_GPU_BASES
from tests._fakes import FakeSession
from tests._logs import LineCapture
from tests._staged_sources import staged_by_default


@pytest.fixture(autouse=True)
def _staged_sources(monkeypatch: pytest.MonkeyPatch) -> None:
    staged_by_default(monkeypatch)


def _settings(**overrides: Any) -> Settings:
    base = {
        "DATABASE_URL": "postgresql://x:x@localhost/x",
        "ARM_SERVICE_TOKEN": "tok-service",
        "MAX_PARALLEL_TRANSCODES": 2,
        "ARM_TRANSCODE_STALE_THRESHOLD_SECONDS": 90,
        "ARM_TRANSCODE_MAX_ATTEMPTS": 3,
        "ARM_TRANSCODE_IMAGE": "arm-transcode:latest",
        "ARM_HOST_RAW_PATH": "/host/raw",
        "ARM_HOST_MEDIA_PATH": "/host/media",
        "ARM_HOST_LOGS_PATH": "/host/logs",
        "ARM_HOST_CERTS_PATH": "/host/certs",
        "ARM_DOCKER_NETWORK": "armv3_default",
        "ARM_TRANSCODE_DISPATCH_INTERVAL_SECONDS": 5,
    }
    base.update(overrides)
    return Settings.model_construct(**base)


def _db_factory(db: FakeSession) -> Any:
    class _Factory:
        def __call__(self) -> "_Factory":
            return self

        async def __aenter__(self) -> FakeSession:
            return db

        async def __aexit__(self, *exc: Any) -> None:
            return None

    return _Factory()


def _build_db(
    *,
    encoder: str = "any_h265",
    gpus: list[tuple[GpuVendor, list[str], str | None]] | None = None,
) -> FakeSession:
    """Stand up a FakeSession with one queued task, one session pointing at
    a TranscodePreset with the given catalog encoder, plus the supplied
    GPU rows.
    """
    db = FakeSession()
    db.rows["session_applications"] = [
        SessionApplication(
            id="sap_x",
            session_id="ses_x",
            job_id="job_01JZXR7K3M5Q8N4VWA00000001",
            status=SessionApplicationStatus.QUEUED,
            overwrite=False,
        )
    ]
    db.rows["sessions"] = [
        Session(
            id="ses_x",
            name="Movie to Plex",
            media_type=MediaType.MOVIE,
            is_builtin=True,
            rip_preset_id="rpr_x",
            transcode_preset_id="tpr_x",
            output_path_template="{title}/{title}.mkv",
        )
    ]
    db.rows["transcode_presets"] = [
        TranscodePreset(
            id="tpr_x",
            name="Plex 1080p",
            media_type=MediaType.MOVIE,
            is_builtin=True,
            tool=TranscodeTool.HANDBRAKE,
            preset_ref="H.265 MKV 1080p30",
            container=ContainerFormat.MKV,
            encoder=encoder,
        )
    ]
    db.rows["transcode_tasks"] = [
        TranscodeTask(
            id="txt_1",
            session_application_id="sap_x",
            source_track_id="trk_1",
            status=TranscodeTaskStatus.QUEUED,
            attempts=0,
            progress_pct=0,
            output_path="Iron Man (2008)/Iron Man.mkv",
            created_at=datetime.now(UTC),
        )
    ]
    db.rows["gpus"] = []
    for i, (vendor, kinds, claimed_by) in enumerate(gpus or []):
        db.rows["gpus"].append(
            Gpu(
                id=f"gpu_{i}",
                vendor=vendor,
                device_path=f"/dev/dri/renderD{128 + i}" if vendor != GpuVendor.NVENC else f"nvidia://{i}",
                encoder_kinds=kinds,
                probed_at=datetime.now(UTC),
            )
        )
        if claimed_by is not None:
            # Another task already holds this device.
            db.rows["transcode_tasks"].append(
                TranscodeTask(
                    id=claimed_by,
                    session_application_id="sap_x",
                    source_track_id="trk_other",
                    status=TranscodeTaskStatus.IN_PROGRESS,
                    attempts=1,
                    progress_pct=10,
                    output_path=f"{claimed_by}.mkv",
                    gpu_id=f"gpu_{i}",
                    pool=TranscodePool.GPU,
                )
            )
    return db


def _capture_hub() -> tuple[WSHub, list[dict[str, Any]]]:
    hub = WSHub()
    sent: list[dict[str, Any]] = []

    async def _capture(**kwargs: Any) -> None:
        sent.append(kwargs)

    hub.emit = _capture  # type: ignore[method-assign]
    return hub, sent


async def _claim(db: FakeSession, disp: TranscodeDispatcher | None = None) -> Any:
    disp = disp or TranscodeDispatcher(_settings(), _db_factory(db), MagicMock(), WSHub())
    task = db.rows["transcode_tasks"][0]
    preset = db.rows["transcode_presets"][0]
    live_claims = claims_per_gpu(await live_slots(db))  # type: ignore[arg-type]
    return await disp._claim_gpu_for_task(db, task, preset, live_claims=live_claims)


# --- CPU-only host (no gpus rows) ---------------------------------------------


@pytest.mark.parametrize("encoder", ["any_h265", "cpu_h265", "preset"])
async def test_no_gpus_on_host_spawns_cpu(encoder: str) -> None:
    db = _build_db(encoder=encoder, gpus=[])
    docker = MagicMock()
    disp = TranscodeDispatcher(_settings(), _db_factory(db), docker, WSHub())
    spawned = await disp.spawn_pending(db)
    assert spawned == 1
    kwargs = docker.containers.run.call_args.kwargs
    assert "ARM_GPU_VENDOR" not in kwargs["environment"]
    assert "devices" not in kwargs
    assert "runtime" not in kwargs
    assert kwargs["log_config"] == {"type": "json-file", "config": {"max-size": "10m", "max-file": "3"}}


async def test_a_cpu_fallback_spawn_records_its_encoder_and_reason() -> None:
    db = _build_db(encoder="any_h265", gpus=[])
    disp = TranscodeDispatcher(_settings(), _db_factory(db), MagicMock(), WSHub())
    await disp.spawn_pending(db)
    task = db.rows["transcode_tasks"][0]
    assert (task.encoder, task.encoder_device, task.cpu_fallback_reason) == ("cpu_h265", None, "no GPU is enabled")


async def test_a_gpu_spawn_records_its_encoder_and_device() -> None:
    db = _build_db(encoder="any_h265", gpus=[(GpuVendor.VAAPI, ["h264", "h265"], None)])
    disp = TranscodeDispatcher(_settings(), _db_factory(db), MagicMock(), WSHub())
    await disp.spawn_pending(db)
    task = db.rows["transcode_tasks"][0]
    assert (task.encoder, task.encoder_device, task.cpu_fallback_reason) == (
        "vaapi_h265",
        "/dev/dri/renderD128",
        None,
    )


@pytest.mark.parametrize("encoder", ["cpu_h265", "preset"])
async def test_a_cpu_profile_spawn_records_no_fallback(encoder: str) -> None:
    db = _build_db(encoder=encoder, gpus=[(GpuVendor.VAAPI, ["h264", "h265"], None)])
    disp = TranscodeDispatcher(_settings(), _db_factory(db), MagicMock(), WSHub())
    await disp.spawn_pending(db)
    task = db.rows["transcode_tasks"][0]
    assert (task.encoder, task.encoder_device, task.cpu_fallback_reason) == (encoder, None, None)


# --- CPU encoder ----------------------------------------------------------------


async def test_cpu_encoder_with_available_gpu_spawns_cpu() -> None:
    db = _build_db(
        encoder="cpu_h265",
        gpus=[(GpuVendor.VAAPI, ["h264", "h265"], None)],
    )
    docker = MagicMock()
    disp = TranscodeDispatcher(_settings(), _db_factory(db), docker, WSHub())
    await disp.spawn_pending(db)
    kwargs = docker.containers.run.call_args.kwargs
    assert "ARM_GPU_VENDOR" not in kwargs["environment"]
    # GPU was untouched.
    assert db.rows["transcode_tasks"][0].gpu_id is None


# --- VAAPI / QSV: devices= injection -----------------------------------------


async def test_vaapi_available_claims_gpu_and_injects_devices() -> None:
    db = _build_db(
        encoder="any_h265",
        gpus=[(GpuVendor.VAAPI, ["h264", "h265"], None)],
    )
    docker = MagicMock()
    disp = TranscodeDispatcher(_settings(), _db_factory(db), docker, WSHub())
    await disp.spawn_pending(db)
    kwargs = docker.containers.run.call_args.kwargs
    assert kwargs["environment"]["ARM_GPU_VENDOR"] == "vaapi"
    assert kwargs["environment"]["ARM_GPU_CODEC"] == "h265"
    assert kwargs["environment"]["ARM_GPU_DEVICE"] == "/dev/dri/renderD128"
    assert kwargs["devices"] == ["/dev/dri/renderD128:/dev/dri/renderD128:rwm"]
    # No render GID configured → no RENDER_GID env; the entrypoint derives the
    # gid from the mounted render node itself (derivation is the default).
    assert "RENDER_GID" not in kwargs["environment"]
    # GPU is claimed.
    assert db.rows["transcode_tasks"][0].gpu_id == "gpu_0"


async def test_qsv_available_uses_devices_injection() -> None:
    db = _build_db(
        encoder="any_h265",
        gpus=[(GpuVendor.QSV, ["h264", "h265"], None)],
    )
    docker = MagicMock()
    disp = TranscodeDispatcher(_settings(), _db_factory(db), docker, WSHub())
    await disp.spawn_pending(db)
    kwargs = docker.containers.run.call_args.kwargs
    assert kwargs["environment"]["ARM_GPU_VENDOR"] == "qsv"
    assert "devices" in kwargs


async def test_render_gid_passed_as_env_for_qsv() -> None:
    """With ARM_RENDER_GID set, VAAPI/QSV spawns get RENDER_GID in the env as a
    forced override — the entrypoint honors it over its own derivation from
    the mounted node."""
    db = _build_db(
        encoder="any_h265",
        gpus=[(GpuVendor.QSV, ["h264", "h265"], None)],
    )
    docker = MagicMock()
    disp = TranscodeDispatcher(_settings(ARM_RENDER_GID="110"), _db_factory(db), docker, WSHub())
    await disp.spawn_pending(db)
    kwargs = docker.containers.run.call_args.kwargs
    assert kwargs["environment"]["RENDER_GID"] == "110"
    assert kwargs["devices"] == ["/dev/dri/renderD128:/dev/dri/renderD128:rwm"]


def test_spawn_with_a_gpu_but_no_encoder_sets_no_codec_or_encoder_env() -> None:
    """A claimed GPU with no resolved encoder still gets its vendor, device and run kwargs, but no codec."""
    db = _build_db(gpus=[(GpuVendor.VAAPI, ["h264", "h265"], None)])
    docker = MagicMock()
    disp = TranscodeDispatcher(_settings(), _db_factory(db), docker, WSHub())
    gpu = db.rows["gpus"][0]
    disp._spawn_container(
        db.rows["transcode_tasks"][0], assignment=GpuAssignment(gpu=gpu, encoder=None, action="spawn")
    )
    kwargs = docker.containers.run.call_args.kwargs
    assert kwargs["environment"]["ARM_GPU_VENDOR"] == "vaapi"
    assert kwargs["environment"]["ARM_GPU_DEVICE"] == gpu.device_path
    assert "ARM_GPU_CODEC" not in kwargs["environment"]
    assert "ARM_TRANSCODE_ENCODER" not in kwargs["environment"]
    assert kwargs["devices"] == [f"{gpu.device_path}:{gpu.device_path}:rwm"]


# --- NVENC: runtime + device_requests injection ------------------------------


async def test_nvenc_available_uses_runtime_and_device_requests() -> None:
    db = _build_db(
        encoder="any_h265",
        gpus=[(GpuVendor.NVENC, ["h264", "h265"], None)],
    )
    docker = MagicMock()
    disp = TranscodeDispatcher(_settings(), _db_factory(db), docker, WSHub())
    await disp.spawn_pending(db)
    kwargs = docker.containers.run.call_args.kwargs
    assert kwargs["environment"]["ARM_GPU_VENDOR"] == "nvenc"
    assert kwargs["runtime"] == "nvidia"
    assert "device_requests" in kwargs
    assert kwargs["device_requests"]  # non-empty
    # Pin to the specific GPU index (`nvidia://0` → DeviceIDs=["0"]). The
    # docker daemon rejects requests that set BOTH Count > 0 AND DeviceIDs
    # ("cannot set both Count and DeviceIDs on device request") — docker-py's
    # DeviceRequest always serialises Count, but defaults it to 0, so we
    # just need to never pass `count=1` when device_ids is set.
    req = kwargs["device_requests"][0]
    assert req["DeviceIDs"] == ["0"]
    assert req.get("Count", 0) == 0


# --- GPU encoder matrix -----------------------------------------------


async def test_any_encoder_with_busy_gpu_leaves_task_queued() -> None:
    db = _build_db(
        encoder="any_h265",
        gpus=[(GpuVendor.VAAPI, ["h264", "h265"], "other-task")],
    )
    docker = MagicMock()
    disp = TranscodeDispatcher(_settings(), _db_factory(db), docker, WSHub())
    spawned = await disp.spawn_pending(db)
    assert spawned == 0
    docker.containers.run.assert_not_called()
    # Task is still queued (next tick will retry).
    assert db.rows["transcode_tasks"][0].status == TranscodeTaskStatus.QUEUED


async def test_any_encoder_no_codec_match_falls_back_to_cpu() -> None:
    """Preset wants h265 but the only GPU only verified h264 -> CPU spawn,
    not queue: no GPU on the host has this codec."""
    db = _build_db(
        encoder="any_h265",
        gpus=[(GpuVendor.VAAPI, ["h264"], None)],
    )
    docker = MagicMock()
    disp = TranscodeDispatcher(_settings(), _db_factory(db), docker, WSHub())
    spawned = await disp.spawn_pending(db)
    assert spawned == 1
    kwargs = docker.containers.run.call_args.kwargs
    assert "ARM_GPU_VENDOR" not in kwargs["environment"]
    # The GPU should NOT have been claimed.
    assert db.rows["transcode_tasks"][0].gpu_id is None


# --- Vendor encoder: busy GPU → queue ---------------------------------------


async def test_vendor_encoder_with_busy_gpu_leaves_task_queued() -> None:
    db = _build_db(
        encoder="qsv_h265",
        gpus=[(GpuVendor.QSV, ["h264", "h265"], "other-task")],
    )
    docker = MagicMock()
    disp = TranscodeDispatcher(_settings(), _db_factory(db), docker, WSHub())
    spawned = await disp.spawn_pending(db)
    assert spawned == 0
    docker.containers.run.assert_not_called()
    assert db.rows["transcode_tasks"][0].status == TranscodeTaskStatus.QUEUED


# --- Stale-claim sweep also releases the GPU ---------------------------------


async def test_stale_claim_sweep_releases_gpu() -> None:
    db = _build_db(
        encoder="any_h265",
        gpus=[(GpuVendor.VAAPI, ["h264", "h265"], None)],
    )
    # Replace the queued task with a stale in-progress one held by the GPU.
    db.rows["transcode_tasks"] = [
        TranscodeTask(
            id="txt_stale",
            session_application_id="sap_x",
            source_track_id="trk_1",
            status=TranscodeTaskStatus.IN_PROGRESS,
            attempts=1,
            progress_pct=50,
            claimed_by="dead-host",
            claim_heartbeat_at=datetime.now(UTC) - timedelta(seconds=300),
            output_path="x.mkv",
            gpu_id="gpu_0",
            pool=TranscodePool.GPU,
        )
    ]
    disp = TranscodeDispatcher(_settings(), _db_factory(db), MagicMock(), WSHub())
    touched = await disp.sweeps.sweep_stale_claims(db)
    assert touched == 1
    # The task no longer holds the device.
    assert db.rows["transcode_tasks"][0].gpu_id is None
    # Task reverted to queued (attempts=1 < MAX_ATTEMPTS=3 so it's not hard-failed).
    assert db.rows["transcode_tasks"][0].status == TranscodeTaskStatus.QUEUED


# --- Spawn failure rolls back the GPU claim ----------------------------------


async def test_spawn_failure_releases_gpu_claim() -> None:
    db = _build_db(
        encoder="any_h265",
        gpus=[(GpuVendor.VAAPI, ["h264", "h265"], None)],
    )
    docker = MagicMock()
    docker.containers.run.side_effect = RuntimeError("docker daemon unhappy")
    disp = TranscodeDispatcher(_settings(), _db_factory(db), docker, WSHub())
    spawned = await disp.spawn_pending(db)
    assert spawned == 0
    # GPU claim was rolled back so the next dispatch tick can retry.
    assert db.rows["transcode_tasks"][0].gpu_id is None


async def test_uncommitted_claim_is_marked_in_process_until_commit() -> None:
    db = _build_db(encoder="any_h265", gpus=[(GpuVendor.VAAPI, ["h265"], None)])
    docker = MagicMock()
    disp = TranscodeDispatcher(_settings(), _db_factory(db), docker, WSHub())
    during_spawn: list[dict[str, int]] = []
    docker.containers.run.side_effect = lambda **_kw: during_spawn.append(dict(disp.pending_gpu_claims))
    assert await disp.spawn_pending(db) == 1
    assert during_spawn == [{"gpu_0": 1}]  # visible while the spawn runs, before the commit
    assert not disp.pending_gpu_claims  # released once committed


async def test_uncommitted_claim_marker_released_after_spawn_failure() -> None:
    db = _build_db(encoder="any_h265", gpus=[(GpuVendor.VAAPI, ["h265"], None)])
    docker = MagicMock()
    docker.containers.run.side_effect = RuntimeError("docker daemon unhappy")
    disp = TranscodeDispatcher(_settings(), _db_factory(db), docker, WSHub())
    assert await disp.spawn_pending(db) == 0
    assert not disp.pending_gpu_claims


async def test_uncommitted_claim_marker_released_when_the_release_commit_fails() -> None:
    db = _build_db(encoder="any_h265", gpus=[(GpuVendor.VAAPI, ["h265"], None)])
    docker = MagicMock()

    def _spawn_then_break_commits(**_kw: Any) -> None:
        db.commit_raises = RuntimeError("db gone")
        raise RuntimeError("docker daemon unhappy")

    docker.containers.run.side_effect = _spawn_then_break_commits
    disp = TranscodeDispatcher(_settings(), _db_factory(db), docker, WSHub())
    with pytest.raises(RuntimeError, match="db gone"):
        await disp.spawn_pending(db)
    assert not disp.pending_gpu_claims


async def test_cpu_spawn_leaves_no_claim_marker() -> None:
    db = _build_db(encoder="cpu_h265", gpus=[])
    disp = TranscodeDispatcher(_settings(), _db_factory(db), MagicMock(), WSHub())
    assert await disp.spawn_pending(db) == 1
    assert not disp.pending_gpu_claims


# --- enabled switch + deterministic vendor ordering ---------------------------


async def test_disabled_gpu_is_never_claimed() -> None:
    db = _build_db(
        encoder="any_h265",
        gpus=[(GpuVendor.QSV, ["h264", "h265"], None)],
    )
    db.rows["gpus"][0].enabled = False
    docker = MagicMock()
    disp = TranscodeDispatcher(_settings(), _db_factory(db), docker, WSHub())
    spawned = await disp.spawn_pending(db)
    # Only disabled silicon advertises the codec -> CPU spawn, GPU untouched.
    assert spawned == 1
    kwargs = docker.containers.run.call_args.kwargs
    assert "ARM_GPU_VENDOR" not in kwargs["environment"]
    assert db.rows["transcode_tasks"][0].gpu_id is None


async def test_claim_prefers_vendor_order_not_row_order() -> None:
    # vaapi row FIRST: row order must not decide; nvenc > qsv > vaapi.
    db = _build_db(
        encoder="any_h265",
        gpus=[
            (GpuVendor.VAAPI, ["h264", "h265"], None),
            (GpuVendor.QSV, ["h264", "h265"], None),
        ],
    )
    docker = MagicMock()
    disp = TranscodeDispatcher(_settings(), _db_factory(db), docker, WSHub())
    await disp.spawn_pending(db)
    kwargs = docker.containers.run.call_args.kwargs
    assert kwargs["environment"]["ARM_GPU_VENDOR"] == "qsv"
    claimed = [g for g in db.rows["gpus"] if g.id == db.rows["transcode_tasks"][0].gpu_id]
    assert len(claimed) == 1 and claimed[0].vendor == GpuVendor.QSV


async def test_disabled_preferred_vendor_falls_through_to_next() -> None:
    db = _build_db(
        encoder="any_h265",
        gpus=[
            (GpuVendor.NVENC, ["h264", "h265"], None),
            (GpuVendor.VAAPI, ["h264", "h265"], None),
        ],
    )
    db.rows["gpus"][0].enabled = False  # nvenc disabled by the operator
    docker = MagicMock()
    disp = TranscodeDispatcher(_settings(), _db_factory(db), docker, WSHub())
    await disp.spawn_pending(db)
    kwargs = docker.containers.run.call_args.kwargs
    assert kwargs["environment"]["ARM_GPU_VENDOR"] == "vaapi"


# --- Encoder-first claim matrix ------------------------------------------------


async def test_pinned_encoder_queues_on_busy_device_never_other_vendor() -> None:
    """A VAAPI row that verified nothing sits free next to a busy QSV row that
    verified h265: a qsv_h265 preset waits for the QSV device and never lands
    on the VAAPI one."""
    db = _build_db(
        encoder="qsv_h265",
        gpus=[
            (GpuVendor.VAAPI, [], None),
            (GpuVendor.QSV, ["h265"], "other-task"),
        ],
    )
    assignment = await _claim(db)
    assert assignment.action == "queue"
    assert assignment.gpu is None
    assert assignment.encoder is not None and assignment.encoder.id == "qsv_h265"
    docker = MagicMock()
    disp = TranscodeDispatcher(_settings(), _db_factory(db), docker, WSHub())
    assert await disp.spawn_pending(db) == 0
    docker.containers.run.assert_not_called()
    assert db.rows["transcode_tasks"][0].gpu_id is None
    assert db.rows["transcode_tasks"][0].status == TranscodeTaskStatus.QUEUED


async def test_any_encoder_skips_device_without_verified_codec() -> None:
    db = _build_db(
        encoder="any_h265",
        gpus=[
            (GpuVendor.NVENC, ["h264"], None),
            (GpuVendor.QSV, ["h265"], None),
        ],
    )
    assignment = await _claim(db)
    assert assignment.action == "spawn"
    assert assignment.gpu is not None and assignment.gpu.vendor == GpuVendor.QSV
    assert assignment.encoder.id == "qsv_h265"
    assert db.rows["transcode_tasks"][0].gpu_id == "gpu_1"


async def test_any_encoder_prefers_vendor_rank() -> None:
    db = _build_db(
        encoder="any_h265",
        gpus=[
            (GpuVendor.QSV, ["h265"], None),
            (GpuVendor.NVENC, ["h265"], None),
        ],
    )
    assignment = await _claim(db)
    assert assignment.gpu is not None and assignment.gpu.vendor == GpuVendor.NVENC
    assert assignment.encoder.id == "nvenc_h265"


async def test_any_webm_encoder_skips_vaapi_devices() -> None:
    """An any_* WebM preset must not land on a VAAPI device, whose
    ffmpeg engine cannot write WebM; it takes another vendor or CPU."""
    db = _build_db(
        encoder="any_av1",
        gpus=[
            (GpuVendor.VAAPI, ["av1"], None),
            (GpuVendor.QSV, ["av1"], None),
        ],
    )
    db.rows["transcode_presets"][0].container = ContainerFormat.WEBM
    assignment = await _claim(db)
    assert assignment.gpu is not None and assignment.gpu.vendor == GpuVendor.QSV

    db = _build_db(encoder="any_av1", gpus=[(GpuVendor.VAAPI, ["av1"], None)])
    db.rows["transcode_presets"][0].container = ContainerFormat.WEBM
    assignment = await _claim(db)
    assert assignment.action == "spawn" and assignment.gpu is None and assignment.encoder.id == "cpu_av1"


async def test_saved_vaapi_webm_preset_fails_with_a_fixable_reason() -> None:
    db = _build_db(encoder="vaapi_av1", gpus=[(GpuVendor.VAAPI, ["av1"], None)])
    db.rows["transcode_presets"][0].container = ContainerFormat.WEBM
    assignment = await _claim(db)
    assert assignment.action == "fail"
    assert assignment.reason == "encoder vaapi_av1 cannot write webm; edit the preset to use mkv or mp4"
    assert db.rows["transcode_tasks"][0].gpu_id is None


def _never_probed_db(encoder: str) -> FakeSession:
    """A never-probed QSV row plus an operator-disabled, never-probed VAAPI row."""
    db = _build_db(
        encoder=encoder,
        gpus=[
            (GpuVendor.QSV, [], None),
            (GpuVendor.VAAPI, [], None),
        ],
    )
    for gpu in db.rows["gpus"]:
        gpu.probed_at = None
    db.rows["gpus"][1].enabled = False
    return db


async def test_any_encoder_never_probed_and_not_awaiting_a_probe_falls_back_to_cpu() -> None:
    db = _never_probed_db("any_h265")
    assignment = await _claim(db)
    assert assignment.action == "spawn"
    assert assignment.gpu is None
    assert assignment.encoder.id == "cpu_h265"
    assert all(t.gpu_id is None for t in db.rows["transcode_tasks"])


@pytest.mark.parametrize("state", ["pending", "probing", "listing"])
async def test_any_encoder_never_probed_and_awaiting_a_probe_queues(state: str) -> None:
    db = _never_probed_db("any_h265")
    disp = TranscodeDispatcher(_settings(), _db_factory(db), MagicMock(), WSHub())
    if state == "pending":
        disp.pending_probe_gpu_ids.add("gpu_0")
    elif state == "probing":
        disp.probing_gpu_ids.add("gpu_0")
    else:
        disp.boot_probe_listing = True
    assignment = await _claim(db, disp)
    assert assignment.action == "queue"
    assert assignment.gpu is None
    assert assignment.encoder.id == "any_h265"
    assert assignment.reason == "waiting for GPU probe"
    assert all(t.gpu_id is None for t in db.rows["transcode_tasks"])


async def test_awaiting_probe_on_a_disabled_row_does_not_hold_work() -> None:
    db = _never_probed_db("any_h265")
    disp = TranscodeDispatcher(_settings(), _db_factory(db), MagicMock(), WSHub())
    disp.pending_probe_gpu_ids.add("gpu_1")  # the disabled VAAPI row
    assignment = await _claim(db, disp)
    assert assignment.action == "spawn"
    assert assignment.encoder.id == "cpu_h265"


async def test_reprobe_of_an_already_probed_row_is_not_awaiting() -> None:
    # A row that was probed and verified nothing for this codec is decided:
    # re-probing it does not hold work that would otherwise run on the CPU.
    db = _build_db(encoder="any_h265", gpus=[(GpuVendor.QSV, ["h264"], None)])
    disp = TranscodeDispatcher(_settings(), _db_factory(db), MagicMock(), WSHub())
    disp.probing_gpu_ids.add("gpu_0")
    assignment = await _claim(db, disp)
    assert assignment.action == "spawn"
    assert assignment.encoder.id == "cpu_h265"


async def test_pinned_encoder_never_probed_and_awaiting_a_probe_queues() -> None:
    db = _never_probed_db("qsv_h265")
    disp = TranscodeDispatcher(_settings(), _db_factory(db), MagicMock(), WSHub())
    disp.pending_probe_gpu_ids.add("gpu_0")
    assignment = await _claim(db, disp)
    assert assignment.action == "queue"
    assert assignment.reason == "waiting for GPU probe"


async def test_pinned_encoder_awaiting_probe_on_another_vendor_still_fails() -> None:
    db = _never_probed_db("nvenc_h265")
    disp = TranscodeDispatcher(_settings(), _db_factory(db), MagicMock(), WSHub())
    disp.pending_probe_gpu_ids.add("gpu_0")  # QSV, cannot serve nvenc_h265
    assignment = await _claim(db, disp)
    assert assignment.action == "fail"


async def test_pinned_encoder_never_probed_and_not_awaiting_a_probe_fails() -> None:
    db = _never_probed_db("qsv_h265")
    assignment = await _claim(db)
    assert assignment.action == "fail"
    assert (
        assignment.reason
        == "no enabled device has verified qsv_h265; re-probe or enable it in Settings > Transcoding > Transcode GPUs"
    )


def test_gpu_awaiting_probe_reads_the_active_dispatcher() -> None:
    db = _never_probed_db("any_h265")
    gpu = db.rows["gpus"][0]
    disp = TranscodeDispatcher(_settings(), _db_factory(db), MagicMock(), WSHub())
    disp.pending_probe_gpu_ids.add(gpu.id)
    assert gpu_awaiting_probe(gpu) is False  # no running dispatcher
    set_active_dispatcher(disp)
    try:
        assert gpu_awaiting_probe(gpu) is True
    finally:
        set_active_dispatcher(None)
    assert gpu_awaiting_probe(gpu) is False


def test_active_handbrake_schema_reads_the_active_dispatcher() -> None:
    from arm_backend.handbrake_schema_store import SchemaStore
    from tests._hb_schema import fixture_schema

    db = _build_db()
    store = SchemaStore()
    disp = TranscodeDispatcher(_settings(), _db_factory(db), MagicMock(), WSHub(), schema_store=store)
    assert active_handbrake_schema() is None  # no running dispatcher
    set_active_dispatcher(disp)
    try:
        assert active_handbrake_schema() is None  # nothing loaded yet
        store.replace(fixture_schema())
        assert active_handbrake_schema() is fixture_schema()
    finally:
        set_active_dispatcher(None)
    assert active_handbrake_schema() is None


async def test_spawn_pending_keeps_a_task_queued_while_its_device_awaits_a_probe(job_log: LineCapture) -> None:
    db = _never_probed_db("qsv_h265")
    docker = MagicMock()
    disp = TranscodeDispatcher(_settings(), _db_factory(db), docker, WSHub())
    disp.pending_probe_gpu_ids.add("gpu_0")
    assert await disp.spawn_pending(db) == 0
    docker.containers.run.assert_not_called()
    assert db.rows["transcode_tasks"][0].status == TranscodeTaskStatus.QUEUED
    (line,) = job_log.lines(event="transcode.waiting")
    assert line["fields"]["reason"] == "waiting for GPU probe"


async def test_any_encoder_all_eligible_busy_queues() -> None:
    db = _build_db(
        encoder="any_h265",
        gpus=[
            (GpuVendor.QSV, ["h265"], "t_a"),
            (GpuVendor.NVENC, ["h265"], "t_b"),
        ],
    )
    assignment = await _claim(db)
    assert assignment.action == "queue"
    assert assignment.gpu is None


async def test_vaapi_encoder_claims_eligible_vaapi_row() -> None:
    db = _build_db(
        encoder="vaapi_h265",
        gpus=[
            (GpuVendor.NVENC, ["h265"], None),
            (GpuVendor.VAAPI, ["h265"], None),
        ],
    )
    assignment = await _claim(db)
    assert assignment.action == "spawn"
    assert assignment.gpu is not None and assignment.gpu.vendor == GpuVendor.VAAPI
    assert assignment.encoder.id == "vaapi_h265"


async def test_pinned_encoder_without_eligible_device_fails() -> None:
    db = _build_db(
        encoder="qsv_h265",
        gpus=[(GpuVendor.QSV, ["h264"], None)],
    )
    assignment = await _claim(db)
    assert assignment.action == "fail"
    assert assignment.gpu is None
    assert (
        assignment.reason
        == "no enabled device has verified qsv_h265; re-probe or enable it in Settings > Transcoding > Transcode GPUs"
    )


async def test_spawn_pending_fails_task_when_pinned_encoder_vanished() -> None:
    db = _build_db(encoder="qsv_h265", gpus=[])
    hub, sent = _capture_hub()
    docker = MagicMock()
    disp = TranscodeDispatcher(_settings(), _db_factory(db), docker, hub)
    assert await disp.spawn_pending(db) == 0
    docker.containers.run.assert_not_called()
    task = db.rows["transcode_tasks"][0]
    assert task.status == TranscodeTaskStatus.FAILED
    assert (
        task.last_error
        == "no enabled device has verified qsv_h265; re-probe or enable it in Settings > Transcoding > Transcode GPUs"
    )
    failed = [e for e in sent if e["event_type"] == "task.failed"]
    assert len(failed) == 1
    assert failed[0]["payload"]["task_id"] == "txt_1"
    assert failed[0]["payload"]["last_error"] == task.last_error
    assert db.rows["session_applications"][0].status == SessionApplicationStatus.FAILED
    assert any(e["event_type"] == "session.failed" for e in sent)


async def test_failed_queued_task_keeps_application_open_while_a_sibling_task_is_live() -> None:
    """Failing a queued task before spawn emits `task.failed` but no `session.*` while a sibling runs."""
    db = _build_db(encoder="qsv_h265", gpus=[])
    db.rows["transcode_tasks"].append(
        TranscodeTask(
            id="txt_2",
            session_application_id="sap_x",
            source_track_id="trk_2",
            status=TranscodeTaskStatus.IN_PROGRESS,
            claimed_by="live-host",
            claim_heartbeat_at=datetime.now(UTC),
            attempts=1,
            progress_pct=10,
            output_path="Iron Man (2008)/Extras.mkv",
        )
    )
    hub, sent = _capture_hub()
    disp = TranscodeDispatcher(_settings(), _db_factory(db), MagicMock(), hub)
    assert await disp.spawn_pending(db) == 0
    failed, sibling = db.rows["transcode_tasks"]
    assert failed.status == TranscodeTaskStatus.FAILED
    assert (
        failed.last_error
        == "no enabled device has verified qsv_h265; re-probe or enable it in Settings > Transcoding > Transcode GPUs"
    )
    assert sibling.status == TranscodeTaskStatus.IN_PROGRESS
    application = db.rows["session_applications"][0]
    assert application.status == SessionApplicationStatus.QUEUED
    assert application.completed_at is None
    event_types = [e["event_type"] for e in sent]
    assert event_types.count("task.failed") == 1
    assert not [t for t in event_types if t.startswith("session.")]


async def test_probing_device_is_never_claimed() -> None:
    db = _build_db(
        encoder="any_h265",
        gpus=[
            (GpuVendor.NVENC, ["h265"], None),
            (GpuVendor.VAAPI, ["h265"], None),
        ],
    )
    disp = TranscodeDispatcher(_settings(), _db_factory(db), MagicMock(), WSHub())
    disp.probing_gpu_ids.add("gpu_0")
    assignment = await _claim(db, disp)
    assert assignment.gpu is not None and assignment.gpu.id == "gpu_1"
    assert db.rows["transcode_tasks"][0].gpu_id == "gpu_1"


async def test_pinned_encoder_whose_only_device_is_probing_queues() -> None:
    db = _build_db(
        encoder="qsv_h265",
        gpus=[(GpuVendor.QSV, ["h265"], None)],
    )
    disp = TranscodeDispatcher(_settings(), _db_factory(db), MagicMock(), WSHub())
    disp.probing_gpu_ids.add("gpu_0")
    assignment = await _claim(db, disp)
    assert assignment.action == "queue"
    assert assignment.gpu is None
    assert db.rows["transcode_tasks"][0].gpu_id is None


async def test_any_encoder_whose_only_device_is_probing_queues() -> None:
    db = _build_db(
        encoder="any_h265",
        gpus=[(GpuVendor.NVENC, ["h265"], None)],
    )
    disp = TranscodeDispatcher(_settings(), _db_factory(db), MagicMock(), WSHub())
    disp.probing_gpu_ids.add("gpu_0")
    assignment = await _claim(db, disp)
    assert assignment.action == "queue"


@pytest.mark.parametrize(("encoder", "resolved"), [("preset", None), ("cpu_h264", "cpu_h264")])
async def test_preset_and_cpu_encoders_spawn_without_gpu(encoder: str, resolved: str | None) -> None:
    db = _build_db(
        encoder=encoder,
        gpus=[(GpuVendor.NVENC, ["h264", "h265"], None)],
    )
    assignment = await _claim(db)
    assert assignment.action == "spawn"
    assert assignment.gpu is None
    assert (assignment.encoder.id if assignment.encoder else None) == resolved
    assert db.rows["transcode_tasks"][0].gpu_id is None


async def test_no_preset_spawns_without_gpu_or_encoder() -> None:
    db = _build_db(gpus=[(GpuVendor.NVENC, ["h265"], None)])
    disp = TranscodeDispatcher(_settings(), _db_factory(db), MagicMock(), WSHub())
    assignment = await disp._claim_gpu_for_task(db, db.rows["transcode_tasks"][0], None, live_claims={})
    assert (assignment.gpu, assignment.encoder, assignment.action) == (None, None, "spawn")


def _add_second_task(db: FakeSession, *, encoder: str) -> None:
    """A second queued task (created after txt_1) on its own session + preset."""
    db.rows["session_applications"].append(
        SessionApplication(
            id="sap_y",
            session_id="ses_y",
            job_id="job_01JZXR7K3M5Q8N4VWA00000002",
            status=SessionApplicationStatus.QUEUED,
            overwrite=False,
        )
    )
    db.rows["sessions"].append(
        Session(
            id="ses_y",
            name="Other",
            media_type=MediaType.MOVIE,
            is_builtin=False,
            rip_preset_id="rpr_x",
            transcode_preset_id="tpr_y",
            output_path_template="{title}/{title}.mkv",
        )
    )
    db.rows["transcode_presets"].append(
        TranscodePreset(
            id="tpr_y",
            name="Other",
            media_type=MediaType.MOVIE,
            is_builtin=False,
            tool=TranscodeTool.HANDBRAKE,
            preset_ref="H.265 MKV 1080p30",
            container=ContainerFormat.MKV,
            encoder=encoder,
        )
    )
    db.rows["transcode_tasks"].append(
        TranscodeTask(
            id="txt_2",
            session_application_id="sap_y",
            source_track_id="trk_2",
            status=TranscodeTaskStatus.QUEUED,
            attempts=0,
            progress_pct=0,
            output_path="Other/Other.mkv",
            created_at=datetime.now(UTC) + timedelta(seconds=1),
        )
    )


async def test_unknown_encoder_fails_only_that_task() -> None:
    db = _build_db(encoder="bogus_codec", gpus=[])
    _add_second_task(db, encoder="cpu_h265")
    hub, sent = _capture_hub()
    docker = MagicMock()
    disp = TranscodeDispatcher(_settings(), _db_factory(db), docker, hub)
    assert await disp.spawn_pending(db) == 1  # must not raise
    first, second = db.rows["transcode_tasks"]
    assert first.status == TranscodeTaskStatus.FAILED
    assert first.last_error == "preset tpr_x has unknown encoder 'bogus_codec'"
    assert any(e["event_type"] == "task.failed" and e["payload"]["task_id"] == "txt_1" for e in sent)
    # The later task still spawned, on the CPU encoder it asked for.
    env = docker.containers.run.call_args.kwargs["environment"]
    assert env["ARM_TRANSCODE_TASK_ID"] == "txt_2"
    assert env["ARM_TRANSCODE_ENCODER"] == "cpu_h265"
    assert second.status == TranscodeTaskStatus.QUEUED


async def test_fail_path_error_rolls_back_and_tick_continues() -> None:
    db = _build_db(encoder="qsv_h265", gpus=[])
    _add_second_task(db, encoder="cpu_h265")
    hub = WSHub()

    async def _boom(**_kwargs: Any) -> None:
        raise RuntimeError("ws down")

    hub.emit = _boom  # type: ignore[method-assign]
    rollbacks: list[int] = []
    real_rollback = db.rollback

    async def _spy_rollback() -> None:
        rollbacks.append(1)
        await real_rollback()

    db.rollback = _spy_rollback  # type: ignore[method-assign]
    docker = MagicMock()
    disp = TranscodeDispatcher(_settings(), _db_factory(db), docker, hub)
    assert await disp.spawn_pending(db) == 1  # must not raise
    assert rollbacks == [1]
    assert docker.containers.run.call_args.kwargs["environment"]["ARM_TRANSCODE_TASK_ID"] == "txt_2"


# --- Worker env contract ---------------------------------------------------------


async def test_env_for_pinned_gpu_claim_carries_encoder_and_legacy_gpu_vars() -> None:
    db = _build_db(
        encoder="qsv_h265",
        gpus=[(GpuVendor.QSV, ["h264", "h265"], None)],
    )
    docker = MagicMock()
    disp = TranscodeDispatcher(_settings(), _db_factory(db), docker, WSHub())
    assert await disp.spawn_pending(db) == 1
    env = docker.containers.run.call_args.kwargs["environment"]
    assert env["ARM_TRANSCODE_ENCODER"] == "qsv_h265"
    assert env["ARM_GPU_VENDOR"] == "qsv"
    assert env["ARM_GPU_DEVICE"] == "/dev/dri/renderD128"
    assert env["ARM_GPU_CODEC"] == "h265"


async def test_env_for_any_encoder_on_an_amd_row_resolves_vaapi_and_the_amd_image() -> None:
    db = _build_db(
        encoder="any_h265",
        gpus=[(GpuVendor.VAAPI, ["h264", "h265"], None)],
    )
    docker = MagicMock()  # every image "exists"
    disp = TranscodeDispatcher(_settings(), _db_factory(db), docker, WSHub())
    assert await disp.spawn_pending(db) == 1
    kwargs = docker.containers.run.call_args.kwargs
    assert kwargs["environment"]["ARM_TRANSCODE_ENCODER"] == "vaapi_h265"
    assert kwargs["environment"]["ARM_GPU_VENDOR"] == "vaapi"
    assert kwargs["image"] == "arm-transcode:latest-amd"


async def test_env_for_any_encoder_cpu_fallback_has_no_gpu_vars() -> None:
    db = _build_db(encoder="any_h265", gpus=[])
    docker = MagicMock()
    disp = TranscodeDispatcher(_settings(), _db_factory(db), docker, WSHub())
    assert await disp.spawn_pending(db) == 1
    env = docker.containers.run.call_args.kwargs["environment"]
    assert env["ARM_TRANSCODE_ENCODER"] == "cpu_h265"
    assert not [k for k in env if k.startswith("ARM_GPU_")]


async def test_env_for_preset_encoder_has_no_encoder_var() -> None:
    db = _build_db(encoder="preset", gpus=[])
    docker = MagicMock()
    disp = TranscodeDispatcher(_settings(), _db_factory(db), docker, WSHub())
    assert await disp.spawn_pending(db) == 1
    env = docker.containers.run.call_args.kwargs["environment"]
    assert "ARM_TRANSCODE_ENCODER" not in env
    assert not [k for k in env if k.startswith("ARM_GPU_")]


# --- max_parallel_transcodes from operator config -----------------------------


async def test_max_parallel_read_from_config_row() -> None:
    from arm_backend.constants import CONFIG_SINGLETON_ID
    from arm_common import Config

    db = _build_db(gpus=[])
    db.rows["config"] = [Config(id=CONFIG_SINGLETON_ID, max_parallel_transcodes=0)]
    docker = MagicMock()
    # env says 2, operator config says 0 -> config wins, nothing spawns.
    disp = TranscodeDispatcher(_settings(MAX_PARALLEL_TRANSCODES=2), _db_factory(db), docker, WSHub())
    spawned = await disp.spawn_pending(db)
    assert spawned == 0
    docker.containers.run.assert_not_called()


async def test_max_parallel_falls_back_to_env_when_unseeded() -> None:
    from arm_backend.constants import CONFIG_SINGLETON_ID
    from arm_common import Config

    db = _build_db(gpus=[])
    db.rows["config"] = [Config(id=CONFIG_SINGLETON_ID, max_parallel_transcodes=None)]
    docker = MagicMock()
    disp = TranscodeDispatcher(_settings(MAX_PARALLEL_TRANSCODES=1), _db_factory(db), docker, WSHub())
    spawned = await disp.spawn_pending(db)
    assert spawned == 1


# --- per-vendor image selection -------------------------------------------------


async def test_qsv_spawn_uses_derived_variant_when_it_exists() -> None:
    db = _build_db(
        encoder="any_h265",
        gpus=[(GpuVendor.QSV, ["h264", "h265"], None)],
    )
    docker = MagicMock()  # every image "exists" (default MagicMock never raises)
    disp = TranscodeDispatcher(_settings(), _db_factory(db), docker, WSHub())
    await disp.spawn_pending(db)
    assert docker.containers.run.call_args.kwargs["image"] == "arm-transcode:latest-intel"


async def test_vaapi_spawn_falls_back_to_base_when_variant_missing() -> None:
    import docker.errors as docker_errors

    db = _build_db(
        encoder="any_h265",
        gpus=[(GpuVendor.VAAPI, ["h264", "h265"], None)],
    )
    docker_client = MagicMock()
    docker_client.images.get.side_effect = docker_errors.ImageNotFound("nope")
    docker_client.images.pull.side_effect = docker_errors.NotFound("no such tag")
    disp = TranscodeDispatcher(_settings(), _db_factory(db), docker_client, WSHub())
    # The host probe is not under test here; only the image choice is.
    disp.probe = lambda: (True, None)  # type: ignore[method-assign]
    await disp.spawn_pending(db)
    assert docker_client.containers.run.call_args.kwargs["image"] == "arm-transcode:latest"
    docker_client.images.pull.assert_called_once_with("arm-transcode", tag="latest-amd")


async def test_vaapi_spawn_pulls_a_missing_variant_and_uses_it() -> None:
    """A production host never builds the variant locally: the dispatcher
    pulls it on demand and spawns it, instead of running a VAAPI job on the
    base image that has no AMD driver."""
    import docker.errors as docker_errors

    db = _build_db(
        encoder="any_h265",
        gpus=[(GpuVendor.VAAPI, ["h264", "h265"], None)],
    )
    docker_client = MagicMock()
    docker_client.images.get.side_effect = docker_errors.ImageNotFound("nope")
    disp = TranscodeDispatcher(
        _settings(ARM_TRANSCODE_IMAGE="reg:5000/ns/arm-transcode:v3.1.0"), _db_factory(db), docker_client, WSHub()
    )
    # The host probe is not under test here; only the image choice is.
    disp.probe = lambda: (True, None)  # type: ignore[method-assign]
    await disp.spawn_pending(db)
    docker_client.images.pull.assert_called_once_with("reg:5000/ns/arm-transcode", tag="v3.1.0-amd")
    assert docker_client.containers.run.call_args.kwargs["image"] == "reg:5000/ns/arm-transcode:v3.1.0-amd"


async def test_nvenc_spawn_uses_base_image_and_never_checks_a_variant() -> None:
    db = _build_db(
        encoder="any_h265",
        gpus=[(GpuVendor.NVENC, ["h264", "h265"], None)],
    )
    docker_client = MagicMock()
    disp = TranscodeDispatcher(_settings(), _db_factory(db), docker_client, WSHub())
    # The host probe is not under test here; only the image choice is.
    disp.probe = lambda: (True, None)  # type: ignore[method-assign]
    await disp.spawn_pending(db)
    assert docker_client.containers.run.call_args.kwargs["image"] == "arm-transcode:latest"
    # NVENC has no derived variant, so the image-exists probe never runs.
    docker_client.images.get.assert_not_called()


async def test_cpu_spawn_uses_base_image() -> None:
    db = _build_db(encoder="preset", gpus=[])
    docker_client = MagicMock()
    disp = TranscodeDispatcher(_settings(), _db_factory(db), docker_client, WSHub())
    await disp.spawn_pending(db)
    assert docker_client.containers.run.call_args.kwargs["image"] == "arm-transcode:latest"


async def test_qsv_spawn_uses_override_without_checking_variant_exists() -> None:
    db = _build_db(
        encoder="any_h265",
        gpus=[(GpuVendor.QSV, ["h264", "h265"], None)],
    )
    docker_client = MagicMock()
    disp = TranscodeDispatcher(
        _settings(ARM_TRANSCODE_IMAGE_QSV="custom-qsv:latest"), _db_factory(db), docker_client, WSHub()
    )
    # The host probe is not under test here; only the image choice is.
    disp.probe = lambda: (True, None)  # type: ignore[method-assign]
    await disp.spawn_pending(db)
    assert docker_client.containers.run.call_args.kwargs["image"] == "custom-qsv:latest"
    docker_client.images.get.assert_not_called()


# --- claim-time HandBrake settings check -----------------------


def _store_with_fixture_schema() -> Any:
    from arm_backend.handbrake_schema_store import SchemaStore
    from tests._hb_schema import fixture_schema

    store = SchemaStore()
    store.replace(fixture_schema())
    return store


def _invalid_blocks(*families: str) -> dict[str, Any]:
    return {"common": {}, "encoders": {f: {"VideoPreset": "nope"} for f in families}}


_NV_AND_QSV = [
    (GpuVendor.NVENC, ["h265"], None),
    (GpuVendor.QSV, ["h265"], None),
]
_AMD_ONLY = [(GpuVendor.VAAPI, ["h265"], None)]


def _settings_db(
    settings: dict[str, Any] | None,
    *,
    encoder: str = "any_h265",
    gpus: list[tuple[GpuVendor, list[str], str | None]] | None = None,
    preset_ref: str = "H.265 MKV 1080p30",
    family_bases: dict[str, str] | None = None,
) -> FakeSession:
    db = _build_db(encoder=encoder, gpus=_NV_AND_QSV if gpus is None else gpus)
    preset = db.rows["transcode_presets"][0]
    preset.is_builtin = False
    preset.handbrake_settings = settings
    preset.preset_ref = preset_ref
    preset.family_bases = STOCK_GPU_BASES.get(preset_ref) if family_bases is None else family_bases
    return db


def _settings_dispatcher(db: FakeSession, store: Any = "fixture", docker: Any = None) -> TranscodeDispatcher:
    schema_store = _store_with_fixture_schema() if store == "fixture" else store
    return TranscodeDispatcher(_settings(), _db_factory(db), docker or MagicMock(), WSHub(), schema_store=schema_store)


async def _settings_claim(db: FakeSession, store: Any = "fixture") -> GpuAssignment:
    return await _claim(db, _settings_dispatcher(db, store))


async def test_valid_settings_claim_the_nvidia_device() -> None:
    db = _settings_db({"common": {}, "encoders": {"nvenc_h265": {"VideoPreset": "slow"}}})
    assignment = await _settings_claim(db)
    assert assignment.gpu is db.rows["gpus"][0]
    assert assignment.encoder is not None and assignment.encoder.id == "nvenc_h265"


@pytest.fixture
def skipped(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """The invalid families each `transcode.encoder_skipped` job-log line was asked for."""
    calls: list[dict[str, Any]] = []

    async def _record(_db: Any, _task: Any, invalid: dict[str, Any]) -> None:
        calls.append(invalid)

    monkeypatch.setattr("arm_backend.transcode_dispatcher.announce_skipped_families", _record)
    return calls


async def test_an_invalid_nvenc_family_reroutes_to_qsv() -> None:
    db = _settings_db(_invalid_blocks("nvenc_h265"))
    assignment = await _settings_claim(db)
    assert assignment.gpu is db.rows["gpus"][1]
    assert assignment.encoder is not None and assignment.encoder.id == "qsv_h265"
    assert assignment.fallback_reason is None
    assert assignment.skipped is not None and list(assignment.skipped) == ["nvenc_h265"]
    assert assignment.skipped["nvenc_h265"][0].message.startswith("'nope' is not one of fastest")


async def test_a_spawn_logs_its_skipped_families_once(skipped: list[dict[str, Any]]) -> None:
    db = _settings_db(_invalid_blocks("nvenc_h265"))
    await _settings_dispatcher(db).spawn_pending(db)
    (invalid,) = skipped
    assert list(invalid) == ["nvenc_h265"]


async def test_a_task_held_for_a_full_cpu_pool_logs_no_skipped_families(skipped: list[dict[str, Any]]) -> None:
    db = _settings_db(_invalid_blocks("nvenc_h265", "qsv_h265"))
    from arm_backend.constants import CONFIG_SINGLETON_ID
    from arm_common import Config

    db.rows["config"] = [Config(id=CONFIG_SINGLETON_ID, max_parallel_transcodes=4, max_parallel_cpu_transcodes=0)]
    disp = _settings_dispatcher(db)
    await disp.spawn_pending(db)
    await disp.spawn_pending(db)
    assert db.rows["transcode_tasks"][0].pool is None
    assert not skipped


async def test_nvenc_and_qsv_invalid_with_no_cpu_block_spawns_on_cpu() -> None:
    db = _settings_db(_invalid_blocks("nvenc_h265", "qsv_h265"))
    assignment = await _settings_claim(db)
    assert assignment.action == "spawn"
    assert assignment.gpu is None
    assert assignment.encoder is not None and assignment.encoder.id == "cpu_h265"
    assert all(t.gpu_id is None for t in db.rows["transcode_tasks"])
    reason = str(assignment.fallback_reason)
    assert reason.startswith("the profile's settings are invalid for nvenc_h265: 'nope' is not one of")
    assert "; qsv_h265: 'nope' is not one of" in reason
    assert assignment.skipped is not None and list(assignment.skipped) == ["nvenc_h265", "qsv_h265"]


async def test_every_family_invalid_fails_the_task_with_every_reason() -> None:
    db = _settings_db(_invalid_blocks("nvenc_h265", "qsv_h265", "x265"))
    disp = _settings_dispatcher(db)
    await disp.spawn_pending(db)
    task = db.rows["transcode_tasks"][0]
    assert task.status == TranscodeTaskStatus.FAILED
    assert task.last_error.startswith("no valid encoder for this preset: nvenc_h265: 'nope' is not one of")
    assert "; qsv_h265: 'nope' is not one of" in task.last_error
    assert "; x265: 'nope' is not one of" in task.last_error


async def test_a_pinned_invalid_family_fails_the_task() -> None:
    db = _settings_db(_invalid_blocks("nvenc_h265"), encoder="nvenc_h265")
    assignment = await _settings_claim(db)
    assert assignment.action == "fail"
    assert str(assignment.reason).startswith("no valid encoder for this preset: nvenc_h265: 'nope'")
    assert db.rows["transcode_tasks"][0].gpu_id is None


async def test_a_cpu_encoder_with_an_invalid_block_fails_the_task() -> None:
    db = _settings_db(_invalid_blocks("x265"), encoder="cpu_h265")
    assignment = await _settings_claim(db)
    assert assignment.action == "fail"
    assert str(assignment.reason).startswith("no valid encoder for this preset: x265: 'nope'")


async def test_the_preset_encoder_fails_when_its_base_family_is_invalid() -> None:
    db = _settings_db(_invalid_blocks("x265"), encoder="preset")
    assignment = await _settings_claim(db)
    assert assignment.action == "fail"
    assert assignment.encoder is None
    assert str(assignment.reason).startswith("no valid encoder for this preset: x265: 'nope'")


async def test_an_unknown_base_preset_fails_the_task_with_its_message() -> None:
    db = _settings_db(_invalid_blocks("x265"), preset_ref="No Such Preset")
    assignment = await _settings_claim(db)
    assert assignment == GpuAssignment(
        gpu=None, encoder=None, action="fail", reason="HandBrake 1.11.1 has no built-in preset named 'No Such Preset'"
    )


@pytest.mark.parametrize("store", [None, "empty"])
@pytest.mark.parametrize("encoder", ["any_h265", "nvenc_h265", "cpu_h265"])
async def test_claim_queues_a_settings_task_without_a_schema(store: Any, encoder: str) -> None:
    from arm_backend.handbrake_schema_store import SchemaStore
    from arm_backend.ten_bit import SCHEMA_WAIT_DETAIL

    db = _settings_db({"common": {}, "encoders": {"nvenc_h265": {"VideoPreset": "slow"}}}, encoder=encoder)
    assignment = await _settings_claim(db, SchemaStore() if store == "empty" else None)
    assert assignment.action == "queue"
    assert assignment.gpu is None
    assert assignment.reason == SCHEMA_WAIT_DETAIL
    assert assignment.encoder is not None and assignment.encoder.id == encoder
    assert db.rows["transcode_tasks"][0].gpu_id is None


async def test_claim_queues_a_settings_task_on_the_preset_encoder_without_a_schema() -> None:
    from arm_backend.ten_bit import SCHEMA_WAIT_DETAIL

    db = _settings_db({"common": {}, "encoders": {"x265": {"VideoPreset": "slow"}}}, encoder="preset")
    assignment = await _settings_claim(db, None)
    assert assignment == GpuAssignment(gpu=None, encoder=None, action="queue", reason=SCHEMA_WAIT_DETAIL)


async def test_claim_without_settings_ignores_a_missing_schema() -> None:
    db = _settings_db(None)
    assignment = await _settings_claim(db, None)
    assert assignment.action == "spawn"
    assert assignment.gpu is db.rows["gpus"][0]
    assert assignment.encoder is not None and assignment.encoder.id == "nvenc_h265"


async def test_spawn_pending_logs_the_schema_wait_once(job_log: LineCapture) -> None:
    db = _settings_db({"common": {}, "encoders": {"nvenc_h265": {"VideoPreset": "slow"}}})
    subject = _busy_gpu_db()
    db.rows["jobs"], db.rows["tracks"] = subject.rows["jobs"], subject.rows["tracks"]
    docker = MagicMock()
    disp = _settings_dispatcher(db, None, docker)
    assert await disp.spawn_pending(db) == 0
    assert await disp.spawn_pending(db) == 0
    docker.containers.run.assert_not_called()
    assert db.rows["transcode_tasks"][0].status == TranscodeTaskStatus.QUEUED
    waits = job_log.lines(event="transcode.waiting")
    assert [line["fields"]["state"] for line in waits] == ["waiting"]
    assert waits[0]["fields"]["reason"] == "waiting for the HandBrake schema"


async def test_settings_on_an_amd_only_host_spawn_on_cpu_never_vaapi() -> None:
    db = _settings_db({"common": {}, "encoders": {"x265": {"VideoPreset": "slow"}}}, gpus=_AMD_ONLY)
    assignment = await _settings_claim(db)
    assert assignment == GpuAssignment(
        gpu=None,
        encoder=assignment.encoder,
        action="spawn",
        fallback_reason="the profile's HandBrake settings cannot run on AMD VAAPI (ffmpeg engine)",
    )
    assert assignment.encoder is not None and assignment.encoder.id == "cpu_h265"
    assert db.rows["transcode_tasks"][0].gpu_id is None


async def test_no_settings_on_an_amd_only_host_claim_vaapi_as_today() -> None:
    db = _settings_db(None, gpus=_AMD_ONLY)
    assignment = await _settings_claim(db)
    assert assignment.gpu is db.rows["gpus"][0]
    assert assignment.encoder is not None and assignment.encoder.id == "vaapi_h265"


async def test_a_queued_claim_carries_no_skipped_family() -> None:
    gpus = [
        (GpuVendor.NVENC, ["h265"], None),
        (GpuVendor.QSV, ["h265"], "txt_other"),
    ]
    db = _settings_db(_invalid_blocks("nvenc_h265"), gpus=gpus)
    assignment = await _settings_claim(db)
    assert assignment.action == "queue"
    assert assignment.skipped is None


_NV_ONLY: list[tuple[GpuVendor, list[str], str | None]] = [(GpuVendor.NVENC, ["h265"], None)]


async def test_any_profile_without_gpu_base_falls_back_to_cpu() -> None:
    db = _settings_db(None, gpus=_NV_ONLY, preset_ref="H.265 MKV 720p30")
    assignment = await _settings_claim(db)
    assert assignment.action == "spawn" and assignment.gpu is None
    assert assignment.encoder is not None and assignment.encoder.id == "cpu_h265"
    assert assignment.fallback_reason == "the profile has no base preset for nvenc_h265"
    assert assignment.skipped is not None and list(assignment.skipped) == ["nvenc_h265", "qsv_h265"]
    assert assignment.skipped["nvenc_h265"][0].message == "no nvenc_h265 base preset for this profile"


async def test_gpu_only_base_on_cpu_only_install_fails_with_reason() -> None:
    db = _settings_db(None, gpus=[], preset_ref="H.265 NVENC 1080p")
    assignment = await _settings_claim(db)
    assert assignment.action == "fail"
    assert "no x265 base preset" in str(assignment.reason)


async def test_a_cpu_profile_on_a_gpu_base_fails() -> None:
    db = _settings_db(None, encoder="cpu_h265", preset_ref="H.265 NVENC 1080p")
    assignment = await _settings_claim(db)
    assert assignment.action == "fail"
    assert assignment.reason == (
        "no valid encoder for this preset: 'H.265 NVENC 1080p' does not encode with x265, so this profile cannot run. "
        "Delete it, then import it or create it again."
    )


async def test_builtin_any_profile_claims_nvenc() -> None:
    from arm_backend.seeders import TRANSCODE_PRESETS

    row = next(r for r in TRANSCODE_PRESETS if r["id"] == "tpr_builtin_tv_plex_1080p_h265")
    db = _build_db(gpus=_NV_ONLY)
    db.rows["transcode_presets"] = [TranscodePreset(**{**row, "id": "tpr_x"}, is_builtin=True)]
    assignment = await _settings_claim(db)
    assert assignment.gpu is db.rows["gpus"][0]
    assert assignment.encoder is not None and assignment.encoder.id == "nvenc_h265"


# --- once-per-wait GPU log ----------------------------------------------------


def _release_other_task(db: FakeSession) -> None:
    """The task holding the device in `_busy_gpu_db` lets go of it."""
    other = next(t for t in db.rows["transcode_tasks"] if t.id == "other-task")
    other.gpu_id = None
    other.pool = None


def _busy_gpu_db(encoder: str = "any_h265") -> FakeSession:
    db = _build_db(encoder=encoder, gpus=[(GpuVendor.QSV, ["h264", "h265"], "other-task")])
    db.rows["jobs"] = [
        Job(
            id="job_01JZXR7K3M5Q8N4VWA00000001",
            drive_id="d",
            disc_type=DiscType.DVD,
            status=JobStatus.RIPPED,
            metadata_json={},
        )
    ]
    db.rows["tracks"] = [
        Track(id="trk_1", job_id="job_01JZXR7K3M5Q8N4VWA00000001", kind=TrackKind.VIDEO_TITLE, index=1, source_ref="1")
    ]
    return db


def _wait_states(job_log: LineCapture) -> list[str]:
    return [line["fields"]["state"] for line in job_log.lines(event="transcode.waiting")]


async def test_a_gpu_wait_logs_once_and_resumes_when_the_task_spawns(job_log: LineCapture) -> None:
    db = _busy_gpu_db()
    disp = TranscodeDispatcher(_settings(), _db_factory(db), MagicMock(), WSHub())
    for _ in range(3):
        assert await disp.spawn_pending(db) == 0
    assert _wait_states(job_log) == ["waiting"]
    (waiting,) = job_log.lines(event="transcode.waiting")
    assert waiting["msg"] == "transcode waiting for a GPU encoder (any_h265): track 1/1"
    assert waiting["job_id"] == "job_01JZXR7K3M5Q8N4VWA00000001"

    _release_other_task(db)
    assert await disp.spawn_pending(db) == 1
    assert _wait_states(job_log) == ["waiting", "resumed"]


async def test_a_spawned_task_not_yet_claimed_does_not_wait_again(job_log: LineCapture) -> None:
    """Until its transcoder claims it the spawned task is still QUEUED, and the next tick finds its GPU
    busy (claimed by the task itself); that is not a new wait."""
    db = _busy_gpu_db()
    disp = TranscodeDispatcher(_settings(), _db_factory(db), MagicMock(), WSHub())
    await disp.spawn_pending(db)
    _release_other_task(db)
    assert await disp.spawn_pending(db) == 1
    assert db.rows["transcode_tasks"][0].status == TranscodeTaskStatus.QUEUED
    assert await disp.spawn_pending(db) == 0
    assert await disp.spawn_pending(db) == 0
    assert _wait_states(job_log) == ["waiting", "resumed"]

    # Once the task leaves the queue it is forgotten: requeued later (holding
    # nothing) while another task holds the device, it waits afresh.
    task = db.rows["transcode_tasks"][0]
    task.status = TranscodeTaskStatus.IN_PROGRESS
    await disp.spawn_pending(db)
    task.status, task.gpu_id, task.pool = TranscodeTaskStatus.QUEUED, None, None
    other = next(t for t in db.rows["transcode_tasks"] if t.id == "other-task")
    other.gpu_id, other.pool = "gpu_0", TranscodePool.GPU
    await disp.spawn_pending(db)
    assert _wait_states(job_log) == ["waiting", "resumed", "waiting"]


async def test_the_wait_check_runs_after_the_pass_commits(job_log: LineCapture) -> None:
    db = _busy_gpu_db()
    disp = TranscodeDispatcher(_settings(), _db_factory(db), MagicMock(), WSHub())
    await disp.spawn_pending(db)
    db.call_log.clear()
    await disp.spawn_pending(db)
    assert db.call_log[-2:] == ["commit", "execute"]


async def test_a_waiting_task_that_is_cancelled_resumes_once(job_log: LineCapture) -> None:
    db = _busy_gpu_db()
    disp = TranscodeDispatcher(_settings(), _db_factory(db), MagicMock(), WSHub())
    await disp.spawn_pending(db)
    db.rows["transcode_tasks"] = []  # DELETE /api/transcodes/{id}
    await disp.spawn_pending(db)
    await disp.spawn_pending(db)
    assert _wait_states(job_log) == ["waiting", "resumed"]
    (resumed,) = job_log.lines(event="transcode.waiting")[1:]
    assert resumed["job_id"] == "job_01JZXR7K3M5Q8N4VWA00000001" and resumed["fields"]["task_id"] == "txt_1"


async def test_a_waiting_task_that_then_fails_resumes(job_log: LineCapture) -> None:
    db = _busy_gpu_db(encoder="qsv_h265")
    disp = TranscodeDispatcher(_settings(), _db_factory(db), MagicMock(), WSHub())
    await disp.spawn_pending(db)
    db.rows["gpus"] = []  # the pinned vendor's GPU is gone: the task can never run
    await disp.spawn_pending(db)
    assert db.rows["transcode_tasks"][0].status == TranscodeTaskStatus.FAILED
    assert _wait_states(job_log) == ["waiting", "resumed"]


async def test_the_spawn_line_is_debug(caplog: pytest.LogCaptureFixture) -> None:
    db = _build_db(encoder="preset", gpus=[])
    disp = TranscodeDispatcher(_settings(), _db_factory(db), MagicMock(), WSHub())
    with caplog.at_level("DEBUG", logger="arm_backend.transcode_dispatcher"):
        assert await disp.spawn_pending(db) == 1
    (record,) = [r for r in caplog.records if r.getMessage().startswith("transcode spawned")]
    assert record.levelname == "DEBUG"


# --- Require 10-bit ------------------------------------------------------------------


def _ten_bit_db(
    *,
    ten_bit: TenBitBehaviour = TenBitBehaviour.REQUIRE_10BIT,
    encoder: str = "any_h265",
    depth: int = 10,
    gpus: list[tuple[GpuVendor, list[str], str | None]] | None = None,
) -> FakeSession:
    """A user profile whose NVENC and QSV blocks encode at `depth` bits, under the global `ten_bit`."""
    blocks = {"nvenc_h265": {"bit_depth": depth}, "qsv_h265": {"bit_depth": depth}}
    db = _settings_db(
        {"common": {}, "encoders": blocks},
        encoder=encoder,
        gpus=[(GpuVendor.NVENC, ["h265"], None)] if gpus is None else gpus,
    )
    db.rows["config"] = [Config(id=1, transcode_ten_bit=ten_bit)]
    return db


async def test_allow_claims_an_eight_bit_gpu_for_a_ten_bit_profile() -> None:
    db = _ten_bit_db(ten_bit=TenBitBehaviour.ALLOW_8BIT, encoder="nvenc_h265")
    assignment = await _settings_claim(db)
    assert assignment.action == "spawn"
    assert assignment.gpu is db.rows["gpus"][0]


async def test_require_with_only_eight_bit_gpus_queues_any_instead_of_cpu() -> None:
    db = _ten_bit_db()
    assignment = await _settings_claim(db)
    assert assignment.action == "queue"
    assert assignment.gpu is None
    assert assignment.encoder is not None and assignment.encoder.id == "any_h265"
    assert assignment.reason == (
        "Require 10-bit: no enabled device has verified 10-bit h265 for any_h265; re-probe or enable one in "
        "Settings > GPUs, or allow 8-bit"
    )
    assert db.rows["transcode_tasks"][0].gpu_id is None


async def test_pinned_require_with_no_ten_bit_device_queues_with_the_ten_bit_reason() -> None:
    db = _ten_bit_db(encoder="nvenc_h265")
    assignment = await _settings_claim(db)
    assert assignment.action == "queue"
    assert str(assignment.reason).startswith(
        "Require 10-bit: no enabled device has verified 10-bit h265 for nvenc_h265"
    )
    assert db.rows["transcode_tasks"][0].gpu_id is None


@pytest.mark.parametrize("kinds", [None, ["h264"]])
async def test_require_without_any_gpu_for_the_codec_falls_back_to_cpu(kinds: list[str] | None) -> None:
    gpus = [] if kinds is None else [(GpuVendor.NVENC, kinds, None)]
    db = _ten_bit_db(gpus=gpus)
    assignment = await _settings_claim(db)
    assert assignment.action == "spawn"
    assert assignment.gpu is None
    assert assignment.encoder is not None and assignment.encoder.id == "cpu_h265"


async def test_require_claims_the_ten_bit_device_over_an_eight_bit_one() -> None:
    db = _ten_bit_db(
        gpus=[
            (GpuVendor.NVENC, ["h265"], None),
            (GpuVendor.QSV, ["h265", "h265_10"], None),
        ]
    )
    assignment = await _settings_claim(db)
    assert assignment.action == "spawn"
    assert assignment.gpu is db.rows["gpus"][1]
    assert assignment.encoder is not None and assignment.encoder.id == "qsv_h265"


async def test_require_waits_for_the_busy_ten_bit_device() -> None:
    db = _ten_bit_db(
        gpus=[
            (GpuVendor.QSV, ["h265"], None),
            (GpuVendor.NVENC, ["h265", "h265_10"], "other-task"),
        ]
    )
    assignment = await _settings_claim(db)
    assert assignment.action == "queue"
    assert assignment.reason is None
    assert db.rows["transcode_tasks"][0].gpu_id is None


async def test_require_on_an_eight_bit_profile_changes_nothing() -> None:
    db = _ten_bit_db(depth=8)
    assignment = await _settings_claim(db)
    assert assignment.action == "spawn"
    assert assignment.gpu is db.rows["gpus"][0]


@pytest.mark.parametrize("encoder", ["any_h265", "nvenc_h265"])
async def test_unprobed_after_0093_queues_instead_of_cpu_fallback(encoder: str) -> None:
    db = _ten_bit_db(encoder=encoder)
    db.rows["gpus"][0].probed_at = None
    db.rows["gpus"][0].encoder_kinds = []
    disp = _settings_dispatcher(db)
    disp.pending_probe_gpu_ids.add("gpu_0")
    assignment = await _claim(db, disp)
    assert assignment.action == "queue"
    assert assignment.reason == "waiting for GPU probe"


async def test_require_waits_for_the_probe_of_a_device_that_may_have_ten_bit() -> None:
    db = _ten_bit_db(
        gpus=[
            (GpuVendor.NVENC, ["h265"], None),
            (GpuVendor.QSV, [], None),
        ]
    )
    db.rows["gpus"][1].probed_at = None
    disp = _settings_dispatcher(db)
    disp.pending_probe_gpu_ids.add("gpu_1")
    assignment = await _claim(db, disp)
    assert assignment.action == "queue"
    assert assignment.reason == "waiting for GPU probe"


@pytest.mark.parametrize(
    ("global_ten_bit", "profile_ten_bit", "action"),
    [
        (TenBitBehaviour.ALLOW_8BIT, TenBitBehaviour.REQUIRE_10BIT, "queue"),
        (TenBitBehaviour.REQUIRE_10BIT, TenBitBehaviour.ALLOW_8BIT, "spawn"),
    ],
)
async def test_profile_override_beats_global_in_the_claim(
    global_ten_bit: TenBitBehaviour, profile_ten_bit: TenBitBehaviour, action: str
) -> None:
    db = _ten_bit_db(ten_bit=global_ten_bit)
    db.rows["transcode_presets"][0].behaviours = {"ten_bit": profile_ten_bit.value}
    assignment = await _settings_claim(db)
    assert assignment.action == action


async def test_require_without_a_config_row_uses_the_allow_default() -> None:
    db = _ten_bit_db()
    db.rows["config"] = []
    assignment = await _settings_claim(db)
    assert assignment.action == "spawn"


@pytest.mark.parametrize(("store", "action"), [("fixture", "queue"), (None, "spawn")])
async def test_a_plain_profile_on_a_ten_bit_base_needs_the_schema_for_the_rule(store: Any, action: str) -> None:
    """A profile without settings is not held for the schema, so the rule applies only once one is loaded."""
    db = _settings_db(
        None,
        encoder="any_av1",
        gpus=[(GpuVendor.QSV, ["av1"], None)],
        preset_ref="AV1 QSV 2160p 4K",
        family_bases={},
    )
    db.rows["config"] = [Config(id=1, transcode_ten_bit=TenBitBehaviour.REQUIRE_10BIT)]
    assignment = await _settings_claim(db, store)
    assert assignment.action == action


async def test_spawn_pending_keeps_a_require_task_queued_and_logs_why(job_log: LineCapture) -> None:
    db = _ten_bit_db()
    subject = _busy_gpu_db()
    db.rows["jobs"], db.rows["tracks"] = subject.rows["jobs"], subject.rows["tracks"]
    docker = MagicMock()
    disp = _settings_dispatcher(db, docker=docker)
    assert await disp.spawn_pending(db) == 0
    docker.containers.run.assert_not_called()
    assert db.rows["transcode_tasks"][0].status == TranscodeTaskStatus.QUEUED
    (waiting,) = job_log.lines(event="transcode.waiting")
    assert str(waiting["fields"]["reason"]).startswith("Require 10-bit")
