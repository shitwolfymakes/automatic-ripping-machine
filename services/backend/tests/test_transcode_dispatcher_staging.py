"""The dispatcher's staging gate: encode tasks wait for a STAGED source and fail with a FAILED one, a
passthrough waits for its stage unless the track has none, and held tasks neither spawn nor use the encode cap."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from arm_backend import transcode_dispatcher
from arm_backend.transcode_dispatcher import TranscodeDispatcher, failed_stage_reason, held_for_staging
from arm_backend.ws import WSHub
from arm_common import (
    ContainerFormat,
    MediaType,
    SessionApplicationStatus,
    StageStatus,
    Track,
    TrackKind,
    TrackStage,
    TrackStatus,
    TranscodePreset,
    TranscodeTask,
    TranscodeTaskStatus,
    TranscodeTool,
)
from tests._fakes import FakeSession
from tests._staged_sources import staged_by_default
from tests.test_transcode_dispatcher import (
    _app_with_one_task,
    _db_factory,
    _passthrough_db,
    _settings,
    _spawn_and_settle,
)


@pytest.fixture(autouse=True)
def _staged_sources(monkeypatch: pytest.MonkeyPatch) -> None:
    staged_by_default(monkeypatch)


def _stage(status: StageStatus, track_id: str = "trk_1", dest: str = "/raw/.staging/j/t.mkv") -> TrackStage:
    return TrackStage(
        track_id=track_id,
        job_id="job_01JZXR7K3M5Q8N4VWA00000001",
        status=status,
        source_path="/raw/j/t.mkv",
        dest_path=dest,
    )


_ENCODE = TranscodePreset(
    id="tpr_x",
    name="Plex 1080p",
    media_type=MediaType.MOVIE,
    is_builtin=True,
    tool=TranscodeTool.HANDBRAKE,
    preset_ref="H.265 MKV 1080p30",
    container=ContainerFormat.MKV,
    encoder="preset",
)


@pytest.mark.parametrize(
    ("stage_status", "encode_held", "passthrough_held"),
    [
        (None, True, False),
        (StageStatus.PENDING, True, True),
        (StageStatus.COPYING, True, True),
        (StageStatus.STALLED, True, True),
        (StageStatus.FAILED, True, True),
        (StageStatus.STAGED, False, False),
    ],
)
def test_held_for_staging_decision(stage_status: StageStatus | None, encode_held: bool, passthrough_held: bool) -> None:
    stage = None if stage_status is None else _stage(stage_status)
    assert held_for_staging(stage, _ENCODE) is encode_held
    assert held_for_staging(stage, None) is passthrough_held


def _encode_db(stages: list[TrackStage] | None) -> FakeSession:
    db = _app_with_one_task(TranscodeTaskStatus.QUEUED, created_at=datetime.now(UTC))
    if stages is not None:
        db.rows["track_stages"] = stages
    return db


@pytest.mark.parametrize(
    ("stage_status", "preset", "expected"),
    [
        (None, _ENCODE, None),
        (StageStatus.COPYING, _ENCODE, None),
        (StageStatus.STAGED, _ENCODE, None),
        (StageStatus.FAILED, None, None),
        (StageStatus.FAILED, _ENCODE, "staging the source failed: source file is gone"),
    ],
)
def test_failed_stage_reason(
    stage_status: StageStatus | None, preset: TranscodePreset | None, expected: str | None
) -> None:
    stage = None if stage_status is None else _stage(stage_status)
    if stage is not None:
        stage.last_error = "source file is gone"
    assert failed_stage_reason(stage, preset) == expected


def test_failed_stage_reason_without_a_recorded_error() -> None:
    assert failed_stage_reason(_stage(StageStatus.FAILED), _ENCODE) == "staging the source failed: no reason recorded"


@pytest.mark.parametrize("stage_status", [None, StageStatus.PENDING, StageStatus.COPYING, StageStatus.STALLED])
async def test_an_encode_task_waits_until_its_source_is_staged(stage_status: StageStatus | None) -> None:
    db = _encode_db([] if stage_status is None else [_stage(stage_status)])
    docker = MagicMock()
    disp = TranscodeDispatcher(_settings(), _db_factory(db), docker, WSHub())

    assert await disp.spawn_pending(db) == 0

    docker.containers.run.assert_not_called()
    assert db.rows["transcode_tasks"][0].status == TranscodeTaskStatus.QUEUED


async def test_an_encode_task_fails_with_its_failed_stage_error() -> None:
    stage = _stage(StageStatus.FAILED)
    stage.last_error = "source file is gone"
    db = _encode_db([stage])
    docker = MagicMock()
    hub = WSHub()
    sent: list[dict[str, Any]] = []

    async def _capture(**kwargs: Any) -> None:
        sent.append(kwargs)

    hub.emit = _capture  # type: ignore[method-assign]
    disp = TranscodeDispatcher(_settings(), _db_factory(db), docker, hub)

    assert await disp.spawn_pending(db) == 0

    docker.containers.run.assert_not_called()
    task = db.rows["transcode_tasks"][0]
    assert task.status == TranscodeTaskStatus.FAILED
    assert task.last_error == "staging the source failed: source file is gone"
    assert db.rows["session_applications"][0].status == SessionApplicationStatus.FAILED
    assert [e["event_type"] for e in sent].count("task.failed") == 1


async def test_an_encode_task_spawns_once_its_source_is_staged() -> None:
    db = _encode_db([_stage(StageStatus.COPYING)])
    docker = MagicMock()
    disp = TranscodeDispatcher(_settings(), _db_factory(db), docker, WSHub())
    assert await disp.spawn_pending(db) == 0

    db.rows["track_stages"][0].status = StageStatus.STAGED

    assert await disp.spawn_pending(db) == 1
    docker.containers.run.assert_called_once()


async def test_held_tasks_do_not_consume_the_encode_slots_or_the_scan_cap(caplog: pytest.LogCaptureFixture) -> None:
    db = _encode_db([_stage(StageStatus.PENDING, "trk_1"), _stage(StageStatus.STAGED, "trk_2")])
    db.rows["transcode_tasks"].append(
        TranscodeTask(
            id="txt_2",
            session_application_id="sap_x",
            source_track_id="trk_2",
            status=TranscodeTaskStatus.QUEUED,
            attempts=0,
            progress_pct=0,
            output_path="Iron Man (2008)/Iron Man 2.mkv",
            created_at=datetime.now(UTC) + timedelta(seconds=1),
        )
    )
    docker = MagicMock()
    disp = TranscodeDispatcher(_settings(MAX_PARALLEL_TRANSCODES=1), _db_factory(db), docker, WSHub())

    with caplog.at_level(logging.DEBUG, logger="arm_backend.transcode_dispatcher"):
        assert await disp.spawn_pending(db) == 1

    spawned_label = docker.containers.run.call_args.kwargs["labels"]
    assert spawned_label == {"arm.task_id": "txt_2"}
    assert "1 task(s) held waiting for staged files" in caplog.text


async def test_a_task_with_no_stage_row_gets_one_queued_and_the_stager_woken(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    db = _encode_db([])
    settings = _settings()
    job_id = "job_01JZXR7K3M5Q8N4VWA00000001"
    db.rows["tracks"] = [
        Track(
            id="trk_1",
            job_id=job_id,
            kind=TrackKind.VIDEO_TITLE,
            status=TrackStatus.DONE,
            output_path=f"{settings.RAW_ROOT}/{job_id}/t.mkv",
        )
    ]
    woken: list[int] = []
    monkeypatch.setattr(transcode_dispatcher, "wake_active_stager", lambda: woken.append(1))
    disp = TranscodeDispatcher(settings, _db_factory(db), MagicMock(), WSHub())

    with caplog.at_level(logging.INFO, logger="arm_backend.transcode_dispatcher"):
        assert await disp.spawn_pending(db) == 0
        await disp.spawn_pending(db)

    assert [(s.track_id, s.status) for s in db.rows["track_stages"]] == [("trk_1", StageStatus.PENDING)]
    assert woken == [1]
    assert caplog.text.count("task_id=txt_1 had no stage row; queued one") == 1


async def test_a_task_whose_track_cannot_be_staged_stays_held(caplog: pytest.LogCaptureFixture) -> None:
    db = _encode_db([])
    db.rows["tracks"] = [Track(id="trk_1", job_id="job_x", kind=TrackKind.VIDEO_TITLE, output_path=None)]
    disp = TranscodeDispatcher(_settings(), _db_factory(db), MagicMock(), WSHub())

    with caplog.at_level(logging.WARNING, logger="arm_backend.transcode_dispatcher"):
        assert await disp.spawn_pending(db) == 0
        assert await disp.spawn_pending(db) == 0

    assert db.rows["track_stages"] == []
    assert db.rows["transcode_tasks"][0].status == TranscodeTaskStatus.QUEUED
    # Held on every pass, logged on the first only.
    assert caplog.text.count("task_id=txt_1 has no stage row and its track can't be staged; held") == 1


async def test_a_held_task_with_a_stage_row_is_not_logged_as_unstaged(caplog: pytest.LogCaptureFixture) -> None:
    db = _encode_db([_stage(StageStatus.PENDING)])
    disp = TranscodeDispatcher(_settings(), _db_factory(db), MagicMock(), WSHub())

    with caplog.at_level(logging.DEBUG, logger="arm_backend.transcode_dispatcher"):
        await disp.spawn_pending(db)

    assert "has no stage row" not in caplog.text


@pytest.mark.parametrize(
    "stage_status", [StageStatus.PENDING, StageStatus.COPYING, StageStatus.STALLED, StageStatus.FAILED]
)
async def test_passthrough_waits_for_its_stage_to_finish(tmp_path: Path, stage_status: StageStatus) -> None:
    db, raw = _passthrough_db(tmp_path)
    db.rows["track_stages"] = [_stage(stage_status)]
    disp = TranscodeDispatcher(_settings(MEDIA_ROOT=str(tmp_path / "media")), _db_factory(db), MagicMock(), WSHub())

    await disp.spawn_pending(db)

    assert db.rows["transcode_tasks"][0].status == TranscodeTaskStatus.QUEUED
    assert raw.exists()


async def test_a_passthrough_held_by_a_failed_stage_is_logged_once(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """S7 stays strict: a FAILED stage holds the passthrough (raw is not used), but the hold is visible, once
    per task however many passes find it."""
    db, raw = _passthrough_db(tmp_path)
    stage = _stage(StageStatus.FAILED)
    stage.last_error = "OSError: [Errno 28] No space left on device"
    db.rows["track_stages"] = [stage]
    disp = TranscodeDispatcher(_settings(MEDIA_ROOT=str(tmp_path / "media")), _db_factory(db), MagicMock(), WSHub())

    with caplog.at_level(logging.WARNING, logger="arm_backend.transcode_dispatcher"):
        for _ in range(3):
            await disp.spawn_pending(db)

    assert db.rows["transcode_tasks"][0].status == TranscodeTaskStatus.QUEUED
    assert raw.exists()
    held = [r.getMessage() for r in caplog.records if "held: the stage of" in r.getMessage()]
    assert held == [
        "task_id=txt_1 held: the stage of track_id=trk_1 failed (OSError: [Errno 28] No space left on device); "
        "retry the stage to run it"
    ]


async def test_a_retried_stage_that_fails_again_is_logged_again(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """A pass that finds the retried stage pending clears the once-only mark, so its next failure warns."""
    db, _raw = _passthrough_db(tmp_path)
    stage = _stage(StageStatus.FAILED)
    db.rows["track_stages"] = [stage]
    disp = TranscodeDispatcher(_settings(MEDIA_ROOT=str(tmp_path / "media")), _db_factory(db), MagicMock(), WSHub())

    with caplog.at_level(logging.WARNING, logger="arm_backend.transcode_dispatcher"):
        for status in (StageStatus.FAILED, StageStatus.PENDING, StageStatus.FAILED):
            stage.status = status
            await disp.spawn_pending(db)

    assert len([r for r in caplog.records if "held: the stage of" in r.getMessage()]) == 2


@pytest.mark.parametrize("stage_status", [None, StageStatus.STAGED])
async def test_passthrough_runs_once_staged_or_without_a_stage(
    tmp_path: Path, stage_status: StageStatus | None
) -> None:
    db, raw = _passthrough_db(tmp_path)
    db.rows["track_stages"] = [] if stage_status is None else [_stage(stage_status)]
    disp = TranscodeDispatcher(_settings(MEDIA_ROOT=str(tmp_path / "media")), _db_factory(db), MagicMock(), WSHub())

    await _spawn_and_settle(disp, db)

    assert db.rows["transcode_tasks"][0].status == TranscodeTaskStatus.DONE
    assert not raw.exists()


async def test_a_finished_passthrough_releases_the_staged_copy(tmp_path: Path) -> None:
    db, _raw = _passthrough_db(tmp_path)
    staged = tmp_path / "staged.mkv"
    staged.write_bytes(b"data")
    db.rows["track_stages"] = [_stage(StageStatus.STAGED, dest=str(staged))]
    disp = TranscodeDispatcher(_settings(MEDIA_ROOT=str(tmp_path / "media")), _db_factory(db), MagicMock(), WSHub())

    await _spawn_and_settle(disp, db)

    assert not staged.exists()
    assert db.rows["track_stages"] == []


async def test_the_passthrough_worker_moves_the_staged_copy_and_then_removes_raw(tmp_path: Path) -> None:
    """The dispatcher hands a staged passthrough to its worker, which moves the staged copy (not raw) into
    media and deletes raw once the DONE commit holds."""
    db, raw = _passthrough_db(tmp_path)
    staged = tmp_path / "staged.mkv"
    staged.write_bytes(b"staged")
    db.rows["track_stages"] = [_stage(StageStatus.STAGED, dest=str(staged))]
    disp = TranscodeDispatcher(_settings(MEDIA_ROOT=str(tmp_path / "media")), _db_factory(db), MagicMock(), WSHub())

    assert await disp.spawn_pending(db) == 0
    assert len(disp.passthrough._tasks) == 1
    await disp.passthrough.stop()

    assert db.rows["transcode_tasks"][0].status == TranscodeTaskStatus.DONE
    assert (tmp_path / "media" / "Iron Man (2008)" / "Iron Man.mkv").read_bytes() == b"staged"
    assert not staged.exists()
    assert not raw.exists()


async def test_a_passthrough_whose_commit_fails_keeps_raw_and_the_stage_row(tmp_path: Path) -> None:
    db, raw = _passthrough_db(tmp_path)
    staged = tmp_path / "staged.mkv"
    staged.write_bytes(b"data")
    db.rows["track_stages"] = [_stage(StageStatus.STAGED, dest=str(staged))]
    real_commit = db.commit
    failed: list[bool] = []

    async def _commit_fails_on_the_terminal_state() -> None:
        # Fails the one commit that writes the terminal state (with the release), whatever commits came first.
        if not failed and db.rows["transcode_tasks"][0].status == TranscodeTaskStatus.DONE:
            failed.append(True)
            raise RuntimeError("commit failed")
        await real_commit()

    db.commit = _commit_fails_on_the_terminal_state  # type: ignore[method-assign]
    disp = TranscodeDispatcher(_settings(MEDIA_ROOT=str(tmp_path / "media")), _db_factory(db), MagicMock(), WSHub())

    await _spawn_and_settle(disp, db)

    assert failed == [True]
    assert raw.exists()  # removed only after the DONE commit


async def test_a_failed_passthrough_keeps_the_staged_copy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db, _raw = _passthrough_db(tmp_path)

    def _refuse(*_a: object, **_k: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr("arm_backend.passthrough_executor.transcode_none", _refuse)
    staged = tmp_path / "staged.mkv"
    staged.write_bytes(b"data")
    db.rows["track_stages"] = [_stage(StageStatus.STAGED, dest=str(staged))]
    disp = TranscodeDispatcher(_settings(MEDIA_ROOT=str(tmp_path / "media")), _db_factory(db), MagicMock(), WSHub())

    await _spawn_and_settle(disp, db)

    assert db.rows["transcode_tasks"][0].status == TranscodeTaskStatus.FAILED
    assert staged.exists()
    assert len(db.rows["track_stages"]) == 1


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({}, True),
        ({"ARM_HOST_RAW_PATH": "", "ARM_HOST_STAGING_PATH": "/host/stage"}, True),
        ({"ARM_HOST_RAW_PATH": ""}, False),
        ({"ARM_HOST_MEDIA_PATH": ""}, False),
        # Transcoders ship their logs over REST, so the logs path is not needed.
        ({"ARM_HOST_LOGS_PATH": ""}, True),
        ({"ARM_HOST_CERTS_PATH": ""}, False),
    ],
)
def test_host_paths_need_media_certs_and_raw_or_staging(overrides: dict[str, str], expected: bool) -> None:
    disp = TranscodeDispatcher(_settings(**overrides), MagicMock(), MagicMock(), WSHub())
    assert disp.host_paths_set() is expected


def test_the_transcoder_mounts_staging_read_only_and_never_raw() -> None:
    from arm_backend.transcode_container_spec import task_volumes

    volumes = task_volumes(_settings())
    assert volumes["/host/raw/.staging"] == {"bind": "/staging", "mode": "ro"}
    assert "/raw" not in {mount["bind"] for mount in volumes.values()}


def test_a_staging_path_outside_raw_is_the_staging_mount() -> None:
    from arm_backend.transcode_container_spec import task_volumes

    volumes = task_volumes(_settings(ARM_HOST_STAGING_PATH="/mnt/fast"))
    assert volumes["/mnt/fast"] == {"bind": "/staging", "mode": "ro"}
    assert "/host/raw" not in volumes


_JOB_ID = "job_01JZXR7K3M5Q8N4VWA00000001"


def _seed_excluded_copy(db: FakeSession, tmp_path: Path) -> tuple[Path, Path]:
    """The task's track and a track excluded at review (no task), both staged; returns their copies."""
    kept, excluded = tmp_path / "t1.mkv", tmp_path / "t9.mkv"
    kept.write_bytes(b"1")
    excluded.write_bytes(b"9")
    db.rows["tracks"] = [
        Track(id=tid, job_id=_JOB_ID, kind=TrackKind.VIDEO_TITLE, status=TrackStatus.DONE) for tid in ("trk_1", "trk_9")
    ]
    db.rows["track_stages"] = [
        _stage(StageStatus.STAGED, "trk_1", dest=str(kept)),
        _stage(StageStatus.STAGED, "trk_9", dest=str(excluded)),
    ]
    return kept, excluded


