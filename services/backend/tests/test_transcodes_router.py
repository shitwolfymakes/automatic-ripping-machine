"""Transcode-task list + delete: filters, 404, the IN_PROGRESS cancel paths
(dispatcher missing → 503, dispatcher present → async cancel + 204), and the
synchronous delete path with/without a job-bearing application and WS hub."""

from __future__ import annotations

import secrets
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


from fastapi import FastAPI
from fastapi.testclient import TestClient

import pytest

from arm_backend.config import settings
from arm_backend.db import get_session
from arm_backend.jwt_utils import issue_access_token
from arm_backend.log_reader import LogReadTimeout
from arm_backend.routers import transcodes as tx_router
from arm_backend.constants import CONFIG_SINGLETON_ID
from arm_backend.transcode_queue import live_slots
from arm_common import (
    Config,
    Gpu,
    GpuVendor,
    SessionApplication,
    SessionApplicationStatus,
    TranscodePool,
    TranscodeTaskStatus,
    User,
)
from arm_common.models import TranscodeTask
from arm_common.models.user import GUEST_ROLE

from tests._fakes import FakeSession


@pytest.fixture
def signing_key() -> bytes:
    return secrets.token_bytes(32)


class _CapturingHub:
    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    async def emit(
        self,
        topic: str,
        event_type: str,
        payload: dict[str, Any],
        *,
        persist: bool = True,
        job_id: str | None = None,
        track_id: str | None = None,
        session: Any = None,
    ) -> None:
        self.events.append({"event_type": event_type, "payload": payload, "job_id": job_id, "track_id": track_id})


class _Dispatcher:
    def __init__(self) -> None:
        self.cancelled: list[str] = []
        self.stopped: list[str] = []

    def cancel_in_background(self, task_id: str) -> None:
        self.cancelled.append(task_id)

    def stop_in_background(self, task_id: str) -> None:
        self.stopped.append(task_id)


def _make_app(
    signing_key: bytes,
    db: FakeSession,
    *,
    hub: _CapturingHub | None = None,
    dispatcher: _Dispatcher | None = None,
) -> tuple[FastAPI, str]:
    app = FastAPI()
    app.state.signing_key = signing_key
    app.state.ws_hub = hub
    app.state.transcode_dispatcher = dispatcher
    app.include_router(tx_router.router)

    async def _override_session() -> FakeSession:
        return db

    app.dependency_overrides[get_session] = _override_session
    db.rows.setdefault("users", []).append(
        User(id="usr_admin", username="admin", password_hash="x", password_must_change=False)
    )
    token, _ = issue_access_token("usr_admin", "admin", signing_key)
    return app, token


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _guest_seeded_db() -> FakeSession:
    """A FakeSession with only an enabled guest row — for exercising the
    no-Authorization-header fallback in require_jwt."""
    db = FakeSession()
    db.rows["users"] = [
        User(
            id="usr_guest",
            username="guest",
            password_hash="x",
            password_must_change=False,
            role=GUEST_ROLE,
            disabled=False,
        )
    ]
    return db


def _task(
    task_id: str = "txt_1",
    *,
    status: TranscodeTaskStatus = TranscodeTaskStatus.QUEUED,
    session_application_id: str = "sap_1",
    source_track_id: str = "trk_1",
    pool: TranscodePool | None = None,
    gpu_id: str | None = None,
) -> TranscodeTask:
    return TranscodeTask(
        id=task_id,
        session_application_id=session_application_id,
        source_track_id=source_track_id,
        status=status,
        progress_pct=0,
        attempts=0,
        pool=pool,
        gpu_id=gpu_id,
    )


def _on_gpu(task_id: str, gpu_id: str, status: TranscodeTaskStatus = TranscodeTaskStatus.IN_PROGRESS) -> TranscodeTask:
    return _task(task_id, status=status, pool=TranscodePool.GPU, gpu_id=gpu_id)


def _gpu(gpu_id: str = "gpu_1", *, max_concurrent_tasks: int = 1) -> Gpu:
    return Gpu(
        id=gpu_id,
        vendor=GpuVendor.VAAPI,
        device_path="/dev/dri/renderD128",
        encoder_kinds=["h264"],
        probed_at=datetime.now(UTC),
        max_concurrent_tasks=max_concurrent_tasks,
    )


