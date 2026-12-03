"""HeartbeatPump reports the whole ProgressState on both surfaces."""

from __future__ import annotations

import asyncio
from typing import Any

import httpx
import pytest

import arm_transcode.heartbeat as hb
from arm_transcode.heartbeat import HeartbeatPump, ProgressState


class _FakeApi:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def heartbeat(self, task_id: str, **kwargs: Any) -> None:
        self.calls.append({"task_id": task_id, **kwargs})


class _FakeWs:
    def __init__(self) -> None:
        self.published: list[dict[str, Any]] = []

    async def publish(self, *, topic: str, event_type: str, payload: dict[str, Any]) -> None:
        self.published.append({"topic": topic, "event_type": event_type, "payload": payload})


@pytest.mark.asyncio
async def test_pump_sends_eta_pass_and_frame_rates_over_rest_and_ws(monkeypatch) -> None:
    monkeypatch.setattr(hb, "REST_HEARTBEAT_INTERVAL_SECONDS", 0.01)
    monkeypatch.setattr(hb, "WS_PUBLISH_INTERVAL_SECONDS", 0.01)
    api, ws = _FakeApi(), _FakeWs()
    state = ProgressState(pct=42, eta_seconds=600, current_pass="1/2", fps=45.67, avg_fps=23.45)

    async with HeartbeatPump(api=api, ws=ws, task_id="txt_1", state=state, claim_lost=asyncio.Event()):  # type: ignore[arg-type]
        for _ in range(100):
            if api.calls and ws.published:
                break
            await asyncio.sleep(0.01)

    assert api.calls[0] == {
        "task_id": "txt_1",
        "progress_pct": 42,
        "current_pass": "1/2",
        "eta_seconds": 600,
        "fps": 45.67,
        "avg_fps": 23.45,
    }
    assert ws.published[0]["topic"] == "transcode.progress.txt_1"
    assert ws.published[0]["payload"] == {
        "task_id": "txt_1",
        "progress_pct": 42,
        "eta_seconds": 600,
        "current_pass": "1/2",
        "fps": 45.67,
        "avg_fps": 23.45,
    }


class _FlakyApi:
    """Fails the heartbeats whose index is in *failing* with *error*, records every attempt."""

    def __init__(self, failing: set[int], error: Exception | None = None) -> None:
        self._failing = failing
        self._error = error or httpx.ConnectError("backend unreachable")
        self.attempts = 0

    async def heartbeat(self, task_id: str, **kwargs: Any) -> None:
        self.attempts += 1
        if self.attempts - 1 in self._failing:
            raise self._error


def _status_error(status: int) -> httpx.HTTPStatusError:
    request = httpx.Request("PATCH", "http://backend/api/v1/transcoder/tasks/txt_1/heartbeat")
    return httpx.HTTPStatusError(f"{status}", request=request, response=httpx.Response(status, request=request))


async def _waits_of_rest_loop(api: _FlakyApi, beats: int) -> list[float]:
    """Run the REST loop for *beats* heartbeats on fake time; return each wait it asked for."""
    pump = HeartbeatPump(api=api, ws=_FakeWs(), task_id="txt_1", state=ProgressState(), claim_lost=asyncio.Event())  # type: ignore[arg-type]
    waits: list[float] = []

    async def _stopped_within(seconds: float) -> bool:
        waits.append(seconds)
        return len(waits) > beats

    pump._stopped_within = _stopped_within  # type: ignore[method-assign]
    await pump._rest_loop()
    return waits


@pytest.mark.asyncio
async def test_rest_loop_retries_a_failed_heartbeat_after_the_short_interval() -> None:
    api = _FlakyApi(failing={0, 1})
    waits = await _waits_of_rest_loop(api, beats=4)
    assert api.attempts == 4
    assert waits == [
        hb.REST_HEARTBEAT_INTERVAL_SECONDS,
        hb.REST_HEARTBEAT_RETRY_SECONDS,
        hb.REST_HEARTBEAT_RETRY_SECONDS,
        hb.REST_HEARTBEAT_INTERVAL_SECONDS,
        hb.REST_HEARTBEAT_INTERVAL_SECONDS,
    ]


