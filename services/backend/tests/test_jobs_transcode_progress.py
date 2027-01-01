"""Tests for the `transcode_progress` summary attached to `JobView`."""

from __future__ import annotations

from pathlib import Path

import pytest

from arm_common import DiscType, JobStatus
from arm_common.schemas.jobs import JobView, TranscodeProgressSummary


def test_transcode_progress_summary_shape() -> None:
    s = TranscodeProgressSummary(state="done", tasks_total=2, tasks_done=2, tasks_failed=0, percent=100.0)
    assert s.model_dump() == {
        "state": "done",
        "tasks_total": 2,
        "tasks_done": 2,
        "tasks_failed": 0,
        "percent": 100.0,
        "tasks_cancellable": 0,
    }


def test_jobview_transcode_progress_defaults_none() -> None:
    view = JobView(
        id="job_x",
        drive_id="drv_x",
        disc_type=DiscType.BLURAY,
        status=JobStatus.RIPPED,
        title="X",
        year=2000,
        metadata_json={},
        resumed_from_crash=False,
    )
    assert view.transcode_progress is None


from arm_common import (  # noqa: E402
    SessionApplication,
    ParkedReason,
    SessionApplicationStatus,
    TranscodePool,
    TranscodeTask,
    TranscodeTaskStatus,
)
from arm_backend.job_views import _summarize_transcode_progress  # noqa: E402


def _sa(sa_id: str, status: SessionApplicationStatus) -> SessionApplication:
    return SessionApplication(id=sa_id, session_id="ses_x", job_id="job_x", status=status)


def _task(task_id: str, sa_id: str, status: TranscodeTaskStatus, pct: int) -> TranscodeTask:
    return TranscodeTask(
        id=task_id,
        session_application_id=sa_id,
        source_track_id="trk_x",
        status=status,
        output_path="/media/x.mkv",
        attempts=0,
        progress_pct=pct,
    )


def test_no_session_apps_returns_none() -> None:
    assert _summarize_transcode_progress([], []) is None


def test_running_session_is_transcoding() -> None:
    sa = _sa("sap_1", SessionApplicationStatus.RUNNING)
    tasks = [
        _task("txt_1", "sap_1", TranscodeTaskStatus.DONE, 100),
        _task("txt_2", "sap_1", TranscodeTaskStatus.IN_PROGRESS, 40),
    ]
    s = _summarize_transcode_progress([sa], tasks)
    assert s is not None
    assert s.state == "transcoding"
    assert s.tasks_total == 2
    assert s.tasks_done == 1
    assert s.percent == 70.0


def test_tasks_cancellable_counts_queued_and_running_tasks() -> None:
    """The count the job's cancel-transcode action is gated on: in progress
    and queued (spawned in any pool or held by the dispatcher), not finished ones."""
    sa = _sa("sap_1", SessionApplicationStatus.RUNNING)
    tasks = [
        _task("txt_1", "sap_1", TranscodeTaskStatus.DONE, 100),
        _task("txt_2", "sap_1", TranscodeTaskStatus.IN_PROGRESS, 40),
        _task("txt_3", "sap_1", TranscodeTaskStatus.QUEUED, 0),
        _task("txt_4", "sap_1", TranscodeTaskStatus.FAILED, 0),
        _task("txt_5", "sap_1", TranscodeTaskStatus.QUEUED, 0),
        _task("txt_6", "sap_1", TranscodeTaskStatus.QUEUED, 0),
    ]
    tasks[2].pool = TranscodePool.CPU
    tasks[5].pool = TranscodePool.AUDIO
    s = _summarize_transcode_progress([sa], tasks)
    assert s is not None
    assert s.tasks_cancellable == 4


def test_all_done_is_done() -> None:
    sa = _sa("sap_1", SessionApplicationStatus.DONE)
    tasks = [
        _task("txt_1", "sap_1", TranscodeTaskStatus.DONE, 100),
        _task("txt_2", "sap_1", TranscodeTaskStatus.DONE, 100),
    ]
    s = _summarize_transcode_progress([sa], tasks)
    assert s is not None
    assert s.state == "done"
    assert s.tasks_done == 2 and s.tasks_total == 2 and s.percent == 100.0
    assert s.tasks_cancellable == 0


def test_done_partial_is_done_partial() -> None:
    sa = _sa("sap_1", SessionApplicationStatus.DONE_PARTIAL)
    tasks = [
        _task("txt_1", "sap_1", TranscodeTaskStatus.DONE, 100),
        _task("txt_2", "sap_1", TranscodeTaskStatus.FAILED, 0),
    ]
    s = _summarize_transcode_progress([sa], tasks)
    assert s is not None
    assert s.state == "done_partial"
    assert s.tasks_done == 1 and s.tasks_total == 2


def test_all_failed_is_failed() -> None:
    sa = _sa("sap_1", SessionApplicationStatus.FAILED)
    tasks = [_task("txt_1", "sap_1", TranscodeTaskStatus.FAILED, 0)]
    s = _summarize_transcode_progress([sa], tasks)
    assert s is not None
    assert s.state == "failed"


