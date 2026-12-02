"""FastAPI WS route — /ws.

Wire shape:
    1. Origin gate: same-origin (Origin matches the request's Host /
       X-Forwarded-Host) or the ARM_ALLOWED_ORIGINS allowlist; skipped only when
       the handshake has no Origin (rippers and transcoders).
    2. Accept upgrade.
    3. 5s window for the first message; must be {op:auth, token:...}.
    4. resolve_principal(), then the REST-equivalent account checks for a UI
       user (missing/disabled 4401, password_must_change 4403); reject on failure.
    5. Send {op:ack, topic:""} as the auth ack.
    6. Loop: subscribe / unsubscribe / publish, gated by authz.
    7. On disconnect: hub.disconnect(ws).
"""

import asyncio
import json
import logging
from typing import Any

from fastapi import APIRouter, Header, WebSocket, WebSocketDisconnect, status
from pydantic import TypeAdapter, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select
from starlette.types import Message
from starlette.websockets import WebSocketState

from arm_backend.config import settings
from arm_backend.db import SessionLocal
from arm_backend.constants import GUEST_USERNAME
from arm_backend.ws.authz import can_publish, can_subscribe
from arm_backend.ws.hub import WSHub
from arm_backend.ws.principal import (
    AuthError,
    Principal,
    ServicePrincipal,
    UIPrincipal,
    resolve_principal,
)
from arm_backend.ws.topics import is_progress_topic, progress_scope
from arm_common import User
from arm_common.schemas import (
    WSAck,
    WSAuthRequest,
    WSError,
    WSInboundMessage,
    WSPublishRequest,
    WSSubscribeRequest,
    WSUnsubscribeRequest,
)

logger = logging.getLogger("arm_backend.ws.router")

router = APIRouter()

_inbound_adapter: TypeAdapter[WSInboundMessage] = TypeAdapter(WSInboundMessage)

AUTH_TIMEOUT_SECONDS = 5.0
SERVICE_TOKEN_SUBPROTOCOL = "arm-service-token"

# WS application-level close codes (4xxx range is reserved for app use per RFC 6455).
CLOSE_BAD_MESSAGE = 4400
CLOSE_UNAUTHORIZED = 4401
CLOSE_FORBIDDEN = 4403
# The auth window elapsed. Distinct from 4401 so a client that treats 4401 as
# "log out" keeps reconnecting after a stall on either side.
CLOSE_AUTH_TIMEOUT = 4408


def _origin_allowed(
    origin: str | None,
    *,
    request_host: str | None = None,
    request_scheme: str = "https",
    forwarded_host: str | None = None,
    forwarded_proto: str | None = None,
) -> bool:
    # No Origin: not a browser. Rippers and transcoders connect this way (they
    # request the service-token subprotocol, but any page can request that
    # too, so it waives nothing); their token is checked at auth.
    if not origin:
        return True
    if origin in settings.ARM_ALLOWED_ORIGINS:
        return True
    # Same-origin default: a browser cannot forge Origin or Host, and
    # X-Forwarded-Host/-Proto are set by our own proxies (ui-neu nginx, vite
    # dev) from the URL the browser actually used. An Origin that matches the
    # host this socket was opened against is this deployment's own UI, whatever
    # LAN name or port it is reachable at, so no static allowlist entry is
    # needed for it. ARM_ALLOWED_ORIGINS remains for split-origin topologies
    # where the UI is served from a different origin than the WS endpoint.
    host = (forwarded_host or request_host or "").split(",")[0].strip().lower()
    if not host:
        return False
    scheme = (forwarded_proto or request_scheme).split(",")[0].strip().lower()
    return origin.strip().lower() == f"{scheme}://{host}"


