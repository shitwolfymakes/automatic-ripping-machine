"""Full /ws handshake + serve-loop coverage via TestClient.websocket_connect.

The ws unit helpers (origin predicate, authz, principal resolver, hub) are
covered by test_ws_*.py; this drives the endpoint itself: origin gate, the
auth handshake (success + every failure), and the dispatch loop
(subscribe/unsubscribe/publish, re-auth, bad shape) for ripper, transcoder,
and UI principals.
"""

from __future__ import annotations

import secrets
from typing import Any


from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

import pytest

from arm_backend.config import settings
from arm_backend.jwt_utils import issue_access_token
from arm_backend.constants import GUEST_USERNAME
from arm_backend.ws import router as ws_router
from arm_common import (
    Drive,
    DriveStatus,
    Job,
    JobStatus,
    TranscodeTaskStatus,
    User,
)
from arm_common.models import TranscodeTask
from arm_common.models.user import GUEST_ROLE

from tests._fakes import FakeSession

_SIGNING_KEY = secrets.token_bytes(32)


class _Hub:
    def __init__(self) -> None:
        self.subscribed: list[str] = []
        self.unsubscribed: list[str] = []
        self.replayed: list[str] = []
        self.emitted: list[dict[str, Any]] = []
        self.disconnected = 0

    async def subscribe(self, _ws: Any, topic: str) -> None:
        self.subscribed.append(topic)

    async def unsubscribe(self, _ws: Any, topic: str) -> None:
        self.unsubscribed.append(topic)

    async def replay_progress(self, _ws: Any, topic: str) -> None:
        self.replayed.append(topic)

    async def emit(
        self,
        topic: str,
        event_type: str,
        payload: Any,
        *,
        persist: bool = True,
        job_id: str | None = None,
        track_id: str | None = None,
        session: Any = None,
    ) -> None:
        self.emitted.append(
            {
                "topic": topic,
                "event_type": event_type,
                "persist": persist,
                "job_id": job_id,
                "track_id": track_id,
                "has_session": session is not None,
            }
        )

    async def disconnect(self, _ws: Any) -> None:
        self.disconnected += 1


class _SessionCtx:
    def __init__(self, db: FakeSession) -> None:
        self._db = db

    async def __aenter__(self) -> FakeSession:
        return self._db

    async def __aexit__(self, *_exc: Any) -> bool:
        return False


@pytest.fixture(autouse=True)
def _restore_origins() -> Any:
    saved = settings.ARM_ALLOWED_ORIGINS
    yield
    settings.ARM_ALLOWED_ORIGINS = saved


def _make_app(db: FakeSession, hub: _Hub, monkeypatch: pytest.MonkeyPatch) -> FastAPI:
    app = FastAPI()
    app.state.ws_hub = hub
    app.state.signing_key = _SIGNING_KEY
    app.include_router(ws_router.router)
    monkeypatch.setattr(ws_router, "SessionLocal", lambda: _SessionCtx(db))
    return app


def _ripper_drive(drive_id: str = "drv_x", hostname: str = "ripper-host") -> Drive:
    return Drive(id=drive_id, hostname=hostname, device_path="/dev/sr0", status=DriveStatus.ONLINE)


def _guest_user(disabled: bool = False) -> User:
    return User(
        id="usr_guest",
        username=GUEST_USERNAME,
        password_hash="x",
        password_must_change=False,
        role=GUEST_ROLE,
        disabled=disabled,
    )


def _job(job_id: str = "job_01JZXR7K3M5Q8N4VWA00000001", drive_id: str = "drv_x") -> Job:
    return Job(
        id=job_id,
        drive_id=drive_id,
        disc_type=__import__("arm_common", fromlist=["DiscType"]).DiscType.DVD,
        title="X",
        year=2000,
        status=JobStatus.RIPPING,
        metadata_json={},
        resumed_from_crash=False,
    )


# --- origin gate -------------------------------------------------------------