def test_multi_session_conflict_done_plus_queued_is_transcoding() -> None:
    # Proves we aggregate ALL session_apps, not the latest. A prior DONE app
    # plus a newer QUEUED app (non-colliding outputs) => still transcoding.
    done_sa = _sa("sap_done", SessionApplicationStatus.DONE)
    queued_sa = _sa("sap_q", SessionApplicationStatus.QUEUED)
    tasks = [
        _task("txt_d", "sap_done", TranscodeTaskStatus.DONE, 100),
        _task("txt_q", "sap_q", TranscodeTaskStatus.QUEUED, 0),
    ]
    s = _summarize_transcode_progress([done_sa, queued_sa], tasks)
    assert s is not None
    assert s.state == "transcoding"


def test_zero_task_queued_session_absorbed_as_done() -> None:
    # Rip-only / all-excluded: QUEUED with 0 tasks is a deadlock in the
    # session subsystem; the read projection absorbs it as terminal/done.
    sa = _sa("sap_1", SessionApplicationStatus.QUEUED)
    s = _summarize_transcode_progress([sa], [])
    assert s is not None
    assert s.state == "done"
    assert s.tasks_total == 0 and s.tasks_done == 0 and s.percent == 100.0


def test_waiting_identify_zero_task_is_not_terminal() -> None:
    # 0 tasks but genuinely waiting — must NOT be treated as done.
    sa = _sa("sap_1", SessionApplicationStatus.WAITING_IDENTIFY)
    s = _summarize_transcode_progress([sa], [])
    assert s is not None
    assert s.state == "transcoding"


def test_settled_parked_app_is_left_out_of_the_rollup() -> None:
    """On a ripped job the drain already ran, so a WAITING_IDENTIFY
    app with no tasks is parked, not in flight: no transcode state at all
    when it is the only app, and it does not hold others at "transcoding"."""
    parked = _sa("sap_1", SessionApplicationStatus.WAITING_IDENTIFY)
    assert _summarize_transcode_progress([parked], [], parked_settled=True) is None
    done = _sa("sap_2", SessionApplicationStatus.DONE)
    s = _summarize_transcode_progress(
        [parked, done], [_task("txt_1", "sap_2", TranscodeTaskStatus.DONE, 100)], parked_settled=True
    )
    assert s is not None and s.state == "done" and s.tasks_total == 1


def test_cancelled_app_with_no_tasks_is_left_out_of_the_rollup() -> None:
    """A withdrawn parked application never transcoded anything: alone it
    gives no transcode state (not "done 0/0"), and beside others it adds
    nothing. One with tasks still counts."""
    cancelled = _sa("sap_1", SessionApplicationStatus.CANCELLED)
    assert _summarize_transcode_progress([cancelled], []) is None
    done = _sa("sap_2", SessionApplicationStatus.DONE)
    s = _summarize_transcode_progress([cancelled, done], [_task("txt_1", "sap_2", TranscodeTaskStatus.DONE, 100)])
    assert s is not None and s.state == "done" and s.tasks_total == 1
    s = _summarize_transcode_progress([cancelled], [_task("txt_2", "sap_1", TranscodeTaskStatus.FAILED, 0)])
    assert s is not None and s.tasks_total == 1


def test_parked_apps_settle_once_the_rip_is_over() -> None:
    """A parked app waiting on resolve (ripped_awaiting_identify, or an
    unidentified partial rip) is waiting on identity, not transcoding, so it
    is settled for the rollup like any other post-rip job's. A job that has
    not ripped yet still drains at rip-complete."""
    from arm_backend.job_views import _parked_apps_are_settled
    from arm_common import Job

    def job(status: JobStatus, metadata: dict[str, Any]) -> Job:
        return Job(id="job_1", drive_id=None, disc_type=DiscType.DVD, status=status, metadata_json=metadata)

    assert _parked_apps_are_settled(job(JobStatus.RIPPED_AWAITING_IDENTIFY, {}))
    assert _parked_apps_are_settled(job(JobStatus.RIPPED_PARTIAL, {"flags": {"unidentified": True}}))
    assert _parked_apps_are_settled(job(JobStatus.RIPPED_PARTIAL, {}))
    assert _parked_apps_are_settled(job(JobStatus.RIPPED, {}))
    assert not _parked_apps_are_settled(job(JobStatus.IDENTIFIED, {}))
    assert not _parked_apps_are_settled(job(JobStatus.AWAITING_USER_ID, {}))


import secrets  # noqa: E402
from typing import Any  # noqa: E402

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from arm_backend.db import get_session  # noqa: E402
from arm_backend.jwt_utils import issue_access_token  # noqa: E402
from arm_backend.routers import jobs as jobs_router  # noqa: E402
from arm_common import Job, User  # noqa: E402
from tests._fakes import FakeSession  # noqa: E402


class _NoopHub:
    async def emit(self, **_: Any) -> None:
        return None


def _make_app(db: FakeSession) -> tuple[FastAPI, str]:
    key = secrets.token_bytes(32)
    app = FastAPI()
    app.state.signing_key = key
    app.state.ws_hub = _NoopHub()
    app.include_router(jobs_router.router)

    async def _override() -> FakeSession:
        return db

    app.dependency_overrides[get_session] = _override
    token, _ = issue_access_token("usr_admin", "admin", key)
    return app, token


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _seed_admin(db: FakeSession) -> None:
    db.rows["users"] = [User(id="usr_admin", username="admin", password_hash="x", password_must_change=False)]


def _ripped_job(job_id: str) -> Job:
    return Job(
        id=job_id,
        drive_id="drv_x",
        disc_type=DiscType.BLURAY,
        title="X",
        year=2000,
        status=JobStatus.RIPPED,
        metadata_json={},
        resumed_from_crash=False,
    )