@router.websocket("/ws")
async def ws_endpoint(
    websocket: WebSocket,
    origin: str | None = Header(default=None),
    sec_websocket_protocol: str | None = Header(default=None),
    x_arm_hostname: str | None = Header(default=None),
    x_arm_task_id: str | None = Header(default=None),
    host: str | None = Header(default=None),
    x_forwarded_host: str | None = Header(default=None),
    x_forwarded_proto: str | None = Header(default=None),
) -> None:
    subprotocols = [p.strip() for p in (sec_websocket_protocol or "").split(",") if p.strip()]

    request_scheme = "https" if websocket.url.scheme in ("wss", "https") else "http"
    if not _origin_allowed(
        origin,
        request_host=host,
        request_scheme=request_scheme,
        forwarded_host=x_forwarded_host,
        forwarded_proto=x_forwarded_proto,
    ):
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason="origin not allowed")
        return

    accept_subprotocol = SERVICE_TOKEN_SUBPROTOCOL if SERVICE_TOKEN_SUBPROTOCOL in subprotocols else None
    await websocket.accept(subprotocol=accept_subprotocol)

    hub: WSHub = websocket.app.state.ws_hub

    signing_key: bytes | None = getattr(websocket.app.state, "signing_key", None)
    try:
        principal = await _do_auth(websocket, x_arm_hostname, x_arm_task_id, signing_key)
    except _ClientGone:
        # The browser closed the socket before authenticating (a page
        # navigation or reload mid-handshake): nothing to answer, nothing to log.
        logger.debug("ws client disconnected before auth")
        return
    except _AuthFailure as e:
        await _send_error(websocket, e.code, e.reason)
        await websocket.close(code=e.code, reason=e.reason)
        return

    await websocket.send_json(WSAck().model_dump())
    logger.debug("ws auth ok principal=%s", principal)

    try:
        await _serve_loop(websocket, hub, principal)
    except WebSocketDisconnect:
        pass
    finally:
        await hub.disconnect(websocket)


class _ClientGone(Exception):
    """The peer disconnected before sending its auth message."""


class _AuthFailure(Exception):
    def __init__(self, code: int, reason: str) -> None:
        self.code = code
        self.reason = reason


async def _do_auth(
    websocket: WebSocket,
    x_arm_hostname: str | None,
    x_arm_task_id: str | None,
    signing_key: bytes | None,
) -> Principal:
    try:
        raw = await asyncio.wait_for(_receive_json(websocket), timeout=AUTH_TIMEOUT_SECONDS)
    except asyncio.TimeoutError as e:
        raise _AuthFailure(CLOSE_AUTH_TIMEOUT, "auth timeout") from e
    except WebSocketDisconnect as e:
        raise _ClientGone from e
    except _NotJSON as e:
        raise _AuthFailure(CLOSE_BAD_MESSAGE, "auth message must be JSON") from e

    try:
        msg = _inbound_adapter.validate_python(raw)
    except ValidationError as e:
        raise _AuthFailure(CLOSE_BAD_MESSAGE, "invalid message shape") from e

    if not isinstance(msg, WSAuthRequest):
        raise _AuthFailure(CLOSE_UNAUTHORIZED, "first message must be auth")

    try:
        principal = resolve_principal(
            msg.token,
            x_arm_hostname,
            task_id_hint=x_arm_task_id,
            signing_key=signing_key,
        )
    except AuthError as e:
        raise _AuthFailure(CLOSE_UNAUTHORIZED, str(e)) from e

    if not msg.token:
        # Anonymous connect (empty auth token) → resolve_principal already
        # handed back the anonymous-guest UIPrincipal without touching the DB
        # (purity preserved there). The DB-backed guest-enabled check lives
        # here, mirroring require_jwt's REST fallback (guest missing/disabled
        # → unauthorized).
        await _check_guest_enabled(websocket)
    elif isinstance(principal, UIPrincipal):
        # A verified JWT signature is not enough: apply the same account
        # checks REST `require_jwt` runs on every UI request.
        await _check_ui_user(principal.user_id)

    return principal


async def _check_guest_enabled(websocket: WebSocket) -> None:
    async with SessionLocal() as session:
        guest = (await session.execute(select(User).where(col(User.username) == GUEST_USERNAME))).scalar_one_or_none()
    if guest is None or guest.disabled:
        raise _AuthFailure(CLOSE_UNAUTHORIZED, "authentication required")


async def _check_ui_user(user_id: str) -> None:
    async with SessionLocal() as session:
        user = (await session.execute(select(User).where(col(User.id) == user_id))).scalar_one_or_none()
    if user is None:
        raise _AuthFailure(CLOSE_UNAUTHORIZED, "unknown user")
    if user.disabled:
        raise _AuthFailure(CLOSE_UNAUTHORIZED, "account disabled")
    if user.password_must_change:
        raise _AuthFailure(CLOSE_FORBIDDEN, "password change required")


class _NotJSON(Exception):
    """A frame arrived but is not JSON text (non-JSON text or a binary frame)."""


async def _receive_frame(websocket: WebSocket) -> Message:
    """Receive the next data frame; raise WebSocketDisconnect once the socket is gone.

    Gone means the peer's disconnect message arrived (now or earlier) or a send
    failed and Starlette marked the socket closed. Starlette's receive raises
    RuntimeError at once on such a socket, so a caller that treated that as bad
    client data would loop without ever suspending.
    """
    if WebSocketState.DISCONNECTED in (websocket.client_state, websocket.application_state):
        raise WebSocketDisconnect(code=status.WS_1006_ABNORMAL_CLOSURE)
    message = await websocket.receive()
    if message["type"] == "websocket.disconnect":
        raise WebSocketDisconnect(message.get("code", status.WS_1000_NORMAL_CLOSURE), message.get("reason"))
    return message


