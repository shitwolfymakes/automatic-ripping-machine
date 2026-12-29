"""Counting over the live transcode slots.

`transcode_queue.live_slots` is the one database read; these pure functions
turn its result into the per-device and per-pool counts the dispatcher, the
probe runner and the routers decide with, so none of them runs its own count
query.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass

from arm_common import TranscodePool


@dataclass(frozen=True)
class LiveSlot:
    """A spawned, unfinished task: the pool it counts against and the device it holds (None off the GPU pool)."""

    task_id: str
    pool: TranscodePool
    gpu_id: str | None


def claims_per_gpu(slots: Iterable[LiveSlot]) -> Counter[str]:
    """How many live tasks hold each device."""
    return Counter(s.gpu_id for s in slots if s.gpu_id is not None)


def task_ids_per_gpu(slots: Iterable[LiveSlot]) -> dict[str, list[str]]:
    """The live task ids holding each device."""
    grouped: dict[str, list[str]] = {}
    for s in slots:
        if s.gpu_id is not None:
            grouped.setdefault(s.gpu_id, []).append(s.task_id)
    return grouped


def slots_per_pool(slots: Iterable[LiveSlot]) -> Counter[TranscodePool]:
    """How many live tasks each pool holds."""
    return Counter(s.pool for s in slots)
