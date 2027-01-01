"""Tests for the in-process passthrough executor.

`execute_passthrough_task` runs one QUEUED passthrough (TranscodeTool.NONE)
task to completion in the backend process instead of spawning a transcoder
container. The lifecycle must mirror `routers/transcoder.py`'s complete/fail
endpoints exactly (claim fields, application QUEUED -> RUNNING,
session.started/task.started/task.completed/task.failed WS events,
aggregate_session_application + its event emit) so the UI and session
rollups cannot tell the difference.
"""

from __future__ import annotations

import errno
from pathlib import Path
from typing import Any

import pytest

from arm_backend.config import Settings
from arm_backend.passthrough_executor import (
    IN_PROCESS_CLAIMANT,
    _remove_raw,
    execute_passthrough_task,
    passthrough_source,
)
from arm_backend.ws import WSHub
from arm_common import (
    DiscType,
    Job,
    JobStatus,
    SessionApplication,
    SessionApplicationStatus,
    StageStatus,
    Track,
    TrackStage,
    TranscodeTask,
    TranscodeTaskStatus,
)
from arm_common.enums import TrackKind
from arm_common.fileops import PlaceResult
from tests._fakes import FakeSession
from tests._logs import LineCapture, log_commits
from tests._settle_hooks import assert_both_hooks_ran, record_settle_hooks


def _settings(**overrides: Any) -> Settings:
    base = {
        "DATABASE_URL": "postgresql://x:x@localhost/x",
        "ARM_SERVICE_TOKEN": "tok-service",
    }
    base.update(overrides)
    return Settings.model_construct(**base)


def _hub_with_recorder() -> tuple[WSHub, list[dict[str, Any]]]:
    hub = WSHub()
    sent: list[dict[str, Any]] = []

    async def _capture(**kwargs: Any) -> None:
        sent.append(kwargs)

    hub.emit = _capture  # type: ignore[method-assign]
    return hub, sent


def _db(
    *,
    track_output_path: str | None,
    task_output_path: str | None,
    task_attempts: int = 0,
    track_kind: TrackKind = TrackKind.VIDEO_TITLE,
) -> FakeSession:
    db = FakeSession()
    db.rows["session_applications"] = [
        SessionApplication(
            id="sap_x",
            session_id="ses_x",
            job_id="job_01JZXR7K3M5Q8N4VWA00000001",
            status=SessionApplicationStatus.QUEUED,
            overwrite=False,
        )
    ]
    db.rows["tracks"] = [
        Track(
            id="trk_1",
            job_id="job_01JZXR7K3M5Q8N4VWA00000001",
            kind=track_kind,
            index=1,
            source_ref="t0",
            output_path=track_output_path,
        )
    ]
    db.rows["transcode_tasks"] = [
        TranscodeTask(
            id="txt_1",
            session_application_id="sap_x",
            source_track_id="trk_1",
            status=TranscodeTaskStatus.QUEUED,
            attempts=task_attempts,
            progress_pct=0,
            output_path=task_output_path,
        )
    ]
    return db


async def test_success_moves_file_and_completes(tmp_path: Path) -> None:
    raw = tmp_path / "raw" / "job1" / "t0.mkv"
    raw.parent.mkdir(parents=True)
    raw.write_bytes(b"data")
    media_root = tmp_path / "media"

    db = _db(track_output_path=str(raw), task_output_path="Title (2020)/t0.mkv")
    hub, sent = _hub_with_recorder()
    task = db.rows["transcode_tasks"][0]

    ok = await execute_passthrough_task(db, task, hub, _settings(MEDIA_ROOT=str(media_root)))

    assert ok is True
    assert task.status == TranscodeTaskStatus.DONE
    assert task.progress_pct == 100
    assert task.last_error is None
    assert task.claimed_by == IN_PROCESS_CLAIMANT
    assert task.attempts == 1
    assert task.started_at is not None
    assert (media_root / "Title (2020)" / "t0.mkv").read_bytes() == b"data"
    assert not raw.exists()

    application = db.rows["session_applications"][0]
    assert application.status == SessionApplicationStatus.DONE

    assert [e["event_type"] for e in sent] == [
        "session.started",
        "task.started",
        "task.completed",
        "session.completed",
    ]
    assert sent[2]["payload"]["task_id"] == "txt_1"
    assert sent[2]["payload"]["output_path"] == "Title (2020)/t0.mkv"
    assert sent[2]["payload"]["size_bytes"] == 4
    # Pin the exact event_type aggregate_session_application returns for the
    # all-done case (see arm_backend.transcode_apply.aggregate_session_application).
    assert sent[3]["payload"]["session_application_id"] == "sap_x"
    assert sent[3]["payload"]["status"] == "done"


async def test_claim_mirrors_claim_router_side_effects(tmp_path: Path, monkeypatch: Any) -> None:
    """The in-process claim performs the same side effects as the container
    path's POST /tasks/{id}/claim: the application flips QUEUED -> RUNNING
    (with session.started) and task.started carries claimed_by + attempts,
    all before the move runs, with progress reset to 0."""
    raw = tmp_path / "raw" / "job1" / "t0.mkv"
    raw.parent.mkdir(parents=True)
    raw.write_bytes(b"data")
    media_root = tmp_path / "media"

    db = _db(track_output_path=str(raw), task_output_path="Title (2020)/t0.mkv", task_attempts=1)
    task = db.rows["transcode_tasks"][0]
    task.progress_pct = 37
    hub, sent = _hub_with_recorder()
    application = db.rows["session_applications"][0]

    import arm_backend.passthrough_executor as mod

    seen_during_move: dict[str, Any] = {}
    real_transcode_none = mod.transcode_none

    def _spy(input_path: Path, output_path: Path, **kwargs: Any) -> PlaceResult:
        seen_during_move["app_status"] = application.status
        seen_during_move["progress_pct"] = task.progress_pct
        seen_during_move["events"] = [e["event_type"] for e in sent]
        return real_transcode_none(input_path, output_path, **kwargs)

    monkeypatch.setattr(mod, "transcode_none", _spy)

    ok = await execute_passthrough_task(db, task, hub, _settings(MEDIA_ROOT=str(media_root)))

    assert ok is True
    assert seen_during_move == {
        "app_status": SessionApplicationStatus.RUNNING,
        "progress_pct": 0,
        "events": ["session.started", "task.started"],
    }
    assert sent[0]["topic"] == "transcode.events"
    assert sent[0]["payload"] == {
        "session_application_id": "sap_x",
        "session_id": "ses_x",
        "job_id": "job_01JZXR7K3M5Q8N4VWA00000001",
    }
    assert sent[0]["job_id"] == "job_01JZXR7K3M5Q8N4VWA00000001"
    assert sent[1]["payload"] == {
        "task_id": "txt_1",
        "session_application_id": "sap_x",
        "claimed_by": IN_PROCESS_CLAIMANT,
        "attempts": 2,
    }
    assert sent[1]["job_id"] == "job_01JZXR7K3M5Q8N4VWA00000001"
    assert sent[1]["track_id"] == "trk_1"


async def test_claim_on_already_running_application_skips_session_started(tmp_path: Path) -> None:
    """A sibling task already moved the application to RUNNING: only
    task.started is emitted at claim time (as the transcoder router does)."""
    raw = tmp_path / "raw" / "job1" / "t0.mkv"
    raw.parent.mkdir(parents=True)
    raw.write_bytes(b"data")
    media_root = tmp_path / "media"

    db = _db(track_output_path=str(raw), task_output_path="Title (2020)/t0.mkv")
    db.rows["session_applications"][0].status = SessionApplicationStatus.RUNNING
    hub, sent = _hub_with_recorder()
    task = db.rows["transcode_tasks"][0]

    ok = await execute_passthrough_task(db, task, hub, _settings(MEDIA_ROOT=str(media_root)))

    assert ok is True
    assert [e["event_type"] for e in sent] == ["task.started", "task.completed", "session.completed"]