def test_list_surfaces_transcode_progress_done() -> None:
    db = FakeSession()
    _seed_admin(db)
    db.rows["jobs"] = [_ripped_job("job_01JZXR7K3M5Q8N4VWA00000010")]
    db.rows["session_applications"] = [_sa("sap_1", SessionApplicationStatus.DONE)]
    db.rows["session_applications"][0].job_id = "job_01JZXR7K3M5Q8N4VWA00000010"
    db.rows["transcode_tasks"] = [_task("txt_1", "sap_1", TranscodeTaskStatus.DONE, 100)]
    app, token = _make_app(db)
    with TestClient(app) as client:
        r = client.get("/api/jobs", headers=_auth(token))
    assert r.status_code == 200
    tp = r.json()[0]["transcode_progress"]
    assert tp["state"] == "done" and tp["tasks_done"] == 1


def test_list_job_without_session_has_null_transcode_progress() -> None:
    db = FakeSession()
    _seed_admin(db)
    db.rows["jobs"] = [_ripped_job("job_01JZXR7K3M5Q8N4VWA00000011")]
    app, token = _make_app(db)
    with TestClient(app) as client:
        r = client.get("/api/jobs", headers=_auth(token))
    assert r.status_code == 200
    assert r.json()[0]["transcode_progress"] is None


def test_list_empty_page_skips_session_lookup() -> None:
    # No jobs in the page → the `if job_ids:` block is skipped entirely
    # (the batched session_application lookup never runs).
    db = FakeSession()
    _seed_admin(db)
    db.rows["jobs"] = []
    app, token = _make_app(db)
    with TestClient(app) as client:
        r = client.get("/api/jobs", headers=_auth(token))
    assert r.status_code == 200
    assert r.json() == []


def test_detail_job_without_session_has_null_transcode_progress() -> None:
    db = FakeSession()
    _seed_admin(db)
    db.rows["jobs"] = [_ripped_job("job_01JZXR7K3M5Q8N4VWA00000021")]
    app, token = _make_app(db)
    with TestClient(app) as client:
        r = client.get("/api/jobs/job_01JZXR7K3M5Q8N4VWA00000021", headers=_auth(token))
    assert r.status_code == 200
    assert r.json()["job"]["transcode_progress"] is None


def test_detail_surfaces_transcode_progress() -> None:
    db = FakeSession()
    _seed_admin(db)
    job = _ripped_job("job_01JZXR7K3M5Q8N4VWA00000020")
    db.rows["jobs"] = [job]
    sa = _sa("sap_1", SessionApplicationStatus.RUNNING)
    sa.job_id = "job_01JZXR7K3M5Q8N4VWA00000020"
    db.rows["session_applications"] = [sa]
    db.rows["transcode_tasks"] = [
        _task("txt_1", "sap_1", TranscodeTaskStatus.DONE, 100),
        _task("txt_2", "sap_1", TranscodeTaskStatus.IN_PROGRESS, 50),
    ]
    app, token = _make_app(db)
    with TestClient(app) as client:
        r = client.get("/api/jobs/job_01JZXR7K3M5Q8N4VWA00000020", headers=_auth(token))
    assert r.status_code == 200
    tp = r.json()["job"]["transcode_progress"]
    assert tp["state"] == "transcoding" and tp["tasks_total"] == 2


from arm_common import TrackKind, TrackStatus  # noqa: E402
from arm_common.models import Track  # noqa: E402


def _track(track_id: str, job_id: str, source_ref: str) -> Track:
    return Track(
        id=track_id,
        job_id=job_id,
        kind=TrackKind.VIDEO_TITLE,
        index=0,
        source_ref=source_ref,
        status=TrackStatus.DONE,
        attempts=0,
        output_path=None,
        size_bytes=None,
        duration_seconds=None,
    )


def _task_for_track(task_id: str, sa_id: str, track_id: str, status: TranscodeTaskStatus) -> TranscodeTask:
    return TranscodeTask(
        id=task_id,
        session_application_id=sa_id,
        source_track_id=track_id,
        status=status,
        output_path="/media/x.mkv",
        attempts=0,
        progress_pct=0,
    )


def test_get_job_detail_populates_track_transcode_status() -> None:
    """Most-recent task per track (ULID order) populates transcode_status on TrackView."""
    db = FakeSession()
    _seed_admin(db)

    job_id = "job_01JZXR7K3M5Q8N4VWA00000030"
    job = _ripped_job(job_id)
    db.rows["jobs"] = [job]

    # Two tracks: A has tasks, B has none.
    track_a = _track("trk_01JZXR7K3M5Q8N4VWAAAAAAA0", job_id, "t:1")
    track_b = _track("trk_01JZXR7K3M5Q8N4VWAAAAAB0", job_id, "t:2")
    db.rows["tracks"] = [track_a, track_b]

    sa = _sa("sap_30", SessionApplicationStatus.DONE)
    sa.job_id = job_id
    db.rows["session_applications"] = [sa]

    # track_a: older task (smaller ULID id) status=done, newer task (greater ULID id) status=failed
    # ULID ids are lexicographically ordered: '...AAA' < '...ZZZ'
    task_old = _task_for_track(
        "txt_01JZXR7K3M5Q8N4VWAAAAAAAA",
        "sap_30",
        track_a.id,
        TranscodeTaskStatus.DONE,
    )
    task_new = _task_for_track(
        "txt_01JZXR7K3M5Q8N4VWAAAAAZZZ",
        "sap_30",
        track_a.id,
        TranscodeTaskStatus.FAILED,
    )
    task_old.fps, task_old.avg_fps = 99.0, 98.0
    task_new.fps, task_new.avg_fps = 45.7, 23.5
    db.rows["transcode_tasks"] = [task_old, task_new]

    app, token = _make_app(db)
    with TestClient(app) as client:
        r = client.get(f"/api/jobs/{job_id}", headers=_auth(token))

    assert r.status_code == 200
    tracks = {t["source_ref"]: t for t in r.json()["tracks"]}
    # Most-recent task (greater ULID id) wins → failed
    assert tracks["t:1"]["transcode_status"] == "failed"
    # The frame rate comes from the same task.
    assert (tracks["t:1"]["transcode_fps"], tracks["t:1"]["transcode_avg_fps"]) == (45.7, 23.5)
    # track_b has no task → None
    assert tracks["t:2"]["transcode_status"] is None
    assert (tracks["t:2"]["transcode_fps"], tracks["t:2"]["transcode_avg_fps"]) == (None, None)