def _decode_json(message: Message) -> Any:
    """Parse a data frame's text as JSON; raise _NotJSON for anything else."""
    text = message.get("text")
    if text is None:
        raise _NotJSON("binary frame")
    try:
        return json.loads(text)
    except (json.JSONDecodeError, RecursionError) as e:
        raise _NotJSON(str(e)) from e


async def _receive_json(websocket: WebSocket) -> Any:
    return _decode_json(await _receive_frame(websocket))


async def _serve_loop(websocket: WebSocket, hub: WSHub, principal: Principal) -> None:
    while True:
        try:
            raw = await _receive_json(websocket)
        except _NotJSON:
            # A client protocol error, answered like the same frame before auth
            # instead of a 1011 + traceback.
            await _send_error(websocket, CLOSE_BAD_MESSAGE, "message must be JSON")
            continue
        try:
            msg = _inbound_adapter.validate_python(raw)
        except ValidationError:
            await _send_error(websocket, CLOSE_BAD_MESSAGE, "invalid message shape")
            continue

        async with SessionLocal() as session:
            await _dispatch(websocket, hub, principal, msg, session)


async def _dispatch(
    websocket: WebSocket,
    hub: WSHub,
    principal: Principal,
    msg: WSInboundMessage,
    session: AsyncSession,
) -> None:
    if isinstance(msg, WSAuthRequest):
        # Re-auth not supported; ignore loud.
        await _send_error(websocket, CLOSE_BAD_MESSAGE, "already authenticated")
        return

    if isinstance(msg, WSSubscribeRequest):
        await _handle_subscribe(websocket, hub, principal, msg, session)
        return

    if isinstance(msg, WSUnsubscribeRequest):
        await _handle_unsubscribe(websocket, hub, msg)
        return

    if isinstance(msg, WSPublishRequest):  # pragma: no branch — WSInboundMessage union is exhaustively handled above
        await _handle_publish(websocket, hub, principal, msg, session)
        return


async def _handle_subscribe(
    websocket: WebSocket,
    hub: WSHub,
    principal: Principal,
    msg: WSSubscribeRequest,
    session: AsyncSession,
) -> None:
    """Subscribe the socket to a topic the principal may read, and ack it."""
    if not await can_subscribe(principal, msg.topic, session):
        await _send_error(websocket, CLOSE_FORBIDDEN, f"cannot subscribe to {msg.topic}")
        return
    await hub.subscribe(websocket, msg.topic)
    await websocket.send_json(WSAck(topic=msg.topic).model_dump())
    if is_progress_topic(msg.topic):
        await hub.replay_progress(websocket, msg.topic)


async def _handle_unsubscribe(websocket: WebSocket, hub: WSHub, msg: WSUnsubscribeRequest) -> None:
    """Unsubscribe the socket from a topic, and ack it."""
    await hub.unsubscribe(websocket, msg.topic)
    await websocket.send_json(WSAck(topic=msg.topic).model_dump())


async def _handle_publish(
    websocket: WebSocket,
    hub: WSHub,
    principal: Principal,
    msg: WSPublishRequest,
    session: AsyncSession,
) -> None:
    """Fan out a service's publish on a topic it may write; progress is never
    persisted."""
    if not await can_publish(principal, msg.topic, session):
        await _send_error(websocket, CLOSE_FORBIDDEN, f"cannot publish to {msg.topic}")
        return
    # Service-published progress is fire-and-forget — never persisted, never blocks the publisher.
    is_progress = is_progress_topic(msg.topic)
    job_id, track_id = progress_scope(msg.topic, msg.payload)
    await hub.emit(
        topic=msg.topic,
        event_type=msg.event_type,
        payload=msg.payload,
        persist=not is_progress,
        job_id=job_id,
        track_id=track_id,
        session=session if not is_progress else None,
    )
    # Unreachable today: can_publish only permits `*.progress.*` topics,
    # which are all is_progress=True. Kept for forward-compat if a
    # persisted publishable topic is ever added to the authz surface.
    if not is_progress:  # pragma: no cover
        await session.commit()


async def _send_error(websocket: WebSocket, code: int, reason: str) -> None:
    err = WSError(code=code, reason=reason)
    try:
        await websocket.send_json(err.model_dump())
    except Exception:
        # Best effort: the socket may already be closed. A failed send marks it
        # closed, so the next receive ends the serve loop as a disconnect.
        pass


# The principal type is referenced for static checkers; ServicePrincipal stays a runtime helper.
_ = ServicePrincipal