async def test_row_already_deleted_before_claim_skips_cleanly(tmp_path: Path) -> None:
    """The tick's initial FOR UPDATE SKIP LOCKED select can grab
    this row minutes before this task's turn in the loop (an earlier task's
    move can run long); by the time we get here a concurrent
    DELETE /api/transcodes/{id} may already have removed it. Attempting the
    claim UPDATE against a gone row raises StaleDataError, so the pre-claim
    re-select must catch this and skip instead."""
    raw = tmp_path / "raw" / "job1" / "t0.mkv"
    raw.parent.mkdir(parents=True)
    raw.write_bytes(b"data")
    media_root = tmp_path / "media"

    db = _db(track_output_path=str(raw), task_output_path="Title (2020)/t0.mkv")
    hub, sent = _hub_with_recorder()
    task = db.rows["transcode_tasks"][0]
    db.rows["transcode_tasks"] = []  # simulate the concurrent delete

    ok = await execute_passthrough_task(db, task, hub, _settings(MEDIA_ROOT=str(media_root)))

    assert ok is None
    assert sent == []  # never claimed, so no task.completed/failed event
    assert not (media_root / "Title (2020)" / "t0.mkv").exists()  # move never ran
    assert raw.exists()  # source untouched


async def test_row_no_longer_queued_before_claim_skips_cleanly(tmp_path: Path) -> None:
    """Same as above but the row still exists and was merely repurposed
    (status changed by a concurrent writer) rather than deleted outright."""
    raw = tmp_path / "raw" / "job1" / "t0.mkv"
    raw.parent.mkdir(parents=True)
    raw.write_bytes(b"data")
    media_root = tmp_path / "media"

    db = _db(track_output_path=str(raw), task_output_path="Title (2020)/t0.mkv")
    hub, sent = _hub_with_recorder()
    task = db.rows["transcode_tasks"][0]
    db.rows["transcode_tasks"][0].status = TranscodeTaskStatus.FAILED  # no longer QUEUED

    ok = await execute_passthrough_task(db, task, hub, _settings(MEDIA_ROOT=str(media_root)))

    assert ok is None
    assert sent == []
    assert raw.exists()


async def test_missing_source_fails_task_not_loop(tmp_path: Path) -> None:
    media_root = tmp_path / "media"
    missing = tmp_path / "raw" / "job1" / "gone.mkv"

    db = _db(track_output_path=str(missing), task_output_path="Title (2020)/t0.mkv")
    hub, sent = _hub_with_recorder()
    task = db.rows["transcode_tasks"][0]

    ok = await execute_passthrough_task(db, task, hub, _settings(MEDIA_ROOT=str(media_root)))

    assert ok is False
    assert task.status == TranscodeTaskStatus.FAILED
    assert task.last_error
    assert "FileNotFoundError" in task.last_error

    application = db.rows["session_applications"][0]
    assert application.status == SessionApplicationStatus.FAILED

    assert sent[2]["event_type"] == "task.failed"
    assert sent[2]["payload"]["last_error"] == task.last_error
    assert sent[3]["event_type"] == "session.failed"


async def test_empty_track_output_path_fails_cleanly(tmp_path: Path) -> None:
    media_root = tmp_path / "media"
    db = _db(track_output_path="", task_output_path="Title (2020)/t0.mkv")
    hub, sent = _hub_with_recorder()
    task = db.rows["transcode_tasks"][0]

    ok = await execute_passthrough_task(db, task, hub, _settings(MEDIA_ROOT=str(media_root)))

    assert ok is False
    assert task.status == TranscodeTaskStatus.FAILED
    assert task.last_error == "source track has no output_path on disk; rip not complete or raw deleted"
    assert sent[2]["event_type"] == "task.failed"


async def test_none_task_output_path_fails_cleanly(tmp_path: Path) -> None:
    media_root = tmp_path / "media"
    raw = tmp_path / "raw" / "job1" / "t0.mkv"
    raw.parent.mkdir(parents=True)
    raw.write_bytes(b"data")

    db = _db(track_output_path=str(raw), task_output_path=None)
    hub, sent = _hub_with_recorder()
    task = db.rows["transcode_tasks"][0]

    ok = await execute_passthrough_task(db, task, hub, _settings(MEDIA_ROOT=str(media_root)))

    assert ok is False
    assert task.status == TranscodeTaskStatus.FAILED
    assert task.last_error == "task has no output_path"
    assert sent[2]["event_type"] == "task.failed"
    # Source file must be left untouched — nothing to move it to.
    assert raw.exists()


async def test_oserror_from_move_is_captured_as_last_error(tmp_path: Path, monkeypatch: Any) -> None:
    raw = tmp_path / "raw" / "job1" / "t0.mkv"
    raw.parent.mkdir(parents=True)
    raw.write_bytes(b"data")
    media_root = tmp_path / "media"

    db = _db(track_output_path=str(raw), task_output_path="Title (2020)/t0.mkv")
    hub, sent = _hub_with_recorder()
    task = db.rows["transcode_tasks"][0]

    import arm_backend.passthrough_executor as mod

    def _boom(_input: Path, _output: Path, **_kwargs: Any) -> PlaceResult:
        raise OSError("disk full")

    monkeypatch.setattr(mod, "transcode_none", _boom)

    ok = await execute_passthrough_task(db, task, hub, _settings(MEDIA_ROOT=str(media_root)))

    assert ok is False
    assert task.status == TranscodeTaskStatus.FAILED
    assert task.last_error == "OSError: disk full"
    assert sent[2]["event_type"] == "task.failed"


async def test_claim_is_committed_before_the_move_runs(tmp_path: Path, monkeypatch: Any) -> None:
    """The IN_PROGRESS claim must be durably committed before the
    (possibly slow, cross-mount) move starts, so the tick's FOR UPDATE row
    locks are released before any blocking I/O, not held across it."""
    raw = tmp_path / "raw" / "job1" / "t0.mkv"
    raw.parent.mkdir(parents=True)
    raw.write_bytes(b"data")
    media_root = tmp_path / "media"

    db = _db(track_output_path=str(raw), task_output_path="Title (2020)/t0.mkv")
    hub, _sent = _hub_with_recorder()
    task = db.rows["transcode_tasks"][0]

    import arm_backend.passthrough_executor as mod

    commits_before_move: list[int] = []
    real_transcode_none = mod.transcode_none

    def _spy_transcode_none(input_path: Path, output_path: Path, **kwargs: Any) -> PlaceResult:
        commits_before_move.append(db.committed)
        return real_transcode_none(input_path, output_path, **kwargs)

    monkeypatch.setattr(mod, "transcode_none", _spy_transcode_none)

    ok = await execute_passthrough_task(db, task, hub, _settings(MEDIA_ROOT=str(media_root)))

    assert ok is True
    assert commits_before_move == [1]  # claim already committed by the time the move ran
    assert db.committed == 2  # claim commit + terminal-state commit


async def test_row_deleted_mid_move_skips_terminal_update_cleanly(tmp_path: Path, monkeypatch: Any) -> None:
    """cancel_running runs in a different session and can delete the
    task row while the move is in flight (after the claim commit). The
    terminal-state write must be skipped cleanly rather than resurrecting a
    row a concurrent cancel already removed."""
    raw = tmp_path / "raw" / "job1" / "t0.mkv"
    raw.parent.mkdir(parents=True)
    raw.write_bytes(b"data")
    media_root = tmp_path / "media"

    db = _db(track_output_path=str(raw), task_output_path="Title (2020)/t0.mkv")
    hub, sent = _hub_with_recorder()
    task = db.rows["transcode_tasks"][0]

    import arm_backend.passthrough_executor as mod

    real_transcode_none = mod.transcode_none

    def _delete_row_then_move(input_path: Path, output_path: Path, **kwargs: Any) -> PlaceResult:
        # Simulate a concurrent cancel_running deleting the row (from a
        # different session) while this move is in flight.
        db.rows["transcode_tasks"] = [t for t in db.rows["transcode_tasks"] if t.id != task.id]
        return real_transcode_none(input_path, output_path, **kwargs)

    monkeypatch.setattr(mod, "transcode_none", _delete_row_then_move)

    ok = await execute_passthrough_task(db, task, hub, _settings(MEDIA_ROOT=str(media_root)))

    assert ok is True  # the move itself succeeded (error is None)
    assert db.rows["transcode_tasks"] == []  # row stays deleted, not resurrected
    # Only the claim-time events; no task.completed/failed for a cancelled task.
    assert [e["event_type"] for e in sent] == ["session.started", "task.started"]
    assert (media_root / "Title (2020)" / "t0.mkv").exists()  # the move still happened


