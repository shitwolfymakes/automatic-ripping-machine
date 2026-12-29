"""`POST /api/transcoder/tasks/{task_id}/logs`: a transcoder ships its log records to the backend.

Same FakeSession + TestClient pattern as `test_transcoder_router.py`, with
`LOG_DIR` pointed at `tmp_path`.
"""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any, AsyncIterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from arm_backend import log_reader
from arm_backend.db import get_session
from arm_backend.routers import transcoder as transcoder_router
from arm_backend.transcode_log_ingest import IngestCursor
from arm_backend.ws import WSHub
from arm_common import TranscodeTask, TranscodeTaskStatus
from tests._fakes import FakeSession

_TASK_ID = "txt_01JZXR7K3M5Q8N4VWA00000001"
_SERVICE = f"arm-transcode-{_TASK_ID[-12:]}"
_HOSTNAME = "arm-transcode-host1"
_HEADERS = {"Authorization": "Bearer tok-service", "X-ARM-Hostname": _HOSTNAME}
_URL = f"/api/transcoder/tasks/{_TASK_ID}/logs"
_INSTANCE = "inst-0001"


@pytest.fixture
def log_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(log_reader, "LOG_DIR", tmp_path)
    return tmp_path


def _log_file(log_dir: Path) -> Path:
    return log_dir / f"arm-transcode-{_TASK_ID[-12:]}.log"


def _line(n: int, **overrides: Any) -> str:
    record = {"service": _SERVICE, "level": "info", "event": f"line {n}"} | overrides
    return json.dumps(record)


def _client(*, raise_server_exceptions: bool = True) -> TestClient:
    db = FakeSession()
    db.rows["transcode_tasks"] = [
        TranscodeTask(
            id=_TASK_ID,
            session_application_id="sap_x",
            source_track_id="trk_1",
            status=TranscodeTaskStatus.IN_PROGRESS,
            output_path="out.mkv",
            attempts=0,
            progress_pct=0,
            claimed_by=_HOSTNAME,
        )
    ]
    app = FastAPI()
    app.state.ws_hub = WSHub()
    app.state.transcode_log_cursor = IngestCursor()
    app.include_router(transcoder_router.router)

    async def _override() -> AsyncIterator[FakeSession]:
        yield db

    app.dependency_overrides[get_session] = _override
    return TestClient(app, raise_server_exceptions=raise_server_exceptions)


def _batch(lines: list[str], seq_start: int = 0) -> dict[str, Any]:
    return {"instance": _INSTANCE, "seq_start": seq_start, "lines": lines}


def test_appends_lines_to_the_tasks_log_file(log_dir: Path) -> None:
    lines = [_line(0), _line(1)]
    with _client() as client:
        r = client.post(_URL, json=_batch(lines), headers=_HEADERS)
    assert r.status_code == 200, r.text
    assert r.json() == {"accepted_through": 2}
    assert _log_file(log_dir).read_text(encoding="utf-8").splitlines() == lines


def test_resent_batch_is_not_written_twice(log_dir: Path) -> None:
    lines = [_line(0), _line(1)]
    with _client() as client:
        first = client.post(_URL, json=_batch(lines), headers=_HEADERS)
        second = client.post(_URL, json=_batch(lines), headers=_HEADERS)
    assert first.json() == {"accepted_through": 2}
    assert second.json() == {"accepted_through": 2}
    assert _log_file(log_dir).read_text(encoding="utf-8").splitlines() == lines


def test_partially_overlapping_batch_writes_only_new_lines(log_dir: Path) -> None:
    with _client() as client:
        client.post(_URL, json=_batch([_line(0), _line(1)]), headers=_HEADERS)
        r = client.post(_URL, json=_batch([_line(1), _line(2)], seq_start=1), headers=_HEADERS)
    assert r.json() == {"accepted_through": 3}
    assert _log_file(log_dir).read_text(encoding="utf-8").splitlines() == [_line(0), _line(1), _line(2)]


