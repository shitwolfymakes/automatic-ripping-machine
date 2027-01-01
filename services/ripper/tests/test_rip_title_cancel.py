"""Cancelling one title mid-rip, driven through the job controller's `track.cancel_rip` command.

Per title, the title being ripped has its makemkvcon stopped and the rip moves on; a queued one is skipped. One
`mkv all` run is never stopped: the cancelled title's output is discarded once the run ends.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest

import arm_ripper.disc_rip as disc_rip_module
import arm_ripper.eject as eject_module
import arm_ripper.raw_dir as raw_dir_module
from arm_common import DiscType, JobStatus, RipInvocation
from arm_common.enums import TrackKind, TrackStatus
from arm_common.schemas import JobView, RipStartResponse, TrackView, WSEnvelope
from arm_ripper.drive_handle import DriveHandle
from arm_ripper.drive_poll import DriveState
from arm_ripper.drive_ready import ReadyOutcome
from arm_ripper.job_controller import JobController
from arm_ripper.rip import optical_rip as optical_rip_module
from arm_ripper.rip.makemkv_rip import RipDiscResult
from arm_ripper.rip.result import RipResult

_JOB = "job_01M4R7157QDCVQ3MX6M2VK0XX0"


def _track(idx: int, status: TrackStatus = TrackStatus.QUEUED) -> TrackView:
    return TrackView(
        id=f"trk_{idx}",
        job_id=_JOB,
        kind=TrackKind.VIDEO_TITLE,
        index=idx,
        source_ref=str(idx),
        status=status,
        output_path=None,
        size_bytes=None,
        duration_seconds=1800,
        expected_size_bytes=10,
        attempts=0,
        last_error=None,
    )


class _Client:
    def __init__(self) -> None:
        self.patches: list[tuple[str, dict[str, object]]] = []
        self.completed: list[str] = []

    async def update_track(self, track_id: str, **fields: object) -> TrackView:
        self.patches.append((track_id, fields))
        return _track(0)

    async def rip_complete(self, job_id: str) -> JobView:
        self.completed.append(job_id)
        return JobView(
            id=job_id,
            drive_id="drv_x",
            disc_type=DiscType.BLURAY,
            status=JobStatus.RIPPED,
            title=None,
            year=None,
            metadata_json={},
            resumed_from_crash=False,
        )

    def statuses(self, track_id: str) -> list[object]:
        return [f.get("status") for tid, f in self.patches if tid == track_id]


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> dict[str, Any]:
    monkeypatch.setattr(raw_dir_module, "RAW_ROOT", tmp_path)
    monkeypatch.setattr(disc_rip_module, "EJECT_GRACE_SECONDS", 0.0)
    monkeypatch.setattr(disc_rip_module, "read_drive_status", lambda _path: DriveState.DISC_OK)

    async def _eject(self: Any, device_path: str) -> None:
        return None

    async def _ready(_path: str) -> ReadyOutcome:
        return ReadyOutcome.READY

    monkeypatch.setattr(eject_module.Ejector, "eject", _eject)
    monkeypatch.setattr(optical_rip_module, "wait_until_readable", _ready)
    client = _Client()
    controller = JobController(client, "drv_x", device_path=DriveHandle("/dev/sr0"))  # type: ignore[arg-type]
    return {"client": client, "controller": controller, "raw": tmp_path / _JOB}


def _start(env: dict[str, Any], tracks: list[TrackView], invocation: RipInvocation) -> asyncio.Task[None]:
    controller: JobController = env["controller"]
    controller._active_job_id = _JOB
    return asyncio.create_task(
        controller._execute_rip(
            job_id=_JOB,
            disc_type=DiscType.BLURAY,
            device_path="/dev/sr0",
            rip_start=RipStartResponse(
                end_on_completion_message=False,
                job_id=_JOB,
                rip_preset_id="rpr",
                tracks=tracks,
                title_numbers={t.source_ref: int(t.source_ref) for t in tracks},
                rip_invocation=invocation,
            ),
        )
    )


async def _cancel(env: dict[str, Any], track_id: str) -> None:
    controller: JobController = env["controller"]
    await controller.on_ws_command(
        WSEnvelope(
            event_id="evt_1",
            event_type="track.cancel_rip",
            emitted_at=datetime.now(UTC),
            topic="ripper.commands.drv_x",
            payload={"job_id": _JOB, "track_id": track_id, "outcome": "cancelled"},
        )
    )
    await asyncio.gather(*controller._drop_tasks)


def _write(output_dir: Path, position: int) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / f"Disc_t{position:02d}.mkv"
    path.write_bytes(b"x" * 8)
    return path


async def test_cancelling_the_title_being_ripped_stops_only_its_run_and_the_next_title_rips(
    monkeypatch: pytest.MonkeyPatch, env: dict[str, Any]
) -> None:
    ripping = asyncio.Event()
    runs: list[int] = []
    stopped: list[int] = []

    async def fake_rip_disc(*, output_dir: Path, title: int, on_title_start: Any, **_kw: Any) -> RipDiscResult:
        runs.append(title)
        if title == 1:
            _write(output_dir, 0)
            await on_title_start(1)
            ripping.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                stopped.append(title)
                raise
        path = _write(output_dir, 0)
        return RipDiscResult(overall_error=None, titles={title: RipResult(ok=True, output_path=path, size_bytes=8)})

    monkeypatch.setattr(optical_rip_module, "rip_disc", fake_rip_disc)
    rip = _start(env, [_track(1), _track(3)], RipInvocation.PER_TITLE)
    await asyncio.wait_for(ripping.wait(), timeout=2.0)
    await _cancel(env, "trk_1")
    await asyncio.wait_for(rip, timeout=2.0)

    client: _Client = env["client"]
    assert runs == [1, 3]
    assert stopped == [1]
    assert client.statuses("trk_1") == [TrackStatus.IN_PROGRESS, TrackStatus.CANCELLED]
    assert client.statuses("trk_3") == [TrackStatus.IN_PROGRESS, TrackStatus.DONE]
    assert not (env["raw"] / "title-01").exists()
    assert (env["raw"] / "title-03" / "Disc_t00.mkv").exists()
    assert client.completed == [_JOB]


async def test_cancelling_a_queued_title_skips_it(monkeypatch: pytest.MonkeyPatch, env: dict[str, Any]) -> None:
    ripping, go_on = asyncio.Event(), asyncio.Event()
    runs: list[int] = []

    async def fake_rip_disc(*, output_dir: Path, title: int, **_kw: Any) -> RipDiscResult:
        runs.append(title)
        ripping.set()
        await go_on.wait()
        path = _write(output_dir, 0)
        return RipDiscResult(overall_error=None, titles={title: RipResult(ok=True, output_path=path, size_bytes=8)})

    monkeypatch.setattr(optical_rip_module, "rip_disc", fake_rip_disc)
    rip = _start(env, [_track(1), _track(3)], RipInvocation.PER_TITLE)
    await asyncio.wait_for(ripping.wait(), timeout=2.0)
    await _cancel(env, "trk_3")
    go_on.set()
    await asyncio.wait_for(rip, timeout=2.0)

    client: _Client = env["client"]
    assert runs == [1]
    assert client.statuses("trk_1") == [TrackStatus.IN_PROGRESS, TrackStatus.DONE]
    assert client.statuses("trk_3") == [TrackStatus.CANCELLED]
    assert not (env["raw"] / "title-03").exists()


async def test_one_mkv_all_run_goes_on_and_the_cancelled_titles_output_is_discarded(
    monkeypatch: pytest.MonkeyPatch, env: dict[str, Any]
) -> None:
    halfway, go_on = asyncio.Event(), asyncio.Event()
    runs: list[dict[str, Any]] = []

    async def fake_rip_disc(*, output_dir: Path, on_title_done: Any, stop: Any, **kw: Any) -> RipDiscResult:
        runs.append(kw)
        _write(output_dir, 0)
        await on_title_done(0)
        halfway.set()
        await go_on.wait()
        for position in (1, 2):
            _write(output_dir, position)
            await on_title_done(position)
        assert stop is None or not stop.is_set()
        # The run is watched against the files it is to leave, so the dropped title's file stays until it ends.
        assert (output_dir / "Disc_t01.mkv").exists()
        return RipDiscResult(overall_error=None, titles={})

    monkeypatch.setattr(optical_rip_module, "rip_disc", fake_rip_disc)
    rip = _start(env, [_track(0), _track(1), _track(2)], RipInvocation.MKV_ALL)
    await asyncio.wait_for(halfway.wait(), timeout=2.0)
    await _cancel(env, "trk_1")
    go_on.set()
    await asyncio.wait_for(rip, timeout=2.0)

    client: _Client = env["client"]
    assert len(runs) == 1
    assert client.statuses("trk_0") == [TrackStatus.IN_PROGRESS, TrackStatus.DONE]
    assert client.statuses("trk_1") == [TrackStatus.CANCELLED]
    assert client.statuses("trk_2") == [TrackStatus.IN_PROGRESS, TrackStatus.DONE]
    assert not (env["raw"] / "Disc_t01.mkv").exists()
    assert (env["raw"] / "Disc_t02.mkv").exists()


async def test_a_cancelled_disc_backups_folder_is_removed_and_the_rip_completes(
    monkeypatch: pytest.MonkeyPatch, env: dict[str, Any]
) -> None:
    reading, go_on = asyncio.Event(), asyncio.Event()

    async def fake_rip_all(
        *, tracks: list[TrackView], output_dir: Path, on_track_start: Any, on_track_done: Any, **_kw: Any
    ) -> None:
        backup = output_dir / "backup"
        (backup / "BDMV").mkdir(parents=True)
        (backup / "BDMV" / "index.bdmv").write_bytes(b"x")
        await on_track_start(tracks[0])
        reading.set()
        await go_on.wait()
        await on_track_done(tracks[0], RipResult(ok=True, output_path=backup))

    monkeypatch.setattr(disc_rip_module, "rip_all", fake_rip_all)
    backup_track = _track(0).model_copy(update={"kind": TrackKind.DISC_BACKUP})
    rip = _start(env, [backup_track], RipInvocation.MKV_ALL)
    await asyncio.wait_for(reading.wait(), timeout=2.0)
    await _cancel(env, "trk_0")
    go_on.set()
    await asyncio.wait_for(rip, timeout=2.0)

    client: _Client = env["client"]
    assert client.statuses("trk_0") == [TrackStatus.IN_PROGRESS, TrackStatus.CANCELLED]
    assert not (env["raw"] / "backup").exists()
    assert client.completed == [_JOB]


async def test_a_cancel_for_a_title_already_ripped_is_left_alone(
    monkeypatch: pytest.MonkeyPatch, env: dict[str, Any]
) -> None:
    ripping, go_on = asyncio.Event(), asyncio.Event()

    async def fake_rip_disc(*, output_dir: Path, title: int, **_kw: Any) -> RipDiscResult:
        if title == 3:
            ripping.set()
            await go_on.wait()
        path = _write(output_dir, 0)
        return RipDiscResult(overall_error=None, titles={title: RipResult(ok=True, output_path=path, size_bytes=8)})

    monkeypatch.setattr(optical_rip_module, "rip_disc", fake_rip_disc)
    rip = _start(env, [_track(1), _track(3)], RipInvocation.PER_TITLE)
    await asyncio.wait_for(ripping.wait(), timeout=2.0)
    await _cancel(env, "trk_1")
    go_on.set()
    await asyncio.wait_for(rip, timeout=2.0)

    client: _Client = env["client"]
    assert client.statuses("trk_1") == [TrackStatus.IN_PROGRESS, TrackStatus.DONE]
    assert (env["raw"] / "title-01" / "Disc_t00.mkv").exists()


async def test_a_cancel_for_another_job_is_ignored_while_this_one_rips(
    monkeypatch: pytest.MonkeyPatch, env: dict[str, Any]
) -> None:
    ripping, go_on = asyncio.Event(), asyncio.Event()
    monkeypatch.setattr(optical_rip_module, "rip_disc", _held_rip_disc(ripping, go_on))
    rip = _start(env, [_track(1)], RipInvocation.PER_TITLE)
    await asyncio.wait_for(ripping.wait(), timeout=2.0)
    controller: JobController = env["controller"]
    await controller.on_ws_command(
        WSEnvelope(
            event_id="evt_1",
            event_type="track.cancel_rip",
            emitted_at=datetime.now(UTC),
            topic="ripper.commands.drv_x",
            payload={"job_id": "job_other", "track_id": "trk_1", "outcome": "cancelled"},
        )
    )
    assert controller._drop_tasks == set()
    go_on.set()
    await asyncio.wait_for(rip, timeout=2.0)
    assert env["client"].statuses("trk_1") == [TrackStatus.IN_PROGRESS, TrackStatus.DONE]


async def test_a_cancel_with_no_rip_under_way_is_ignored(env: dict[str, Any]) -> None:
    controller: JobController = env["controller"]
    await controller.on_ws_command(
        WSEnvelope(
            event_id="evt_1",
            event_type="track.cancel_rip",
            emitted_at=datetime.now(UTC),
            topic="ripper.commands.drv_x",
            payload={"job_id": _JOB, "track_id": "trk_1", "outcome": "cancelled"},
        )
    )
    assert controller._drop_tasks == set()
    assert env["client"].patches == []


async def test_a_title_cancelled_before_a_restart_is_not_read_again(
    monkeypatch: pytest.MonkeyPatch, env: dict[str, Any]
) -> None:
    """Crash recovery leaves a CANCELLED title as it is, so the resumed rip's start lists it so; the ripper never
    reads it (a read would 409 at its IN_PROGRESS mark)."""
    runs: list[int] = []

    async def fake_rip_disc(*, output_dir: Path, title: int, **_kw: Any) -> RipDiscResult:
        runs.append(title)
        path = _write(output_dir, 0)
        return RipDiscResult(overall_error=None, titles={title: RipResult(ok=True, output_path=path, size_bytes=8)})

    monkeypatch.setattr(optical_rip_module, "rip_disc", fake_rip_disc)
    rip = _start(env, [_track(1), _track(3, TrackStatus.CANCELLED)], RipInvocation.PER_TITLE)
    await asyncio.wait_for(rip, timeout=2.0)

    client: _Client = env["client"]
    assert runs == [1]
    assert client.statuses("trk_3") == []
    assert client.completed == [_JOB]


async def _drop(env: dict[str, Any], track_id: str, outcome: str) -> None:
    controller: JobController = env["controller"]
    await controller.on_ws_command(
        WSEnvelope(
            event_id="evt_2",
            event_type="track.cancel_rip",
            emitted_at=datetime.now(UTC),
            topic="ripper.commands.drv_x",
            payload={"job_id": _JOB, "track_id": track_id, "outcome": outcome},
        )
    )
    await asyncio.gather(*controller._drop_tasks)


def _held_rip_disc(ripping: asyncio.Event, go_on: asyncio.Event) -> Any:
    """A per-title rip_disc that holds title 1 mid-read until `go_on`, then finishes every title."""

    async def fake_rip_disc(*, output_dir: Path, title: int, on_title_start: Any, **_kw: Any) -> RipDiscResult:
        if title == 1:
            await on_title_start(1)
            ripping.set()
            await go_on.wait()
        path = _write(output_dir, 0)
        return RipDiscResult(overall_error=None, titles={title: RipResult(ok=True, output_path=path, size_bytes=8)})

    return fake_rip_disc


async def test_an_untick_of_the_title_being_read_leaves_it_ripping(
    monkeypatch: pytest.MonkeyPatch, env: dict[str, Any], caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger="arm_ripper.job_controller")
    ripping, go_on = asyncio.Event(), asyncio.Event()
    monkeypatch.setattr(optical_rip_module, "rip_disc", _held_rip_disc(ripping, go_on))
    rip = _start(env, [_track(1)], RipInvocation.PER_TITLE)
    await asyncio.wait_for(ripping.wait(), timeout=2.0)
    await _drop(env, "trk_1", "skipped")
    go_on.set()
    await asyncio.wait_for(rip, timeout=2.0)

    client: _Client = env["client"]
    assert client.statuses("trk_1") == [TrackStatus.IN_PROGRESS, TrackStatus.DONE]
    assert "was unticked after its read began; it is ripped" in caplog.text


async def test_a_drop_the_backend_refuses_leaves_the_title_ripping(
    monkeypatch: pytest.MonkeyPatch, env: dict[str, Any], caplog: pytest.LogCaptureFixture
) -> None:
    ripping, go_on = asyncio.Event(), asyncio.Event()
    monkeypatch.setattr(optical_rip_module, "rip_disc", _held_rip_disc(ripping, go_on))
    client: _Client = env["client"]
    accept = client.update_track

    async def refuse_drops(track_id: str, **fields: object) -> TrackView:
        if fields.get("status") is TrackStatus.CANCELLED:
            req = httpx.Request("PATCH", f"https://x/api/ripper/tracks/{track_id}")
            raise httpx.HTTPStatusError("409", request=req, response=httpx.Response(409, request=req))
        return await accept(track_id, **fields)

    monkeypatch.setattr(client, "update_track", refuse_drops)
    rip = _start(env, [_track(1), _track(3)], RipInvocation.PER_TITLE)
    await asyncio.wait_for(ripping.wait(), timeout=2.0)
    await _drop(env, "trk_1", "cancelled")
    go_on.set()
    await asyncio.wait_for(rip, timeout=2.0)

    assert "the backend refused the cancelled mark" in caplog.text
    # Nothing was dropped here either: the refused title rips on and its file is kept.
    assert client.statuses("trk_1") == [TrackStatus.IN_PROGRESS, TrackStatus.DONE]
    assert client.statuses("trk_3") == [TrackStatus.IN_PROGRESS, TrackStatus.DONE]
    assert (env["raw"] / "title-01" / "Disc_t00.mkv").exists()
    assert client.completed == [_JOB]


async def test_a_cancel_rip_command_with_a_bad_payload_is_ignored(
    env: dict[str, Any], caplog: pytest.LogCaptureFixture
) -> None:
    controller: JobController = env["controller"]
    await controller.on_ws_command(
        WSEnvelope(
            event_id="evt_3",
            event_type="track.cancel_rip",
            emitted_at=datetime.now(UTC),
            topic="ripper.commands.drv_x",
            payload={"job_id": _JOB, "track_id": "trk_1", "outcome": "done"},
        )
    )
    assert "track.cancel_rip with a bad payload" in caplog.text
    assert controller._drop_tasks == set()


def _title_run(tmp_path: Path, cancel: asyncio.Event) -> Any:
    async def _start_cb(_track: TrackView) -> None:
        return None

    return optical_rip_module._TitleRun(
        device_path="/dev/sr0",
        output_dir=tmp_path / "title-01",
        track=_track(1),
        title=1,
        on_track_start=_start_cb,
        on_track_progress=None,
        min_length_seconds=0,
        stop=None,
        drive_lost=None,
        end_on_completion=False,
        cancel=cancel,
        keep_3d=False,
    )


async def test_a_title_dropped_before_its_attempt_is_reported_cancelled_without_a_run(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    async def no_run(**_kw: Any) -> RipDiscResult:  # pragma: no cover - must not run
        raise AssertionError("makemkvcon must not run for a dropped title")

    monkeypatch.setattr(optical_rip_module, "rip_disc", no_run)
    cancel = asyncio.Event()
    cancel.set()
    done: list[RipResult] = []

    async def on_done(_track: TrackView, result: RipResult) -> None:
        done.append(result)

    await _title_run(tmp_path, cancel).attempt(on_done)

    assert [r.error for r in done] == [optical_rip_module.CANCELLED_ERROR]


async def test_cancelling_an_attempt_from_outside_stops_its_run(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    started, stopped = asyncio.Event(), asyncio.Event()

    async def held(**_kw: Any) -> RipDiscResult:
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            # Killing and reaping makemkvcon takes the run a few turns of the loop.
            for _ in range(3):
                await asyncio.sleep(0)
            stopped.set()
        raise AssertionError("unreachable")  # pragma: no cover

    monkeypatch.setattr(optical_rip_module, "rip_disc", held)

    async def on_done(_track: TrackView, _result: RipResult) -> None:  # pragma: no cover - not reached
        return None

    attempt = asyncio.create_task(_title_run(tmp_path, asyncio.Event()).attempt(on_done))
    await asyncio.wait_for(started.wait(), timeout=2.0)
    attempt.cancel()
    with pytest.raises(asyncio.CancelledError):
        await attempt
    # The attempt ends only once its run has unwound: the drive is not released under a live makemkvcon.
    assert stopped.is_set()