async def test_chown_applied_when_transcode_puid_configured(tmp_path: Path, monkeypatch: Any) -> None:
    raw = tmp_path / "raw" / "job1" / "t0.mkv"
    raw.parent.mkdir(parents=True)
    raw.write_bytes(b"data")
    media_root = tmp_path / "media"

    db = _db(track_output_path=str(raw), task_output_path="Title (2020)/t0.mkv")
    hub, _sent = _hub_with_recorder()
    task = db.rows["transcode_tasks"][0]

    import arm_backend.passthrough_executor as mod

    calls: list[tuple[Path, int, int]] = []

    def _fake_chown(path: Path, uid: int, gid: int) -> None:
        calls.append((path, uid, gid))

    monkeypatch.setattr(mod.os, "chown", _fake_chown)

    settings = _settings(MEDIA_ROOT=str(media_root), ARM_TRANSCODE_PUID="1001", ARM_TRANSCODE_PGID="1000")
    ok = await execute_passthrough_task(db, task, hub, settings)

    assert ok is True
    assert len(calls) == 1
    assert calls[0][1] == 1001
    assert calls[0][2] == 1000


async def test_chown_skipped_without_transcode_puid(tmp_path: Path, monkeypatch: Any) -> None:
    raw = tmp_path / "raw" / "job1" / "t0.mkv"
    raw.parent.mkdir(parents=True)
    raw.write_bytes(b"data")
    media_root = tmp_path / "media"

    db = _db(track_output_path=str(raw), task_output_path="Title (2020)/t0.mkv")
    hub, _sent = _hub_with_recorder()
    task = db.rows["transcode_tasks"][0]

    import arm_backend.passthrough_executor as mod

    calls: list[Any] = []
    monkeypatch.setattr(mod.os, "chown", lambda *a, **kw: calls.append((a, kw)))

    ok = await execute_passthrough_task(db, task, hub, _settings(MEDIA_ROOT=str(media_root)))

    assert ok is True
    assert calls == []


async def test_chown_failure_is_best_effort_and_does_not_fail_task(tmp_path: Path, monkeypatch: Any) -> None:
    raw = tmp_path / "raw" / "job1" / "t0.mkv"
    raw.parent.mkdir(parents=True)
    raw.write_bytes(b"data")
    media_root = tmp_path / "media"

    db = _db(track_output_path=str(raw), task_output_path="Title (2020)/t0.mkv")
    hub, sent = _hub_with_recorder()
    task = db.rows["transcode_tasks"][0]

    import arm_backend.passthrough_executor as mod

    def _boom(*_a: Any, **_kw: Any) -> None:
        raise OSError("not permitted")

    monkeypatch.setattr(mod.os, "chown", _boom)

    settings = _settings(MEDIA_ROOT=str(media_root), ARM_TRANSCODE_PUID="1001")
    ok = await execute_passthrough_task(db, task, hub, settings)

    assert ok is True
    assert task.status == TranscodeTaskStatus.DONE
    assert sent[2]["event_type"] == "task.completed"


async def test_attempts_incremented_on_each_run(tmp_path: Path) -> None:
    raw = tmp_path / "raw" / "job1" / "t0.mkv"
    raw.parent.mkdir(parents=True)
    raw.write_bytes(b"data")
    media_root = tmp_path / "media"

    db = _db(track_output_path=str(raw), task_output_path="Title (2020)/t0.mkv", task_attempts=2)
    hub, _sent = _hub_with_recorder()
    task = db.rows["transcode_tasks"][0]

    ok = await execute_passthrough_task(db, task, hub, _settings(MEDIA_ROOT=str(media_root)))

    assert ok is True
    assert task.attempts == 3


async def test_aggregate_still_running_emits_no_second_event(tmp_path: Path) -> None:
    """A sibling task under the same application is still QUEUED, so
    aggregate_session_application leaves the application RUNNING
    (event_type=None) — only the task.completed event is emitted."""
    raw = tmp_path / "raw" / "job1" / "t0.mkv"
    raw.parent.mkdir(parents=True)
    raw.write_bytes(b"data")
    media_root = tmp_path / "media"

    db = _db(track_output_path=str(raw), task_output_path="Title (2020)/t0.mkv")
    db.rows["transcode_tasks"].append(
        TranscodeTask(
            id="txt_2",
            session_application_id="sap_x",
            source_track_id="trk_2",
            status=TranscodeTaskStatus.QUEUED,
            attempts=0,
            progress_pct=0,
            output_path="Title (2020)/t1.mkv",
        )
    )
    hub, sent = _hub_with_recorder()
    task = db.rows["transcode_tasks"][0]

    ok = await execute_passthrough_task(db, task, hub, _settings(MEDIA_ROOT=str(media_root)))

    assert ok is True
    application = db.rows["session_applications"][0]
    assert application.status == SessionApplicationStatus.RUNNING  # claim flipped it; a sibling is still live
    assert [e["event_type"] for e in sent] == ["session.started", "task.started", "task.completed"]


async def test_no_application_row_skips_aggregate(tmp_path: Path) -> None:
    """Defensive: session_application_id points nowhere (shouldn't happen in
    practice, but the row lookup can legitimately miss under a hard
    FakeSession/test setup). The task itself still completes and only the
    task-level events are emitted."""
    raw = tmp_path / "raw" / "job1" / "t0.mkv"
    raw.parent.mkdir(parents=True)
    raw.write_bytes(b"data")
    media_root = tmp_path / "media"

    db = _db(track_output_path=str(raw), task_output_path="Title (2020)/t0.mkv")
    db.rows["session_applications"] = []
    hub, sent = _hub_with_recorder()
    task = db.rows["transcode_tasks"][0]

    ok = await execute_passthrough_task(db, task, hub, _settings(MEDIA_ROOT=str(media_root)))

    assert ok is True
    assert [e["event_type"] for e in sent] == ["task.started", "task.completed"]


def _backup_dir(root: Path) -> Path:
    (root / "BDMV").mkdir(parents=True)
    (root / "BDMV" / "index.bdmv").write_bytes(b"idx")
    return root


async def test_disc_backup_is_moved_as_a_folder(tmp_path: Path) -> None:
    raw = _backup_dir(tmp_path / "raw" / "job1" / "backup")
    media_root = tmp_path / "media"
    db = _db(track_output_path=str(raw), task_output_path="Iron Man (2008)", track_kind=TrackKind.DISC_BACKUP)
    hub, sent = _hub_with_recorder()
    task = db.rows["transcode_tasks"][0]

    ok = await execute_passthrough_task(db, task, hub, _settings(MEDIA_ROOT=str(media_root)))

    assert ok is True
    assert (media_root / "Iron Man (2008)" / "BDMV" / "index.bdmv").read_bytes() == b"idx"
    assert not raw.exists()
    assert sent[2]["payload"]["size_bytes"] == 3


async def test_a_same_filesystem_folder_move_does_not_size_the_tree_first(tmp_path: Path, monkeypatch: Any) -> None:
    """A same-filesystem move is a rename. Sizing the tree
    for progress is needed only once a copy starts copying bytes."""
    import arm_backend.passthrough_executor as mod

    raw = _backup_dir(tmp_path / "raw" / "job1" / "backup")
    db = _db(track_output_path=str(raw), task_output_path="Iron Man (2008)", track_kind=TrackKind.DISC_BACKUP)
    hub, _sent = _hub_with_recorder()
    sized: list[Path] = []
    monkeypatch.setattr(mod, "tree_size", lambda root: sized.append(root) or 0)

    ok = await execute_passthrough_task(
        db, db.rows["transcode_tasks"][0], hub, _settings(MEDIA_ROOT=str(tmp_path / "m"))
    )

    assert ok is True and sized == []


def test_copy_progress_sizes_the_tree_on_the_first_copied_bytes() -> None:
    from arm_backend.passthrough_executor import _CopyProgress

    progress = _CopyProgress(sizer=lambda: 300)
    assert progress.total == 0
    progress.add(100)
    progress.add(50)
    assert (progress.total, progress.done) == (300, 150)


async def test_disc_backup_onto_an_existing_folder_fails_and_keeps_it(tmp_path: Path) -> None:
    raw = _backup_dir(tmp_path / "raw" / "job1" / "backup")
    media_root = tmp_path / "media"
    existing = media_root / "Iron Man (2008)"
    existing.mkdir(parents=True)
    (existing / "old.txt").write_text("keep")
    db = _db(track_output_path=str(raw), task_output_path="Iron Man (2008)", track_kind=TrackKind.DISC_BACKUP)
    hub, _sent = _hub_with_recorder()
    task = db.rows["transcode_tasks"][0]

    ok = await execute_passthrough_task(db, task, hub, _settings(MEDIA_ROOT=str(media_root)))

    assert ok is False
    assert "FileExistsError" in (task.last_error or "")
    assert sorted(p.name for p in existing.iterdir()) == ["old.txt"]
    assert raw.exists()


