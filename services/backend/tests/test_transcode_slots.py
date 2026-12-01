"""The transcode limits read and the per-pool slot budget."""

from __future__ import annotations

import pytest

from arm_backend.constants import CONFIG_SINGLETON_ID
from arm_backend.gpu_claim import GpuAssignment
from arm_backend.transcode_queue import PoolLimits, pool_limits
from arm_backend.transcode_slots import SlotBudget, pool_before_claim, task_pool
from arm_common import Config, Gpu, GpuVendor, TranscodePool, TranscodePreset
from arm_common.encoders import get_encoder
from arm_common.enums import ContainerFormat, MediaType, TranscodeTool
from tests._fakes import FakeSession

GPU, CPU, AUDIO = TranscodePool.GPU, TranscodePool.CPU, TranscodePool.AUDIO


async def test_pool_limits_reads_config_and_env_seed() -> None:
    db = FakeSession()
    db.rows["config"] = [
        Config(
            id=CONFIG_SINGLETON_ID,
            max_parallel_transcodes=3,
            max_parallel_cpu_transcodes=2,
            max_parallel_audio_transcodes=4,
        )
    ]
    assert await pool_limits(db, default_total=9) == PoolLimits(total=3, cpu=2, audio=4)  # type: ignore[arg-type]

    db.rows["config"][0].max_parallel_transcodes = None
    assert (await pool_limits(db, default_total=9)).total == 9  # type: ignore[arg-type]


async def test_pool_limits_without_a_config_row_uses_the_defaults() -> None:
    from arm_backend.config import settings

    limits = await pool_limits(FakeSession())  # type: ignore[arg-type]
    assert limits == PoolLimits(total=settings.MAX_PARALLEL_TRANSCODES, cpu=1, audio=8)


def _budget(total: int, *, cpu: int = 1, audio: int = 8, live: dict[TranscodePool, int] | None = None) -> SlotBudget:
    return SlotBudget(PoolLimits(total=total, cpu=cpu, audio=audio), live or {})


def test_ceiling_caps_every_pool() -> None:
    assert _budget(1, live={CPU: 1}).can_admit(AUDIO) is False


def test_has_room_is_the_ceiling_alone() -> None:
    assert _budget(2, cpu=1, live={CPU: 1}).has_room() is True  # CPU pool full, ceiling not
    assert _budget(2, live={CPU: 1, GPU: 1}).has_room() is False


def test_cpu_pool_full_still_admits_gpu() -> None:
    assert _budget(4, cpu=1, live={CPU: 1}).can_admit(GPU) is True


def test_audio_pool_independent_of_cpu() -> None:
    assert _budget(4, cpu=1, audio=3, live={CPU: 1}).can_admit(AUDIO) is True


def test_take_counts_toward_pool_and_ceiling() -> None:
    budget = _budget(2, cpu=1, audio=3)
    budget.take(CPU)
    assert budget.can_admit(CPU) is False
    assert budget.can_admit(AUDIO) is True
    budget.take(GPU)
    assert [budget.can_admit(p) for p in TranscodePool] == [False, False, False]


@pytest.mark.parametrize("pool", list(TranscodePool))
def test_lowered_ceiling_below_live_admits_nothing(pool: TranscodePool) -> None:
    assert _budget(1, live={GPU: 2}).can_admit(pool) is False


def test_pool_over_a_lowered_limit_admits_nothing_new() -> None:
    assert _budget(8, audio=1, live={AUDIO: 2}).can_admit(AUDIO) is False


def _preset(tool: TranscodeTool, encoder: str = "preset") -> TranscodePreset:
    return TranscodePreset(
        id="tpr_x",
        name="x",
        media_type=MediaType.MOVIE,
        is_builtin=False,
        tool=tool,
        preset_ref="x",
        container=ContainerFormat.MKV,
        encoder=encoder,
    )


def test_task_pool_audio_for_abcde() -> None:
    assert task_pool(_preset(TranscodeTool.ABCDE), GpuAssignment(None, None, "spawn")) is AUDIO


def test_task_pool_gpu_with_device() -> None:
    gpu = Gpu(id="g", vendor=GpuVendor.NVENC, device_path="nvidia://0")
    assignment = GpuAssignment(gpu, get_encoder("nvenc_h265"), "spawn")
    assert task_pool(_preset(TranscodeTool.HANDBRAKE, "any_h265"), assignment) is GPU


def test_task_pool_cpu_for_any_fallback() -> None:
    assignment = GpuAssignment(None, get_encoder("cpu_h265"), "spawn")
    assert task_pool(_preset(TranscodeTool.HANDBRAKE, "any_h265"), assignment) is CPU


def test_task_pool_cpu_without_a_preset() -> None:
    assert task_pool(None, GpuAssignment(None, None, "spawn")) is CPU


@pytest.mark.parametrize(
    ("preset", "pool"),
    [
        (None, CPU),
        (_preset(TranscodeTool.HANDBRAKE), CPU),
        (_preset(TranscodeTool.HANDBRAKE, "cpu_h265"), CPU),
        (_preset(TranscodeTool.ABCDE), AUDIO),
        (_preset(TranscodeTool.HANDBRAKE, "any_h265"), None),
        (_preset(TranscodeTool.HANDBRAKE, "nvenc_h265"), None),
        (_preset(TranscodeTool.HANDBRAKE, "no_such_encoder"), None),
    ],
)
def test_pool_before_claim(preset: TranscodePreset | None, pool: TranscodePool | None) -> None:
    assert pool_before_claim(preset) is pool
