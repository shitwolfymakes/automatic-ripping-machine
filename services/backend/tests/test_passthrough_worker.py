"""PassthroughWorker: one passthrough move at a time, off the dispatcher tick."""

from __future__ import annotations

import asyncio
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

import arm_backend.passthrough_executor as executor_mod
from arm_backend.config import Settings
from arm_backend.passthrough_worker import PassthroughWorker
from arm_backend.transcode_dispatcher import TranscodeDispatcher
from arm_backend.ws import WSHub
from arm_common import (
    ContainerFormat,
    MediaType,
    Session,
    SessionApplication,
    SessionApplicationStatus,
    Track,
    TranscodePreset,
    TranscodeTask,
    TranscodeTaskStatus,
    TranscodeTool,
)
from arm_common.enums import TrackKind
from arm_common.fileops import CopyCancelled
from tests._fakes import FakeSession
from tests._staged_sources import staged_by_default

_JOB = "job_01JZXR7K3M5Q8N4VWA00000001"


@pytest.fixture(autouse=True)
def _staged_sources(monkeypatch: pytest.MonkeyPatch) -> None:
    staged_by_default(monkeypatch)


def _settings(tmp_path: Path) -> Settings:
    return Settings.model_construct(
        DATABASE_URL="postgresql://x:x@localhost/x",
        ARM_SERVICE_TOKEN="tok-service",
        MAX_PARALLEL_TRANSCODES=2,
        ARM_TRANSCODE_STALE_THRESHOLD_SECONDS=90,
        ARM_TRANSCODE_MAX_ATTEMPTS=3,
        ARM_TRANSCODE_IMAGE="arm-transcode:latest",
        ARM_HOST_RAW_PATH="/host/raw",
        ARM_HOST_MEDIA_PATH="/host/media",
        ARM_HOST_LOGS_PATH="/host/logs",
        ARM_HOST_CERTS_PATH="/host/certs",
        ARM_DOCKER_NETWORK="armv3_default",
        ARM_TRANSCODE_DISPATCH_INTERVAL_SECONDS=5,
        MEDIA_ROOT=str(tmp_path / "media"),
    )


def _factory(db: FakeSession) -> Any:
    class _Factory:
        def __call__(self) -> FakeSession:
            return db

    return _Factory()


def _db_with_passthrough_tasks(tmp_path: Path, count: int = 2) -> FakeSession:
    """`count` queued passthrough tasks (no preset), each with a real raw file."""
    db = FakeSession()
    db.rows["session_applications"] = [
        SessionApplication(id="sap_x", session_id="ses_x", job_id=_JOB, status=SessionApplicationStatus.QUEUED)
    ]
    db.rows["tracks"] = []
    db.rows["transcode_tasks"] = []
    for n in range(count):
        raw = tmp_path / "raw" / f"t{n}.mkv"
        raw.parent.mkdir(parents=True, exist_ok=True)
        raw.write_bytes(b"data")
        db.rows["tracks"].append(
            Track(
                id=f"trk_{n}",
                job_id=_JOB,
                kind=TrackKind.VIDEO_TITLE,
                index=n,
                source_ref=f"t{n}",
                output_path=str(raw),
            )
        )
        db.rows["transcode_tasks"].append(
            TranscodeTask(
                id=f"txt_{n}",
                session_application_id="sap_x",
                source_track_id=f"trk_{n}",
                status=TranscodeTaskStatus.QUEUED,
                attempts=0,
                progress_pct=0,
                output_path=f"Docs/{n}.mkv",
                created_at=datetime.now(UTC) + timedelta(seconds=n),
            )
        )
    return db


class _GatedMove:
    """Stands in for `transcode_none`: blocks in the worker thread until released or cancelled."""

    def __init__(self, real: Any) -> None:
        self._real = real
        self.started = threading.Event()
        self.release = threading.Event()

    def __call__(self, input_path: Path, output_path: Path, **kwargs: Any) -> int:
        self.started.set()
        cancel: threading.Event = kwargs["cancel"]
        while not self.release.is_set():
            if cancel.is_set():
                raise CopyCancelled
            self.release.wait(0.005)
        return self._real(input_path, output_path, **kwargs)


@pytest.fixture
def gate(monkeypatch: pytest.MonkeyPatch) -> _GatedMove:
    gated = _GatedMove(executor_mod.transcode_none)
    monkeypatch.setattr(executor_mod, "transcode_none", gated)
    return gated


async def _until(predicate: Any) -> None:
    for _ in range(500):
        if predicate():
            return
        await asyncio.sleep(0.005)
    raise AssertionError("condition never became true")