async def test_disc_backup_chowns_the_whole_tree(tmp_path: Path, monkeypatch: Any) -> None:
    raw = _backup_dir(tmp_path / "raw" / "job1" / "backup")
    media_root = tmp_path / "media"
    db = _db(track_output_path=str(raw), task_output_path="Iron Man (2008)", track_kind=TrackKind.DISC_BACKUP)
    hub, _sent = _hub_with_recorder()
    chowned: list[Path] = []
    monkeypatch.setattr("arm_backend.passthrough_executor.os.chown", lambda p, _u, _g: chowned.append(Path(p)))

    await execute_passthrough_task(
        db,
        db.rows["transcode_tasks"][0],
        hub,
        _settings(MEDIA_ROOT=str(media_root), ARM_TRANSCODE_PUID="1000", ARM_TRANSCODE_PGID="1000"),
    )

    final = media_root / "Iron Man (2008)"
    assert set(chowned) == {final, final / "BDMV", final / "BDMV" / "index.bdmv"}


async def test_disc_backup_tree_chown_runs_off_the_event_loop(tmp_path: Path, monkeypatch: Any) -> None:
    """Chowning a whole backup tree walks thousands of files: it runs in the
    worker thread with the move, never on the event loop."""
    import threading

    raw = _backup_dir(tmp_path / "raw" / "job1" / "backup")
    media_root = tmp_path / "media"
    db = _db(track_output_path=str(raw), task_output_path="Iron Man (2008)", track_kind=TrackKind.DISC_BACKUP)
    hub, _sent = _hub_with_recorder()
    threads: set[int] = set()
    monkeypatch.setattr(
        "arm_backend.passthrough_executor.os.chown", lambda _p, _u, _g: threads.add(threading.get_ident())
    )

    ok = await execute_passthrough_task(
        db,
        db.rows["transcode_tasks"][0],
        hub,
        _settings(MEDIA_ROOT=str(media_root), ARM_TRANSCODE_PUID="1000", ARM_TRANSCODE_PGID="1000"),
    )

    assert ok is True
    assert threads
    assert threading.get_ident() not in threads


async def test_cancel_stops_an_in_flight_copy_and_keeps_the_raw_source(tmp_path: Path, monkeypatch: Any) -> None:
    """There is no container to stop, so cancel_running's
    request_cancel must stop the copy itself: nothing lands in /media, the
    raw source stays, and the task fails as cancelled."""
    raw = tmp_path / "raw" / "job1" / "t0.mkv"
    raw.parent.mkdir(parents=True)
    raw.write_bytes(b"data")
    media_root = tmp_path / "media"
    db = _db(track_output_path=str(raw), task_output_path="Title (2020)/t0.mkv")
    hub, sent = _hub_with_recorder()
    task = db.rows["transcode_tasks"][0]

    import arm_backend.passthrough_executor as mod
    from arm_common import fileops

    def _exdev(a: object, b: object) -> None:
        raise OSError(18, "Invalid cross-device link")

    monkeypatch.setattr(fileops.os, "link", _exdev)
    real_transcode_none = mod.transcode_none

    def _cancel_then_move(input_path: Path, output_path: Path, **kwargs: Any) -> PlaceResult:
        assert mod.request_cancel("txt_1") is True  # what cancel_running does mid-copy
        return real_transcode_none(input_path, output_path, **kwargs)

    monkeypatch.setattr(mod, "transcode_none", _cancel_then_move)
    ok = await execute_passthrough_task(db, task, hub, _settings(MEDIA_ROOT=str(media_root)))

    assert ok is False and task.status == TranscodeTaskStatus.FAILED and task.last_error == "cancelled"
    assert raw.read_bytes() == b"data"
    assert list((media_root / "Title (2020)").iterdir()) == []
    assert "task.failed" in [e["event_type"] for e in sent]
    assert mod.request_cancel("txt_1") is False  # unregistered once the move ends


async def test_a_passthrough_stopped_by_the_dispatchers_cancel_announces_no_failure(
    tmp_path: Path, monkeypatch: Any, job_log: LineCapture
) -> None:
    """While `cancel_running` holds the task (`task_cancel.cancelling`), the stopped copy records FAILED
    silently: no `task.failed`, no settle (the application stays RUNNING) and no job-log failure. The
    cancel's delete then settles the application to CANCELLED."""
    raw = tmp_path / "raw" / "job1" / "t0.mkv"
    raw.parent.mkdir(parents=True)
    raw.write_bytes(b"data")
    db = _db(track_output_path=str(raw), task_output_path="Title (2020)/t0.mkv")
    hub, sent = _hub_with_recorder()
    task = db.rows["transcode_tasks"][0]

    import arm_backend.passthrough_executor as mod
    from arm_backend.task_cancel import cancelling, delete_task_row
    from arm_common import fileops

    def _exdev(a: object, b: object) -> None:
        raise OSError(18, "Invalid cross-device link")

    monkeypatch.setattr(fileops.os, "link", _exdev)
    real_transcode_none = mod.transcode_none

    def _cancel_then_move(input_path: Path, output_path: Path, **kwargs: Any) -> PlaceResult:
        assert mod.request_cancel("txt_1") is True
        return real_transcode_none(input_path, output_path, **kwargs)

    monkeypatch.setattr(mod, "transcode_none", _cancel_then_move)
    with cancelling("txt_1"):
        ok = await execute_passthrough_task(db, task, hub, _settings(MEDIA_ROOT=str(tmp_path / "media")))

        assert ok is False and task.status == TranscodeTaskStatus.FAILED and task.last_error == "cancelled"
        assert raw.read_bytes() == b"data"
        application = db.rows["session_applications"][0]
        assert application.status == SessionApplicationStatus.RUNNING
        types = [e["event_type"] for e in sent]
        assert "task.failed" not in types and not [
            t for t in types if t.startswith("session.") and t != "session.started"
        ]
        assert job_log.lines(event="transcode.failed") == []

        await delete_task_row(db, hub, task, tmp_path / "media")  # what cancel_running's tail does
    assert application.status == SessionApplicationStatus.CANCELLED
    assert [e["event_type"] for e in sent][-2:] == ["task.deleted", "session.cancelled"]


async def test_copy_publishes_progress_while_it_runs(tmp_path: Path, monkeypatch: Any) -> None:
    """A long cross-mount copy heartbeats progress_pct onto the row and
    publishes transcode.progress, instead of sitting at 0 % until it ends."""
    import threading

    raw = tmp_path / "raw" / "job1" / "t0.mkv"
    raw.parent.mkdir(parents=True)
    raw.write_bytes(b"x" * 100)
    media_root = tmp_path / "media"
    db = _db(track_output_path=str(raw), task_output_path="Title (2020)/t0.mkv")
    hub, sent = _hub_with_recorder()
    task = db.rows["transcode_tasks"][0]

    import arm_backend.passthrough_executor as mod

    monkeypatch.setattr(mod, "PROGRESS_INTERVAL_SECONDS", 0.01)
    seen_pct: list[int] = []

    def _slow_copy(input_path: Path, output_path: Path, *, on_bytes: Any, **_kw: Any) -> PlaceResult:
        on_bytes(50)
        # Hold the copy at 50 % until the row shows it.
        for _ in range(500):
            if db.rows["transcode_tasks"][0].progress_pct == 50:
                break
            threading.Event().wait(0.01)
        seen_pct.append(db.rows["transcode_tasks"][0].progress_pct)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        input_path.rename(output_path)
        return PlaceResult(size=100, linked=True)

    monkeypatch.setattr(mod, "transcode_none", _slow_copy)
    ok = await execute_passthrough_task(db, task, hub, _settings(MEDIA_ROOT=str(media_root)))

    assert ok is True and seen_pct == [50] and task.progress_pct == 100
    progress = [e for e in sent if e["event_type"] == "transcode.progress"]
    assert progress and progress[0]["topic"] == "transcode.progress.txt_1"
    assert progress[0]["payload"]["progress_pct"] == 50 and progress[0]["persist"] is False


