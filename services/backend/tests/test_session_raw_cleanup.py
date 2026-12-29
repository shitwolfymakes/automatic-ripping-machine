"""Raw cleanup after a session finishes a job (#887).

A session application that settles DONE removes the job's /raw/<job_id>/
when its session has `remove_raw_on_complete` on, once nothing else on the
job needs the raw files: another application still in flight makes it wait,
and a FAILED or DONE_PARTIAL application keeps the files for a retry.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from arm_backend import session_raw_cleanup
from arm_backend.transcode_apply import AggregateOutcome, log_session_settled
from arm_common import DiscType, Job, JobStatus, MediaType, Session, SessionApplication, SessionApplicationStatus

from tests._fakes import FakeSession

JOB_ID = "job_01JZXR7K3M5Q8N4VWA00000001"
S = SessionApplicationStatus


def _job(status: JobStatus = JobStatus.RIPPED) -> Job:
    return Job(id=JOB_ID, drive_id="drv_x", disc_type=DiscType.BLURAY, title="X", status=status, metadata_json={})


def _session(session_id: str, *, remove_raw: bool) -> Session:
    return Session(
        id=session_id,
        name=session_id,
        media_type=MediaType.MOVIE,
        is_builtin=False,
        rip_preset_id="rpr_movie",
        output_path_template="{title}.{ext}",
        remove_raw_on_complete=remove_raw,
    )


def _app(app_id: str, session_id: str, status: SessionApplicationStatus) -> SessionApplication:
    return SessionApplication(id=app_id, session_id=session_id, job_id=JOB_ID, status=status, overwrite=False)


def _db(
    apps: list[SessionApplication],
    *,
    sessions: list[Session] | None = None,
    job_status: JobStatus = JobStatus.RIPPED,
) -> FakeSession:
    db = FakeSession()
    db.rows["jobs"] = [_job(job_status)]
    db.rows["sessions"] = sessions if sessions is not None else [_session("ses_on", remove_raw=True)]
    db.rows["session_applications"] = apps
    return db


@pytest.fixture
def raw_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    raw_root = tmp_path / "raw"
    job_dir = raw_root / JOB_ID
    job_dir.mkdir(parents=True)
    (job_dir / "title_t00.mkv").write_bytes(b"x")
    monkeypatch.setattr(session_raw_cleanup.settings, "RAW_ROOT", str(raw_root))
    return job_dir


@pytest.mark.parametrize(
    ("apps", "sessions", "job_status", "due"),
    [
        pytest.param([_app("sap_1", "ses_on", S.DONE)], None, JobStatus.RIPPED, True, id="done-option-on"),
        pytest.param(
            [_app("sap_1", "ses_off", S.DONE)],
            [_session("ses_off", remove_raw=False)],
            JobStatus.RIPPED,
            False,
            id="done-option-off",
        ),
        pytest.param([_app("sap_1", "ses_on", S.DONE)], None, JobStatus.RIPPING, False, id="rip-still-running"),
        pytest.param(
            [_app("sap_1", "ses_on", S.DONE), _app("sap_2", "ses_on", S.RUNNING)],
            None,
            JobStatus.RIPPED,
            False,
            id="another-session-running",
        ),
        pytest.param(
            [_app("sap_1", "ses_on", S.DONE), _app("sap_2", "ses_on", S.QUEUED)],
            None,
            JobStatus.RIPPED,
            False,
            id="another-session-queued",
        ),
        pytest.param(
            [_app("sap_1", "ses_on", S.DONE), _app("sap_2", "ses_on", S.FAILED)],
            None,
            JobStatus.RIPPED,
            False,
            id="another-session-failed",
        ),
        pytest.param([_app("sap_1", "ses_on", S.DONE_PARTIAL)], None, JobStatus.RIPPED, False, id="partial"),
        pytest.param([], None, JobStatus.RIPPED, False, id="rip-only-no-session"),
        pytest.param(
            [_app("sap_1", "ses_on", S.DONE), _app("sap_2", "ses_off", S.DONE)],
            [_session("ses_on", remove_raw=True), _session("ses_off", remove_raw=False)],
            JobStatus.RIPPED,
            True,
            id="option-off-session-does-not-veto",
        ),
        pytest.param(
            [_app("sap_1", "ses_on", S.DONE), _app("sap_2", "ses_on", S.CANCELLED)],
            None,
            JobStatus.RIPPED,
            True,
            id="cancelled-other-session",
        ),
        pytest.param([_app("sap_1", "ses_gone", S.DONE)], [], JobStatus.RIPPED, False, id="session-deleted-since"),
    ],
)
async def test_raw_removal_due(
    apps: list[SessionApplication], sessions: list[Session] | None, job_status: JobStatus, due: bool
) -> None:
    db = _db(apps, sessions=sessions, job_status=job_status)
    assert await session_raw_cleanup.raw_removal_due(db, JOB_ID) is due


async def test_unknown_job_is_never_due() -> None:
    db = _db([_app("sap_1", "ses_on", S.DONE)])
    db.rows["jobs"] = []
    assert await session_raw_cleanup.raw_removal_due(db, JOB_ID) is False


async def test_remove_raw_after_sessions_removes_the_raw_dir(raw_dir: Path) -> None:
    await session_raw_cleanup.remove_raw_after_sessions(_db([_app("sap_1", "ses_on", S.DONE)]), JOB_ID)
    assert not raw_dir.exists()


async def test_remove_raw_after_sessions_keeps_it_when_not_due(raw_dir: Path) -> None:
    db = _db([_app("sap_1", "ses_off", S.DONE)], sessions=[_session("ses_off", remove_raw=False)])
    await session_raw_cleanup.remove_raw_after_sessions(db, JOB_ID)
    assert raw_dir.exists()


async def test_cleanup_waits_for_a_running_session_then_runs(raw_dir: Path) -> None:
    """The DONE session that asked still counts when the other one settles later,
    even though that one has the option off."""
    running = _app("sap_2", "ses_off", S.RUNNING)
    db = _db(
        [_app("sap_1", "ses_on", S.DONE), running],
        sessions=[_session("ses_on", remove_raw=True), _session("ses_off", remove_raw=False)],
    )
    await session_raw_cleanup.remove_raw_after_sessions(db, JOB_ID)
    assert raw_dir.exists()

    running.status = S.DONE
    await session_raw_cleanup.remove_raw_after_sessions(db, JOB_ID)
    assert not raw_dir.exists()


async def test_remove_raw_after_sessions_never_raises(
    raw_dir: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    async def _boom(_db: object, _job_id: str) -> bool:
        raise RuntimeError("db gone")

    monkeypatch.setattr(session_raw_cleanup, "raw_removal_due", _boom)
    await session_raw_cleanup.remove_raw_after_sessions(_db([]), JOB_ID)
    assert raw_dir.exists()
    assert "raw cleanup after sessions failed" in caplog.text


_SETTLED_DONE = AggregateOutcome(transitioned_to=S.DONE, event_type="session.completed", done=1, total=1)


@pytest.mark.parametrize(
    ("outcome", "cleaned"),
    [(_SETTLED_DONE, True), (AggregateOutcome(transitioned_to=None, event_type=None), False)],
)
async def test_remove_raw_when_session_settled_runs_cleanup_only_on_a_settle(
    monkeypatch: pytest.MonkeyPatch, outcome: AggregateOutcome, cleaned: bool
) -> None:
    calls: list[str] = []

    async def _cleanup(_db: object, job_id: str) -> None:
        calls.append(job_id)

    monkeypatch.setattr(session_raw_cleanup, "remove_raw_after_sessions", _cleanup)
    application = _app("sap_1", "ses_on", S.DONE)
    await session_raw_cleanup.remove_raw_when_session_settled(_db([application]), application, outcome)
    assert calls == ([JOB_ID] if cleaned else [])


async def test_remove_raw_when_session_settled_removes_the_raw_dir_when_due(raw_dir: Path) -> None:
    application = _app("sap_1", "ses_on", S.DONE)
    await session_raw_cleanup.remove_raw_when_session_settled(_db([application]), application, _SETTLED_DONE)
    assert not raw_dir.exists()


async def test_log_session_settled_only_logs_and_leaves_the_raw_dir(raw_dir: Path) -> None:
    """The removal is its own hook: logging a settle that calls for it removes nothing."""
    application = _app("sap_1", "ses_on", S.DONE)
    await log_session_settled(_db([application]), application, _SETTLED_DONE)
    assert raw_dir.exists()
