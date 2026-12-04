"""Stopping an encoder process on request: terminate, then kill, always reaped."""

from __future__ import annotations

import asyncio
import signal

import pytest

import arm_transcode.stop as stop_mod
from arm_transcode.stop import EncodeStopped, StopRequest, run_until_stopped


class _FakeProcess:
    """A child that exits on SIGTERM (unless told to ignore it) and always on SIGKILL."""

    def __init__(self, *, ignores_term: bool = False, returncode: int | None = None) -> None:
        self.returncode = returncode
        self.signals: list[int] = []
        self.waited = False
        self._ignores_term = ignores_term
        self._exited = asyncio.Event()
        if returncode is not None:
            self._exited.set()

    def terminate(self) -> None:
        self.signals.append(signal.SIGTERM)
        if not self._ignores_term:
            self._exit(-signal.SIGTERM)

    def kill(self) -> None:
        self.signals.append(signal.SIGKILL)
        self._exit(-signal.SIGKILL)

    def _exit(self, rc: int) -> None:
        self.returncode = rc
        self._exited.set()

    async def wait(self) -> int:
        await self._exited.wait()
        self.waited = True
        assert self.returncode is not None
        return self.returncode


async def _forever() -> int:
    await asyncio.Event().wait()
    return 0  # pragma: no cover - never reached


@pytest.mark.asyncio
async def test_a_stop_terminates_a_quiet_process_reaps_it_and_raises() -> None:
    proc, stop = _FakeProcess(), asyncio.Event()
    asyncio.get_running_loop().call_later(0.01, stop.set)

    with pytest.raises(EncodeStopped):
        await asyncio.wait_for(run_until_stopped(proc, _forever(), stop), timeout=1.0)  # type: ignore[arg-type]

    assert proc.signals == [signal.SIGTERM]
    assert proc.waited


@pytest.mark.asyncio
async def test_a_process_ignoring_sigterm_is_killed_after_the_grace_period(monkeypatch) -> None:
    monkeypatch.setattr(stop_mod, "STOP_GRACE_SECONDS", 0.01)
    proc, stop = _FakeProcess(ignores_term=True), asyncio.Event()
    stop.set()

    with pytest.raises(EncodeStopped):
        await asyncio.wait_for(run_until_stopped(proc, _forever(), stop), timeout=1.0)  # type: ignore[arg-type]

    assert proc.signals == [signal.SIGTERM, signal.SIGKILL]
    assert proc.waited


@pytest.mark.asyncio
async def test_an_error_out_of_the_work_stops_the_process_and_propagates() -> None:
    proc = _FakeProcess()

    async def _broken() -> int:
        raise ValueError("progress callback broke")

    with pytest.raises(ValueError, match="progress callback broke"):
        await run_until_stopped(proc, _broken(), asyncio.Event())  # type: ignore[arg-type]

    assert proc.signals == [signal.SIGTERM]
    assert proc.waited


@pytest.mark.asyncio
async def test_work_that_finishes_returns_its_result_and_leaves_the_process_alone() -> None:
    proc = _FakeProcess(returncode=0)

    async def _done() -> int:
        return 7

    assert await run_until_stopped(proc, _done(), asyncio.Event()) == 7  # type: ignore[arg-type]
    assert proc.signals == []


@pytest.mark.asyncio
async def test_an_exited_process_is_not_signalled() -> None:
    proc, stop = _FakeProcess(returncode=0), asyncio.Event()
    stop.set()

    with pytest.raises(EncodeStopped):
        await run_until_stopped(proc, _forever(), stop)  # type: ignore[arg-type]

    assert proc.signals == []


@pytest.mark.asyncio
async def test_cancelling_the_caller_stops_the_process() -> None:
    proc = _FakeProcess()
    task = asyncio.create_task(run_until_stopped(proc, _forever(), asyncio.Event()))  # type: ignore[arg-type]
    await asyncio.sleep(0.01)
    task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await task

    assert proc.signals == [signal.SIGTERM]
    assert proc.waited


def test_stop_request_records_a_lost_claim() -> None:
    request = StopRequest()
    assert not request.event.is_set()
    request.cancel()
    assert request.event.is_set()
    assert not request.claim_lost
    request.lose_claim()
    assert request.claim_lost