def test_origin_not_allowed_closes(monkeypatch: pytest.MonkeyPatch) -> None:
    settings.ARM_ALLOWED_ORIGINS = []
    app = _make_app(FakeSession(), _Hub(), monkeypatch)
    with TestClient(app) as client:
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect("/ws", headers={"origin": "https://evil.example"}) as ws:
                ws.receive_json()


def test_same_origin_accepted_without_allowlist(monkeypatch: pytest.MonkeyPatch) -> None:
    """An Origin matching the host the socket was opened against passes
    the gate with an empty allowlist (TestClient connects as ws://testserver)."""
    settings.ARM_ALLOWED_ORIGINS = []
    db = FakeSession()
    db.rows["users"] = [_guest_user()]
    app = _make_app(db, _Hub(), monkeypatch)
    with TestClient(app) as client:
        with client.websocket_connect("/ws", headers={"origin": "http://testserver"}) as ws:
            ws.send_json({"op": "auth", "token": ""})
            ack = ws.receive_json()
            assert ack["op"] == "ack"


def test_service_subprotocol_does_not_waive_the_origin_check(monkeypatch: pytest.MonkeyPatch) -> None:
    """Any page can ask for the `arm-service-token` subprotocol; a foreign
    origin that does is still refused before auth, instead of being accepted
    and let in as the guest."""
    settings.ARM_ALLOWED_ORIGINS = []
    db = FakeSession()
    db.rows["users"] = [_guest_user()]
    app = _make_app(db, _Hub(), monkeypatch)
    with TestClient(app) as client:
        with pytest.raises(WebSocketDisconnect) as closed:
            with client.websocket_connect(
                "/ws",
                subprotocols=[ws_router.SERVICE_TOKEN_SUBPROTOCOL],
                headers={"origin": "https://evil.example"},
            ) as ws:
                ws.send_json({"op": "auth", "token": ""})
                ws.receive_json()
    assert closed.value.code == 1008


def test_service_client_without_origin_still_connects(monkeypatch: pytest.MonkeyPatch) -> None:
    """Rippers and transcoders send the subprotocol and no Origin header, so
    the no-Origin rule admits them and the subprotocol is still echoed."""
    settings.ARM_ALLOWED_ORIGINS = []
    db = FakeSession()
    db.rows["drives"] = [_ripper_drive()]
    app = _make_app(db, _Hub(), monkeypatch)
    with TestClient(app) as client:
        with client.websocket_connect(
            "/ws",
            subprotocols=[ws_router.SERVICE_TOKEN_SUBPROTOCOL],
            headers={"x-arm-hostname": "ripper-host"},
        ) as ws:
            assert ws.accepted_subprotocol == ws_router.SERVICE_TOKEN_SUBPROTOCOL
            ws.send_json({"op": "auth", "token": "tok-service"})
            assert ws.receive_json()["op"] == "ack"


# --- auth handshake failures -------------------------------------------------


def test_auth_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ws_router, "AUTH_TIMEOUT_SECONDS", 0.05)
    app = _make_app(FakeSession(), _Hub(), monkeypatch)
    with TestClient(app) as client:
        with client.websocket_connect("/ws") as ws:
            err = ws.receive_json()
            assert err["op"] == "error"
            assert err["code"] == ws_router.CLOSE_AUTH_TIMEOUT
            assert "timeout" in err["reason"]


def test_client_closing_before_auth_is_quiet(monkeypatch: pytest.MonkeyPatch) -> None:
    """A browser that navigates away mid-handshake closes the socket before its
    auth message: the server must not try to answer it (that raised on the
    closed socket and logged a full traceback per page navigation)."""
    from arm_backend.ws import router as ws_router

    sent: list[tuple[int, str]] = []

    async def _record(_ws, code: int, reason: str) -> None:  # type: ignore[no-untyped-def]
        sent.append((code, reason))

    monkeypatch.setattr(ws_router, "_send_error", _record)
    app = _make_app(FakeSession(), _Hub(), monkeypatch)
    with TestClient(app) as client:
        with client.websocket_connect("/ws") as ws:
            ws.close()
    assert sent == []


