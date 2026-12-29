"""Pure counting over the live-slot read."""

from __future__ import annotations

from collections import Counter

from arm_backend.live_slots import LiveSlot, claims_per_gpu, slots_per_pool, task_ids_per_gpu
from arm_common import TranscodePool


def _slot(task_id: str, pool: TranscodePool, gpu_id: str | None) -> LiveSlot:
    return LiveSlot(task_id=task_id, pool=pool, gpu_id=gpu_id)


def test_claims_per_gpu_skips_slots_without_a_device() -> None:
    slots = [
        _slot("a", TranscodePool.GPU, "g1"),
        _slot("b", TranscodePool.CPU, None),
        _slot("c", TranscodePool.GPU, "g1"),
    ]
    assert claims_per_gpu(slots) == Counter({"g1": 2})


def test_task_ids_per_gpu_groups_two_tasks_on_one_device() -> None:
    slots = [
        _slot("a", TranscodePool.GPU, "g1"),
        _slot("b", TranscodePool.GPU, "g1"),
        _slot("c", TranscodePool.GPU, "g2"),
    ]
    assert task_ids_per_gpu(slots) == {"g1": ["a", "b"], "g2": ["c"]}


def test_task_ids_per_gpu_skips_slots_without_a_device() -> None:
    assert task_ids_per_gpu([_slot("a", TranscodePool.CPU, None)]) == {}


def test_slots_per_pool_counts_each_pool() -> None:
    slots = [
        _slot("a", TranscodePool.GPU, "g1"),
        _slot("b", TranscodePool.CPU, None),
        _slot("c", TranscodePool.CPU, None),
    ]
    assert slots_per_pool(slots) == Counter({TranscodePool.GPU: 1, TranscodePool.CPU: 2})