async def test_a_failing_progress_publish_does_not_strand_the_task(tmp_path: Path, monkeypatch: Any) -> None:
    """A hub error while publishing progress is telemetry
    only. The move's result still lands as the task's terminal status."""
    import threading

    raw = tmp_path / "raw" / "job1" / "t0.mkv"
    raw.parent.mkdir(parents=True)
    raw.write_bytes(b"x" * 100)
    db = _db(track_output_path=str(raw), task_output_path="Title (2020)/t0.mkv")
    hub, sent = _hub_with_recorder()
    task = db.rows["transcode_tasks"][0]
    progress_tried = threading.Event()

    async def _emit(**kwargs: Any) -> None:
        if kwargs["event_type"] == "transcode.progress":
            progress_tried.set()
            raise RuntimeError("hub down")
        sent.append(kwargs)

    hub.emit = _emit  # type: ignore[method-assign]

    import arm_backend.passthrough_executor as mod

    monkeypatch.setattr(mod, "PROGRESS_INTERVAL_SECONDS", 0.01)

    def _slow_copy(input_path: Path, output_path: Path, *, on_bytes: Any, **_kw: Any) -> PlaceResult:
        on_bytes(50)
        progress_tried.wait(5)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        input_path.rename(output_path)
        return PlaceResult(size=100, linked=True)

    monkeypatch.setattr(mod, "transcode_none", _slow_copy)
    ok = await execute_passthrough_task(db, task, hub, _settings(MEDIA_ROOT=str(tmp_path / "media")))

    assert progress_tried.is_set()
    assert ok is True and task.status == TranscodeTaskStatus.DONE


async def test_a_crashing_progress_publisher_does_not_change_the_result(
    tmp_path: Path, monkeypatch: Any, caplog: Any
) -> None:
    """The publisher is awaited after the move; whatever it raises is logged
    and the move's own result still decides the task's terminal state."""
    raw = tmp_path / "raw" / "job1" / "t0.mkv"
    raw.parent.mkdir(parents=True)
    raw.write_bytes(b"x" * 100)
    db = _db(track_output_path=str(raw), task_output_path="Title (2020)/t0.mkv")
    hub, _sent = _hub_with_recorder()
    task = db.rows["transcode_tasks"][0]

    import arm_backend.passthrough_executor as mod

    async def _crashing_publisher(*_args: Any, **_kw: Any) -> None:
        raise RuntimeError("publisher bug")

    monkeypatch.setattr(mod, "_publish_progress", _crashing_publisher)
    ok = await execute_passthrough_task(db, task, hub, _settings(MEDIA_ROOT=str(tmp_path / "media")))

    assert ok is True and task.status == TranscodeTaskStatus.DONE
    assert "passthrough progress publisher failed task_id=txt_1" in caplog.text


async def test_progress_publisher_skips_unknown_totals_and_repeat_percentages(monkeypatch: Any) -> None:
    """No total yet (the sizer has not run) publishes nothing, and an unchanged
    percentage is not re-published."""
    import asyncio

    import arm_backend.passthrough_executor as mod

    monkeypatch.setattr(mod, "PROGRESS_INTERVAL_SECONDS", 0.001)
    stop = asyncio.Event()
    hub, sent = _hub_with_recorder()

    class _Progress:
        done = 50
        reads = 0

        @property
        def total(self) -> int:
            self.reads += 1
            if self.reads == 1:
                return 0  # first tick: total unknown
            if sent:
                stop.set()  # a tick after the publish: same 50 %, then stop
            return 100

    db = FakeSession()
    await mod._publish_progress(db, hub, "txt_1", None, None, _Progress(), stop, report=_no_report)  # type: ignore[arg-type]

    assert [e["payload"]["progress_pct"] for e in sent] == [50]
    # Two heartbeat-only writes (no total yet, same percentage) and one progress write.
    assert db.committed == 3


async def test_progress_publisher_keeps_heartbeating_after_a_failed_write(monkeypatch: Any, caplog: Any) -> None:
    """A failed write rolls back and is retried at the next interval: the claim heartbeat keeps
    refreshing, so the stale sweep never requeues a move that is still copying. The same
    percentage is written and reported once the retry lands."""
    import asyncio

    import arm_backend.passthrough_executor as mod
    from arm_backend.passthrough_executor import _CopyProgress

    monkeypatch.setattr(mod, "PROGRESS_INTERVAL_SECONDS", 0.001)
    hub, sent = _hub_with_recorder()
    db = FakeSession()
    stop = asyncio.Event()
    calls = 0

    async def _flaky_execute(_stmt: Any) -> None:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("db gone")
        stop.set()

    monkeypatch.setattr(db, "execute", _flaky_execute)
    progress = _CopyProgress()
    progress.add(50)
    progress.total = 100
    reported: list[tuple[int, int]] = []

    async def _report(previous: int, current: int) -> None:
        reported.append((previous, current))

    await mod._publish_progress(db, hub, "txt_1", None, None, progress, stop, report=_report)

    assert calls == 2 and db.call_log.count("rollback") == 1 and db.committed == 1
    assert [e["payload"]["progress_pct"] for e in sent] == [50]
    assert reported == [(-1, 50)]
    assert "progress write failed task_id=txt_1" in caplog.text


async def test_progress_publisher_keeps_heartbeating_after_a_failed_heartbeat_with_no_total(
    monkeypatch: Any, caplog: Any
) -> None:
    """With no total yet the publisher still heartbeats the row; a failed heartbeat is retried."""
    import asyncio

    import arm_backend.passthrough_executor as mod
    from arm_backend.passthrough_executor import _CopyProgress

    monkeypatch.setattr(mod, "PROGRESS_INTERVAL_SECONDS", 0.001)
    hub, sent = _hub_with_recorder()
    db = FakeSession()
    stop = asyncio.Event()
    calls = 0

    async def _flaky_execute(_stmt: Any) -> None:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("db gone")
        stop.set()

    monkeypatch.setattr(db, "execute", _flaky_execute)

    await mod._publish_progress(db, hub, "txt_1", None, None, _CopyProgress(), stop, report=_no_report)

    assert calls == 2 and db.call_log.count("rollback") == 1 and db.committed == 1 and sent == []
    assert "progress write failed task_id=txt_1" in caplog.text


@pytest.mark.parametrize(
    ("status", "claimed_by"),
    [
        (TranscodeTaskStatus.QUEUED, None),  # requeued by the stale sweep
        (TranscodeTaskStatus.FAILED, "backend-inprocess"),  # hard-failed by the stale sweep
        (TranscodeTaskStatus.IN_PROGRESS, "worker-other"),  # re-claimed by someone else
    ],
)
async def test_finish_does_not_overwrite_a_row_the_sweep_took_mid_move(
    tmp_path: Path, monkeypatch: Any, caplog: Any, status: TranscodeTaskStatus, claimed_by: str | None
) -> None:
    """A row no longer IN_PROGRESS for this claimant (the stale sweep requeued or failed it, or
    another claimant holds it) keeps its state: no terminal write, no terminal event."""
    raw = tmp_path / "raw" / "job1" / "t0.mkv"
    raw.parent.mkdir(parents=True)
    raw.write_bytes(b"data")
    db = _db(track_output_path=str(raw), task_output_path="Title (2020)/t0.mkv")
    hub, sent = _hub_with_recorder()
    task = db.rows["transcode_tasks"][0]

    import arm_backend.passthrough_executor as mod

    real_transcode_none = mod.transcode_none

    def _sweep_then_move(input_path: Path, output_path: Path, **kwargs: Any) -> int:
        task.status = status
        task.claimed_by = claimed_by
        return real_transcode_none(input_path, output_path, **kwargs)

    monkeypatch.setattr(mod, "transcode_none", _sweep_then_move)

    ok = await execute_passthrough_task(db, task, hub, _settings(MEDIA_ROOT=str(tmp_path / "media")))

    assert ok is False
    assert (task.status, task.claimed_by) == (status, claimed_by)
    assert task.progress_pct != 100
    assert [e["event_type"] for e in sent] == ["session.started", "task.started"]
    assert db.committed == 1  # the claim commit only
    assert "no longer claimed" in caplog.text