def test_get_job_detail_keeps_the_newer_task_when_an_older_one_is_listed_after_it() -> None:
    """An older task seen after a newer one for the same track does not replace it."""
    db = FakeSession()
    _seed_admin(db)
    job_id = "job_01JZXR7K3M5Q8N4VWA00000031"
    db.rows["jobs"] = [_ripped_job(job_id)]
    track_a = _track("trk_01JZXR7K3M5Q8N4VWAAAAAAA1", job_id, "t:1")
    db.rows["tracks"] = [track_a]
    sa = _sa("sap_31", SessionApplicationStatus.DONE)
    sa.job_id = job_id
    db.rows["session_applications"] = [sa]
    task_old = _task_for_track("txt_01JZXR7K3M5Q8N4VWAAAAAAAA", "sap_31", track_a.id, TranscodeTaskStatus.DONE)
    task_new = _task_for_track("txt_01JZXR7K3M5Q8N4VWAAAAAZZZ", "sap_31", track_a.id, TranscodeTaskStatus.FAILED)
    task_old.fps, task_old.avg_fps = 99.0, 98.0
    task_new.fps, task_new.avg_fps = 45.7, 23.5
    db.rows["transcode_tasks"] = [task_new, task_old]

    app, token = _make_app(db)
    with TestClient(app) as client:
        r = client.get(f"/api/jobs/{job_id}", headers=_auth(token))

    assert r.status_code == 200
    track = r.json()["tracks"][0]
    assert track["transcode_status"] == "failed"
    assert (track["transcode_fps"], track["transcode_avg_fps"]) == (45.7, 23.5)


def test_summarize_includes_tasks_failed() -> None:
    """TranscodeProgressSummary.tasks_failed is populated and surfaced via the detail endpoint."""
    db = FakeSession()
    _seed_admin(db)

    job_id = "job_01JZXR7K3M5Q8N4VWA00000040"
    db.rows["jobs"] = [_ripped_job(job_id)]

    sa = _sa("sap_40", SessionApplicationStatus.DONE_PARTIAL)
    sa.job_id = job_id
    db.rows["session_applications"] = [sa]

    db.rows["transcode_tasks"] = [
        _task("txt_40a", "sap_40", TranscodeTaskStatus.DONE, 100),
        _task("txt_40b", "sap_40", TranscodeTaskStatus.FAILED, 0),
    ]

    app, token = _make_app(db)
    with TestClient(app) as client:
        r = client.get(f"/api/jobs/{job_id}", headers=_auth(token))

    assert r.status_code == 200
    tp = r.json()["job"]["transcode_progress"]
    assert tp["tasks_failed"] == 1
    assert tp["state"] == "done_partial"


def _parked_ids(view: dict) -> list[str]:
    return [parked["session_id"] for parked in view["parked_applications"]]


def _parked_seed(db: FakeSession, job_id: str) -> None:
    _seed_admin(db)
    db.rows["jobs"] = [_ripped_job(job_id)]
    rows = [
        ("sap_1", "ses_a", job_id, SessionApplicationStatus.WAITING_IDENTIFY),
        ("sap_2", "ses_b", job_id, SessionApplicationStatus.QUEUED),
        ("sap_3", "ses_c", job_id, SessionApplicationStatus.DONE),
        ("sap_4", "ses_d", "job_OTHER", SessionApplicationStatus.WAITING_IDENTIFY),
    ]
    db.rows["session_applications"] = [
        SessionApplication(id=i, session_id=s, job_id=j, status=st, overwrite=False) for i, s, j, st in rows
    ]


def test_list_and_detail_parked_ids_only_waiting_applications_for_the_job() -> None:
    job_id = "job_01JZXR7K3M5Q8N4VWA00000030"
    db = FakeSession()
    _parked_seed(db, job_id)
    app, token = _make_app(db)
    with TestClient(app) as client:
        listed = client.get("/api/jobs", headers=_auth(token)).json()
        detail = client.get(f"/api/jobs/{job_id}", headers=_auth(token)).json()
    row = next(j for j in listed if j["id"] == job_id)
    assert _parked_ids(row) == ["ses_a"]
    assert _parked_ids(detail["job"]) == ["ses_a"]