def test_auth_non_json_first_message(monkeypatch: pytest.MonkeyPatch) -> None:
    app = _make_app(FakeSession(), _Hub(), monkeypatch)
    with TestClient(app) as client:
        with client.websocket_connect("/ws") as ws:
            ws.send_text("not json at all")
            err = ws.receive_json()
            assert err["code"] == ws_router.CLOSE_BAD_MESSAGE


def test_auth_invalid_shape(monkeypatch: pytest.MonkeyPatch) -> None:
    app = _make_app(FakeSession(), _Hub(), monkeypatch)
    with TestClient(app) as client:
        with client.websocket_connect("/ws") as ws:
            ws.send_json({"op": "totally-bogus"})
            err = ws.receive_json()
            assert err["code"] == ws_router.CLOSE_BAD_MESSAGE
            assert "invalid message shape" in err["reason"]


def test_auth_first_message_not_auth(monkeypatch: pytest.MonkeyPatch) -> None:
    app = _make_app(FakeSession(), _Hub(), monkeypatch)
    with TestClient(app) as client:
        with client.websocket_connect("/ws") as ws:
            ws.send_json({"op": "subscribe", "topic": "ripper.events"})
            err = ws.receive_json()
            assert err["code"] == ws_router.CLOSE_UNAUTHORIZED
            assert "must be auth" in err["reason"]


def test_auth_bad_token_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    app = _make_app(FakeSession(), _Hub(), monkeypatch)
    with TestClient(app) as client:
        with client.websocket_connect("/ws") as ws:
            ws.send_json({"op": "auth", "token": "garbage"})
            err = ws.receive_json()
            assert err["code"] == ws_router.CLOSE_UNAUTHORIZED


# --- ripper principal: full loop ---------------------------------------------


def test_ripper_subscribe_publish_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    db = FakeSession()
    db.rows["drives"] = [_ripper_drive()]
    db.rows["jobs"] = [_job()]
    hub = _Hub()
    app = _make_app(db, hub, monkeypatch)
    with TestClient(app) as client:
        with client.websocket_connect(
            "/ws",
            subprotocols=[ws_router.SERVICE_TOKEN_SUBPROTOCOL],
            headers={"x-arm-hostname": "ripper-host"},
        ) as ws:
            ws.send_json({"op": "auth", "token": "tok-service"})
            assert ws.receive_json()["op"] == "ack"

            # subscribe allowed (drive owned by this hostname)
            ws.send_json({"op": "subscribe", "topic": "ripper.commands.drv_x"})
            assert ws.receive_json() == {"op": "ack", "topic": "ripper.commands.drv_x"}

            # subscribe forbidden (unknown drive scope)
            ws.send_json({"op": "subscribe", "topic": "ripper.commands.drv_other"})
            assert ws.receive_json()["code"] == ws_router.CLOSE_FORBIDDEN

            # unsubscribe always acks
            ws.send_json({"op": "unsubscribe", "topic": "ripper.commands.drv_x"})
            assert ws.receive_json() == {"op": "ack", "topic": "ripper.commands.drv_x"}

            # publish allowed → progress topic (fire-and-forget, not persisted)
            ws.send_json(
                {
                    "op": "publish",
                    "topic": "ripper.progress.job_01JZXR7K3M5Q8N4VWA00000001",
                    "event_type": "rip.progress",
                    "payload": {"pct": 5},
                }
            )
            # publish forbidden topic
            ws.send_json(
                {
                    "op": "publish",
                    "topic": "ripper.progress.job_01JZXR7K3M5Q8N4VWA0000000J",
                    "event_type": "x",
                    "payload": {},
                }
            )
            err = ws.receive_json()
            assert err["code"] == ws_router.CLOSE_FORBIDDEN

            # re-auth rejected
            ws.send_json({"op": "auth", "token": "tok-service"})
            assert "already authenticated" in ws.receive_json()["reason"]

            # malformed message in loop
            ws.send_json({"op": "nope"})
            assert ws.receive_json()["code"] == ws_router.CLOSE_BAD_MESSAGE

    emitted = [e for e in hub.emitted if e["topic"] == "ripper.progress.job_01JZXR7K3M5Q8N4VWA00000001"]
    assert len(emitted) == 1
    assert emitted[0]["persist"] is False
    assert emitted[0]["job_id"] == "job_01JZXR7K3M5Q8N4VWA00000001"
    assert emitted[0]["has_session"] is False
    assert hub.disconnected == 1


