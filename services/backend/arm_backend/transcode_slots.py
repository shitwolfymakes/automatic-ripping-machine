"""Which pool a transcode task runs in, and whether that pool has room.

Each spawned task holds one slot in its pool (GPU, CPU or audio) until it
finishes, and every slot counts toward the overall ceiling. The CPU and audio
pools have limits of their own; the GPU pool is limited only by each device's
`max_concurrent_tasks`, which the GPU pick checks.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping

from arm_backend.gpu_claim import GpuAssignment, assignment_before_device_lookup
from arm_backend.transcode_queue import PoolLimits
from arm_common import TranscodePool, TranscodePreset
from arm_common.enums import TranscodeTool


class SlotBudget:
    """The room left this pass: the live slots per pool plus the ones the pass has taken."""

    def __init__(self, limits: PoolLimits, live: Mapping[TranscodePool, int]) -> None:
        self._limits = limits
        self._used: Counter[TranscodePool] = Counter(live)

    def _pool_limit(self, pool: TranscodePool) -> int | None:
        return {TranscodePool.CPU: self._limits.cpu, TranscodePool.AUDIO: self._limits.audio}.get(pool)

    def has_room(self) -> bool:
        """Under the overall ceiling, whatever the pool."""
        return self._used.total() < self._limits.total

    def can_admit(self, pool: TranscodePool) -> bool:
        """Room in `pool` and under the ceiling. A limit lowered below what is live admits nothing."""
        if not self.has_room():
            return False
        limit = self._pool_limit(pool)
        return limit is None or self._used[pool] < limit

    def take(self, pool: TranscodePool) -> None:
        self._used[pool] += 1

    def give_back(self, pool: TranscodePool) -> None:
        """A slot taken this pass whose container never started."""
        self._used[pool] -= 1


def task_pool(preset: TranscodePreset | None, assignment: GpuAssignment) -> TranscodePool:
    """AUDIO for an abcde preset, GPU when a device was claimed, else CPU (a `cpu_*` or `preset` encoder,
    no preset, or an `any_*` task that fell back)."""
    if preset is not None and preset.tool == TranscodeTool.ABCDE:
        return TranscodePool.AUDIO
    if assignment.gpu is not None:
        return TranscodePool.GPU
    return TranscodePool.CPU


def pool_before_claim(preset: TranscodePreset | None) -> TranscodePool | None:
    """The pool a task will run in when that is known without a device lookup: audio for an abcde
    preset, CPU for a `cpu_*` or `preset` encoder or no preset. None when a device lookup decides it
    (an `any_*` or vendor encoder) or when the claim will fail the task."""
    decided = assignment_before_device_lookup(preset)
    if not isinstance(decided, GpuAssignment) or decided.action != "spawn":
        return None
    return task_pool(preset, decided)