def test_overlapping_identical_batches_are_written_once(log_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A resend that arrives while the first send's slow write is still running must not write the lines again."""
    real_append = transcoder_router.append_lines
    entered: list[threading.Event] = [threading.Event(), threading.Event()]
    release = threading.Event()
    calls = 0

    def _slow(path: Path, lines: list[str]) -> None:
        nonlocal calls
        entered[min(calls, 1)].set()
        calls += 1
        release.wait(timeout=5)
        real_append(path, lines)

    monkeypatch.setattr(transcoder_router, "append_lines", _slow)
    lines = [_line(0), _line(1)]
    responses: list[Any] = []

    def _send(client: TestClient) -> None:
        responses.append(client.post(_URL, json=_batch(lines), headers=_HEADERS))

    with _client() as client:
        first = threading.Thread(target=_send, args=(client,))
        first.start()
        assert entered[0].wait(timeout=5)
        second = threading.Thread(target=_send, args=(client,))
        second.start()
        second_entered = entered[1].wait(timeout=0.5)
        release.set()
        first.join(timeout=5)
        second.join(timeout=5)
    assert not second_entered
    assert [r.json() for r in responses] == [{"accepted_through": 2}] * 2
    assert _log_file(log_dir).read_text(encoding="utf-8").splitlines() == lines


def test_creates_a_missing_log_directory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    missing = tmp_path / "not-yet"
    monkeypatch.setattr(log_reader, "LOG_DIR", missing)
    with _client() as client:
        r = client.post(_URL, json=_batch([_line(0)]), headers=_HEADERS)
    assert r.status_code == 200, r.text
    assert _log_file(missing).read_text(encoding="utf-8").splitlines() == [_line(0)]


def test_a_failed_append_leaves_the_batch_for_a_resend(log_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    real_append = transcoder_router.append_lines

    def _fail(path: Path, lines: list[str]) -> None:
        raise OSError("disk full")

    lines = [_line(0), _line(1)]
    with _client(raise_server_exceptions=False) as client:
        monkeypatch.setattr(transcoder_router, "append_lines", _fail)
        failed = client.post(_URL, json=_batch(lines), headers=_HEADERS)
        monkeypatch.setattr(transcoder_router, "append_lines", real_append)
        resent = client.post(_URL, json=_batch(lines), headers=_HEADERS)
    assert failed.status_code == 500
    assert resent.json() == {"accepted_through": 2}
    assert _log_file(log_dir).read_text(encoding="utf-8").splitlines() == lines


def test_logs_from_a_non_owner_are_403(log_dir: Path) -> None:
    with _client() as client:
        r = client.post(_URL, json=_batch([_line(0)]), headers=_HEADERS | {"X-ARM-Hostname": "other"})
    assert r.status_code == 403
    assert not _log_file(log_dir).exists()


def test_unknown_task_is_404(log_dir: Path) -> None:
    with _client() as client:
        r = client.post("/api/transcoder/tasks/txt_missing/logs", json=_batch([_line(0)]), headers=_HEADERS)
    assert r.status_code == 404


def test_rejects_a_line_from_another_service(log_dir: Path) -> None:
    with _client() as client:
        r = client.post(_URL, json=_batch([_line(0, service="arm-backend")]), headers=_HEADERS)
    assert r.status_code == 422
    assert not _log_file(log_dir).exists()


@pytest.mark.parametrize("bad", ["[1,2]", "not json", '{"service": "%s",\n "event": "x"}' % _SERVICE])
def test_rejects_a_line_that_is_not_a_single_line_json_object(log_dir: Path, bad: str) -> None:
    with _client() as client:
        r = client.post(_URL, json=_batch([bad]), headers=_HEADERS)
    assert r.status_code == 422
    assert not _log_file(log_dir).exists()


def test_rejects_an_oversized_line(log_dir: Path) -> None:
    with _client() as client:
        r = client.post(_URL, json=_batch([_line(0, pad="x" * (64 * 1024))]), headers=_HEADERS)
    assert r.status_code == 413
    assert not _log_file(log_dir).exists()


def test_rejects_too_many_lines(log_dir: Path) -> None:
    with _client() as client:
        r = client.post(_URL, json=_batch([_line(n) for n in range(1001)]), headers=_HEADERS)
    assert r.status_code == 413
    assert not _log_file(log_dir).exists()


def test_rejects_a_batch_over_the_byte_limit(log_dir: Path) -> None:
    line = _line(0, pad="x" * (60 * 1024))
    with _client() as client:
        r = client.post(_URL, json=_batch([line] * 18), headers=_HEADERS)
    assert r.status_code == 413
    assert not _log_file(log_dir).exists()


def test_requires_the_service_token(log_dir: Path) -> None:
    with _client() as client:
        r = client.post(_URL, json=_batch([_line(0)]), headers={"X-ARM-Hostname": _HOSTNAME})
    assert r.status_code == 401