def test_parked_applications_empty_by_default() -> None:
    job_id = "job_01JZXR7K3M5Q8N4VWA00000031"
    db = FakeSession()
    _parked_seed(db, job_id)
    db.rows["session_applications"] = []
    app, token = _make_app(db)
    with TestClient(app) as client:
        detail = client.get(f"/api/jobs/{job_id}", headers=_auth(token)).json()
    assert _parked_ids(detail["job"]) == []


def test_parked_applications_ordered_by_created_at_none_last() -> None:
    from datetime import UTC, datetime

    job_id = "job_01JZXR7K3M5Q8N4VWA00000032"
    db = FakeSession()
    _seed_admin(db)
    db.rows["jobs"] = [_ripped_job(job_id)]
    waiting = SessionApplicationStatus.WAITING_IDENTIFY
    db.rows["session_applications"] = [
        SessionApplication(
            id="sap_1",
            session_id="ses_late",
            job_id=job_id,
            status=waiting,
            overwrite=False,
            created_at=datetime(2026, 1, 2, tzinfo=UTC),
        ),
        SessionApplication(id="sap_2", session_id="ses_none", job_id=job_id, status=waiting, overwrite=False),
        SessionApplication(
            id="sap_3",
            session_id="ses_early",
            job_id=job_id,
            status=waiting,
            overwrite=False,
            created_at=datetime(2026, 1, 1, tzinfo=UTC),
        ),
    ]
    app, token = _make_app(db)
    with TestClient(app) as client:
        detail = client.get(f"/api/jobs/{job_id}", headers=_auth(token)).json()
    assert _parked_ids(detail["job"]) == ["ses_early", "ses_late", "ses_none"]


def test_parked_applications_carry_the_parked_reason_and_detail() -> None:
    job_id = "job_01JZXR7K3M5Q8N4VWA00000034"
    db = FakeSession()
    _seed_admin(db)
    db.rows["jobs"] = [_ripped_job(job_id)]
    collision = {
        "output_path": "TV/Show/S01D01T01.mkv",
        "existing_task_id": "txt_other",
        "on_filesystem": False,
        "reason": "existing_task",
        "existing_job_id": "job_other",
    }
    waiting = SessionApplicationStatus.WAITING_IDENTIFY
    db.rows["session_applications"] = [
        SessionApplication(
            id="sap_1",
            session_id="ses_a",
            job_id=job_id,
            status=waiting,
            overwrite=False,
            parked_reason=ParkedReason.COLLISIONS,
            parked_detail={"encoder": None, "collisions": [collision]},
        ),
        SessionApplication(
            id="sap_2",
            session_id="ses_b",
            job_id=job_id,
            status=waiting,
            overwrite=False,
            parked_reason=ParkedReason.ENCODER_UNAVAILABLE,
            parked_detail={"encoder": "qsv_h265", "collisions": []},
        ),
        SessionApplication(id="sap_3", session_id="ses_c", job_id=job_id, status=waiting, overwrite=False),
        SessionApplication(
            id="sap_4",
            session_id="ses_d",
            job_id=job_id,
            status=waiting,
            overwrite=False,
            parked_reason=ParkedReason.NO_OUTPUTS,
            parked_detail={"excluded_count": 2, "unrouted_count": 1, "session_media_type": "movie"},
        ),
    ]
    app, token = _make_app(db)
    with TestClient(app) as client:
        detail = client.get(f"/api/jobs/{job_id}", headers=_auth(token)).json()
    no_facts = {
        "encoder": None,
        "collisions": [],
        "excluded_count": None,
        "unrouted_count": None,
        "template_error": None,
        "job_media_type": None,
        "session_media_type": None,
        "missing": None,
    }
    assert detail["job"]["parked_applications"] == [
        {
            "id": "sap_1",
            "session_id": "ses_a",
            "reason": "collisions",
            **no_facts,
            # Stored before collisions named their tracks and cause: those read as empty.
            "collisions": [{**collision, "existing_job": None, "track_ids": [], "cause": None}],
        },
        {
            "id": "sap_2",
            "session_id": "ses_b",
            "reason": "encoder_unavailable",
            **no_facts,
            "encoder": "qsv_h265",
        },
        {"id": "sap_3", "session_id": "ses_c", "reason": None, **no_facts},
        {
            "id": "sap_4",
            "session_id": "ses_d",
            "reason": "no_outputs",
            **no_facts,
            "excluded_count": 2,
            "unrouted_count": 1,
            "session_media_type": "movie",
        },
    ]


def test_ripped_job_with_only_a_parked_app_reads_no_transcode_state() -> None:
    """The detail view of a ripped job whose application
    stayed parked has no transcode_progress (not "transcoding 0/0") and
    still lists the parked session."""
    job_id = "job_01JZXR7K3M5Q8N4VWA00000033"
    db = FakeSession()
    _seed_admin(db)
    db.rows["jobs"] = [_ripped_job(job_id)]
    db.rows["session_applications"] = [
        SessionApplication(
            id="sap_1",
            session_id="ses_x",
            job_id=job_id,
            status=SessionApplicationStatus.WAITING_IDENTIFY,
            overwrite=False,
        )
    ]
    app, token = _make_app(db)
    with TestClient(app) as client:
        detail = client.get(f"/api/jobs/{job_id}", headers=_auth(token)).json()
        listed = client.get("/api/jobs", headers=_auth(token)).json()
    assert detail["job"]["transcode_progress"] is None
    assert _parked_ids(detail["job"]) == ["ses_x"]
    assert next(j for j in listed if j["id"] == job_id)["transcode_progress"] is None