@pytest.mark.parametrize(
    ("topic", "replays"),
    [("ripper.progress.job_1", True), ("transcode.progress.txt_1", True), ("ripper.events", False)],
)
async def test_subscribe_replays_progress_after_ack(topic: str, replays: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    order: list[str] = []
    hub = _Hub()

    async def _replay(_ws: Any, t: str) -> None:
        order.append("replay")
        hub.replayed.append(t)

    class _Sock:
        async def send_json(self, frame: dict[str, Any]) -> None:
            order.append(frame["op"])

    async def _allow(*_a: Any, **_k: Any) -> bool:
        return True

    monkeypatch.setattr(hub, "replay_progress", _replay)
    monkeypatch.setattr(ws_router, "can_subscribe", _allow)
    msg = ws_router.WSSubscribeRequest(op="subscribe", topic=topic)
    await ws_router._handle_subscribe(_Sock(), hub, None, msg, None)  # type: ignore[arg-type]

    assert order == (["ack", "replay"] if replays else ["ack"])
    assert hub.replayed == ([topic] if replays else [])


# --- transcoder principal: progress publish w/ track_id from payload ---------


def test_transcoder_publish_uses_payload_track_id(monkeypatch: pytest.MonkeyPatch) -> None:
    db = FakeSession()
    db.rows["transcode_tasks"] = [
        TranscodeTask(
            id="txt_1",
            session_application_id="sap_1",
            source_track_id="trk_1",
            status=TranscodeTaskStatus.IN_PROGRESS,
            claimed_by="tc-host",
            progress_pct=0,
            attempts=0,
        )
    ]
    hub = _Hub()
    app = _make_app(db, hub, monkeypatch)
    with TestClient(app) as client:
        with client.websocket_connect(
            "/ws",
            subprotocols=[ws_router.SERVICE_TOKEN_SUBPROTOCOL],
            headers={"x-arm-hostname": "tc-host", "x-arm-task-id": "txt_1"},
        ) as ws:
            ws.send_json({"op": "auth", "token": "tok-service"})
            assert ws.receive_json()["op"] == "ack"
            ws.send_json(
                {
                    "op": "publish",
                    "topic": "transcode.progress.txt_1",
                    "event_type": "transcode.progress",
                    "payload": {"track_id": "trk_explicit", "pct": 40},
                }
            )
            ws.send_json({"op": "unsubscribe", "topic": "transcode.progress.txt_1"})
            ws.receive_json()  # unsubscribe ack — proves the publish was processed
    prog = [e for e in hub.emitted if e["topic"] == "transcode.progress.txt_1"]
    assert prog and prog[0]["track_id"] == "trk_explicit"


def test_transcoder_publish_falls_back_to_topic_task_id(monkeypatch: pytest.MonkeyPatch) -> None:
    db = FakeSession()
    db.rows["transcode_tasks"] = [
        TranscodeTask(
            id="txt_2",
            session_application_id="sap_2",
            source_track_id="trk_2",
            status=TranscodeTaskStatus.IN_PROGRESS,
            claimed_by="tc-host",
            progress_pct=0,
            attempts=0,
        )
    ]
    hub = _Hub()
    app = _make_app(db, hub, monkeypatch)
    with TestClient(app) as client:
        with client.websocket_connect(
            "/ws",
            subprotocols=[ws_router.SERVICE_TOKEN_SUBPROTOCOL],
            headers={"x-arm-hostname": "tc-host", "x-arm-task-id": "txt_2"},
        ) as ws:
            ws.send_json({"op": "auth", "token": "tok-service"})
            assert ws.receive_json()["op"] == "ack"
            ws.send_json(
                {
                    "op": "publish",
                    "topic": "transcode.progress.txt_2",
                    "event_type": "transcode.progress",
                    "payload": {"pct": 70},
                }
            )
            ws.send_json({"op": "unsubscribe", "topic": "x.y"})
            ws.receive_json()
    prog = [e for e in hub.emitted if e["topic"] == "transcode.progress.txt_2"]
    assert prog and prog[0]["track_id"] == "txt_2"


# --- UI principal (JWT) ------------------------------------------------------


def test_ui_jwt_principal_subscribe(monkeypatch: pytest.MonkeyPatch) -> None:
    db = FakeSession()
    db.rows["users"] = [User(id="usr_1", username="admin", password_hash="x", password_must_change=False)]
    hub = _Hub()
    app = _make_app(db, hub, monkeypatch)
    token, _ = issue_access_token("usr_1", "admin", _SIGNING_KEY)
    with TestClient(app) as client:
        with client.websocket_connect("/ws") as ws:
            ws.send_json({"op": "auth", "token": token})
            assert ws.receive_json()["op"] == "ack"
            ws.send_json({"op": "subscribe", "topic": "ripper.events"})
            assert ws.receive_json() == {"op": "ack", "topic": "ripper.events"}
    assert "ripper.events" in hub.subscribed


@pytest.mark.parametrize(
    ("user", "code", "reason"),
    [
        (None, ws_router.CLOSE_UNAUTHORIZED, "unknown user"),
        (
            User(id="usr_1", username="guest", password_hash="x", password_must_change=False, disabled=True),
            ws_router.CLOSE_UNAUTHORIZED,
            "account disabled",
        ),
        (
            User(id="usr_1", username="admin", password_hash="x", password_must_change=True),
            ws_router.CLOSE_FORBIDDEN,
            "password change required",
        ),
    ],
)
def test_ui_jwt_account_checks_reject(
    monkeypatch: pytest.MonkeyPatch, user: User | None, code: int, reason: str
) -> None:
    # A validly signed JWT for a missing, disabled, or must-change
    # account is refused at the handshake, matching REST require_jwt.
    db = FakeSession()
    db.rows["users"] = [user] if user is not None else []
    app = _make_app(db, _Hub(), monkeypatch)
    token, _ = issue_access_token("usr_1", "admin", _SIGNING_KEY)
    with TestClient(app) as client:
        with client.websocket_connect("/ws") as ws:
            ws.send_json({"op": "auth", "token": token})
            err = ws.receive_json()
            assert err["code"] == code
            assert err["reason"] == reason


def test_non_json_frames_after_auth_get_error_not_crash(monkeypatch: pytest.MonkeyPatch) -> None:
    # Bad text and binary frames after auth answer with an error frame
    # and the connection keeps serving.
    db = FakeSession()
    db.rows["users"] = [_guest_user()]
    hub = _Hub()
    app = _make_app(db, hub, monkeypatch)
    with TestClient(app) as client:
        with client.websocket_connect("/ws") as ws:
            ws.send_json({"op": "auth", "token": ""})
            assert ws.receive_json()["op"] == "ack"
            ws.send_text("not json at all")
            err = ws.receive_json()
            assert err["code"] == ws_router.CLOSE_BAD_MESSAGE
            assert err["reason"] == "message must be JSON"
            ws.send_bytes(b"\x00\x01")
            assert ws.receive_json()["code"] == ws_router.CLOSE_BAD_MESSAGE
            ws.send_json({"op": "subscribe", "topic": "ripper.events"})
            assert ws.receive_json() == {"op": "ack", "topic": "ripper.events"}


# --- UI principal (anonymous guest, empty auth token) -------------------------


def test_ws_anonymous_auth_enabled_ack(monkeypatch: pytest.MonkeyPatch) -> None:
    db = FakeSession()
    db.rows["users"] = [_guest_user()]
    hub = _Hub()
    app = _make_app(db, hub, monkeypatch)
    with TestClient(app) as client:
        with client.websocket_connect("/ws") as ws:
            ws.send_json({"op": "auth", "token": ""})
            assert ws.receive_json()["op"] == "ack"


def test_ws_anonymous_auth_disabled_4401(monkeypatch: pytest.MonkeyPatch) -> None:
    db = FakeSession()
    db.rows["users"] = [_guest_user(disabled=True)]
    hub = _Hub()
    app = _make_app(db, hub, monkeypatch)
    with TestClient(app) as client:
        with client.websocket_connect("/ws") as ws:
            ws.send_json({"op": "auth", "token": ""})
            err = ws.receive_json()
            assert err["code"] == ws_router.CLOSE_UNAUTHORIZED


def test_ws_anonymous_auth_missing_guest_row_4401(monkeypatch: pytest.MonkeyPatch) -> None:
    db = FakeSession()  # no "users" rows at all — guest row missing
    hub = _Hub()
    app = _make_app(db, hub, monkeypatch)
    with TestClient(app) as client:
        with client.websocket_connect("/ws") as ws:
            ws.send_json({"op": "auth", "token": ""})
            err = ws.receive_json()
            assert err["code"] == ws_router.CLOSE_UNAUTHORIZED


def test_ws_anonymous_publish_denied(monkeypatch: pytest.MonkeyPatch) -> None:
    db = FakeSession()
    db.rows["users"] = [_guest_user()]
    hub = _Hub()
    app = _make_app(db, hub, monkeypatch)
    with TestClient(app) as client:
        with client.websocket_connect("/ws") as ws:
            ws.send_json({"op": "auth", "token": ""})
            assert ws.receive_json()["op"] == "ack"
            ws.send_json(
                {
                    "op": "publish",
                    "topic": "ripper.progress.job_01JZXR7K3M5Q8N4VWA00000001",
                    "event_type": "rip.progress",
                    "payload": {"pct": 5},
                }
            )
            err = ws.receive_json()
            assert err["code"] == ws_router.CLOSE_FORBIDDEN


def test_ws_anonymous_subscribe_ui_topic_ok(monkeypatch: pytest.MonkeyPatch) -> None:
    db = FakeSession()
    db.rows["users"] = [_guest_user()]
    hub = _Hub()
    app = _make_app(db, hub, monkeypatch)
    with TestClient(app) as client:
        with client.websocket_connect("/ws") as ws:
            ws.send_json({"op": "auth", "token": ""})
            assert ws.receive_json()["op"] == "ack"
            ws.send_json({"op": "subscribe", "topic": "ripper.events"})
            assert ws.receive_json() == {"op": "ack", "topic": "ripper.events"}
    assert "ripper.events" in hub.subscribed


def test_ws_auth_ok_logs_at_debug(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    db = FakeSession()
    db.rows["users"] = [_guest_user()]
    app = _make_app(db, _Hub(), monkeypatch)
    with caplog.at_level("DEBUG", logger="arm_backend.ws.router"):
        with TestClient(app) as client:
            with client.websocket_connect("/ws") as ws:
                ws.send_json({"op": "auth", "token": ""})
                assert ws.receive_json()["op"] == "ack"
    (record,) = [r for r in caplog.records if r.getMessage().startswith("ws auth ok")]
    assert record.levelname == "DEBUG"
