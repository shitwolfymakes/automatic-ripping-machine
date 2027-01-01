"""Unit tests for the fire-and-forget task helper."""

import asyncio
import logging

import pytest

from arm_ripper.background_tasks import spawn_tracked


async def test_task_is_tracked_while_running_and_coroutine_runs():
    """Pin that the task sits in the set while it runs and the coroutine actually executes."""
    release = asyncio.Event()
    ran: list[str] = []

    async def _work() -> None:
        ran.append("started")
        await release.wait()
        ran.append("finished")

    tasks: set[asyncio.Task[None]] = set()
    spawn_tracked(_work(), tasks)
    await asyncio.sleep(0)
    assert len(tasks) == 1
    assert ran == ["started"]
    release.set()
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    assert ran == ["started", "finished"]


async def test_set_drops_the_task_after_a_normal_finish():
    """Pin that a finished task is discarded from the set."""

    async def _work() -> None:
        return None

    tasks: set[asyncio.Task[None]] = set()
    spawn_tracked(_work(), tasks)
    (task,) = tasks
    await task
    await asyncio.sleep(0)
    assert not tasks


async def test_set_drops_the_task_after_the_coroutine_raises(caplog: pytest.LogCaptureFixture):
    """A task whose coroutine raised is still discarded from the set, and the failure is logged under its name:
    nobody awaits it."""

    async def _boom() -> None:
        raise RuntimeError("boom")

    tasks: set[asyncio.Task[None]] = set()
    with caplog.at_level(logging.ERROR, logger="arm_ripper.background_tasks"):
        spawn_tracked(_boom(), tasks)
        (task,) = tasks
        await asyncio.wait([task])
        await asyncio.sleep(0)
    assert not tasks
    assert isinstance(task.exception(), RuntimeError)
    [record] = caplog.records
    assert record.getMessage().endswith("_boom failed") and "boom" in caplog.text


async def test_a_failure_is_logged_under_the_name_the_caller_gave(caplog: pytest.LogCaptureFixture):
    async def _boom() -> None:
        raise RuntimeError("no such job")

    tasks: set[asyncio.Task[None]] = set()
    with caplog.at_level(logging.ERROR, logger="arm_ripper.background_tasks"):
        spawn_tracked(_boom(), tasks, what="titles.retry job_id=job_1")
        await asyncio.wait(tasks)
        await asyncio.sleep(0)
    assert [r.getMessage() for r in caplog.records] == ["titles.retry job_id=job_1 failed"]


async def test_a_cancelled_task_logs_nothing(caplog: pytest.LogCaptureFixture):
    async def _wait() -> None:
        await asyncio.Event().wait()

    tasks: set[asyncio.Task[None]] = set()
    with caplog.at_level(logging.ERROR, logger="arm_ripper.background_tasks"):
        spawn_tracked(_wait(), tasks)
        (task,) = tasks
        task.cancel()
        await asyncio.wait([task])
        await asyncio.sleep(0)
    assert not tasks and caplog.records == []