async def test_a_task_failed_before_spawn_releases_the_copies_no_task_will_read(tmp_path: Path) -> None:
    db = _encode_db(None)
    kept, excluded = _seed_excluded_copy(db, tmp_path)
    disp = TranscodeDispatcher(_settings(), _db_factory(db), MagicMock(), WSHub())

    await disp._fail_queued_task(db, db.rows["transcode_tasks"][0], "no encoder")

    assert not excluded.exists()
    assert kept.exists()  # a FAILED task keeps its copy for a retry
    assert [s.track_id for s in db.rows["track_stages"]] == ["trk_1"]


async def test_a_stale_task_hard_failed_by_the_sweep_releases_the_copies_no_task_will_read(tmp_path: Path) -> None:
    db = _app_with_one_task(
        TranscodeTaskStatus.IN_PROGRESS,
        claimed_by="dead-host",
        claim_heartbeat_at=datetime.now(UTC) - timedelta(seconds=200),
        attempts=3,
    )
    kept, excluded = _seed_excluded_copy(db, tmp_path)
    disp = TranscodeDispatcher(_settings(ARM_TRANSCODE_MAX_ATTEMPTS=3), _db_factory(db), MagicMock(), WSHub())

    await disp.sweeps.sweep_stale_claims(db)

    assert not excluded.exists() and kept.exists()
    assert [s.track_id for s in db.rows["track_stages"]] == ["trk_1"]


