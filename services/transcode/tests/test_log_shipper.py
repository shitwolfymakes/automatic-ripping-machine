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

from arm_transcode.log_shipper import BUFFER_MAX_LINES, MAX_BATCH_BYTES, MAX_LINE_BYTES, LogShipper

TASK_ID = "txt_1"
LOGS_PATH = f"/api/transcoder/tasks/{TASK_ID}/logs"

Responder = Callable[[httpx.Request, dict[str, Any]], httpx.Response]


def _ack(request: httpx.Request, body: dict[str, Any]) -> httpx.Response:
    # Like the Backend: `accepted_through` is the next seq it expects (exclusive).
    return httpx.Response(200, json={"accepted_through": body["seq_start"] + len(body["lines"])})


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


def _accept_through(n: int) -> Responder:
    def respond(request: httpx.Request, body: dict[str, Any]) -> httpx.Response:
        return httpx.Response(200, json={"accepted_through": n})

    return respond


class _Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


class _Harness:
    def __init__(self, backend: _Backend, *, clock: Callable[[], float] | None, real_sleep: bool) -> None:
        self.backend = backend
        self.sleeps: list[float] = []
        extra: dict[str, Any] = {}
        if clock is not None:
            extra["clock"] = clock
        if not real_sleep:
            extra["sleep"] = self.sleeps.append
        self.shipper = LogShipper(
            base_url="https://backend:8443",
            service_token="tok",
            hostname="tx-host",
            task_id=TASK_ID,
            service_name="arm-transcode",
            client=httpx.Client(base_url="https://backend:8443", transport=httpx.MockTransport(backend)),
            **extra,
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

    def make(
        script: list[Responder] | None = None,
        *,
        clock: Callable[[], float] | None = None,
        real_sleep: bool = False,
    ) -> _Harness:
        harness = _Harness(_Backend(script), clock=clock, real_sleep=real_sleep)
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


def _wait_for(condition: Callable[[], bool], timeout: float = 2.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.01)
    return condition()


@pytest.mark.parametrize("status", [413, 422])
def test_rejected_batch_is_dropped_and_later_lines_still_ship(make_harness, capsys, status: int) -> None:
    h = make_harness([_status(status)])
    h.logger.info("rejected")
    h.shipper.start()
    assert h.shipper.flush(1) is True

    h.logger.info("after")
    assert h.shipper.flush(1) is True

    assert h.shipper.stopped is False
    assert [line["msg"] for line in h.backend.shipped_lines()] == ["rejected", "after"]
    assert h.backend.bodies[1]["seq_start"] == 1
    assert h.sleeps == []
    warnings = [line for line in capsys.readouterr().out.splitlines() if str(status) in line]
    assert len(warnings) == 1
    assert "1 log line" in json.loads(warnings[0])["msg"]
    assert all(str(status) not in line["msg"] for line in h.backend.shipped_lines())


@pytest.mark.parametrize("status", [401, 403, 404])
def test_stops_shipping_on_auth_or_missing_task(make_harness, capsys, status: int) -> None:
    h = make_harness([_status(status)])
    h.logger.info("first")
    h.shipper.start()

    assert h.shipper.flush(1) is False
    assert h.shipper.stopped is True
    h.logger.info("after stop")
    assert h.shipper.flush(0.1) is False

    assert len(h.backend.bodies) == 1
    stdout = capsys.readouterr().out
    assert stdout.count("log shipping stopped") == 1


def test_429_retry_after_is_honoured(make_harness) -> None:
    h = make_harness([_status(429, {"Retry-After": "5"}), _ack])
    h.logger.info("record")
    h.shipper.start()

    assert h.shipper.flush(1) is True
    assert h.sleeps == [5]


def test_retry_after_is_capped_at_30_seconds(make_harness) -> None:
    h = make_harness([_status(503, {"Retry-After": "3600"}), _ack])
    h.logger.info("record")
    h.shipper.start()

    assert h.shipper.flush(1) is True
    assert h.sleeps == [30]


def test_unparseable_retry_after_falls_back_to_backoff(make_harness) -> None:
    h = make_harness([_status(503, {"Retry-After": "soon"}), _ack])
    h.logger.info("record")
    h.shipper.start()

    assert h.shipper.flush(1) is True
    assert h.sleeps == [1]


def test_splits_at_max_batch_bytes(make_harness) -> None:
    h = make_harness()
    for i in range(5):
        h.logger.info("%d %s", i, "x" * 60_000)
    h.shipper.start()

    assert h.shipper.flush(1) is True

    assert [len(b["lines"]) for b in h.backend.bodies] == [4, 1]
    assert [b["seq_start"] for b in h.backend.bodies] == [0, 4]
    assert all(sum(len(line.encode()) for line in b["lines"]) <= MAX_BATCH_BYTES for b in h.backend.bodies)


def test_partial_ack_resends_only_the_rest(make_harness) -> None:
    h = make_harness([_accept_through(2), _ack])
    for i in range(5):
        h.logger.info("record %d", i)
    h.shipper.start()

    assert h.shipper.flush(1) is True

    first, second = h.backend.bodies
    assert first["seq_start"] == 0 and len(first["lines"]) == 5
    assert second["seq_start"] == 2
    assert [json.loads(line)["msg"] for line in second["lines"]] == ["record 2", "record 3", "record 4"]
    assert first["instance"] == second["instance"]
    assert h.sleeps == []


def test_an_ack_of_the_batch_start_acknowledges_nothing(make_harness) -> None:
    h = make_harness([_accept_through(0), _ack])
    for i in range(3):
        h.logger.info("record %d", i)
    h.shipper.start()

    assert h.shipper.flush(1) is True

    first, second = h.backend.bodies
    assert first == second
    assert h.sleeps == [1]


def test_ships_after_the_flush_interval_without_a_flush_call(make_harness) -> None:
    clock = _Clock()
    h = make_harness(clock=clock)
    h.shipper.start()
    h.logger.info("a")
    time.sleep(0.05)
    assert h.backend.bodies == []

    clock.now = 1.0
    h.logger.info("b")

    assert _wait_for(lambda: len(h.backend.bodies) == 1)
    assert [line["msg"] for line in h.backend.shipped_lines()] == ["a", "b"]


def test_frozen_clock_cannot_hang_flush(make_harness) -> None:
    h = make_harness([_connect_error] * 50, clock=_Clock(), real_sleep=True)
    h.logger.info("never delivered")
    h.shipper.start()

    started = time.monotonic()
    assert h.shipper.flush(0.2) is False
    assert time.monotonic() - started < 1


def test_close_during_a_backoff_returns_within_its_timeout(make_harness) -> None:
    h = make_harness([_connect_error] * 50, real_sleep=True)
    h.logger.info("never delivered")
    h.shipper.start()
    assert _wait_for(lambda: len(h.backend.bodies) >= 1)

    started = time.monotonic()
    h.shipper.close(0.3)

    assert time.monotonic() - started < 1
    assert h.shipper._thread is not None
    assert _wait_for(lambda: not h.shipper._thread.is_alive(), timeout=0.5)


def test_oversized_line_is_truncated_to_valid_json(make_harness) -> None:
    h = make_harness()
    try:
        raise ValueError("y" * 100_000)
    except ValueError:
        h.logger.exception("z" * 100_000)
    h.logger.info("small")
    h.shipper.start()

    assert h.shipper.flush(1) is True

    raw = h.backend.bodies[0]["lines"][0]
    assert len(raw.encode("utf-8")) <= MAX_LINE_BYTES
    line = json.loads(raw)
    assert line["fields"]["truncated"] is True
    assert line["msg"].startswith("zzz")
    assert set(line) == set(h.backend.shipped_lines()[1])
    assert "truncated" not in h.backend.shipped_lines()[1]["fields"]


def test_builds_its_own_client_for_the_backend() -> None:
    shipper = LogShipper(
        base_url="https://backend:8443",
        service_token="tok",
        hostname="tx-host",
        task_id=TASK_ID,
        service_name="arm-transcode",
    )
    try:
        client = shipper._client
        assert str(client.base_url) == "https://backend:8443"
        assert client.headers["Authorization"] == "Bearer tok"
        assert client.headers["X-ARM-Hostname"] == "tx-host"
    finally:
        shipper.close(1)


def test_the_sender_s_own_logging_is_not_shipped(make_harness) -> None:
    h = make_harness()

    def log_while_sending(request: httpx.Request, body: dict[str, Any]) -> httpx.Response:
        h.logger.info("logged by the sender thread")
        return _ack(request, body)

    h.backend.script.append(log_while_sending)
    h.logger.info("record")
    h.shipper.start()

    assert h.shipper.flush(1) is True
    assert [line["msg"] for line in h.backend.shipped_lines()] == ["record"]


def test_an_unexpected_error_while_sending_backs_off_and_retries(make_harness) -> None:
    def explode(request: httpx.Request, body: dict[str, Any]) -> httpx.Response:
        raise RuntimeError("surprise")

    h = make_harness([explode, _ack])
    h.logger.info("record")
    h.shipper.start()

    assert h.shipper.flush(1) is True
    assert h.sleeps == [1]
    assert [line["msg"] for line in h.backend.shipped_lines()] == ["record", "record"]


@pytest.mark.parametrize(
    "response",
    [httpx.Response(200, text="not json"), httpx.Response(200, json={"other": 1}), httpx.Response(200, json=[])],
    ids=["not-json", "no-ack-field", "not-an-object"],
)
def test_a_success_whose_body_is_not_an_ack_is_resent(make_harness, response: httpx.Response) -> None:
    h = make_harness([lambda request, body: response, _ack])
    h.logger.info("record")
    h.shipper.start()

    assert h.shipper.flush(1) is True
    assert h.sleeps == [1]
    assert len(h.backend.bodies) == 2


def test_a_status_outside_every_class_backs_off_and_resends(make_harness) -> None:
    h = make_harness([_status(500), _ack])  # the Backend's answer to a failed write
    h.logger.info("record")
    h.shipper.start()

    assert h.shipper.flush(1) is True
    assert h.sleeps == [1]
    assert h.backend.bodies[0] == h.backend.bodies[1]


def test_a_retry_after_pause_ends_when_its_time_is_up(make_harness) -> None:
    h = make_harness([_status(429, {"Retry-After": "0.05"}), _ack], real_sleep=True)
    h.logger.info("record")
    h.shipper.start()
    assert _wait_for(lambda: len(h.backend.bodies) >= 2, timeout=2)

    assert h.shipper.flush(1) is True


@pytest.mark.parametrize("value", ["nan", "-1"])
def test_a_nan_or_negative_retry_after_falls_back_to_backoff(make_harness, value: str) -> None:
    h = make_harness([_status(503, {"Retry-After": value}), _ack])
    h.logger.info("record")
    h.shipper.start()

    assert h.shipper.flush(1) is True
    assert h.sleeps == [1]


def test_oversized_fields_are_replaced_by_the_truncated_marker(make_harness) -> None:
    h = make_harness()
    h.logger.info("small message", extra={"blob": "b" * 100_000})
    h.shipper.start()

    assert h.shipper.flush(1) is True

    (line,) = h.backend.shipped_lines()
    assert line["msg"] == "small message"
    assert line["fields"] == {"truncated": True}


def test_a_record_that_cannot_be_cut_to_fit_is_not_shipped(make_harness) -> None:
    h = make_harness()
    huge = logging.getLogger("x" * (MAX_LINE_BYTES + 1))
    huge.propagate = False
    huge.addHandler(h.shipper.handler)
    try:
        huge.warning("lost")
    finally:
        huge.removeHandler(h.shipper.handler)
    h.logger.info("kept")
    h.shipper.start()

    assert h.shipper.flush(1) is True
    assert [line["msg"] for line in h.backend.shipped_lines()] == ["kept"]