def test_cancelling_a_ripped_jobs_only_parked_app_leaves_no_transcode_state() -> None:
    """Withdrawing the only parked application of a ripped job leaves it with
    no transcode progress, so it does not read as transcoded ("done 0/0")."""
    job_id = "job_01JZXR7K3M5Q8N4VWA00000034"
    db = FakeSession()
    _seed_admin(db)
    db.rows["jobs"] = [_ripped_job(job_id)]
    db.rows["session_applications"] = [
        SessionApplication(
            id="sap_1",
            session_id="ses_x",
            job_id=job_id,
            status=SessionApplicationStatus.WAITING_IDENTIFY,
            overwrite=False,
        )
    ]
    app, token = _make_app(db)
    with TestClient(app) as client:
        before = client.get(f"/api/jobs/{job_id}", headers=_auth(token)).json()
        cancelled = client.post(f"/api/jobs/{job_id}/transcode/sap_1/cancel", headers=_auth(token))
        after = client.get(f"/api/jobs/{job_id}", headers=_auth(token)).json()
        listed = client.get("/api/jobs", headers=_auth(token)).json()
    assert before["job"]["status"] == "ripped"
    assert before["job"]["transcode_progress"] is None
    assert [a["session_id"] for a in before["job"]["parked_applications"]] == ["ses_x"]
    assert cancelled.status_code == 200, cancelled.text
    assert after["job"]["status"] == "ripped"
    assert after["job"]["transcode_progress"] is None
    assert after["job"]["parked_applications"] == []
    assert next(j for j in listed if j["id"] == job_id)["transcode_progress"] is None


_QUEUED_JOB = "job_01JZXR7K3M5Q8N4VWA00000040"


def _seed_queued_job(db: FakeSession, *, pool: TranscodePool | None) -> None:
    db.rows["jobs"] = [_ripped_job(_QUEUED_JOB)]
    sa = _sa("sap_40", SessionApplicationStatus.RUNNING)
    sa.job_id = _QUEUED_JOB
    db.rows["session_applications"] = [sa]
    task = _task("txt_40", "sap_40", TranscodeTaskStatus.QUEUED, 0)
    task.pool = pool
    if pool == TranscodePool.GPU:
        task.gpu_id = "gpu_1"
    db.rows["transcode_tasks"] = [task]


@pytest.mark.parametrize(
    "pool",
    [None, TranscodePool.GPU, TranscodePool.CPU, TranscodePool.AUDIO],
    ids=["held", "spawned_gpu", "spawned_cpu", "spawned_audio"],
)
def test_list_and_detail_offer_cancel_not_delete_for_a_queued_task(pool: TranscodePool | None) -> None:
    """A queued task, held by the dispatcher or spawned in any pool, is cancellable
    and takes Delete away."""
    db = FakeSession()
    _seed_admin(db)
    _seed_queued_job(db, pool=pool)
    app, token = _make_app(db)
    with TestClient(app) as client:
        listed = client.get("/api/jobs", headers=_auth(token))
        detail = client.get(f"/api/jobs/{_QUEUED_JOB}", headers=_auth(token))
    for actions in (listed.json()[0]["actions"], detail.json()["job"]["actions"]):
        assert actions["can_cancel_transcode"] is True
        assert actions["can_delete"] is False


_TWO_APP_JOB = "job_01JZXR7K3M5Q8N4VWA00000050"


def test_a_running_task_on_a_jobs_second_application_blocks_delete() -> None:
    """The views and DELETE gather a job's tasks through every application, not
    only the first: app1's task is done, app2's is still running."""
    db = FakeSession()
    _seed_admin(db)
    db.rows["jobs"] = [_ripped_job(_TWO_APP_JOB)]
    db.rows["session_applications"] = [
        _sa("sap_51", SessionApplicationStatus.DONE),
        _sa("sap_52", SessionApplicationStatus.RUNNING),
    ]
    for sa in db.rows["session_applications"]:
        sa.job_id = _TWO_APP_JOB
    db.rows["transcode_tasks"] = [
        _task("txt_51", "sap_51", TranscodeTaskStatus.DONE, 100),
        _task("txt_52", "sap_52", TranscodeTaskStatus.IN_PROGRESS, 40),
    ]
    app, token = _make_app(db)
    with TestClient(app) as client:
        listed = client.get("/api/jobs", headers=_auth(token))
        detail = client.get(f"/api/jobs/{_TWO_APP_JOB}", headers=_auth(token))
        deleted = client.delete(f"/api/jobs/{_TWO_APP_JOB}", headers=_auth(token))
    assert listed.json()[0]["actions"]["can_delete"] is False
    assert detail.json()["job"]["actions"]["can_delete"] is False
    assert deleted.status_code == 409
    assert len(db.rows["jobs"]) == 1


_CANCEL_JOB = "job_01JZXR7K3M5Q8N4VWA00000020"


class _StopDispatcher:
    def __init__(self) -> None:
        self.stopped: list[str] = []

    def stop_in_background(self, task_id: str) -> None:
        self.stopped.append(task_id)


