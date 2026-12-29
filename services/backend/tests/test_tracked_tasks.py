"""TrackedTasks: the set of background tasks a runner owns."""

from __future__ import annotations

import asyncio

from arm_backend.tracked_tasks import TrackedTasks


async def test_spawn_tracks_then_discards_on_done() -> None:
    tracked = TrackedTasks()
    gate = asyncio.Event()

    async def work() -> None:
        await gate.wait()

    task = tracked.spawn(work())
    assert tracked.pending() == [task]
    assert len(tracked) == 1

    gate.set()
    await task
    await asyncio.sleep(0)
    assert tracked.pending() == []
    assert len(tracked) == 0


async def test_on_done_runs_with_the_finished_task() -> None:
    tracked = TrackedTasks()
    seen: list[asyncio.Task[None]] = []

    async def work() -> None:
        return None

    task = tracked.spawn(work(), on_done=seen.append)
    await task
    await asyncio.sleep(0)
    assert seen == [task]
    assert len(tracked) == 0


async def test_on_done_runs_for_a_task_cancelled_before_its_first_step() -> None:
    tracked = TrackedTasks()
    seen: list[asyncio.Task[None]] = []

    async def work() -> None:
        raise AssertionError("never started")

    task = tracked.spawn(work(), on_done=seen.append)
    await tracked.cancel_all()
    assert task.cancelled()
    assert seen == [task]
    assert len(tracked) == 0


async def test_cancel_all_cancels_a_blocked_task_and_returns() -> None:
    tracked = TrackedTasks()
    started = asyncio.Event()

    async def blocked() -> None:
        started.set()
        await asyncio.Event().wait()

    task = tracked.spawn(blocked())
    await started.wait()
    await tracked.cancel_all()
    assert task.cancelled()


async def test_cancel_all_gives_up_after_the_grace_period() -> None:
    tracked = TrackedTasks()
    started = asyncio.Event()
    release = asyncio.Event()

    async def stubborn() -> None:
        started.set()
        while not release.is_set():
            try:
                await release.wait()
            except asyncio.CancelledError:
                await asyncio.sleep(0.2)

    task = tracked.spawn(stubborn())
    await started.wait()
    await tracked.cancel_all(grace_s=0.01)
    assert not task.done()
    release.set()
    await task


async def test_cancel_all_on_an_empty_set_returns() -> None:
    await TrackedTasks().cancel_all()