def _worker(db: FakeSession, tmp_path: Path, on_move_done: Any = lambda: None) -> PassthroughWorker:
    return PassthroughWorker(_factory(db), WSHub(), _settings(tmp_path), on_move_done=on_move_done)


def _statuses(db: FakeSession) -> dict[str, TranscodeTaskStatus]:
    return {t.id: t.status for t in db.rows["transcode_tasks"]}


async def test_a_submitted_move_runs_to_done_in_its_own_session(tmp_path: Path) -> None:
    db = _db_with_passthrough_tasks(tmp_path, 1)
    worker = _worker(db, tmp_path)

    assert worker.submit("txt_0") is True
    await worker.stop()

    assert _statuses(db) == {"txt_0": TranscodeTaskStatus.DONE}


async def test_second_passthrough_waits_for_the_first(tmp_path: Path, gate: _GatedMove) -> None:
    db = _db_with_passthrough_tasks(tmp_path)
    worker = _worker(db, tmp_path)

    assert worker.submit("txt_0") is True
    await _until(gate.started.is_set)
    assert worker.submit("txt_1") is False  # one move at a time
    assert worker.submit("txt_0") is False  # nor the same id twice
    assert _statuses(db)["txt_1"] == TranscodeTaskStatus.QUEUED

    gate.release.set()
    await worker.stop()
    assert _statuses(db)["txt_0"] == TranscodeTaskStatus.DONE
    assert worker.submit("txt_1") is True
    await worker.stop()
    assert _statuses(db)["txt_1"] == TranscodeTaskStatus.DONE