def _cancel_app(
    statuses: dict[str, TranscodeTaskStatus], *, spawned: frozenset[str] = frozenset(), dispatcher: bool = True
) -> tuple[FakeSession, FastAPI, str, _StopDispatcher]:
    """A ripped job with one running application holding `statuses`; the tasks in `spawned` have a pool."""
    db = FakeSession()
    _seed_admin(db)
    db.rows["jobs"] = [_ripped_job(_CANCEL_JOB)]
    sa = _sa("sap_1", SessionApplicationStatus.RUNNING)
    sa.job_id = _CANCEL_JOB
    db.rows["session_applications"] = [sa]
    tasks = [_task(tid, "sap_1", st, 0) for tid, st in statuses.items()]
    for t in tasks:
        if t.id in spawned or t.status == TranscodeTaskStatus.IN_PROGRESS:
            t.pool = TranscodePool.GPU
    db.rows["transcode_tasks"] = tasks
    app, token = _make_app(db)
    stopper = _StopDispatcher()
    if dispatcher:
        app.state.transcode_dispatcher = stopper
    return db, app, token, stopper


def _statuses(db: FakeSession) -> dict[str, TranscodeTaskStatus]:
    return {t.id: t.status for t in db.rows["transcode_tasks"]}


def test_cancel_transcodes_stops_running_tasks_deletes_held_ones_and_keeps_finished_ones() -> None:
    db, app, token, stopper = _cancel_app(
        {
            "txt_run": TranscodeTaskStatus.IN_PROGRESS,
            "txt_spawned": TranscodeTaskStatus.QUEUED,
            "txt_held": TranscodeTaskStatus.QUEUED,
            "txt_done": TranscodeTaskStatus.DONE,
            "txt_failed": TranscodeTaskStatus.FAILED,
        },
        spawned=frozenset({"txt_spawned"}),
    )
    with TestClient(app) as client:
        r = client.post(f"/api/jobs/{_CANCEL_JOB}/cancel-transcodes", headers=_auth(token))
    assert r.status_code == 200
    assert r.json()["id"] == _CANCEL_JOB
    assert stopper.stopped == ["txt_run", "txt_spawned"]
    assert _statuses(db) == {
        "txt_run": TranscodeTaskStatus.CANCELLED,
        "txt_spawned": TranscodeTaskStatus.CANCELLED,
        "txt_done": TranscodeTaskStatus.DONE,
        "txt_failed": TranscodeTaskStatus.FAILED,
    }
    assert db.rows["transcode_tasks"][0].last_error == "Stopped by admin"
    # No live task is left, so the application settled instead of waiting for the sweep.
    assert db.rows["session_applications"][0].status != SessionApplicationStatus.RUNNING


def test_cancel_transcodes_of_a_running_and_a_held_task_runs_the_settle_hooks_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The held task goes first, so the stop finds only terminal tasks left, settles the application and runs
    both settle hooks with the final outcome. Stopped first, the aggregate still saw the held QUEUED task: the
    outcome had no event, the hooks were no-ops, and the raw folder a remove-raw session asked for stayed."""
    from arm_backend import task_stop
    from tests._settle_hooks import assert_both_hooks_ran, record_settle_hooks

    calls = record_settle_hooks(monkeypatch, task_stop, task_stop)
    db, app, token, stopper = _cancel_app(
        {
            "txt_run": TranscodeTaskStatus.IN_PROGRESS,
            "txt_held": TranscodeTaskStatus.QUEUED,
            "txt_done": TranscodeTaskStatus.DONE,
        }
    )
    with TestClient(app) as client:
        r = client.post(f"/api/jobs/{_CANCEL_JOB}/cancel-transcodes", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert stopper.stopped == ["txt_run"]
    assert_both_hooks_ran(calls, "sap_1")
    assert calls[0][2].event_type is not None
    assert db.rows["session_applications"][0].status not in (
        SessionApplicationStatus.RUNNING,
        SessionApplicationStatus.WAITING_IDENTIFY,
    )


def test_cancel_transcodes_of_held_tasks_settles_the_application_cancelled() -> None:
    """The shared cancel path settles an application left with no task CANCELLED, never a FAILED husk."""
    db, app, token, stopper = _cancel_app({"txt_q": TranscodeTaskStatus.QUEUED}, dispatcher=False)
    with TestClient(app) as client:
        r = client.post(f"/api/jobs/{_CANCEL_JOB}/cancel-transcodes", headers=_auth(token))
    assert r.status_code == 200
    assert stopper.stopped == []
    assert db.rows["transcode_tasks"] == []
    assert db.rows["session_applications"][0].status == SessionApplicationStatus.CANCELLED


def test_cancel_transcodes_removes_the_partial_output_of_a_held_task(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A requeued task's earlier attempt left `<output>.arm-inprogress`; nothing names it once the row is gone."""
    monkeypatch.setattr(jobs_router.settings, "MEDIA_ROOT", str(tmp_path))
    db, app, token, _ = _cancel_app({"txt_q": TranscodeTaskStatus.QUEUED}, dispatcher=False)
    db.rows["transcode_tasks"][0].output_path = "Movie (2020)/Movie.mkv"
    partial = tmp_path / "Movie (2020)" / "Movie.mkv.arm-inprogress"
    partial.parent.mkdir()
    partial.write_text("half")
    with TestClient(app) as client:
        r = client.post(f"/api/jobs/{_CANCEL_JOB}/cancel-transcodes", headers=_auth(token))
    assert r.status_code == 200
    assert db.rows["transcode_tasks"] == []
    assert not partial.exists()


