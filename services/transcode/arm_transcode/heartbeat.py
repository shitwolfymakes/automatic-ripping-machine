"""Heartbeat loop — REST every 30 s (5 s when the Backend did not answer), WS every ~1 s.

The REST heartbeat is the durable surface the Backend's stale-claim
sweep reads (`claim_heartbeat_at < now() - 90s` triggers reset). A
refusal saying the claim is gone (see `CLAIM_GONE_STATUSES`) stops both
loops and records the lost claim on the `StopRequest`, which stops the
encoder. The WS
publish is fire-and-forget telemetry the UI consumes for live progress
bars; the hub already throttles `transcode.progress.*` at 1 Hz so a
publisher tick rate slightly above 1 Hz is harmless.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass

import httpx

from arm_transcode.api_client import BackendClient
from arm_transcode.stop import StopRequest
from arm_transcode.ws_client import WSClient

logger = logging.getLogger("arm_transcode.heartbeat")

REST_HEARTBEAT_INTERVAL_SECONDS = 30.0
# A REST heartbeat the Backend did not answer (transport error, timeout or
# 5xx) is retried this soon, so a brief Backend stall does not leave the
# claim unrefreshed until the stale-claim sweep fires. A 4xx reply keeps the
# full interval: the Backend is up, so retrying sooner cannot help.
REST_HEARTBEAT_RETRY_SECONDS = 5.0
# Heartbeat refusals that mean the Backend has moved the task on: 403 this
# container no longer owns the claim, 404 the task is gone, 409 it is no
# longer in progress. Encoding further only holds a slot for a result the
# Backend will refuse.
CLAIM_GONE_STATUSES = frozenset({403, 404, 409})
WS_PUBLISH_INTERVAL_SECONDS = 1.0


def _delay_after_failure(exc: Exception) -> float:
    """Return the wait before retrying a heartbeat that failed with *exc*."""
    if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code < 500:
        return REST_HEARTBEAT_INTERVAL_SECONDS
    return REST_HEARTBEAT_RETRY_SECONDS


@dataclass
class ProgressState:
    pct: int = 0
    eta_seconds: int | None = None
    current_pass: str | None = None
    fps: float | None = None
    avg_fps: float | None = None


class HeartbeatPump:
    """Background task that periodically reports `state.pct` to Backend."""

    def __init__(
        self,
        *,
        api: BackendClient,
        ws: WSClient,
        task_id: str,
        state: ProgressState,
        stop: StopRequest,
    ) -> None:
        self._api = api
        self._ws = ws
        self._task_id = task_id
        self._state = state
        self._stop_request = stop
        self._stop = asyncio.Event()
        self._rest_task: asyncio.Task[None] | None = None
        self._ws_task: asyncio.Task[None] | None = None

    async def __aenter__(self) -> "HeartbeatPump":
        self._rest_task = asyncio.create_task(self._rest_loop(), name="hb-rest")
        self._ws_task = asyncio.create_task(self._ws_loop(), name="hb-ws")
        return self

    async def __aexit__(self, *exc: object) -> None:
        self._stop.set()
        for t in (self._rest_task, self._ws_task):
            if t is None:
                continue
            try:
                await asyncio.wait_for(t, timeout=2.0)
            except asyncio.TimeoutError:
                t.cancel()

    async def _stopped_within(self, seconds: float) -> bool:
        """Wait up to *seconds* for stop; return whether it was requested."""
        try:
            await asyncio.wait_for(self._stop.wait(), timeout=seconds)
        except asyncio.TimeoutError:
            return False
        return True

    async def _rest_loop(self) -> None:
        delay = REST_HEARTBEAT_INTERVAL_SECONDS
        while not await self._stopped_within(delay):
            delay = await self._send_rest_heartbeat()

    async def _send_rest_heartbeat(self) -> float:
        """Report the progress state over REST; return the wait before the next heartbeat."""
        try:
            await self._api.heartbeat(
                self._task_id,
                progress_pct=self._state.pct,
                current_pass=self._state.current_pass,
                eta_seconds=self._state.eta_seconds,
                fps=self._state.fps,
                avg_fps=self._state.avg_fps,
            )
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code not in CLAIM_GONE_STATUSES:
                return self._retry_after(exc)
            logger.warning(
                "backend refused the heartbeat with HTTP %d: the task has moved on; stopping the encode",
                exc.response.status_code,
            )
            self._stop_request.lose_claim()
            self._stop.set()
        except Exception as exc:  # noqa: BLE001
            return self._retry_after(exc)
        return REST_HEARTBEAT_INTERVAL_SECONDS

    @staticmethod
    def _retry_after(exc: Exception) -> float:
        """Log a heartbeat that failed with *exc* and return the wait before retrying it."""
        delay = _delay_after_failure(exc)
        logger.warning("heartbeat REST failed (retrying in %.0f s): %s", delay, exc)
        return delay

    async def _ws_loop(self) -> None:
        last_pct = -1
        while not await self._stopped_within(WS_PUBLISH_INTERVAL_SECONDS):
            if self._state.pct == last_pct:
                continue
            last_pct = self._state.pct
            await self._ws.publish(
                topic=f"transcode.progress.{self._task_id}",
                event_type="transcode.progress",
                payload={
                    "task_id": self._task_id,
                    "progress_pct": self._state.pct,
                    "eta_seconds": self._state.eta_seconds,
                    "current_pass": self._state.current_pass,
                    "fps": self._state.fps,
                    "avg_fps": self._state.avg_fps,
                },
            )
