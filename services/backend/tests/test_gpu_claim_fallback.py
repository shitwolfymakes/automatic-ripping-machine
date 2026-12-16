"""Why an `any_*` preset falls back to the CPU, and the claim outcome recorded on a spawning task."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest

from arm_backend.gpu_claim import GpuAssignment, cpu_fallback_reason, record_assignment
from arm_common import ContainerFormat, Gpu, GpuVendor, TranscodePreset, TranscodeTask, TranscodeTaskStatus
from arm_common.encoders import get_encoder
from arm_common.enums import TranscodeTool
from arm_common.schemas import SettingIssue

_PROBED = datetime(2026, 12, 1, tzinfo=UTC)


def _gpu(
    vendor: GpuVendor,
    *,
    enabled: bool = True,
    probed: bool = True,
    codecs: tuple[str, ...] = ("h265",),
    path: str = "nvidia://0",
) -> Gpu:
    return Gpu(
        id=f"gpu_{path}",
        vendor=vendor,
        device_path=path,
        enabled=enabled,
        probed_at=_PROBED if probed else None,
        encoder_kinds=list(codecs),
        max_concurrent_tasks=1,
    )


def _preset(**kw: Any) -> TranscodePreset:
    base: dict[str, Any] = {
        "id": "tpr_1",
        "name": "Plex",
        "tool": TranscodeTool.HANDBRAKE,
        "container": ContainerFormat.MKV,
        "encoder": "any_h265",
        "preset_ref": "H.265 MKV 1080p30",
        "handbrake_settings": None,
    }
    return TranscodePreset(**{**base, **kw})


def _issue(message: str) -> SettingIssue:
    return SettingIssue(key="VideoPreset", code="not_in_list", message=message)


_SETTINGS = {"common": {}, "encoders": {"x265": {"VideoPreset": "slow"}}}


@pytest.mark.parametrize(
    ("gpus", "preset", "invalid", "expected"),
    [
        ([], _preset(), {}, "no GPU is enabled"),
        ([_gpu(GpuVendor.NVENC, enabled=False)], _preset(), {}, "no GPU is enabled"),
        ([_gpu(GpuVendor.NVENC, codecs=("h264",))], _preset(), {}, "no enabled GPU has verified h265"),
        (
            [_gpu(GpuVendor.NVENC, probed=False)],
            _preset(),
            {},
            "no enabled GPU has verified h265 (never probed: nvidia://0)",
        ),
        (
            [_gpu(GpuVendor.VAAPI, path="/dev/dri/renderD128")],
            _preset(container=ContainerFormat.WEBM),
            {},
            "no GPU that verified h265 can write webm",
        ),
        (
            [_gpu(GpuVendor.VAAPI, path="/dev/dri/renderD128")],
            _preset(handbrake_settings=_SETTINGS),
            {},
            "the profile's HandBrake settings cannot run on AMD VAAPI (ffmpeg engine)",
        ),
        (
            [_gpu(GpuVendor.NVENC), _gpu(GpuVendor.QSV, path="/dev/dri/renderD129")],
            _preset(handbrake_settings=_SETTINGS),
            {"nvenc_h265": [_issue("bad nv")], "qsv_h265": [_issue("bad qsv")]},
            "the profile's settings are invalid for nvenc_h265: bad nv; qsv_h265: bad qsv",
        ),
        ([_gpu(GpuVendor.NVENC)], _preset(), {}, "no GPU could run this profile"),
    ],
)
def test_cpu_fallback_reason_names_the_rule_that_left_no_device(
    gpus: list[Gpu], preset: TranscodePreset, invalid: dict[str, list[SettingIssue]], expected: str
) -> None:
    assert cpu_fallback_reason(gpus, "h265", preset, invalid) == expected


def test_cpu_fallback_reason_only_names_families_of_devices_still_in_play() -> None:
    gpus = [_gpu(GpuVendor.NVENC)]
    invalid = {"nvenc_h265": [_issue("bad nv")], "x265": [_issue("bad cpu")]}
    reason = cpu_fallback_reason(gpus, "h265", _preset(handbrake_settings=_SETTINGS), invalid)
    assert reason == "the profile's settings are invalid for nvenc_h265: bad nv"


def _task() -> TranscodeTask:
    return TranscodeTask(
        id="txt_1",
        session_application_id="sap_1",
        source_track_id="trk_1",
        status=TranscodeTaskStatus.QUEUED,
        attempts=0,
        progress_pct=0,
        cpu_fallback_reason="from an earlier attempt",
        encoder_device="nvidia://9",
    )


def test_record_a_gpu_spawn() -> None:
    task = _task()
    gpu = _gpu(GpuVendor.NVENC)
    record_assignment(task, _preset(), GpuAssignment(gpu=gpu, encoder=get_encoder("nvenc_h265"), action="spawn"))
    assert (task.encoder, task.encoder_device, task.cpu_fallback_reason) == ("nvenc_h265", "nvidia://0", None)


def test_record_a_cpu_fallback() -> None:
    task = _task()
    assignment = GpuAssignment(
        gpu=None, encoder=get_encoder("cpu_h265"), action="spawn", fallback_reason="no GPU is enabled"
    )
    record_assignment(task, _preset(), assignment)
    assert (task.encoder, task.encoder_device, task.cpu_fallback_reason) == ("cpu_h265", None, "no GPU is enabled")


def test_record_the_presets_own_encoder() -> None:
    task = _task()
    record_assignment(task, _preset(encoder="preset"), GpuAssignment(gpu=None, encoder=None, action="spawn"))
    assert (task.encoder, task.encoder_device, task.cpu_fallback_reason) == ("preset", None, None)


def test_record_no_encoder_for_abcde() -> None:
    task = _task()
    preset = _preset(tool=TranscodeTool.ABCDE, encoder="preset", preset_ref=None)
    record_assignment(task, preset, GpuAssignment(gpu=None, encoder=None, action="spawn"))
    assert task.encoder is None
