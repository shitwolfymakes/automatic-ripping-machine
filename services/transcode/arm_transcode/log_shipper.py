"""Ship the transcode task's log records to the Backend over REST.

`LogShipper.handler` formats each record with the service's
`JsonFormatter` and appends the line to a bounded in-memory buffer; a
daemon thread POSTs the buffer in batches to
`/api/transcoder/tasks/{task_id}/logs`. The handler never blocks and
never raises: when the buffer is full the oldest line is dropped and the
next batch opens with one marker line counting the drops, and a line
over the Backend's per-line limit is cut down to fit.

Every line gets a sequence number when it first goes into a batch, and a
batch is resent unchanged (same `instance`, `seq_start` and lines) until
the Backend acknowledges it with `accepted_through` (the next seq it
expects, exclusive), so a retry after a lost response never duplicates
lines. A batch the Backend rejects as too large or invalid (413/422) is
dropped and shipping moves on; a
401, 403, 404 or 409 means the token is bad or the task is gone or not
ours, so shipping stops for good and logging carries on through the
other handlers.
"""

from __future__ import annotations

import collections
import json
import logging
import secrets
import sys
import threading
import time
from collections.abc import Callable
from typing import Any

import httpx

from arm_common.logging import JsonFormatter

FLUSH_INTERVAL_SECONDS = 1.0
MAX_BATCH_LINES = 200
MAX_BATCH_BYTES = 256 * 1024
BUFFER_MAX_LINES = 10_000
BACKOFF_SECONDS = (1, 2, 4, 8, 16, 30)
MAX_LINE_BYTES = 64 * 1024
MAX_RETRY_AFTER_SECONDS = 30.0

_LOGGER_NAME = "arm_transcode.log_shipper"
_STOP_STATUSES = frozenset({401, 403, 404, 409})
_REJECT_STATUSES = frozenset({413, 422})
_RETRY_AFTER_STATUSES = frozenset({429, 503})


class _ShippingHandler(logging.Handler):
    def __init__(self, shipper: LogShipper, formatter: logging.Formatter) -> None:
        super().__init__()
        self._shipper = shipper
        self.setFormatter(formatter)

    def emit(self, record: logging.LogRecord) -> None:
        try:
            line = _fit_line(self.format(record))
            if line is not None:
                self._shipper._enqueue(line)
        except Exception:  # noqa: BLE001 - a log handler must never raise into the caller
            return