async def test_finish_locks_the_row_it_checks_before_writing_the_terminal_state(tmp_path: Path) -> None:
    """The ownership check and the terminal write happen under one row lock (`FOR UPDATE`): a stale
    sweep committing between the two cannot be overwritten, because its UPDATE holds the lock and
    the refetch waits for it, then sees the sweep's result. The claim select and the refetch lock."""
    raw = tmp_path / "raw" / "job1" / "t0.mkv"
    raw.parent.mkdir(parents=True)
    raw.write_bytes(b"data")
    db = _db(track_output_path=str(raw), task_output_path="Title (2020)/t0.mkv")
    hub, _sent = _hub_with_recorder()

    ok = await execute_passthrough_task(
        db, db.rows["transcode_tasks"][0], hub, _settings(MEDIA_ROOT=str(tmp_path / "media"))
    )

    assert ok is True
    assert db.locked == ["transcode_tasks", "transcode_tasks"]


async def test_progress_publisher_keeps_heartbeating_after_a_failed_report(monkeypatch: Any, caplog: Any) -> None:
    """A `report` that raises is logged and the loop carries on: the next interval heartbeats again."""
    import asyncio

    import arm_backend.passthrough_executor as mod
    from arm_backend.passthrough_executor import _CopyProgress

    monkeypatch.setattr(mod, "PROGRESS_INTERVAL_SECONDS", 0.001)
    hub, sent = _hub_with_recorder()
    db = FakeSession()
    stop = asyncio.Event()
    progress = _CopyProgress()
    progress.add(50)
    progress.total = 100
    reports = 0

    async def _failing_report(_previous: int, _current: int) -> None:
        nonlocal reports
        reports += 1
        raise RuntimeError("log gone")

    real_write = mod._write_progress
    writes = 0

    async def _counting_write(db_: Any, task_id: str, values: dict[str, int]) -> bool:
        nonlocal writes
        writes += 1
        ok = await real_write(db_, task_id, values)
        if writes == 2:
            stop.set()  # the heartbeat after the failed report
        return ok

    monkeypatch.setattr(mod, "_write_progress", _counting_write)

    await mod._publish_progress(db, hub, "txt_1", None, None, progress, stop, report=_failing_report)  # type: ignore[arg-type]

    assert reports == 1 and writes == 2
    assert [e["payload"]["progress_pct"] for e in sent] == [50]
    assert "progress report failed task_id=txt_1" in caplog.text


async def _no_report(_previous: int, _current: int) -> None:
    return None


# --- job-log milestones ----------------------------------------------------


def _with_job(db: FakeSession) -> FakeSession:
    db.rows["jobs"] = [
        Job(
            id="job_01JZXR7K3M5Q8N4VWA00000001",
            drive_id="drv_x",
            disc_type=DiscType.DVD,
            title="Title",
            year=2020,
            status=JobStatus.RIPPED,
            metadata_json={},
        )
    ]
    return db


async def test_passthrough_task_logs_started_completed_and_the_session(tmp_path: Path, job_log: LineCapture) -> None:
    raw = tmp_path / "raw" / "job1" / "t0.mkv"
    raw.parent.mkdir(parents=True)
    raw.write_bytes(b"data")
    db = _with_job(_db(track_output_path=str(raw), task_output_path="Title (2020)/t0.mkv"))
    hub, _sent = _hub_with_recorder()

    ok = await execute_passthrough_task(db, db.rows["transcode_tasks"][0], hub, _settings(MEDIA_ROOT=str(tmp_path)))

    assert ok is True
    (started,) = job_log.lines(event="transcode.started")
    assert started["msg"] == "copying track 1/1 as is (no transcode preset)"
    assert started["job_id"] == "job_01JZXR7K3M5Q8N4VWA00000001" and started["session_application_id"] == "sap_x"
    (completed,) = job_log.lines(event="transcode.completed")
    assert completed["fields"]["size_bytes"] == 4 and completed["fields"]["output"] == "Title (2020)/t0.mkv"
    assert completed["msg"] == "track 1/1 transcoded: .../t0.mkv (4 B)"
    (session_done,) = job_log.lines(event="session.completed")
    assert session_done["fields"] == {"done": 1, "failed": 0, "cancelled": 0, "total": 1}
    assert job_log.lines(logger_prefix="arm_backend.passthrough_executor") == []


async def test_passthrough_failure_logs_an_error(tmp_path: Path, job_log: LineCapture) -> None:
    db = _with_job(_db(track_output_path=str(tmp_path / "gone.mkv"), task_output_path="Title (2020)/t0.mkv"))
    hub, _sent = _hub_with_recorder()

    ok = await execute_passthrough_task(db, db.rows["transcode_tasks"][0], hub, _settings(MEDIA_ROOT=str(tmp_path)))

    assert ok is False
    (failed,) = job_log.lines(event="transcode.failed")
    assert failed["level"] == "error" and "FileNotFoundError" in failed["fields"]["error"]
    assert [line["event"] for line in job_log.lines(level="error")] == ["transcode.failed"]


async def test_passthrough_copy_logs_each_quarter_once(tmp_path: Path, job_log: LineCapture, monkeypatch: Any) -> None:
    """A copy going 10, 30, 30, 80, 100 % logs 25 and 75 from its progress writes and 100 when it completes."""
    import threading

    import arm_backend.passthrough_executor as mod

    raw = tmp_path / "raw" / "job1" / "t0.mkv"
    raw.parent.mkdir(parents=True)
    raw.write_bytes(b"x" * 100)
    db = _with_job(_db(track_output_path=str(raw), task_output_path="Title (2020)/t0.mkv"))
    hub, _sent = _hub_with_recorder()
    monkeypatch.setattr(mod, "PROGRESS_INTERVAL_SECONDS", 0.01)

    def _stepped_copy(input_path: Path, output_path: Path, *, on_bytes: Any, **_kw: Any) -> PlaceResult:
        copied = 0
        for step in (10, 30, 30, 80, 100):
            on_bytes(step - copied)
            copied = step
            # Hold each step until the row shows it (the copy caps at 99 %).
            for _ in range(500):
                if db.rows["transcode_tasks"][0].progress_pct == min(99, step):
                    break
                threading.Event().wait(0.01)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        input_path.rename(output_path)
        return PlaceResult(size=100, linked=False)

    monkeypatch.setattr(mod, "transcode_none", _stepped_copy)
    await execute_passthrough_task(db, db.rows["transcode_tasks"][0], hub, _settings(MEDIA_ROOT=str(tmp_path)))

    progress = job_log.lines(event="transcode.progress")
    assert [line["fields"]["percent"] for line in progress] == [25, 75, 100]
    assert [line["event"] for line in job_log.lines(logger_prefix="arm_backend.transcode_task_events")][-2:] == [
        "transcode.progress",
        "transcode.completed",
    ]


async def test_progress_publisher_reports_each_written_percentage(monkeypatch: Any) -> None:
    """The publisher hands every percentage it writes, with the one before it, to `report`."""
    import asyncio

    import arm_backend.passthrough_executor as mod
    from arm_backend.passthrough_executor import _CopyProgress

    stop = asyncio.Event()
    hub, _sent = _hub_with_recorder()
    progress = _CopyProgress()
    progress.total = 100
    steps = iter([10, 30, 30, 80, 100])
    reported: list[tuple[int, int]] = []

    async def _interval_passes(waited: Any, _timeout: float) -> None:
        # Each interval the copy reaches its next step; after the last one the copy ends.
        waited.close()
        step = next(steps, None)
        if step is None:
            stop.set()
        else:
            progress.done = step
        raise TimeoutError

    async def _report(previous: int, current: int) -> None:
        reported.append((previous, current))

    monkeypatch.setattr(mod.asyncio, "wait_for", _interval_passes)
    await mod._publish_progress(FakeSession(), hub, "txt_1", None, None, progress, stop, report=_report)

    # The copy caps at 99 %: completion, not progress, reports the end.
    assert reported == [(-1, 10), (10, 30), (30, 80), (80, 99)]


async def test_passthrough_session_completed_follows_the_commit_and_the_task_line(
    tmp_path: Path, job_log: LineCapture
) -> None:
    raw = tmp_path / "raw" / "job1" / "t0.mkv"
    raw.parent.mkdir(parents=True)
    raw.write_bytes(b"data")
    db = _with_job(_db(track_output_path=str(raw), task_output_path="Title (2020)/t0.mkv"))
    log_commits(db)
    hub, _sent = _hub_with_recorder()

    assert await execute_passthrough_task(db, db.rows["transcode_tasks"][0], hub, _settings(MEDIA_ROOT=str(tmp_path)))

    order = job_log.events("commit", "transcode.completed", "session.completed")
    assert order[-3:] == ["commit", "transcode.completed", "session.completed"]