async def test_an_encode_held_for_staging_takes_no_pool_slot_or_scan_window(monkeypatch: pytest.MonkeyPatch) -> None:
    # A one-task scan window: if the held task counted against it, the staged task behind it would not run.
    monkeypatch.setattr(transcode_dispatcher, "_QUEUE_SCAN_LIMIT", 1)
    db = _encode_db([_stage(StageStatus.PENDING, "trk_1"), _stage(StageStatus.STAGED, "trk_2")])
    db.rows["transcode_tasks"].append(
        TranscodeTask(
            id="txt_2",
            session_application_id="sap_x",
            source_track_id="trk_2",
            status=TranscodeTaskStatus.QUEUED,
            attempts=0,
            progress_pct=0,
            output_path="Iron Man (2008)/Iron Man 2.mkv",
            created_at=datetime.now(UTC) + timedelta(seconds=1),
        )
    )
    docker = MagicMock()
    disp = TranscodeDispatcher(_settings(MAX_PARALLEL_TRANSCODES=1), _db_factory(db), docker, WSHub())

    assert await disp.spawn_pending(db) == 1

    held, spawned = db.rows["transcode_tasks"]
    assert docker.containers.run.call_args.kwargs["labels"] == {"arm.task_id": "txt_2"}
    assert (held.status, held.pool, held.gpu_id) == (TranscodeTaskStatus.QUEUED, None, None)
    assert spawned.pool is not None


async def test_a_passthrough_held_for_staging_is_not_submitted(tmp_path: Path) -> None:
    db, raw = _passthrough_db(tmp_path)
    db.rows["track_stages"] = [_stage(StageStatus.COPYING)]
    disp = TranscodeDispatcher(_settings(MEDIA_ROOT=str(tmp_path / "media")), _db_factory(db), MagicMock(), WSHub())
    submit = MagicMock()
    disp.passthrough.submit = submit  # type: ignore[method-assign]

    await disp.spawn_pending(db)

    submit.assert_not_called()
    task = db.rows["transcode_tasks"][0]
    assert (task.status, task.pool) == (TranscodeTaskStatus.QUEUED, None)
    assert raw.exists()