class LogShipper:
    """Buffered, batched, acknowledged delivery of one task's log lines to the Backend.

    `clock` decides when the oldest buffered line is due (the 1 s flush
    interval); every blocking wait and the `flush`/`close` deadlines use
    real monotonic time, so a fake clock can't hang them. `sleep` replaces
    the retry pauses in tests; left as None, a pause is a wait that
    `close()` (and a new `flush()`) cut short.
    """

    def __init__(
        self,
        *,
        base_url: str,
        service_token: str,
        hostname: str,
        task_id: str,
        service_name: str,
        client: httpx.Client | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] | None = None,
    ) -> None:
        self._path = f"/api/transcoder/tasks/{task_id}/logs"
        self._task_id = task_id
        if client is None:
            client = httpx.Client(
                base_url=base_url,
                headers={
                    "Authorization": f"Bearer {service_token}",
                    "X-ARM-Hostname": hostname,
                },
                timeout=30.0,
                verify="/etc/ssl/certs/ca-certificates.crt",
            )
        self._client = client
        self._clock = clock
        self._sleep = sleep
        self._instance = secrets.token_hex(8)
        self._formatter = JsonFormatter(service_name)
        self._stdout_logger = _stdout_only_logger(self._formatter)
        self.handler: logging.Handler = _ShippingHandler(self, self._formatter)

        self._cond = threading.Condition()
        # Lines not yet in a batch, as (line, utf-8 size).
        self._pending: collections.deque[tuple[str, int]] = collections.deque(maxlen=BUFFER_MAX_LINES)
        self._pending_bytes = 0
        self._first_pending_at = 0.0
        self._dropped = 0
        # The batch being delivered, as (line, is a real record rather than the drop marker).
        self._in_flight: list[tuple[str, bool]] = []
        self._in_flight_seq = 0
        self._next_seq = 0
        # Records accepted by emit, and records acknowledged or dropped; flush waits for the second to catch up.
        self._enqueued = 0
        self._settled = 0
        self._flush_waiters = 0
        # Bumped by every flush() so a retry pause in progress ends early.
        self._flush_requests = 0
        self._failures = 0
        self._closed = False
        self.stopped = False
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        """Start the daemon sender thread."""
        self._thread = threading.Thread(target=self._run, name="log-shipper", daemon=True)
        self._thread.start()

    def flush(self, timeout: float) -> bool:
        """Wait until every line buffered now is acknowledged or settled by a drop.

        False on timeout, once closed, and always once shipping has stopped:
        a stop discards undelivered lines and every later one.
        """
        deadline = time.monotonic() + timeout
        with self._cond:
            target = self._enqueued
            self._flush_waiters += 1
            self._flush_requests += 1
            self._cond.notify_all()
            try:
                while not (self.stopped or self._closed):
                    if self._settled >= target:
                        return True
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        return False
                    self._cond.wait(remaining)
                return False
            finally:
                self._flush_waiters -= 1

    def close(self, timeout: float) -> None:
        """Flush, then stop the sender thread and close the client; lines still undelivered are abandoned."""
        deadline = time.monotonic() + timeout
        if self._thread is not None and not self._closed:
            self.flush(timeout)
        with self._cond:
            self._closed = True
            self._cond.notify_all()
        if self._thread is not None:
            self._thread.join(max(0.0, deadline - time.monotonic()))
        self._client.close()

    def _enqueue(self, line: str) -> None:
        if threading.current_thread() is self._thread:
            return  # the sender's own logging (httpx) would feed itself
        size = len(line.encode("utf-8"))
        with self._cond:
            if self.stopped or self._closed:
                return
            if len(self._pending) == BUFFER_MAX_LINES:
                _, dropped_size = self._pending.popleft()
                self._pending_bytes -= dropped_size
                self._dropped += 1
                self._settled += 1
            if not self._pending:
                self._first_pending_at = self._clock()
            self._pending.append((line, size))
            self._pending_bytes += size
            self._enqueued += 1
            self._cond.notify_all()

    def _run(self) -> None:
        while True:
            batch = self._next_batch()
            if batch is None:
                return
            try:
                self._deliver(*batch)
            except Exception:  # noqa: BLE001 - the sender thread must outlive any surprise
                self._back_off()

    def _next_batch(self) -> tuple[int, list[str]] | None:
        """Block until a batch is due; None once shipping has stopped or the shipper is closed."""
        with self._cond:
            while True:
                if self.stopped or self._closed:
                    return None
                if self._in_flight:
                    return self._in_flight_seq, [line for line, _ in self._in_flight]
                if self._pending:
                    age = self._clock() - self._first_pending_at
                    if (
                        self._flush_waiters
                        or len(self._pending) >= MAX_BATCH_LINES
                        or self._pending_bytes >= MAX_BATCH_BYTES
                        or age >= FLUSH_INTERVAL_SECONDS
                    ):
                        self._fill_in_flight()
                        continue
                    self._cond.wait(min(FLUSH_INTERVAL_SECONDS, FLUSH_INTERVAL_SECONDS - age))
                else:
                    self._cond.wait(FLUSH_INTERVAL_SECONDS)

    def _fill_in_flight(self) -> None:
        """Move the next batch from the buffer into `_in_flight`, the drop marker first. Caller holds the lock."""
        batch: list[tuple[str, bool]] = []
        size = 0
        if self._dropped:
            marker = self._drop_marker(self._dropped)
            self._dropped = 0
            batch.append((marker, False))
            size += len(marker.encode("utf-8"))
        while self._pending and len(batch) < MAX_BATCH_LINES:
            line, line_size = self._pending[0]
            if batch and size + line_size > MAX_BATCH_BYTES:
                break
            self._pending.popleft()
            self._pending_bytes -= line_size
            batch.append((line, True))
            size += line_size
        if self._pending:
            self._first_pending_at = self._clock()
        self._in_flight = batch
        self._in_flight_seq = self._next_seq
        self._next_seq += len(batch)

    def _drop_marker(self, count: int) -> str:
        record = logging.LogRecord(
            _LOGGER_NAME, logging.WARNING, __file__, 0, f"dropped {count} log records (buffer full)", None, None
        )
        return self._formatter.format(record)

    def _deliver(self, seq_start: int, lines: list[str]) -> None:
        payload = {"instance": self._instance, "seq_start": seq_start, "lines": lines}
        try:
            r = self._client.post(self._path, json=payload)
        except httpx.HTTPError:
            self._back_off()
            return
        if r.is_success:
            try:
                accepted_through = int(r.json()["accepted_through"])
            except ValueError, KeyError, TypeError:
                self._back_off()
                return
            if self._acknowledge(accepted_through):
                self._failures = 0
            else:
                self._back_off()
            return
        if r.status_code in _STOP_STATUSES:
            self._stop(r.status_code)
            return
        if r.status_code in _REJECT_STATUSES:
            self._reject(r.status_code)
            return
        if r.status_code in _RETRY_AFTER_STATUSES:
            delay = _retry_after(r)
            if delay is not None:
                self._pause(delay)
                return
        self._back_off()

    def _acknowledge(self, accepted_through: int) -> bool:
        """Drop the in-flight lines before `accepted_through` (exclusive); False when that acknowledges nothing new."""
        with self._cond:
            count = min(max(accepted_through - self._in_flight_seq, 0), len(self._in_flight))
            self._settled += sum(1 for _, real in self._in_flight[:count] if real)
            del self._in_flight[:count]
            self._in_flight_seq += count
            self._cond.notify_all()
            return count > 0

    def _reject(self, status_code: int) -> None:
        """Give up on the in-flight batch the Backend refused; its seqs stay used, which the Backend takes as a gap."""
        with self._cond:
            count = len(self._in_flight)
            self._settled += sum(1 for _, real in self._in_flight if real)
            self._in_flight = []
            self._failures = 0
            self._cond.notify_all()
        self._stdout_logger.warning(
            "backend answered %d for a batch of %d log lines for task %s; dropped the batch",
            status_code,
            count,
            self._task_id,
        )

    def _back_off(self) -> None:
        delay = BACKOFF_SECONDS[min(self._failures, len(BACKOFF_SECONDS) - 1)]
        self._failures += 1
        self._pause(delay)

    def _pause(self, delay: float) -> None:
        """Wait `delay` seconds before the next attempt, ending early on close, stop or a new flush."""
        if self._sleep is not None:
            self._sleep(delay)
            return
        deadline = time.monotonic() + delay
        with self._cond:
            flush_requests = self._flush_requests
            while not (self._closed or self.stopped) and self._flush_requests == flush_requests:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return
                self._cond.wait(remaining)

    def _stop(self, status_code: int) -> None:
        with self._cond:
            self.stopped = True
            self._pending.clear()
            self._pending_bytes = 0
            self._in_flight = []
            self._dropped = 0
            self._cond.notify_all()
        self._stdout_logger.warning(
            "log shipping stopped: backend answered %d for task %s; logs continue on stdout only",
            status_code,
            self._task_id,
        )


