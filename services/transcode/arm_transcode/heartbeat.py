"""Heartbeat loop — REST every 30 s (5 s after a failure), WS publish every ~1 s.

The REST heartbeat is the durable surface the Backend's stale-claim
sweep reads (`claim_heartbeat_at < now() - 90s` triggers reset). The WS
publish is fire-and-forget telemetry the UI consumes for live progress
bars; the hub already throttles `transcode.progress.*` at 1 Hz so a
publisher tick rate slightly above 1 Hz is harmless.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass

from arm_transcode.api_client import BackendClient
from arm_transcode.ws_client import WSClient

logger = logging.getLogger("arm_transcode.heartbeat")

REST_HEARTBEAT_INTERVAL_SECONDS = 30.0
# A failed REST heartbeat is retried this soon, so a brief Backend stall
# does not leave the claim unrefreshed until the stale-claim sweep fires.
REST_HEARTBEAT_RETRY_SECONDS = 5.0
WS_PUBLISH_INTERVAL_SECONDS = 1.0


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
    ) -> None:
        self._api = api
        self._ws = ws
        self._task_id = task_id
        self._state = state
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
            sent = await self._send_rest_heartbeat()
            delay = REST_HEARTBEAT_INTERVAL_SECONDS if sent else REST_HEARTBEAT_RETRY_SECONDS

    async def _send_rest_heartbeat(self) -> bool:
        """Report the progress state over REST; return whether it was accepted."""
        try:
            await self._api.heartbeat(
                self._task_id,
                progress_pct=self._state.pct,
                current_pass=self._state.current_pass,
                eta_seconds=self._state.eta_seconds,
                fps=self._state.fps,
                avg_fps=self._state.avg_fps,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("heartbeat REST failed (retrying in %.0f s): %s", REST_HEARTBEAT_RETRY_SECONDS, exc)
            return False
        return True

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