def test_list_all_and_filters(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    db.rows["transcode_tasks"] = [
        _task("txt_q", status=TranscodeTaskStatus.QUEUED, session_application_id="sap_a"),
        _task("txt_d", status=TranscodeTaskStatus.DONE, session_application_id="sap_b"),
    ]
    with TestClient(app) as client:
        all_rows = client.get("/api/transcodes", headers=_auth(token))
        by_status = client.get("/api/transcodes?status=done", headers=_auth(token))
        by_app = client.get("/api/transcodes?session_application_id=sap_a", headers=_auth(token))
    assert all_rows.status_code == 200
    assert len(all_rows.json()) == 2
    assert [r["id"] for r in by_status.json()] == ["txt_d"]
    assert [r["id"] for r in by_app.json()] == ["txt_q"]


def test_delete_404(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.delete("/api/transcodes/txt_missing", headers=_auth(token))
    assert r.status_code == 404
    assert "unknown transcode_task_id" in r.json()["detail"]


def test_delete_in_progress_without_dispatcher_503(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db, dispatcher=None)
    db.rows["transcode_tasks"] = [_task("txt_run", status=TranscodeTaskStatus.IN_PROGRESS)]
    with TestClient(app) as client:
        r = client.delete("/api/transcodes/txt_run", headers=_auth(token))
    assert r.status_code == 503
    assert "dispatcher unavailable" in r.json()["detail"]


def test_delete_in_progress_triggers_cancel_and_204(signing_key: bytes) -> None:
    db = FakeSession()
    dispatcher = _Dispatcher()
    app, token = _make_app(signing_key, db, dispatcher=dispatcher)
    db.rows["transcode_tasks"] = [_task("txt_run", status=TranscodeTaskStatus.IN_PROGRESS)]
    with TestClient(app) as client:
        r = client.delete("/api/transcodes/txt_run", headers=_auth(token))
    assert r.status_code == 204
    assert dispatcher.cancelled == ["txt_run"]


def test_delete_terminal_emits_with_job_id(signing_key: bytes) -> None:
    db = FakeSession()
    hub = _CapturingHub()
    app, token = _make_app(signing_key, db, hub=hub)
    db.rows["transcode_tasks"] = [
        _task("txt_done", status=TranscodeTaskStatus.DONE, session_application_id="sap_1", source_track_id="trk_9")
    ]
    db.rows["session_applications"] = [
        SessionApplication(
            id="sap_1",
            session_id="ses_1",
            job_id="job_01JZXR7K3M5Q8N4VWA0000000C",
            status=SessionApplicationStatus.DONE,
        )
    ]
    with TestClient(app) as client:
        r = client.delete("/api/transcodes/txt_done", headers=_auth(token))
    assert r.status_code == 204
    # Deleting a finished task clears history: the application's DONE stands, and nothing is announced again.
    assert db.rows["session_applications"][0].status == SessionApplicationStatus.DONE
    assert [e["event_type"] for e in hub.events] == ["task.deleted"]
    evt = hub.events[0]
    assert evt["payload"] == {"task_id": "txt_done", "session_application_id": "sap_1"}
    assert evt["job_id"] == "job_01JZXR7K3M5Q8N4VWA0000000C"
    assert evt["track_id"] == "trk_9"


def test_deleting_the_last_task_cancels_its_application_not_a_failed_husk(signing_key: bytes) -> None:
    """A deliberate cancel never ends as a failure: with no task left the application is CANCELLED at once,
    before the orphan sweep could call it a FAILED husk."""
    db = FakeSession()
    hub = _CapturingHub()
    app, token = _make_app(signing_key, db, hub=hub)
    application = SessionApplication(
        id="sap_1", session_id="ses_1", job_id="job_1", status=SessionApplicationStatus.RUNNING
    )
    db.rows["session_applications"] = [application]
    db.rows["transcode_tasks"] = [_task("txt_q", status=TranscodeTaskStatus.QUEUED)]
    with TestClient(app) as client:
        r = client.delete("/api/transcodes/txt_q", headers=_auth(token))
    assert r.status_code == 204
    assert application.status == SessionApplicationStatus.CANCELLED
    assert application.completed_at is not None
    assert hub.events[-1]["event_type"] == "session.cancelled"
    assert hub.events[-1]["payload"]["status"] == "cancelled"


def test_deleting_the_done_task_of_a_partial_application_keeps_its_outcome(signing_key: bytes) -> None:
    """Only the FAILED task is left, but the partial outcome was already announced: the delete must not turn it
    into FAILED and announce a failure."""
    db = FakeSession()
    hub = _CapturingHub()
    app, token = _make_app(signing_key, db, hub=hub)
    application = SessionApplication(
        id="sap_1", session_id="ses_1", job_id="job_1", status=SessionApplicationStatus.DONE_PARTIAL
    )
    db.rows["session_applications"] = [application]
    db.rows["transcode_tasks"] = [
        _task("txt_done", status=TranscodeTaskStatus.DONE),
        _task("txt_failed", status=TranscodeTaskStatus.FAILED),
    ]
    with TestClient(app) as client:
        r = client.delete("/api/transcodes/txt_done", headers=_auth(token))
    assert r.status_code == 204
    assert application.status == SessionApplicationStatus.DONE_PARTIAL
    assert [e["event_type"] for e in hub.events] == ["task.deleted"]


def test_deleting_one_of_two_tasks_leaves_the_application_running(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db, hub=_CapturingHub())
    application = SessionApplication(
        id="sap_1", session_id="ses_1", job_id="job_1", status=SessionApplicationStatus.RUNNING
    )
    db.rows["session_applications"] = [application]
    db.rows["transcode_tasks"] = [
        _task("txt_q", status=TranscodeTaskStatus.QUEUED),
        _task("txt_run", status=TranscodeTaskStatus.IN_PROGRESS),
    ]
    with TestClient(app) as client:
        r = client.delete("/api/transcodes/txt_q", headers=_auth(token))
    assert r.status_code == 204
    assert application.status == SessionApplicationStatus.RUNNING


def test_delete_terminal_no_application_no_hub(signing_key: bytes) -> None:
    """application lookup misses (job_id None) and no ws_hub on app.state —
    both `is not None` guards take their false branch; still 204."""
    db = FakeSession()
    app, token = _make_app(signing_key, db, hub=None)
    db.rows["transcode_tasks"] = [_task("txt_orphan", status=TranscodeTaskStatus.FAILED)]
    db.rows["session_applications"] = []
    with TestClient(app) as client:
        r = client.delete("/api/transcodes/txt_orphan", headers=_auth(token))
    assert r.status_code == 204


async def test_delete_queued_task_frees_its_spawn_time_slot(signing_key: bytes) -> None:
    """The slot and device are claimed at spawn, while the task is still QUEUED;
    they live on the task row, so the delete frees them."""
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    db.rows["transcode_tasks"] = [_on_gpu("txt_q", "gpu_1", TranscodeTaskStatus.QUEUED)]
    db.rows["gpus"] = [_gpu()]
    with TestClient(app) as client:
        r = client.delete("/api/transcodes/txt_q", headers=_auth(token))
    assert r.status_code == 204
    assert db.rows["transcode_tasks"] == []
    assert await live_slots(db) == []  # type: ignore[arg-type]


def test_stats_counts_tasks_and_gpus(signing_key: bytes) -> None:
    db = FakeSession()
    db.rows["transcode_tasks"] = [
        _task("txt_1", status=TranscodeTaskStatus.QUEUED),
        _task("txt_2", status=TranscodeTaskStatus.QUEUED),
        _on_gpu("txt_3", "gpu_2"),
        _task("txt_4", status=TranscodeTaskStatus.DONE),
        _task("txt_5", status=TranscodeTaskStatus.FAILED),
    ]
    db.rows["gpus"] = [_gpu("gpu_1"), _gpu("gpu_2")]
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get("/api/transcodes/stats", headers=_auth(token))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["tasks_by_status"] == {"queued": 2, "in_progress": 1, "done": 1, "failed": 1}
    assert body["total_tasks"] == 5
    assert body["gpus_total"] == 2
    assert body["gpus_available"] == 1
    assert body["max_parallel"] == settings.MAX_PARALLEL_TRANSCODES


def test_stats_counts_queued_encode_tasks_apart_from_passthrough(signing_key: bytes) -> None:
    """The Transcoder page's ripper-only branch shows how many encode
    tasks are held; a queued passthrough is not one of them."""
    db = FakeSession()
    _seed_encode_and_passthrough_queue(db)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        body = c.get("/api/transcodes/stats", headers=_auth(token)).json()
    assert body["tasks_by_status"] == {"queued": 3} and body["queued_encode_tasks"] == 2


async def test_queued_encode_count_does_not_query_per_task() -> None:
    """The Transcoder page polls this, so it reads each table
    once rather than three queries per queued task."""
    from arm_backend.transcode_queue import count_queued_encode_tasks

    db = FakeSession()
    _seed_encode_and_passthrough_queue(db)
    real_execute = db.execute
    statements = 0

    async def _counting(stmt: Any, *a: Any, **kw: Any) -> Any:
        nonlocal statements
        statements += 1
        return await real_execute(stmt, *a, **kw)

    db.execute = _counting  # type: ignore[method-assign]
    assert await count_queued_encode_tasks(db) == 2  # type: ignore[arg-type]
    assert statements == 4


def test_stats_disabled_gpu_is_not_available(signing_key: bytes) -> None:
    db = FakeSession()
    disabled = _gpu("gpu_off")
    disabled.enabled = False
    db.rows["gpus"] = [_gpu("gpu_on"), disabled]
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get("/api/transcodes/stats", headers=_auth(token))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["gpus_total"] == 2
    assert body["gpus_available"] == 1


def test_stats_unverified_gpu_is_not_available(signing_key: bytes) -> None:
    """A GPU the dispatcher never uses (never probed, or nothing verified)
    is not counted as available."""
    db = FakeSession()
    unprobed = _gpu("gpu_unprobed")
    unprobed.probed_at = None
    nothing_verified = _gpu("gpu_none")
    nothing_verified.encoder_kinds = []
    db.rows["gpus"] = [_gpu("gpu_ok"), unprobed, nothing_verified]
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get("/api/transcodes/stats", headers=_auth(token))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["gpus_total"] == 3
    assert body["gpus_available"] == 1


def test_stats_report_pool_usage(signing_key: bytes) -> None:
    db = FakeSession()
    db.rows["config"] = [
        Config(
            id=CONFIG_SINGLETON_ID,
            max_parallel_transcodes=16,
            max_parallel_cpu_transcodes=2,
            max_parallel_audio_transcodes=8,
        )
    ]
    db.rows["transcode_tasks"] = [
        _on_gpu("txt_gpu", "gpu_a"),
        _task("txt_cpu", status=TranscodeTaskStatus.IN_PROGRESS, pool=TranscodePool.CPU),
        _task("txt_audio_1", status=TranscodeTaskStatus.IN_PROGRESS, pool=TranscodePool.AUDIO),
        _task("txt_audio_2", status=TranscodeTaskStatus.QUEUED, pool=TranscodePool.AUDIO),
        _task("txt_done", status=TranscodeTaskStatus.DONE),
    ]
    disabled = _gpu("gpu_off", max_concurrent_tasks=4)
    disabled.enabled = False
    db.rows["gpus"] = [_gpu("gpu_a", max_concurrent_tasks=2), _gpu("gpu_b"), disabled]
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get("/api/transcodes/stats", headers=_auth(token))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["gpus_total"] == 3
    # gpu_a has 1 of 2 slots free, gpu_b 1 of 1; the disabled device is not usable.
    assert body["gpus_available"] == 2
    assert (body["gpu_slots_in_use"], body["gpu_slots_total"]) == (1, 3)
    assert (body["cpu_in_use"], body["max_parallel_cpu"]) == (1, 2)
    assert (body["audio_in_use"], body["max_parallel_audio"]) == (2, 8)
    assert body["max_parallel"] == 16


def test_stats_full_device_is_not_available(signing_key: bytes) -> None:
    db = FakeSession()
    db.rows["transcode_tasks"] = [_on_gpu("txt_a", "gpu_a"), _on_gpu("txt_b", "gpu_a")]
    db.rows["gpus"] = [_gpu("gpu_a", max_concurrent_tasks=2)]
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        body = c.get("/api/transcodes/stats", headers=_auth(token)).json()
    assert body["gpus_available"] == 0
    assert (body["gpu_slots_in_use"], body["gpu_slots_total"]) == (2, 2)


def test_stats_empty_db_all_zero(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get("/api/transcodes/stats", headers=_auth(token))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["tasks_by_status"] == {}
    assert body["total_tasks"] == 0
    assert body["gpus_total"] == 0
    assert body["gpus_available"] == 0


def test_stats_requires_jwt(signing_key: bytes) -> None:
    """No Authorization header falls back to the guest account (read-only route)."""
    app, _ = _make_app(signing_key, _guest_seeded_db())
    with TestClient(app) as c:
        r = c.get("/api/transcodes/stats")
    assert r.status_code == 200


def test_workers_lists_only_in_progress_with_gpu(signing_key: bytes) -> None:
    db = FakeSession()
    db.rows["transcode_tasks"] = [
        _task(
            "txt_run_gpu",
            status=TranscodeTaskStatus.IN_PROGRESS,
            source_track_id="trk_a",
            pool=TranscodePool.GPU,
            gpu_id="gpu_1",
        ),
        _task("txt_run_cpu", status=TranscodeTaskStatus.IN_PROGRESS, source_track_id="trk_b", pool=TranscodePool.CPU),
        _task("txt_queued", status=TranscodeTaskStatus.QUEUED),
        _task("txt_done", status=TranscodeTaskStatus.DONE),
    ]
    db.rows["gpus"] = [_gpu("gpu_1")]
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get("/api/transcodes/workers", headers=_auth(token))
    assert r.status_code == 200, r.text
    workers = {w["task_id"]: w for w in r.json()}
    assert set(workers) == {"txt_run_gpu", "txt_run_cpu"}  # only in-progress
    assert workers["txt_run_gpu"]["gpu_id"] == "gpu_1"
    assert workers["txt_run_cpu"]["gpu_id"] is None
    assert workers["txt_run_gpu"]["source_track_id"] == "trk_a"


def test_workers_show_gpu_and_pool_per_task(signing_key: bytes) -> None:
    db = FakeSession()
    db.rows["transcode_tasks"] = [
        _on_gpu("txt_gpu_a", "gpu_1"),
        _on_gpu("txt_gpu_b", "gpu_1"),
        _task("txt_cpu", status=TranscodeTaskStatus.IN_PROGRESS, pool=TranscodePool.CPU),
        _task("txt_audio", status=TranscodeTaskStatus.IN_PROGRESS, pool=TranscodePool.AUDIO),
        _task("txt_move", status=TranscodeTaskStatus.IN_PROGRESS),
    ]
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get("/api/transcodes/workers", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert {w["task_id"]: (w["gpu_id"], w["pool"]) for w in r.json()} == {
        "txt_gpu_a": ("gpu_1", "gpu"),
        "txt_gpu_b": ("gpu_1", "gpu"),
        "txt_cpu": (None, "cpu"),
        "txt_audio": (None, "audio"),
        "txt_move": (None, None),
    }


def test_workers_empty_when_nothing_running(signing_key: bytes) -> None:
    db = FakeSession()
    db.rows["transcode_tasks"] = [_task("txt_q", status=TranscodeTaskStatus.QUEUED)]
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get("/api/transcodes/workers", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json() == []


def test_workers_requires_jwt(signing_key: bytes) -> None:
    """No Authorization header falls back to the guest account (read-only route)."""
    app, _ = _make_app(signing_key, _guest_seeded_db())
    with TestClient(app) as c:
        r = c.get("/api/transcodes/workers")
    assert r.status_code == 200


def test_retry_failed_requeues_and_resets(signing_key: bytes) -> None:
    db = FakeSession()
    failed = _task("txt_f", status=TranscodeTaskStatus.FAILED)
    failed.progress_pct = 47
    failed.last_error = "boom"
    failed.claimed_by = "transcoder-xyz"
    failed.claim_heartbeat_at = datetime.now(UTC)
    failed.started_at = datetime.now(UTC)
    failed.attempts = 2
    db.rows["transcode_tasks"] = [failed]
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.post("/api/transcodes/txt_f/retry", headers=_auth(token))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "queued"
    assert body["progress_pct"] == 0
    assert body["last_error"] is None
    assert body["claimed_by"] is None
    assert body["claim_heartbeat_at"] is None
    assert body["started_at"] is None  # the retry's own claim sets it again
    assert body["attempts"] == 2  # preserved for audit
    assert db.rows["transcode_tasks"][0].status == TranscodeTaskStatus.QUEUED


@pytest.mark.parametrize("app_status", [SessionApplicationStatus.FAILED, SessionApplicationStatus.DONE_PARTIAL])
def test_retry_reopens_a_settled_session_application(signing_key: bytes, app_status: SessionApplicationStatus) -> None:
    """The application was settled when its last task failed. Retrying puts it
    back to running (completed_at cleared), as re-applying the session does,
    so the job reads as transcoding again and the aggregate settles it afresh
    when the retry finishes."""
    from arm_backend.job_views import _summarize_transcode_progress

    db = FakeSession()
    application = SessionApplication(
        id="sap_1",
        session_id="ses_1",
        job_id="job_1",
        status=app_status,
        completed_at=datetime.now(UTC),
    )
    db.rows["session_applications"] = [application]
    db.rows["transcode_tasks"] = [
        _task("txt_done", status=TranscodeTaskStatus.DONE),
        _task("txt_f", status=TranscodeTaskStatus.FAILED),
    ]
    hub = _CapturingHub()
    app, token = _make_app(signing_key, db, hub=hub)
    with TestClient(app) as c:
        r = c.post("/api/transcodes/txt_f/retry", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert application.status == SessionApplicationStatus.RUNNING
    assert application.completed_at is None
    assert [(e["event_type"], e["payload"]) for e in hub.events] == [
        ("task.retried", {"task_id": "txt_f", "session_application_id": "sap_1"})
    ]
    summary = _summarize_transcode_progress([application], db.rows["transcode_tasks"])
    assert summary is not None and summary.state == "transcoding"


def test_retry_leaves_a_running_session_application_running(signing_key: bytes) -> None:
    """Another task of the session is still encoding: nothing to reopen."""
    db = FakeSession()
    application = SessionApplication(
        id="sap_1", session_id="ses_1", job_id="job_1", status=SessionApplicationStatus.RUNNING
    )
    db.rows["session_applications"] = [application]
    db.rows["transcode_tasks"] = [
        _task("txt_run", status=TranscodeTaskStatus.IN_PROGRESS),
        _task("txt_f", status=TranscodeTaskStatus.FAILED),
    ]
    app, token = _make_app(signing_key, db, hub=_CapturingHub())
    with TestClient(app) as c:
        r = c.post("/api/transcodes/txt_f/retry", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert application.status == SessionApplicationStatus.RUNNING


def test_retry_non_failed_409(signing_key: bytes) -> None:
    db = FakeSession()
    db.rows["transcode_tasks"] = [_task("txt_run", status=TranscodeTaskStatus.IN_PROGRESS)]
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.post("/api/transcodes/txt_run/retry", headers=_auth(token))
    assert r.status_code == 409, r.text
    assert "in_progress" in r.json()["detail"]


def test_retry_of_a_task_on_a_disabled_track_409(signing_key: bytes) -> None:
    """A disabled track's work is cancelled; retrying it would queue a task (and a stage) nothing may run."""
    from arm_common import Track, TrackKind, TrackStatus

    db = FakeSession()
    db.rows["transcode_tasks"] = [_task("txt_f", status=TranscodeTaskStatus.FAILED)]
    db.rows["tracks"] = [
        Track(
            id="trk_1",
            job_id="job_1",
            kind=TrackKind.VIDEO_TITLE,
            index=1,
            source_ref="1",
            status=TrackStatus.DONE,
            excluded=True,
        )
    ]
    app, token = _make_app(signing_key, db, hub=_CapturingHub())
    with TestClient(app) as c:
        r = c.post("/api/transcodes/txt_f/retry", headers=_auth(token))
    assert r.status_code == 409, r.text
    assert r.json()["detail"] == "the task's track is disabled; enable it to transcode it again"
    assert db.rows["transcode_tasks"][0].status == TranscodeTaskStatus.FAILED
    assert db.rows.get("track_stages", []) == []


def test_retry_unknown_404(signing_key: bytes) -> None:
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.post("/api/transcodes/txt_nope/retry", headers=_auth(token))
    assert r.status_code == 404


def test_retry_requires_jwt(signing_key: bytes) -> None:
    """No Authorization header falls back to the guest account; retry is a
    write route, so guest gets 403, not 401."""
    app, _ = _make_app(signing_key, _guest_seeded_db())
    with TestClient(app) as c:
        r = c.post("/api/transcodes/txt_x/retry")
    assert r.status_code == 403
    assert r.json()["detail"] == "read-only role: write access required"


def _write_task_log(log_dir: Path, task_id: str, lines: list[str]) -> None:
    p = log_dir / f"arm-transcode-{task_id[-12:]}.log"
    p.write_text("".join(line if line.endswith("\n") else line + "\n" for line in lines), encoding="utf-8")


def test_log_streams_task_file(signing_key: bytes, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tx_router, "LOG_DIR", tmp_path)
    db = FakeSession()
    db.rows["transcode_tasks"] = [_task("txt_log000000001", status=TranscodeTaskStatus.DONE)]
    _write_task_log(tmp_path, "txt_log000000001", ["line one", "line two"])
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get("/api/transcodes/txt_log000000001/log", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert "line one" in r.text and "line two" in r.text


def test_log_unknown_task_404(signing_key: bytes, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tx_router, "LOG_DIR", tmp_path)
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get("/api/transcodes/txt_missing0001/log", headers=_auth(token))
    assert r.status_code == 404


def test_log_task_exists_no_file_404(signing_key: bytes, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tx_router, "LOG_DIR", tmp_path)
    db = FakeSession()
    db.rows["transcode_tasks"] = [_task("txt_nofile00001", status=TranscodeTaskStatus.DONE)]
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get("/api/transcodes/txt_nofile00001/log", headers=_auth(token))
    assert r.status_code == 404
    assert "no transcoder log" in r.json()["detail"]


def test_log_respects_limit_cap(signing_key: bytes, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tx_router, "LOG_DIR", tmp_path)
    db = FakeSession()
    db.rows["transcode_tasks"] = [_task("txt_cap000000001", status=TranscodeTaskStatus.DONE)]
    _write_task_log(tmp_path, "txt_cap000000001", ["a", "b", "c"])
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get("/api/transcodes/txt_cap000000001/log?limit=2", headers=_auth(token))
    assert r.status_code == 200, r.text
    # only the first 2 lines are streamed
    assert r.text.count("\n") == 2


def test_log_gives_the_connection_back_before_the_read(signing_key: bytes, monkeypatch: pytest.MonkeyPatch) -> None:
    """The read can be slow on a network share; the request must not hold its pooled connection through it."""
    db = FakeSession()
    db.rows["transcode_tasks"] = [_task("txt_ord000000001", status=TranscodeTaskStatus.DONE)]

    async def _read(_path: Path, _cap: int) -> bytes:
        db.call_log.append("read")
        return b"line\n"

    monkeypatch.setattr(tx_router, "read_file_log", _read)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get("/api/transcodes/txt_ord000000001/log", headers=_auth(token))

    assert r.status_code == 200, r.text
    reads = db.call_log.index("read")
    last_query = max(i for i, call in enumerate(db.call_log[:reads]) if call == "execute")
    assert "commit" in db.call_log[last_query:reads]


def test_log_answers_503_when_the_read_does_not_finish(signing_key: bytes, monkeypatch: pytest.MonkeyPatch) -> None:
    async def _stuck(_path: Path, _cap: int) -> bytes:
        raise LogReadTimeout("log storage did not answer within 10 s")

    db = FakeSession()
    db.rows["transcode_tasks"] = [_task("txt_slow00000001", status=TranscodeTaskStatus.DONE)]
    monkeypatch.setattr(tx_router, "read_file_log", _stuck)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get("/api/transcodes/txt_slow00000001/log", headers=_auth(token))

    assert r.status_code == 503
    assert r.json()["detail"] == "log storage did not answer within 10 s"


def test_log_zip_returns_zip(signing_key: bytes, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import io
    import zipfile

    monkeypatch.setattr(tx_router, "LOG_DIR", tmp_path)
    db = FakeSession()
    db.rows["transcode_tasks"] = [_task("txt_zip000000001", status=TranscodeTaskStatus.DONE)]
    _write_task_log(tmp_path, "txt_zip000000001", ["zipline"])
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get("/api/transcodes/txt_zip000000001/log.zip", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.headers["content-type"] == "application/zip"
    zf = zipfile.ZipFile(io.BytesIO(r.content))
    assert zf.namelist() == ["arm-transcode-zip000000001.log"]
    assert b"zipline" in zf.read("arm-transcode-zip000000001.log")


def test_log_zip_reads_the_log_off_the_event_loop(
    signing_key: bytes, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """/logs is often a network share: the blocking read runs in a worker
    thread, where there is no running event loop, so one slow download can't
    stall every other request."""
    import asyncio

    loop_running: list[bool] = []

    def spy(path: Path) -> list[str]:
        try:
            asyncio.get_running_loop()
            loop_running.append(True)
        except RuntimeError:
            loop_running.append(False)
        return ["zipline\n"]

    monkeypatch.setattr(tx_router, "LOG_DIR", tmp_path)
    monkeypatch.setattr(tx_router, "file_log_slice", spy)
    db = FakeSession()
    db.rows["transcode_tasks"] = [_task("txt_zip000000002", status=TranscodeTaskStatus.DONE)]
    _write_task_log(tmp_path, "txt_zip000000002", ["zipline"])
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get("/api/transcodes/txt_zip000000002/log.zip", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert loop_running == [False]


def test_log_zip_no_file_404(signing_key: bytes, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tx_router, "LOG_DIR", tmp_path)
    db = FakeSession()
    db.rows["transcode_tasks"] = [_task("txt_zipno000001", status=TranscodeTaskStatus.DONE)]
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get("/api/transcodes/txt_zipno000001/log.zip", headers=_auth(token))
    assert r.status_code == 404


def test_log_requires_jwt(signing_key: bytes, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """No Authorization header falls back to the guest account (read-only
    route). No transcode_task row seeded, so it 404s same as it would for an
    authenticated caller — the point is it's not a 401."""
    monkeypatch.setattr(tx_router, "LOG_DIR", tmp_path)
    app, _ = _make_app(signing_key, _guest_seeded_db())
    with TestClient(app) as c:
        r = c.get("/api/transcodes/txt_x/log")
    assert r.status_code == 404


def test_log_zip_respects_entry_line_cap(signing_key: bytes, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import io
    import zipfile

    monkeypatch.setattr(tx_router, "LOG_DIR", tmp_path)
    monkeypatch.setattr(settings, "ARM_LOG_ZIP_PER_ENTRY_LINE_CAP", 2)  # cheap cap for the test
    db = FakeSession()
    db.rows["transcode_tasks"] = [_task("txt_zipcap000001", status=TranscodeTaskStatus.DONE)]
    _write_task_log(tmp_path, "txt_zipcap000001", ["x1", "x2", "x3", "x4"])
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get("/api/transcodes/txt_zipcap000001/log.zip", headers=_auth(token))
    assert r.status_code == 200, r.text
    zf = zipfile.ZipFile(io.BytesIO(r.content))
    content = zf.read("arm-transcode-zipcap000001.log").decode()
    assert content.count("\n") == 2  # capped at ARM_LOG_ZIP_PER_ENTRY_LINE_CAP lines


def test_log_zip_respects_entry_byte_cap(signing_key: bytes, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import io
    import zipfile

    monkeypatch.setattr(tx_router, "LOG_DIR", tmp_path)
    monkeypatch.setattr(settings, "ARM_LOG_ZIP_PER_ENTRY_BYTE_CAP", 3)
    db = FakeSession()
    db.rows["transcode_tasks"] = [_task("txt_zipbyte00001", status=TranscodeTaskStatus.DONE)]
    _write_task_log(tmp_path, "txt_zipbyte00001", ["ab", "cd"])
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get("/api/transcodes/txt_zipbyte00001/log.zip", headers=_auth(token))
    assert r.status_code == 200, r.text
    zf = zipfile.ZipFile(io.BytesIO(r.content))
    assert zf.read("arm-transcode-zipbyte00001.log").decode() == "ab\n"


def test_log_zip_terminates_the_last_line(signing_key: bytes, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import io
    import zipfile

    monkeypatch.setattr(tx_router, "LOG_DIR", tmp_path)
    db = FakeSession()
    db.rows["transcode_tasks"] = [_task("txt_zipterm00001", status=TranscodeTaskStatus.DONE)]
    (tmp_path / "arm-transcode-zipterm00001.log").write_text("one\ntwo", encoding="utf-8")
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get("/api/transcodes/txt_zipterm00001/log.zip", headers=_auth(token))
    assert r.status_code == 200, r.text
    zf = zipfile.ZipFile(io.BytesIO(r.content))
    assert zf.read("arm-transcode-zipterm00001.log").decode() == "one\ntwo\n"


class _UnopenableFile:
    name = "arm-transcode-unopenable1.log"

    def is_file(self) -> bool:
        return True

    def open(self, *_a: object, **_k: object) -> object:
        raise OSError("permission denied")


def test_log_limit_zero_streams_nothing(signing_key: bytes, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tx_router, "LOG_DIR", tmp_path)
    db = FakeSession()
    db.rows["transcode_tasks"] = [_task("txt_limzero00001", status=TranscodeTaskStatus.DONE)]
    _write_task_log(tmp_path, "txt_limzero00001", ["a", "b"])
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get("/api/transcodes/txt_limzero00001/log?limit=0", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.text == ""


def test_log_open_error_streams_nothing(signing_key: bytes, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tx_router, "_transcode_log_path", lambda _tid: _UnopenableFile())
    db = FakeSession()
    db.rows["transcode_tasks"] = [_task("txt_openerr00001", status=TranscodeTaskStatus.DONE)]
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get("/api/transcodes/txt_openerr00001/log", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.text == ""


def test_log_zip_open_error_writes_an_empty_entry(signing_key: bytes, monkeypatch: pytest.MonkeyPatch) -> None:
    import io
    import zipfile

    monkeypatch.setattr(tx_router, "_transcode_log_path", lambda _tid: _UnopenableFile())
    db = FakeSession()
    db.rows["transcode_tasks"] = [_task("txt_zipopenerr01", status=TranscodeTaskStatus.DONE)]
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get("/api/transcodes/txt_zipopenerr01/log.zip", headers=_auth(token))
    assert r.status_code == 200, r.text
    zf = zipfile.ZipFile(io.BytesIO(r.content))
    assert zf.namelist() == ["arm-transcode-unopenable1.log"]
    assert zf.read("arm-transcode-unopenable1.log") == b""


def test_log_zip_unknown_task_404(signing_key: bytes, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tx_router, "LOG_DIR", tmp_path)
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    with TestClient(app) as c:
        r = c.get("/api/transcodes/txt_zipmissing/log.zip", headers=_auth(token))
    assert r.status_code == 404


def test_log_zip_requires_jwt(signing_key: bytes, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """No Authorization header falls back to the guest account (read-only
    route). No transcode_task row seeded, so it 404s same as it would for an
    authenticated caller — the point is it's not a 401."""
    monkeypatch.setattr(tx_router, "LOG_DIR", tmp_path)
    app, _ = _make_app(signing_key, _guest_seeded_db())
    with TestClient(app) as c:
        r = c.get("/api/transcodes/txt_x/log.zip")
    assert r.status_code == 404


def test_list_transcodes_populates_job_id(signing_key: bytes) -> None:
    """GET /api/transcodes resolves job_id via the task's SessionApplication."""
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    db.rows["transcode_tasks"] = [
        _task("txt_j1", status=TranscodeTaskStatus.QUEUED, session_application_id="sap_j1"),
    ]
    db.rows["session_applications"] = [
        SessionApplication(
            id="sap_j1",
            session_id="ses_1",
            job_id="job_01JZXR7K3M5Q8N4VWA0000000J",
            status=SessionApplicationStatus.QUEUED,
        )
    ]
    with TestClient(app) as client:
        r = client.get("/api/transcodes", headers=_auth(token))
    assert r.status_code == 200
    tasks = r.json()
    assert tasks, "expected at least one task"
    assert tasks[0]["job_id"] == "job_01JZXR7K3M5Q8N4VWA0000000J"


def test_list_transcodes_job_id_none_when_no_application(signing_key: bytes) -> None:
    """job_id is None when the task's SessionApplication is not found."""
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    db.rows["transcode_tasks"] = [
        _task("txt_orphan2", status=TranscodeTaskStatus.QUEUED, session_application_id="sap_missing"),
    ]
    db.rows["session_applications"] = []
    with TestClient(app) as client:
        r = client.get("/api/transcodes", headers=_auth(token))
    assert r.status_code == 200
    tasks = r.json()
    assert tasks[0]["job_id"] is None


def _seed_encode_and_passthrough_queue(db: Any) -> None:
    """Two QUEUED tasks under an encode session, one under a passthrough one."""
    from arm_common import ContainerFormat, MediaType, Session, SessionApplication, SessionApplicationStatus
    from arm_common import TranscodePreset, TranscodeTask, TranscodeTaskStatus, TranscodeTool

    db.rows["session_applications"] = [
        SessionApplication(id="sap_enc", session_id="ses_enc", job_id="job_1", status=SessionApplicationStatus.QUEUED),
        SessionApplication(id="sap_pt", session_id="ses_pt", job_id="job_1", status=SessionApplicationStatus.QUEUED),
    ]
    db.rows["sessions"] = [
        Session(
            id=sid,
            name=sid,
            media_type=MediaType.MOVIE,
            rip_preset_id="rpr_x",
            transcode_preset_id=preset,
            output_path_template="{title}",
        )
        for sid, preset in (("ses_enc", "tpr_enc"), ("ses_pt", None))
    ]
    db.rows["transcode_presets"] = [
        TranscodePreset(
            id="tpr_enc",
            name="enc",
            media_type=MediaType.MOVIE,
            tool=TranscodeTool.HANDBRAKE,
            preset_ref="H.265 MKV 1080p30",
            container=ContainerFormat.MKV,
        )
    ]
    db.rows["transcode_tasks"] = [
        TranscodeTask(id=tid, session_application_id=sap, source_track_id="trk_1", status=TranscodeTaskStatus.QUEUED)
        for tid, sap in (("txt_e1", "sap_enc"), ("txt_e2", "sap_enc"), ("txt_p", "sap_pt"))
    ]


def test_delete_failed_task_removes_its_partial_output(
    signing_key: bytes, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tx_router.settings, "MEDIA_ROOT", str(tmp_path))
    partial = tmp_path / "Movie.mkv.arm-inprogress"
    partial.write_text("half")
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    failed = _task("txt_f", status=TranscodeTaskStatus.FAILED)
    failed.output_path = "Movie.mkv"
    db.rows["transcode_tasks"] = [failed]
    with TestClient(app) as client:
        r = client.delete("/api/transcodes/txt_f", headers=_auth(token))
    assert r.status_code == 204
    assert not partial.exists()


def test_delete_keeps_a_partial_output_a_running_task_writes(
    signing_key: bytes, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failed attempt and its retry name one path; the retry's file is not the failed row's to delete."""
    monkeypatch.setattr(tx_router.settings, "MEDIA_ROOT", str(tmp_path))
    partial = tmp_path / "Movie.mkv.arm-inprogress"
    partial.write_text("the retry's encode")
    db = FakeSession()
    app, token = _make_app(signing_key, db)
    failed = _task("txt_f", status=TranscodeTaskStatus.FAILED)
    retry = _task("txt_r", status=TranscodeTaskStatus.IN_PROGRESS)
    failed.output_path = retry.output_path = "Movie.mkv"
    db.rows["transcode_tasks"] = [failed, retry]
    with TestClient(app) as client:
        r = client.delete("/api/transcodes/txt_f", headers=_auth(token))
    assert r.status_code == 204
    assert partial.exists()
