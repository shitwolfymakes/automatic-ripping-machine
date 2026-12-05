"""LogShipper buffers JSON log lines and POSTs them to the Backend in acknowledged batches."""

from __future__ import annotations

import json
import logging
import threading
import time
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from arm_transcode.log_shipper import BUFFER_MAX_LINES, LogShipper

TASK_ID = "txt_1"
LOGS_PATH = f"/api/transcoder/tasks/{TASK_ID}/logs"

Responder = Callable[[httpx.Request, dict[str, Any]], httpx.Response]


def _ack(request: httpx.Request, body: dict[str, Any]) -> httpx.Response:
    return httpx.Response(200, json={"accepted_through": body["seq_start"] + len(body["lines"]) - 1})


class _Backend:
    """MockTransport handler that records every POST body and answers from a per-call script."""

    def __init__(self, script: list[Responder] | None = None) -> None:
        self.script = list(script or [])
        self.bodies: list[dict[str, Any]] = []
        self.requests: list[httpx.Request] = []
        self._lock = threading.Lock()

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        with self._lock:
            self.requests.append(request)
            self.bodies.append(body)
            responder = self.script.pop(0) if self.script else _ack
        return responder(request, body)

    def shipped_lines(self) -> list[dict[str, Any]]:
        return [json.loads(line) for body in self.bodies for line in body["lines"]]


def _status(code: int, headers: dict[str, str] | None = None) -> Responder:
    def respond(request: httpx.Request, body: dict[str, Any]) -> httpx.Response:
        return httpx.Response(code, headers=headers)

    return respond


def _connect_error(request: httpx.Request, body: dict[str, Any]) -> httpx.Response:
    raise httpx.ConnectError("backend unreachable", request=request)


class _Harness:
    def __init__(self, backend: _Backend) -> None:
        self.backend = backend
        self.sleeps: list[float] = []
        self.shipper = LogShipper(
            base_url="https://backend:8443",
            service_token="tok",
            hostname="tx-host",
            task_id=TASK_ID,
            service_name="arm-transcode",
            client=httpx.Client(base_url="https://backend:8443", transport=httpx.MockTransport(backend)),
            sleep=self.sleeps.append,
        )
        self.logger = logging.getLogger(f"test_log_shipper.{id(self)}")
        self.logger.propagate = False
        self.logger.setLevel(logging.DEBUG)
        self.logger.addHandler(self.shipper.handler)

    def close(self) -> None:
        self.logger.removeHandler(self.shipper.handler)
        self.shipper.close(1)


@pytest.fixture
def make_harness():
    made: list[_Harness] = []

    def make(script: list[Responder] | None = None) -> _Harness:
        harness = _Harness(_Backend(script))
        made.append(harness)
        return harness

    yield make
    for harness in made:
        harness.close()


def test_batches_records_and_posts_them_in_order(make_harness) -> None:
    h = make_harness()
    h.shipper.start()
    for i in range(3):
        h.logger.info("record %d", i)

    assert h.shipper.flush(1) is True

    assert len(h.backend.bodies) == 1
    body = h.backend.bodies[0]
    assert body["seq_start"] == 0
    assert [line["msg"] for line in h.backend.shipped_lines()] == ["record 0", "record 1", "record 2"]
    assert isinstance(body["instance"], str) and body["instance"]
    request = h.backend.requests[0]
    assert request.method == "POST"
    assert request.url.path == LOGS_PATH


def test_splits_at_max_batch_lines(make_harness) -> None:
    h = make_harness()
    for i in range(450):
        h.logger.info("record %d", i)
    h.shipper.start()

    assert h.shipper.flush(1) is True

    assert [len(b["lines"]) for b in h.backend.bodies] == [200, 200, 50]
    assert [b["seq_start"] for b in h.backend.bodies] == [0, 200, 400]
    assert [line["msg"] for line in h.backend.shipped_lines()] == [f"record {i}" for i in range(450)]


def test_records_before_backend_is_reachable_are_delivered(make_harness) -> None:
    h = make_harness([_connect_error, _connect_error, _ack])
    for i in range(5):
        h.logger.info("record %d", i)
    h.shipper.start()

    assert h.shipper.flush(1) is True

    assert [line["msg"] for line in h.backend.shipped_lines()[-5:]] == [f"record {i}" for i in range(5)]
    delivered = h.backend.bodies[-1]
    assert [json.loads(line)["msg"] for line in delivered["lines"]] == [f"record {i}" for i in range(5)]
    assert h.sleeps == [1, 2]


def test_resends_the_same_batch_after_a_5xx(make_harness) -> None:
    h = make_harness([_status(503, {"Retry-After": "3"}), _ack])
    for i in range(3):
        h.logger.info("record %d", i)
    h.shipper.start()

    assert h.shipper.flush(1) is True

    assert len(h.backend.bodies) == 2
    first, second = h.backend.bodies
    assert first == second
    assert h.sleeps == [3]


def test_stops_shipping_after_409(make_harness) -> None:
    h = make_harness([_status(409)])
    h.logger.info("first")
    h.shipper.start()

    started = time.monotonic()
    assert h.shipper.flush(5) is False
    assert time.monotonic() - started < 2
    assert h.shipper.stopped is True

    h.logger.info("after stop")
    assert h.shipper.flush(0.2) is False
    assert len(h.backend.bodies) == 1


def test_overflow_drops_oldest_and_reports_the_drop(make_harness) -> None:
    h = make_harness()
    started = time.monotonic()
    for i in range(BUFFER_MAX_LINES + 5):
        h.logger.info("record %d", i + 1)
    assert time.monotonic() - started < 1

    h.shipper.start()
    assert h.shipper.flush(1) is True

    lines = h.backend.shipped_lines()
    assert lines[0]["level"] == "warning"
    assert lines[0]["msg"] == "dropped 5 log records (buffer full)"
    assert lines[1]["msg"] == "record 6"
    assert len(lines) == BUFFER_MAX_LINES + 1
    assert h.backend.bodies[0]["seq_start"] == 0


def test_emit_never_raises(make_harness) -> None:
    h = make_harness()
    record = logging.LogRecord("x", logging.INFO, __file__, 1, "needs %d args %d", ("one",), None)

    h.shipper.handler.emit(record)


def test_close_flushes_remaining_records(make_harness) -> None:
    h = make_harness()
    h.shipper.start()
    h.logger.info("last words")
    h.logger.removeHandler(h.shipper.handler)

    h.shipper.close(1)

    assert [line["msg"] for line in h.backend.shipped_lines()] == ["last words"]