def _file_case(tmp_path: Path, data: bytes = b"data") -> tuple[Path, Path, Any]:
    raw = tmp_path / "raw" / "job1" / "t0.mkv"
    raw.parent.mkdir(parents=True)
    raw.write_bytes(data)
    db = _db(track_output_path=str(raw), task_output_path="Title (2020)/t0.mkv")
    return raw, tmp_path / "media", db


async def test_cross_fs_copy_moves_the_file(tmp_path: Path, monkeypatch: Any) -> None:
    from arm_common import fileops

    raw, media_root, db = _file_case(tmp_path, b"copied bytes")
    hub, _sent = _hub_with_recorder()

    def _exdev(a: object, b: object) -> None:
        raise OSError(errno.EXDEV, "Invalid cross-device link")

    monkeypatch.setattr(fileops.os, "link", _exdev)
    monkeypatch.setattr(fileops.os, "rename", _exdev)

    ok = await execute_passthrough_task(db, db.rows["transcode_tasks"][0], hub, _settings(MEDIA_ROOT=str(media_root)))

    assert ok is True and not raw.exists()
    assert (media_root / "Title (2020)" / "t0.mkv").read_bytes() == b"copied bytes"


async def test_failed_move_fails_the_task(tmp_path: Path, monkeypatch: Any) -> None:
    import arm_backend.passthrough_executor as mod

    _raw, media_root, db = _file_case(tmp_path)
    hub, _sent = _hub_with_recorder()

    def _boom(_i: Path, _o: Path, **_kw: Any) -> PlaceResult:
        raise OSError("disk full")

    monkeypatch.setattr(mod, "transcode_none", _boom)
    ok = await execute_passthrough_task(db, db.rows["transcode_tasks"][0], hub, _settings(MEDIA_ROOT=str(media_root)))

    assert ok is False


async def test_cancel_during_a_cross_fs_copy_fails_the_task_and_keeps_the_source(
    tmp_path: Path, monkeypatch: Any
) -> None:
    import arm_backend.passthrough_executor as mod
    from arm_common import fileops

    raw, media_root, db = _file_case(tmp_path)

    def _exdev(a: object, b: object) -> None:
        raise OSError(errno.EXDEV, "Invalid cross-device link")

    monkeypatch.setattr(fileops.os, "link", _exdev)
    monkeypatch.setattr(fileops.os, "rename", _exdev)
    hub, _sent = _hub_with_recorder()
    real = mod.transcode_none

    def _cancel_then_move(i: Path, o: Path, **kw: Any) -> PlaceResult:
        assert mod.request_cancel("txt_1") is True
        return real(i, o, **kw)

    monkeypatch.setattr(mod, "transcode_none", _cancel_then_move)
    ok = await execute_passthrough_task(db, db.rows["transcode_tasks"][0], hub, _settings(MEDIA_ROOT=str(media_root)))
    assert ok is False and raw.exists()
    assert ok is False


async def test_track_deleted_mid_move_still_completes_task(tmp_path: Path, monkeypatch: Any) -> None:
    import arm_backend.passthrough_executor as mod

    _raw, media_root, db = _file_case(tmp_path)
    hub, _sent = _hub_with_recorder()
    task = db.rows["transcode_tasks"][0]
    real = mod.transcode_none

    def _delete_track_then_move(i: Path, o: Path, **kw: Any) -> PlaceResult:
        db.rows["tracks"] = []  # the track was cascade-deleted while the file moved
        return real(i, o, **kw)

    monkeypatch.setattr(mod, "transcode_none", _delete_track_then_move)
    ok = await execute_passthrough_task(db, task, hub, _settings(MEDIA_ROOT=str(media_root)))

    assert ok is True and task.status == TranscodeTaskStatus.DONE


def test_link_path_moves_without_reading(tmp_path: Path) -> None:
    from arm_backend.passthrough_executor import _CopyProgress, _move_and_chown
    import threading

    raw = tmp_path / "raw" / "t0.mkv"
    raw.parent.mkdir(parents=True)
    raw.write_bytes(b"x" * 100)
    progress = _CopyProgress()

    size = _move_and_chown(raw, tmp_path / "media" / "t0.mkv", _settings(), False, threading.Event(), progress)

    assert size == 100
    assert progress.total == 100 and progress.done == 0


# --- completing from the staged copy ---


def _staged_case(
    tmp_path: Path, *, status: StageStatus = StageStatus.STAGED, write_staged: bool = True
) -> tuple[FakeSession, Path, Path, Path]:
    """A passthrough task whose track is staged: (db, raw, staged, media_root). Raw holds b"raw", staged b"staged"."""
    raw = tmp_path / "raw" / "job1" / "t0.mkv"
    raw.parent.mkdir(parents=True)
    raw.write_bytes(b"raw")
    staged = tmp_path / "raw" / ".staging" / "job1" / "t0.mkv"
    staged.parent.mkdir(parents=True)
    if write_staged:
        staged.write_bytes(b"staged")
    db = _db(track_output_path=str(raw), task_output_path="Title (2020)/t0.mkv")
    db.rows["track_stages"] = [
        TrackStage(
            track_id="trk_1",
            job_id="job_01JZXR7K3M5Q8N4VWA00000001",
            status=status,
            source_path=str(raw),
            dest_path=str(staged),
        )
    ]
    return db, raw, staged, tmp_path / "media"


async def test_passthrough_moves_the_staged_copy_into_media(tmp_path: Path) -> None:
    db, raw, staged, media_root = _staged_case(tmp_path)
    hub, _sent = _hub_with_recorder()

    ok = await execute_passthrough_task(db, db.rows["transcode_tasks"][0], hub, _settings(MEDIA_ROOT=str(media_root)))

    assert ok is True
    assert (media_root / "Title (2020)" / "t0.mkv").read_bytes() == b"staged"
    assert db.rows["track_stages"] == []
    assert not staged.exists()
    assert not raw.exists()


async def test_passthrough_without_a_stage_moves_raw(tmp_path: Path) -> None:
    db, raw, staged, media_root = _staged_case(tmp_path)
    db.rows["track_stages"] = []
    hub, _sent = _hub_with_recorder()

    ok = await execute_passthrough_task(db, db.rows["transcode_tasks"][0], hub, _settings(MEDIA_ROOT=str(media_root)))

    assert ok is True
    assert (media_root / "Title (2020)" / "t0.mkv").read_bytes() == b"raw"
    assert not raw.exists()
    assert staged.read_bytes() == b"staged"  # not this task's stage


async def test_a_staged_row_whose_file_is_missing_falls_back_to_raw(tmp_path: Path) -> None:
    db, raw, staged, media_root = _staged_case(tmp_path, write_staged=False)
    hub, _sent = _hub_with_recorder()

    ok = await execute_passthrough_task(db, db.rows["transcode_tasks"][0], hub, _settings(MEDIA_ROOT=str(media_root)))

    assert ok is True
    assert (media_root / "Title (2020)" / "t0.mkv").read_bytes() == b"raw"
    assert not raw.exists()
    assert db.rows["track_stages"] == []


async def test_a_hard_linked_stage_moves_and_raw_goes_after_the_commit(tmp_path: Path) -> None:
    """The default layout stages by link: moving the staged name leaves raw's other name, which is removed."""
    db, raw, staged, media_root = _staged_case(tmp_path, write_staged=False)
    staged.hardlink_to(raw)
    hub, _sent = _hub_with_recorder()

    ok = await execute_passthrough_task(db, db.rows["transcode_tasks"][0], hub, _settings(MEDIA_ROOT=str(media_root)))

    assert ok is True
    assert (media_root / "Title (2020)" / "t0.mkv").read_bytes() == b"raw"
    assert not raw.exists() and not staged.exists()