async def test_cancel_reaches_an_in_flight_move(
    tmp_path: Path, gate: _GatedMove, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`cancel_running` stops the worker's copy, which fails itself within the
    grace window (so no container stop is tried), then deletes the row."""
    import arm_backend.transcode_dispatcher as dispatcher_mod

    monkeypatch.setattr(dispatcher_mod, "_CANCEL_GRACE_SECONDS", 0.2)
    db = _db_with_passthrough_tasks(tmp_path, 1)
    docker = MagicMock()
    disp = TranscodeDispatcher(_settings(tmp_path), _factory(db), docker, WSHub())
    failed: list[tuple[TranscodeTaskStatus, str | None]] = []
    real_finish = executor_mod._PassthroughRun._finish

    async def _record_finish(run: Any, *args: Any, **kwargs: Any) -> Any:
        result = await real_finish(run, *args, **kwargs)
        task = db.rows["transcode_tasks"][0]
        failed.append((task.status, task.last_error))
        return result

    monkeypatch.setattr(executor_mod._PassthroughRun, "_finish", _record_finish)
    disp.passthrough.submit("txt_0")
    await _until(gate.started.is_set)

    await disp.cancel_running("txt_0")
    await disp.passthrough.stop()

    assert failed == [(TranscodeTaskStatus.FAILED, "cancelled")]
    docker.containers.list.assert_not_called()
    assert db.rows["transcode_tasks"] == []


async def test_stop_waits_for_the_running_move(tmp_path: Path, gate: _GatedMove) -> None:
    db = _db_with_passthrough_tasks(tmp_path, 1)
    worker = _worker(db, tmp_path)
    worker.submit("txt_0")
    await _until(gate.started.is_set)

    stopping = asyncio.ensure_future(worker.stop())
    await asyncio.sleep(0.05)
    assert not stopping.done()  # the move is still running
    assert _statuses(db)["txt_0"] == TranscodeTaskStatus.IN_PROGRESS

    gate.release.set()
    await stopping
    assert _statuses(db)["txt_0"] == TranscodeTaskStatus.DONE


async def test_stop_with_nothing_running_returns(tmp_path: Path) -> None:
    await _worker(_db_with_passthrough_tasks(tmp_path, 0), tmp_path).stop()


async def test_a_task_that_is_gone_is_skipped(tmp_path: Path) -> None:
    db = _db_with_passthrough_tasks(tmp_path, 0)
    worker = _worker(db, tmp_path)

    assert worker.submit("txt_missing") is True
    await worker.stop()
    assert worker.submit("txt_missing") is True  # the worker is free again
    await worker.stop()


async def test_a_failing_move_is_logged_and_the_worker_takes_the_next_task(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = _db_with_passthrough_tasks(tmp_path)
    worker = _worker(db, tmp_path)
    real = executor_mod.execute_passthrough_task

    async def _boom_for_first(db_: Any, task: Any, hub: Any, settings_: Any) -> bool | None:
        if task.id == "txt_0":
            raise RuntimeError("boom from hub.emit")
        return await real(db_, task, hub, settings_)

    monkeypatch.setattr(executor_mod, "execute_passthrough_task", _boom_for_first)

    worker.submit("txt_0")
    await worker.stop()
    assert _statuses(db)["txt_0"] == TranscodeTaskStatus.QUEUED

    assert worker.submit("txt_1") is True
    await worker.stop()
    assert _statuses(db)["txt_1"] == TranscodeTaskStatus.DONE


async def test_a_long_move_does_not_block_an_encode_spawn(tmp_path: Path, gate: _GatedMove) -> None:
    """A passthrough task ahead of an encode task in the queue, with its move blocked: one pass still
    spawns the encode while the move is running."""
    db = _db_with_passthrough_tasks(tmp_path, 1)
    db.rows["session_applications"].append(
        SessionApplication(id="sap_enc", session_id="ses_enc", job_id=_JOB, status=SessionApplicationStatus.QUEUED)
    )
    db.rows["sessions"] = [
        Session(
            id="ses_enc",
            name="Movie to Plex",
            media_type=MediaType.MOVIE,
            is_builtin=True,
            rip_preset_id="rpr_x",
            transcode_preset_id="tpr_x",
            output_path_template="{title}/{title}.mkv",
        )
    ]
    db.rows["transcode_presets"] = [
        TranscodePreset(
            id="tpr_x",
            name="Plex 1080p",
            media_type=MediaType.MOVIE,
            is_builtin=True,
            tool=TranscodeTool.HANDBRAKE,
            preset_ref="H.265 MKV 1080p30",
            container=ContainerFormat.MKV,
            encoder="preset",
        )
    ]
    db.rows["transcode_tasks"].append(
        TranscodeTask(
            id="txt_enc",
            session_application_id="sap_enc",
            source_track_id="trk_enc",
            status=TranscodeTaskStatus.QUEUED,
            attempts=0,
            progress_pct=0,
            output_path="Iron Man (2008)/Iron Man.mkv",
            created_at=datetime.now(UTC) + timedelta(seconds=5),
        )
    )
    docker = MagicMock()
    disp = TranscodeDispatcher(_settings(tmp_path), _factory(db), docker, WSHub())

    spawned = await disp.spawn_pending(db)

    assert spawned == 1
    assert docker.containers.run.call_count == 1
    await _until(gate.started.is_set)
    assert not gate.release.is_set()  # the move is still running
    assert _statuses(db)["txt_0"] == TranscodeTaskStatus.IN_PROGRESS

    # The next tick does not submit it again or mistake it for an encode.
    assert await disp.spawn_pending(db) == 0
    assert docker.containers.run.call_count == 1

    gate.release.set()
    await disp.passthrough.stop()
    assert _statuses(db)["txt_0"] == TranscodeTaskStatus.DONE


async def test_the_worker_signals_when_a_move_ends_even_when_it_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = _db_with_passthrough_tasks(tmp_path, 2)
    signals: list[bool] = []

    def _on_move_done() -> None:
        # Signalled once the worker is free, so a resubmit from the signal is accepted.
        signals.append(worker.submit("txt_missing") if not signals else False)

    worker = _worker(db, tmp_path, on_move_done=_on_move_done)

    assert worker.submit("txt_0")
    await worker.stop()
    assert signals[0] is True
    await _until(lambda: len(signals) == 2)  # the resubmitted (missing) task ends and signals again

    async def _boom(*_args: Any) -> bool:
        raise RuntimeError("boom")

    monkeypatch.setattr(executor_mod, "execute_passthrough_task", _boom)
    assert worker.submit("txt_1")
    await _until(lambda: len(signals) == 3)  # a failed move signals too


async def test_a_finished_move_wakes_the_dispatcher_so_the_next_one_starts_at_once(tmp_path: Path) -> None:
    """Two queued passthrough tasks and a tick interval of an hour: the run loop starts the second
    move as soon as the first ends, not at the next tick."""
    db = _db_with_passthrough_tasks(tmp_path, 2)
    disp = TranscodeDispatcher(_settings(tmp_path), _factory(db), MagicMock(), WSHub())
    disp._tick_interval = 3600
    run = asyncio.create_task(disp.run())
    try:
        await _until(lambda: set(_statuses(db).values()) == {TranscodeTaskStatus.DONE})
    finally:
        disp.stop()
        await asyncio.wait_for(run, timeout=2.0)
    await disp.passthrough.stop()
