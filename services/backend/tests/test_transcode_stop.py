"""Stopping a running transcode keeps its row as CANCELLED.

`POST /api/transcodes/{id}/stop` marks a running task (in progress, or queued
and spawned) CANCELLED with who stopped it, frees its slot and settles its
session application the way an intentional cancel settles: never FAILED. The
dispatcher then sends `task.cancel` and, after the grace, stops a container
that is still there. The stopped transcoder's late /fail or /complete is
refused and leaves the row CANCELLED; a retry requeues it.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime
from typing import Any
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

import arm_backend.transcode_dispatcher as tdmod
from arm_backend.job_events import session_completed_message
from arm_backend.job_views import _summarize_transcode_progress
from arm_backend.transcode_apply import aggregate_session_application
from arm_backend.transcode_dispatcher import TranscodeDispatcher
from arm_backend.ws import WSHub
from arm_common import (
    SessionApplication,
    SessionApplicationStatus,
    TranscodePool,
    TranscodeTaskStatus,
)
from arm_common.enums import transcode_task_blocks_job_delete
from arm_common.models import TranscodeTask
from tests._fakes import FakeSession
from tests._settle_hooks import assert_both_hooks_ran, record_settle_hooks
from tests.test_transcode_dispatcher import _db_factory, _settings
from tests.test_transcode_dispatcher_full import _disp
from tests.test_transcoder_router_gpu import _SERVICE_AUTH, _seed_running_task_with_claimed_gpu
from tests.test_transcoder_router_gpu import _make_app as _make_transcoder_app
from tests.test_transcodes_router import _auth, _CapturingHub, _Dispatcher, _make_app, _task, signing_key

__all__ = ["signing_key"]


def _application(status: SessionApplicationStatus = SessionApplicationStatus.RUNNING) -> SessionApplication:
    return SessionApplication(id="sap_1", session_id="ses_1", job_id="job_1", status=status)


def _seeded(*tasks: TranscodeTask) -> tuple[FakeSession, SessionApplication]:
    db = FakeSession()
    application = _application()
    db.rows["session_applications"] = [application]
    db.rows["transcode_tasks"] = list(tasks)
    return db, application


# --- the stop route ------------------------------------------------------------------


def test_stopping_a_running_task_keeps_it_cancelled_with_who_stopped_it(signing_key: bytes) -> None:
    running = _task("txt_run", status=TranscodeTaskStatus.IN_PROGRESS, pool=TranscodePool.GPU, gpu_id="gpu_1")
    running.claimed_by = "arm-transcode-000000txt_run"
    running.claim_heartbeat_at = datetime.now(UTC)
    db, application = _seeded(running)
    hub, dispatcher = _CapturingHub(), _Dispatcher()
    app, token = _make_app(signing_key, db, hub=hub, dispatcher=dispatcher)

    with TestClient(app) as client:
        r = client.post("/api/transcodes/txt_run/stop", headers=_auth(token))

    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["status"], body["last_error"], body["job_id"]) == ("cancelled", "Stopped by admin", "job_1")
    task = db.rows["transcode_tasks"][0]
    assert (task.status, task.pool, task.gpu_id, task.claimed_by, task.claim_heartbeat_at) == (
        TranscodeTaskStatus.CANCELLED,
        None,
        None,
        None,
        None,
    )
    assert dispatcher.stopped == ["txt_run"]
    assert dispatcher.cancelled == []
    assert application.status == SessionApplicationStatus.CANCELLED
    assert [e["event_type"] for e in hub.events] == ["task.cancelled", "session.cancelled"]
    assert hub.events[0]["payload"] == {
        "task_id": "txt_run",
        "session_application_id": "sap_1",
        "last_error": "Stopped by admin",
    }


def test_the_task_list_says_which_queued_tasks_are_spawned(signing_key: bytes) -> None:
    """The Stop button shows for a queued task only once it is spawned (its pool set)."""
    db, _ = _seeded(
        _task("txt_held", status=TranscodeTaskStatus.QUEUED),
        _task("txt_spawned", status=TranscodeTaskStatus.QUEUED, pool=TranscodePool.GPU, gpu_id="gpu_1"),
    )
    app, token = _make_app(signing_key, db)

    with TestClient(app) as client:
        rows = client.get("/api/transcodes", headers=_auth(token)).json()

    assert {r["id"]: r["pool"] for r in rows} == {"txt_held": None, "txt_spawned": "gpu"}


def test_stopping_a_spawned_queued_task(signing_key: bytes) -> None:
    db, _ = _seeded(_task("txt_q", status=TranscodeTaskStatus.QUEUED, pool=TranscodePool.CPU))
    dispatcher = _Dispatcher()
    app, token = _make_app(signing_key, db, hub=_CapturingHub(), dispatcher=dispatcher)

    with TestClient(app) as client:
        r = client.post("/api/transcodes/txt_q/stop", headers=_auth(token))

    assert r.status_code == 200, r.text
    assert db.rows["transcode_tasks"][0].status == TranscodeTaskStatus.CANCELLED
    assert dispatcher.stopped == ["txt_q"]


def test_stopping_one_task_of_several_leaves_the_application_running(signing_key: bytes) -> None:
    db, application = _seeded(
        _task("txt_run", status=TranscodeTaskStatus.IN_PROGRESS, pool=TranscodePool.CPU),
        _task("txt_other", status=TranscodeTaskStatus.IN_PROGRESS, pool=TranscodePool.CPU),
    )
    app, token = _make_app(signing_key, db, hub=_CapturingHub(), dispatcher=_Dispatcher())

    with TestClient(app) as client:
        assert client.post("/api/transcodes/txt_run/stop", headers=_auth(token)).status_code == 200

    assert application.status == SessionApplicationStatus.RUNNING


@pytest.mark.parametrize(
    ("status", "pool"),
    [
        (TranscodeTaskStatus.QUEUED, None),
        (TranscodeTaskStatus.DONE, None),
        (TranscodeTaskStatus.FAILED, None),
        (TranscodeTaskStatus.CANCELLED, None),
    ],
)
def test_only_a_running_task_can_be_stopped(
    signing_key: bytes, status: TranscodeTaskStatus, pool: TranscodePool | None
) -> None:
    db, _ = _seeded(_task("txt_1", status=status, pool=pool))
    dispatcher = _Dispatcher()
    app, token = _make_app(signing_key, db, hub=_CapturingHub(), dispatcher=dispatcher)

    with TestClient(app) as client:
        r = client.post("/api/transcodes/txt_1/stop", headers=_auth(token))

    assert r.status_code == 409, r.text
    assert status.value in r.json()["detail"]
    assert db.rows["transcode_tasks"][0].status == status
    assert dispatcher.stopped == []


def test_stop_without_a_dispatcher_is_503(signing_key: bytes) -> None:
    db, _ = _seeded(_task("txt_run", status=TranscodeTaskStatus.IN_PROGRESS))
    app, token = _make_app(signing_key, db, dispatcher=None)

    with TestClient(app) as client:
        r = client.post("/api/transcodes/txt_run/stop", headers=_auth(token))

    assert r.status_code == 503
    assert db.rows["transcode_tasks"][0].status == TranscodeTaskStatus.IN_PROGRESS


def test_stop_locks_the_task_row_before_reading_its_status(signing_key: bytes) -> None:
    db, _ = _seeded(_task("txt_run", status=TranscodeTaskStatus.IN_PROGRESS, pool=TranscodePool.CPU))
    app, token = _make_app(signing_key, db, hub=_CapturingHub(), dispatcher=_Dispatcher())

    with TestClient(app) as client:
        assert client.post("/api/transcodes/txt_run/stop", headers=_auth(token)).status_code == 200

    assert "transcode_tasks" in db.locked


def test_stop_without_a_ws_hub_still_cancels_and_settles(signing_key: bytes) -> None:
    db, application = _seeded(_task("txt_run", status=TranscodeTaskStatus.IN_PROGRESS, pool=TranscodePool.CPU))
    dispatcher = _Dispatcher()
    app, token = _make_app(signing_key, db, hub=None, dispatcher=dispatcher)

    with TestClient(app) as client:
        r = client.post("/api/transcodes/txt_run/stop", headers=_auth(token))

    assert r.status_code == 200, r.text
    assert db.rows["transcode_tasks"][0].status == TranscodeTaskStatus.CANCELLED
    assert application.status == SessionApplicationStatus.CANCELLED
    assert dispatcher.stopped == ["txt_run"]


def test_a_stop_that_settles_the_application_runs_both_settle_hooks(
    signing_key: bytes, monkeypatch: pytest.MonkeyPatch
) -> None:
    from arm_backend.routers import transcodes

    calls = record_settle_hooks(monkeypatch, transcodes, transcodes)
    db, _application = _seeded(_task("txt_run", status=TranscodeTaskStatus.IN_PROGRESS, pool=TranscodePool.CPU))
    app, token = _make_app(signing_key, db, hub=_CapturingHub(), dispatcher=_Dispatcher())

    with TestClient(app) as client:
        r = client.post("/api/transcodes/txt_run/stop", headers=_auth(token))

    assert r.status_code == 200, r.text
    assert_both_hooks_ran(calls, "sap_1")


def test_stopping_a_task_whose_application_is_gone(signing_key: bytes) -> None:
    db = FakeSession()
    db.rows["transcode_tasks"] = [_task("txt_run", status=TranscodeTaskStatus.IN_PROGRESS, pool=TranscodePool.CPU)]
    hub, dispatcher = _CapturingHub(), _Dispatcher()
    app, token = _make_app(signing_key, db, hub=hub, dispatcher=dispatcher)

    with TestClient(app) as client:
        r = client.post("/api/transcodes/txt_run/stop", headers=_auth(token))

    assert r.status_code == 200, r.text
    assert (r.json()["status"], r.json()["job_id"]) == ("cancelled", None)
    assert [e["event_type"] for e in hub.events] == ["task.cancelled"]
    assert dispatcher.stopped == ["txt_run"]


def test_stop_unknown_task_is_404(signing_key: bytes) -> None:
    app, token = _make_app(signing_key, FakeSession(), dispatcher=_Dispatcher())
    with TestClient(app) as client:
        assert client.post("/api/transcodes/txt_nope/stop", headers=_auth(token)).status_code == 404


# --- the stopped transcoder's late reports -----------------------------------------


@pytest.mark.parametrize(
    ("path", "body"),
    [("fail", {"last_error": "HandBrakeCLI exited rc=1"}), ("complete", {"output_path": "X (2020)/X.mkv"})],
)
def test_a_stopped_transcoders_late_report_is_refused_and_the_row_stays_cancelled(
    path: str, body: dict[str, Any]
) -> None:
    db = FakeSession()
    _seed_running_task_with_claimed_gpu(db)
    task = db.rows["transcode_tasks"][0]
    task.status, task.last_error = TranscodeTaskStatus.CANCELLED, "Stopped by admin"

    with TestClient(_make_transcoder_app(db)) as client:
        r = client.patch(f"/api/transcoder/tasks/txt_1/{path}", json=body, headers=_SERVICE_AUTH)

    assert r.status_code == 409, r.text
    assert (task.status, task.last_error) == (TranscodeTaskStatus.CANCELLED, "Stopped by admin")


# --- retry -------------------------------------------------------------------------


def test_retry_requeues_a_cancelled_task_and_reopens_its_application(signing_key: bytes) -> None:
    stopped = _task("txt_c", status=TranscodeTaskStatus.CANCELLED)
    stopped.last_error = "Stopped by admin"
    db, application = _seeded(stopped)
    application.status = SessionApplicationStatus.CANCELLED
    application.completed_at = datetime.now(UTC)
    app, token = _make_app(signing_key, db, hub=_CapturingHub())

    with TestClient(app) as client:
        r = client.post("/api/transcodes/txt_c/retry", headers=_auth(token))

    assert r.status_code == 200, r.text
    assert (r.json()["status"], r.json()["last_error"]) == ("queued", None)
    assert (application.status, application.completed_at) == (SessionApplicationStatus.RUNNING, None)


# --- settling ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("statuses", "target", "event", "counts"),
    [
        ([TranscodeTaskStatus.CANCELLED], SessionApplicationStatus.CANCELLED, "session.cancelled", (0, 0, 1, 1)),
        (
            [TranscodeTaskStatus.DONE, TranscodeTaskStatus.CANCELLED],
            SessionApplicationStatus.DONE,
            "session.completed",
            (1, 0, 1, 2),
        ),
        (
            [TranscodeTaskStatus.FAILED, TranscodeTaskStatus.CANCELLED],
            SessionApplicationStatus.FAILED,
            "session.failed",
            (0, 1, 1, 2),
        ),
        (
            [TranscodeTaskStatus.DONE, TranscodeTaskStatus.FAILED, TranscodeTaskStatus.CANCELLED],
            SessionApplicationStatus.DONE_PARTIAL,
            "session.partial",
            (1, 1, 1, 3),
        ),
    ],
)
async def test_a_stopped_task_settles_its_application_without_failing_it(
    statuses: list[TranscodeTaskStatus],
    target: SessionApplicationStatus,
    event: str,
    counts: tuple[int, int, int, int],
) -> None:
    db, application = _seeded(*(_task(f"txt_{i}", status=s) for i, s in enumerate(statuses)))

    outcome = await aggregate_session_application(db, application)  # type: ignore[arg-type]

    assert (outcome.transitioned_to, outcome.event_type) == (target, event)
    assert (outcome.done, outcome.failed, outcome.cancelled, outcome.total) == counts
    assert application.status == target


async def test_a_running_task_beside_a_stopped_one_keeps_the_application_open() -> None:
    db, application = _seeded(
        _task("txt_0", status=TranscodeTaskStatus.CANCELLED), _task("txt_1", status=TranscodeTaskStatus.IN_PROGRESS)
    )

    outcome = await aggregate_session_application(db, application)  # type: ignore[arg-type]

    assert outcome.transitioned_to is None


@pytest.mark.parametrize(
    ("done", "failed", "cancelled", "expected"),
    [
        (0, 0, 3, "transcode stopped: 0/3"),
        (2, 0, 1, "transcode complete: 2/3 (1 stopped)"),
        (1, 1, 1, "transcode complete: 1/3 (1 failed, 1 stopped)"),
        (0, 2, 1, "transcode failed: 0/3"),
    ],
)
def test_the_session_log_line_counts_stopped_tasks(done: int, failed: int, cancelled: int, expected: str) -> None:
    assert session_completed_message(done, failed, 3, cancelled=cancelled) == expected


# --- the job rollup ----------------------------------------------------------------


def test_a_job_whose_tasks_were_all_stopped_reads_cancelled() -> None:
    application = _application(SessionApplicationStatus.CANCELLED)
    summary = _summarize_transcode_progress([application], [_task("txt_0", status=TranscodeTaskStatus.CANCELLED)])
    assert summary is not None and summary.state == "cancelled"


def test_a_job_with_done_and_stopped_tasks_reads_done() -> None:
    application = _application(SessionApplicationStatus.DONE)
    tasks = [_task("txt_0", status=TranscodeTaskStatus.DONE), _task("txt_1", status=TranscodeTaskStatus.CANCELLED)]
    summary = _summarize_transcode_progress([application], tasks)
    assert summary is not None
    assert (summary.state, summary.tasks_done, summary.tasks_failed, summary.tasks_total) == ("done", 1, 0, 2)


def test_a_stopped_task_does_not_block_its_jobs_delete() -> None:
    assert not transcode_task_blocks_job_delete(TranscodeTaskStatus.CANCELLED, spawned=False)


# --- the dispatcher's stop ---------------------------------------------------------


@pytest.fixture
def _no_grace(monkeypatch: pytest.MonkeyPatch) -> None:
    real_sleep = asyncio.sleep

    async def _maybe_instant(secs: float) -> None:
        if secs == tdmod._CANCEL_GRACE_SECONDS:
            return None
        await real_sleep(secs)

    monkeypatch.setattr(tdmod.asyncio, "sleep", _maybe_instant)


def _cancelled_db() -> FakeSession:
    db = FakeSession()
    db.rows["transcode_tasks"] = [_task("txt_1", status=TranscodeTaskStatus.CANCELLED)]
    return db


async def test_stop_running_signals_the_transcoder_then_stops_a_survivor_and_keeps_the_row(_no_grace: None) -> None:
    db = _cancelled_db()
    disp = _disp(db)
    survivor = MagicMock()
    disp._docker.containers.list.return_value = [survivor]
    sent: list[tuple[str, str]] = []

    async def _emit(topic: str, event_type: str, payload: dict[str, Any], **_: Any) -> None:
        sent.append((topic, event_type))

    disp._hub.emit = _emit  # type: ignore[method-assign]

    await disp.stop_running("txt_1")

    assert sent == [("transcoder.commands.txt_1", "task.cancel")]
    survivor.stop.assert_called_once_with(timeout=5)
    assert db.rows["transcode_tasks"][0].status == TranscodeTaskStatus.CANCELLED
    assert not db.deleted


async def test_stop_running_leaves_a_task_retried_during_the_grace_alone(monkeypatch: pytest.MonkeyPatch) -> None:
    db = _cancelled_db()
    disp = _disp(db)

    async def _retried_during_grace(secs: float) -> None:
        assert secs == tdmod._CANCEL_GRACE_SECONDS
        db.rows["transcode_tasks"][0].status = TranscodeTaskStatus.QUEUED

    monkeypatch.setattr(tdmod.asyncio, "sleep", _retried_during_grace)

    await disp.stop_running("txt_1")

    disp._docker.containers.list.assert_not_called()


async def test_stop_running_without_docker_only_signals_and_keeps_the_row(
    _no_grace: None, caplog: pytest.LogCaptureFixture
) -> None:
    """A ripper-only deployment has no docker client: the stop still sends
    `task.cancel`, keeps the row, and skips the docker-stop fallback rather
    than logging it as failed."""
    db = _cancelled_db()
    disp = TranscodeDispatcher(_settings(), _db_factory(db), None, WSHub())
    sent: list[tuple[str, str]] = []

    async def _emit(topic: str, event_type: str, payload: dict[str, Any], **_: Any) -> None:
        sent.append((topic, event_type))

    disp._hub.emit = _emit  # type: ignore[method-assign]

    await disp.stop_running("txt_1")

    assert sent == [("transcoder.commands.txt_1", "task.cancel")]
    assert db.rows["transcode_tasks"][0].status == TranscodeTaskStatus.CANCELLED
    assert not db.deleted
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]


async def test_a_stop_runs_in_the_background_until_it_ends(monkeypatch: pytest.MonkeyPatch) -> None:
    disp = _disp(FakeSession())
    release = asyncio.Event()
    stopped: list[str] = []

    async def _stop(task_id: str) -> None:
        await release.wait()
        stopped.append(task_id)

    monkeypatch.setattr(disp, "stop_running", _stop)
    disp.stop_in_background("txt_1")
    (task,) = disp.background_cancels.pending()

    release.set()
    await task
    assert stopped == ["txt_1"]