@pytest.mark.parametrize(
    "sibling_status",
    [TranscodeTaskStatus.QUEUED, TranscodeTaskStatus.IN_PROGRESS, TranscodeTaskStatus.FAILED],
)
async def test_another_unfinished_task_on_the_track_keeps_its_staged_copy(
    tmp_path: Path, sibling_status: TranscodeTaskStatus
) -> None:
    """A second session's task that is not DONE (a FAILED one retries) reads the stage: the passthrough moves
    raw, which the move consumes, and the staged copy and its row stay."""
    db, raw, staged, media_root = _staged_case(tmp_path)
    db.rows["transcode_tasks"].append(
        TranscodeTask(
            id="txt_2",
            session_application_id="sap_y",
            source_track_id="trk_1",
            status=sibling_status,
            attempts=0,
            progress_pct=0,
            output_path="Other/t0.mkv",
        )
    )
    hub, _sent = _hub_with_recorder()

    ok = await execute_passthrough_task(db, db.rows["transcode_tasks"][0], hub, _settings(MEDIA_ROOT=str(media_root)))

    assert ok is True
    assert (media_root / "Title (2020)" / "t0.mkv").read_bytes() == b"raw"
    assert not raw.exists()
    assert staged.read_bytes() == b"staged"
    assert len(db.rows["track_stages"]) == 1
    assert db.rows["track_stages"][0].status == StageStatus.STAGED


async def test_a_task_queued_during_the_move_keeps_raw_and_restages(tmp_path: Path, monkeypatch: Any) -> None:
    """The reader check ran before the move; a task that appears while it runs would find no staged copy, so
    raw stays and the stage goes back to PENDING for a fresh copy, announced, with the stager woken once the
    restage committed."""
    db, raw, staged, media_root = _staged_case(tmp_path)
    db.rows["track_stages"][0].bytes_durable = 6
    db.rows["track_stages"][0].linked = False
    hub, sent = _hub_with_recorder()
    import arm_backend.passthrough_executor as mod

    woken: list[int] = []
    real_commit = db.commit

    async def _commit() -> None:
        await real_commit()
        woken.append(0)  # a commit landed: any wake recorded after this one followed it

    monkeypatch.setattr(db, "commit", _commit)
    monkeypatch.setattr(mod, "wake_active_stager", lambda: woken.append(1))

    real_move = mod._move_and_chown

    def _move_then_queue_a_sibling(*args: Any, **kwargs: Any) -> Any:
        result = real_move(*args, **kwargs)
        db.rows["transcode_tasks"].append(
            TranscodeTask(
                id="txt_2",
                session_application_id="sap_y",
                source_track_id="trk_1",
                status=TranscodeTaskStatus.QUEUED,
                attempts=0,
                progress_pct=0,
                output_path="Other/t0.mkv",
            )
        )
        return result

    monkeypatch.setattr(mod, "_move_and_chown", _move_then_queue_a_sibling)

    ok = await execute_passthrough_task(db, db.rows["transcode_tasks"][0], hub, _settings(MEDIA_ROOT=str(media_root)))

    assert ok is True
    assert (media_root / "Title (2020)" / "t0.mkv").read_bytes() == b"staged"
    assert raw.read_bytes() == b"raw"
    [stage] = db.rows["track_stages"]
    assert stage.status == StageStatus.PENDING
    assert stage.bytes_durable == 0 and stage.linked is None and stage.staged_at is None
    restarted = [e for e in sent if e["event_type"] == "stage.restarted"]
    assert [(e["topic"], e["payload"]["status"], e["track_id"]) for e in restarted] == [
        ("staging.events", "pending", "trk_1")
    ]
    assert woken[-2:] == [0, 1]  # woken after the terminal commit, once


async def test_a_cancelled_passthrough_from_staging_keeps_the_staged_copy_and_raw(
    tmp_path: Path, monkeypatch: Any
) -> None:
    db, raw, staged, media_root = _staged_case(tmp_path)
    hub, _sent = _hub_with_recorder()
    task = db.rows["transcode_tasks"][0]

    import arm_backend.passthrough_executor as mod
    from arm_common import fileops

    def _exdev(a: object, b: object) -> None:
        raise OSError(18, "Invalid cross-device link")

    monkeypatch.setattr(fileops.os, "link", _exdev)
    real = mod.transcode_none

    def _cancel_then_move(input_path: Path, output_path: Path, **kwargs: Any) -> PlaceResult:
        assert mod.request_cancel("txt_1") is True
        return real(input_path, output_path, **kwargs)

    monkeypatch.setattr(mod, "transcode_none", _cancel_then_move)
    ok = await execute_passthrough_task(db, task, hub, _settings(MEDIA_ROOT=str(media_root)))

    assert ok is False and task.last_error == "cancelled"
    assert staged.read_bytes() == b"staged"
    assert raw.read_bytes() == b"raw"
    assert db.rows["track_stages"][0].status == StageStatus.STAGED


async def test_a_failed_commit_leaves_raw_in_place(tmp_path: Path, monkeypatch: Any) -> None:
    db, raw, staged, media_root = _staged_case(tmp_path)
    hub, _sent = _hub_with_recorder()
    stage = db.rows["track_stages"][0]
    real_commit = db.commit

    async def _commit_fails_on_the_second(*, _n: list[int] = [0]) -> None:  # noqa: B006 - a per-test counter
        _n[0] += 1
        if _n[0] == 2:
            raise RuntimeError("commit failed")
        await real_commit()

    monkeypatch.setattr(db, "commit", _commit_fails_on_the_second)

    with pytest.raises(RuntimeError, match="commit failed"):
        await execute_passthrough_task(db, db.rows["transcode_tasks"][0], hub, _settings(MEDIA_ROOT=str(media_root)))

    assert raw.read_bytes() == b"raw"
    # The move consumed the staged copy; the row's delete rolled back with the failed commit, so it stays STAGED.
    assert stage.status == StageStatus.STAGED


def test_passthrough_source_picks_the_staged_copy_only_when_staged_and_present(tmp_path: Path) -> None:
    staged = tmp_path / "s.mkv"
    staged.write_bytes(b"x")
    raw = tmp_path / "r.mkv"
    track = Track(id="trk_1", job_id="j", kind=TrackKind.VIDEO_TITLE, index=1, source_ref="t0", output_path=str(raw))

    def stage(status: StageStatus, dest: Path = staged) -> TrackStage:
        return TrackStage(track_id="trk_1", job_id="j", status=status, source_path=str(raw), dest_path=str(dest))

    assert passthrough_source(track, stage(StageStatus.STAGED)) == staged
    assert passthrough_source(track, stage(StageStatus.COPYING)) == raw
    assert passthrough_source(track, stage(StageStatus.STAGED, tmp_path / "gone.mkv")) == raw
    assert passthrough_source(track, None) == raw


def test_remove_raw_deletes_the_file_and_only_logs_a_failure(tmp_path: Path, caplog: Any) -> None:
    f = tmp_path / "a.mkv"
    f.write_bytes(b"x")
    _remove_raw(f)
    assert not f.exists()
    _remove_raw(f)  # already gone: silent

    folder = tmp_path / "not-a-file"
    folder.mkdir()
    with caplog.at_level("WARNING"):
        _remove_raw(folder)
    assert "raw source not removed" in caplog.text


@pytest.mark.parametrize("output_path", ["../escaped.mkv", "/abs/escaped.mkv"])
async def test_output_path_outside_media_root_fails_without_moving(tmp_path: Path, output_path: str) -> None:
    media_root = tmp_path / "media"
    raw = tmp_path / "raw" / "job1" / "t0.mkv"
    raw.parent.mkdir(parents=True)
    raw.write_bytes(b"data")

    db = _db(track_output_path=str(raw), task_output_path=output_path)
    hub, _sent = _hub_with_recorder()
    task = db.rows["transcode_tasks"][0]

    ok = await execute_passthrough_task(db, task, hub, _settings(MEDIA_ROOT=str(media_root)))

    assert ok is False
    assert task.status == TranscodeTaskStatus.FAILED
    assert task.last_error is not None and "escapes" in task.last_error
    assert raw.exists()
    assert not (tmp_path / "escaped.mkv").exists()


async def test_passthrough_settle_runs_both_settle_hooks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from arm_backend import passthrough_executor, transcode_apply

    calls = record_settle_hooks(monkeypatch, transcode_apply, passthrough_executor)
    raw = tmp_path / "raw" / "job1" / "t0.mkv"
    raw.parent.mkdir(parents=True)
    raw.write_bytes(b"data")
    db = _with_job(_db(track_output_path=str(raw), task_output_path="Title (2020)/t0.mkv"))
    hub, _sent = _hub_with_recorder()

    assert await execute_passthrough_task(db, db.rows["transcode_tasks"][0], hub, _settings(MEDIA_ROOT=str(tmp_path)))

    assert_both_hooks_ran(calls, "sap_x")