def _retry_after(response: httpx.Response) -> float | None:
    """The `Retry-After` delay in seconds capped at 30, or None when it is missing or not a number."""
    try:
        delay = float(response.headers["Retry-After"])
    except KeyError, ValueError:
        return None
    if delay != delay or delay < 0:  # NaN or negative
        return None
    return min(delay, MAX_RETRY_AFTER_SECONDS)


def _fit_line(line: str) -> str | None:
    """`line` when it fits MAX_LINE_BYTES, else the same JSON object marked `fields.truncated`, with the
    biggest of `fields`, `msg` and `exc` cut first (fields are replaced by the marker).

    None when even that can't be made to fit.
    """
    if len(line.encode("utf-8")) <= MAX_LINE_BYTES:
        return line
    obj: dict[str, Any] = json.loads(line)
    fields = obj.get("fields")
    obj["fields"] = {**(fields if isinstance(fields, dict) else {}), "truncated": True}
    while True:
        fitted = json.dumps(obj, default=str)
        excess = len(fitted.encode("utf-8")) - MAX_LINE_BYTES
        if excess <= 0:
            return fitted
        key = max(("msg", "exc"), key=lambda k: len(obj.get(k) or ""))
        text = obj.get(key) or ""
        # The biggest part (as encoded) goes first, so a short message survives oversized fields.
        if obj["fields"] != {"truncated": True} and len(json.dumps(obj["fields"], default=str)) >= len(
            json.dumps(text)
        ):
            obj["fields"] = {"truncated": True}
        elif text:
            # Every character costs at least one encoded byte, so cutting `excess` characters
            # from the longer text removes at least `excess` bytes.
            obj[key] = text[: max(len(text) - excess, 0)]
        else:
            return None


def _stdout_only_logger(formatter: logging.Formatter) -> logging.Logger:
    """A logger of this shipper's own that writes to stdout and nowhere else.

    It is not registered with `logging.getLogger`, so it has no parent to
    propagate to and the shipper's warnings can't loop back into the shipper.
    """
    logger = logging.Logger(_LOGGER_NAME)
    stream = logging.StreamHandler(sys.stdout)
    stream.setFormatter(formatter)
    logger.addHandler(stream)
    return logger