def test_cancel_transcodes_with_a_running_task_needs_the_dispatcher() -> None:
    db, app, token, _ = _cancel_app({"txt_run": TranscodeTaskStatus.IN_PROGRESS}, dispatcher=False)
    with TestClient(app) as client:
        r = client.post(f"/api/jobs/{_CANCEL_JOB}/cancel-transcodes", headers=_auth(token))
    assert r.status_code == 503
    assert _statuses(db) == {"txt_run": TranscodeTaskStatus.IN_PROGRESS}


def test_cancel_transcodes_withdraws_a_parked_session_as_cancelled() -> None:
    """A session parked on the job (waiting for identify) would transcode later: the cancel withdraws it too."""
    db, app, token, stopper = _cancel_app({"txt_q": TranscodeTaskStatus.QUEUED})
    parked = _sa("sap_parked", SessionApplicationStatus.WAITING_IDENTIFY)
    parked.job_id = _CANCEL_JOB
    db.rows["session_applications"].append(parked)
    with TestClient(app) as client:
        r = client.post(f"/api/jobs/{_CANCEL_JOB}/cancel-transcodes", headers=_auth(token))
    assert r.status_code == 200
    assert parked.status == SessionApplicationStatus.CANCELLED
    assert db.rows["transcode_tasks"] == []


def test_cancel_transcodes_of_only_a_parked_session_withdraws_it() -> None:
    db, app, token, _ = _cancel_app({"txt_done": TranscodeTaskStatus.DONE})
    parked = _sa("sap_parked", SessionApplicationStatus.WAITING_IDENTIFY)
    parked.job_id = _CANCEL_JOB
    db.rows["session_applications"].append(parked)
    with TestClient(app) as client:
        r = client.post(f"/api/jobs/{_CANCEL_JOB}/cancel-transcodes", headers=_auth(token))
    assert r.status_code == 200
    assert parked.status == SessionApplicationStatus.CANCELLED


@pytest.mark.parametrize("route", ["transcode/sap_held/cancel", "cancel-transcodes"])
@pytest.mark.parametrize("remove_raw", [True, False])
def test_withdrawing_the_last_held_session_runs_the_raw_cleanup_it_was_holding_back(
    route: str, remove_raw: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A finished session asked for the raw folder to go, and a session held on the job kept it. Withdrawing
    the held one settles the last row, so the folder goes then; it stays when the finished session never asked."""
    from arm_backend import session_raw_cleanup
    from arm_common import MediaType, Session

    job_dir = tmp_path / "raw" / _CANCEL_JOB
    job_dir.mkdir(parents=True)
    (job_dir / "title_t00.mkv").write_bytes(b"x")
    monkeypatch.setattr(session_raw_cleanup.settings, "RAW_ROOT", str(tmp_path / "raw"))
    db = FakeSession()
    _seed_admin(db)
    db.rows["jobs"] = [_ripped_job(_CANCEL_JOB)]
    db.rows["sessions"] = [
        Session(
            id="ses_done",
            name="ses_done",
            media_type=MediaType.MOVIE,
            is_builtin=False,
            rip_preset_id="rpr_movie",
            output_path_template="{title}.{ext}",
            remove_raw_on_complete=remove_raw,
        )
    ]
    done = _sa("sap_done", SessionApplicationStatus.DONE)
    done.session_id = "ses_done"
    held = _sa("sap_held", SessionApplicationStatus.WAITING_IDENTIFY)
    for row in (done, held):
        row.job_id = _CANCEL_JOB
        row.overwrite = False
    db.rows["session_applications"] = [done, held]
    app, token = _make_app(db)

    with TestClient(app) as client:
        r = client.post(f"/api/jobs/{_CANCEL_JOB}/{route}", headers=_auth(token))

    assert r.status_code == 200, r.text
    assert held.status == SessionApplicationStatus.CANCELLED
    assert job_dir.exists() is not remove_raw


def test_cancel_transcodes_409_with_nothing_active() -> None:
    db, app, token, stopper = _cancel_app({"txt_done": TranscodeTaskStatus.DONE})
    with TestClient(app) as client:
        r = client.post(f"/api/jobs/{_CANCEL_JOB}/cancel-transcodes", headers=_auth(token))
    assert r.status_code == 409
    assert stopper.stopped == []
    assert [t.id for t in db.rows["transcode_tasks"]] == ["txt_done"]


def test_cancel_transcodes_unknown_job_404() -> None:
    _, app, token, _ = _cancel_app({})
    with TestClient(app) as client:
        r = client.post("/api/jobs/job_01JZXR7K3M5Q8N4VWA00000099/cancel-transcodes", headers=_auth(token))
    assert r.status_code == 404


def test_job_actions_flip_with_active_transcodes() -> None:
    _, app, token, _ = _cancel_app({"txt_q": TranscodeTaskStatus.QUEUED})
    with TestClient(app) as client:
        r = client.get("/api/jobs", headers=_auth(token))
    actions = r.json()[0]["actions"]
    assert actions["can_cancel_transcode"] is True
    assert actions["can_delete"] is False

    _, app, token, _ = _cancel_app({"txt_done": TranscodeTaskStatus.DONE})
    with TestClient(app) as client:
        r = client.get("/api/jobs", headers=_auth(token))
    actions = r.json()[0]["actions"]
    assert actions["can_cancel_transcode"] is False
    assert actions["can_delete"] is True