@pytest.mark.asyncio
async def test_rest_loop_retries_a_5xx_reply_after_the_short_interval() -> None:
    waits = await _waits_of_rest_loop(_FlakyApi(failing={0}, error=_status_error(503)), beats=2)
    assert waits == [
        hb.REST_HEARTBEAT_INTERVAL_SECONDS,
        hb.REST_HEARTBEAT_RETRY_SECONDS,
        hb.REST_HEARTBEAT_INTERVAL_SECONDS,
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [400, 422])
async def test_rest_loop_keeps_the_full_interval_after_other_4xx_replies(status: int) -> None:
    waits = await _waits_of_rest_loop(_FlakyApi(failing={0, 1}, error=_status_error(status)), beats=2)
    assert waits == [hb.REST_HEARTBEAT_INTERVAL_SECONDS] * 3


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [403, 404, 409])
async def test_a_refusal_saying_the_claim_is_gone_stops_the_pump_and_signals_claim_lost(
    status: int, caplog: pytest.LogCaptureFixture
) -> None:
    api = _FlakyApi(failing={0}, error=_status_error(status))
    claim_lost = asyncio.Event()
    pump = HeartbeatPump(api=api, ws=_FakeWs(), task_id="txt_1", state=ProgressState(), claim_lost=claim_lost)  # type: ignore[arg-type]
    waits: list[float] = []

    async def _stopped_within(seconds: float) -> bool:
        waits.append(seconds)
        return pump._stop.is_set() or len(waits) > 3

    pump._stopped_within = _stopped_within  # type: ignore[method-assign]
    with caplog.at_level("WARNING", logger="arm_transcode.heartbeat"):
        await pump._rest_loop()

    assert api.attempts == 1
    assert claim_lost.is_set()
    assert pump._stop.is_set()
    assert len(waits) == 2
    (record,) = caplog.records
    assert f"HTTP {status}" in record.getMessage()
    assert "stopping the encode" in record.getMessage()


@pytest.mark.asyncio
@pytest.mark.parametrize("error", [_status_error(400), _status_error(503), httpx.ConnectError("down")])
async def test_other_heartbeat_failures_leave_the_claim_alone(error: Exception) -> None:
    claim_lost = asyncio.Event()
    pump = HeartbeatPump(  # type: ignore[arg-type]
        api=_FlakyApi(failing={0}, error=error),
        ws=_FakeWs(),
        task_id="txt_1",
        state=ProgressState(),
        claim_lost=claim_lost,
    )
    await pump._send_rest_heartbeat()
    assert not claim_lost.is_set()
    assert not pump._stop.is_set()


def test_retry_interval_is_five_seconds() -> None:
    assert hb.REST_HEARTBEAT_RETRY_SECONDS == 5.0


@pytest.mark.asyncio
async def test_stopped_within_reports_a_stop_before_the_timeout() -> None:
    pump = HeartbeatPump(
        api=_FakeApi(), ws=_FakeWs(), task_id="txt_1", state=ProgressState(), claim_lost=asyncio.Event()
    )  # type: ignore[arg-type]
    assert await pump._stopped_within(0) is False
    pump._stop.set()
    assert await pump._stopped_within(30) is True


@pytest.mark.asyncio
async def test_ws_loop_publishes_only_when_the_percentage_changes() -> None:
    ws = _FakeWs()
    state = ProgressState(pct=10)
    pump = HeartbeatPump(api=_FakeApi(), ws=ws, task_id="txt_1", state=state, claim_lost=asyncio.Event())  # type: ignore[arg-type]
    ticks = 0

    async def _stopped_within(seconds: float) -> bool:
        nonlocal ticks
        ticks += 1
        if ticks == 3:
            state.pct = 20
        return ticks > 4

    pump._stopped_within = _stopped_within  # type: ignore[method-assign]
    await pump._ws_loop()
    assert [p["payload"]["progress_pct"] for p in ws.published] == [10, 20]
