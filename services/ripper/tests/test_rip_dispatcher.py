"""Dispatcher tests.

Two surfaces:

(1) `probe_drive_media` — the heartbeat/manual-trigger pre-check probe.
    Pure ioctl, no read-verify.

(2) `rip_all` for DVD/BD discs — the single-invocation flow.
    Faked `rip_disc` simulates per-title outcomes (a TitleStart hook
    fires, then a per-title RipResult comes back); the dispatcher
    fans the lifecycle hooks out to the right TrackView and handles
    skipped-by-minlength + disc-level failures.
"""

from __future__ import annotations

import asyncio
import contextlib
import errno
import logging
import os
from pathlib import Path
from typing import Any

import pytest

import arm_ripper.drive_status as drive_status_module
import arm_ripper.rip.dispatcher as dispatcher_module
import arm_ripper.rip.optical_rip as optical_rip_module
import arm_ripper.rip.track_callbacks as track_callbacks_module
from arm_common import DiscType, DriveMediaStatus
from arm_common.enums import TrackKind, TrackStatus
from arm_common.schemas import TrackView

from arm_ripper.drive_status import probe_drive_media
from arm_ripper.rip.dispatcher import NO_RIP_TOOL, rip_all as _rip_all, rip_tool
from arm_ripper.rip.makemkv_rip import RipDiscResult
from arm_ripper.rip.optical_rip import (
    _eligible_source_indexes,
    _finished_file,
    _first_eligible_track,
    _index_tracks,
    _meets_min_length,
    _no_output_error,
    _scan_duration,
)
from arm_ripper.rip.result import RipResult


def _identity_numbers(tracks: list[TrackView]) -> dict[str, int]:
    """The backend's answer for a DVD or a fallback Blu-ray: each numeric ref is its own title number."""
    return {t.source_ref: int(t.source_ref) for t in tracks if t.source_ref.isdigit()}


async def rip_all(*, tracks: list[TrackView], **kwargs: Any) -> None:
    """`rip_all` with the identity title numbers unless a test names its own."""
    kwargs.setdefault("title_numbers", _identity_numbers(tracks))
    await _rip_all(tracks=tracks, **kwargs)


def _track(
    idx: int,
    source_ref: str | None = None,
    duration_seconds: int | None = 1800,
    expected_duration_seconds: int | None = None,
) -> TrackView:
    """Default duration is 30 min so the dispatcher's eligibility
    filter (`duration_seconds >= min_length_seconds`) treats it as
    rippable. Pass an explicit duration to test below-minlength
    skipping."""
    return TrackView(
        id=f"trk_{idx}",
        job_id="job_test",
        kind=TrackKind.VIDEO_TITLE,
        index=idx,
        source_ref=str(idx) if source_ref is None else source_ref,
        status=TrackStatus.QUEUED,
        output_path=None,
        size_bytes=None,
        duration_seconds=duration_seconds,
        expected_duration_seconds=expected_duration_seconds,
        attempts=0,
        last_error=None,
    )


# --- probe_drive_media -------------------------------------------------------


def _patch_open_close_ioctl(monkeypatch, *, open_result, ioctl_result):
    """Stub os.open/os.close + fcntl.ioctl together so a single test
    can describe one probe's behaviour. *_result accepts a value or
    an Exception."""

    def fake_open(path: str, flags: int) -> int:
        if isinstance(open_result, Exception):
            raise open_result
        return open_result

    def fake_close(fd: int) -> None:
        return None

    def fake_ioctl(fd: int, request: int, arg: int) -> int:
        if isinstance(ioctl_result, Exception):
            raise ioctl_result
        return ioctl_result

    monkeypatch.setattr(os, "open", fake_open)
    monkeypatch.setattr(os, "close", fake_close)
    monkeypatch.setattr(drive_status_module.fcntl, "ioctl", fake_ioctl)


def test_probe_returns_loaded_when_disc_ok(monkeypatch):
    _patch_open_close_ioctl(monkeypatch, open_result=11, ioctl_result=4)  # CDS_DISC_OK
    status, reason = probe_drive_media("/dev/sr0")
    assert status is DriveMediaStatus.LOADED
    assert "loaded" in reason


def test_probe_returns_detached_when_open_says_the_drive_is_gone(monkeypatch):
    """ENODEV/ENOENT/ENXIO mean the drive is unplugged, not misconfigured —
    the heartbeat must carry DETACHED so the backend can derive OFFLINE."""
    _patch_open_close_ioctl(
        monkeypatch,
        open_result=OSError(errno.ENODEV, "No such device"),
        ioctl_result=4,
    )
    status, reason = probe_drive_media("/dev/sr0")
    assert status is DriveMediaStatus.DETACHED
    assert "errno=19" in reason


def test_probe_returns_detached_when_the_node_has_no_hardware_behind_it(monkeypatch):
    _patch_open_close_ioctl(
        monkeypatch,
        open_result=OSError(errno.ENXIO, "No such device or address"),
        ioctl_result=4,
    )
    status, _ = probe_drive_media("/dev/sr0")
    assert status is DriveMediaStatus.DETACHED


def test_probe_returns_unavailable_when_open_is_denied(monkeypatch):
    """EACCES: the node exists but the cgroup rule / CDROM_GID is wrong.
    That is an operator misconfiguration, not a detached drive."""
    _patch_open_close_ioctl(
        monkeypatch,
        open_result=OSError(errno.EACCES, "Permission denied"),
        ioctl_result=4,
    )
    status, reason = probe_drive_media("/dev/sr0")
    assert status is DriveMediaStatus.UNAVAILABLE
    assert "errno=13" in reason


def test_probe_returns_not_ready_when_disc_becoming_ready(monkeypatch):
    _patch_open_close_ioctl(monkeypatch, open_result=11, ioctl_result=3)  # CDS_DRIVE_NOT_READY
    status, _ = probe_drive_media("/dev/sr0")
    assert status is DriveMediaStatus.NOT_READY


def test_probe_returns_tray_open(monkeypatch):
    _patch_open_close_ioctl(monkeypatch, open_result=11, ioctl_result=2)  # CDS_TRAY_OPEN
    status, _ = probe_drive_media("/dev/sr0")
    assert status is DriveMediaStatus.TRAY_OPEN


def test_probe_returns_no_disc(monkeypatch):
    _patch_open_close_ioctl(monkeypatch, open_result=11, ioctl_result=1)  # CDS_NO_DISC
    status, _ = probe_drive_media("/dev/sr0")
    assert status is DriveMediaStatus.NO_DISC


def test_probe_returns_unknown_when_ioctl_unsupported(monkeypatch):
    _patch_open_close_ioctl(
        monkeypatch,
        open_result=11,
        ioctl_result=OSError(errno.ENOTTY, "Inappropriate ioctl for device"),
    )
    status, reason = probe_drive_media("/dev/sr0")
    assert status is DriveMediaStatus.UNKNOWN
    assert "ioctl unsupported" in reason


def test_probe_does_not_call_read(monkeypatch):
    """Probe is ioctl-only: the single-invocation rip needs no read-verify.
    Any os.read attempt is a regression."""

    def boom(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("os.read must not be called by the probe")

    monkeypatch.setattr(os, "open", lambda path, flags: 11)
    monkeypatch.setattr(os, "close", lambda fd: None)
    monkeypatch.setattr(os, "read", boom)
    monkeypatch.setattr(drive_status_module.fcntl, "ioctl", lambda fd, req, arg: 4)

    status, _ = probe_drive_media("/dev/sr0")
    assert status is DriveMediaStatus.LOADED


# --- rip_all (DVD/BD single-invocation) --------------------------------------


def _stub_rip_disc(
    monkeypatch,
    fake_result: RipDiscResult,
    *,
    captured: dict[str, Any] | None = None,
    fire_per_title_start: bool = True,
    fire_per_title_done: bool = False,
    fire_disc_progress: list[float] | None = None,
):
    """Replace dispatcher's rip_disc with a fake that captures kwargs
    and returns the canned RipDiscResult. Optionally invokes
    on_title_start for each title in `fake_result.titles` so the
    dispatcher's lifecycle-hook plumbing is exercised.

    `fire_per_title_start=False` simulates MakeMKV's `mkv all` mode,
    where no per-title PRGT fires — the dispatcher must still drive
    the on_track_start → on_track_done sequence post-rip for every
    track the user selected.

    `fire_per_title_done=True` invokes on_title_done for each title in
    `fake_result.titles` — simulates the streamer's PRGC:5017
    transitions that finalise each title mid-rip. With this on, the
    dispatcher PATCHes DONE per-title via the live path and skips
    those tracks in its post-rip attribution loop.

    `fire_disc_progress=[0.1, 0.5, ...]` invokes on_disc_progress with
    each fraction in order, simulating the disc-overall PRGV stream
    that's the only progress signal in `mkv all` mode."""

    async def fake_rip_disc(
        *,
        device_path: str,
        output_dir: Path,
        minlength_seconds: int,
        eligible_source_indexes: list[int] | None = None,
        on_title_start: Any | None = None,
        on_title_progress: Any | None = None,
        on_disc_progress: Any | None = None,
        on_title_done: Any | None = None,
        stop: Any | None = None,
        title: int | None = None,
        end_on_completion: bool = False,
        keep_3d: bool = False,
    ) -> RipDiscResult:
        if captured is not None:
            captured["title"] = title
            captured["device_path"] = device_path
            captured["output_dir"] = output_dir
            captured["minlength_seconds"] = minlength_seconds
            captured["eligible_source_indexes"] = eligible_source_indexes
        if fire_per_title_start and on_title_start is not None:
            for idx in fake_result.titles:
                await on_title_start(idx)
        if fire_disc_progress is not None and on_disc_progress is not None:
            for frac in fire_disc_progress:
                await on_disc_progress(frac)
        if fire_per_title_done and on_title_done is not None:
            for idx in fake_result.titles:
                await on_title_done(idx)
        return fake_result

    monkeypatch.setattr(optical_rip_module, "rip_disc", fake_rip_disc)


async def test_rip_all_dvd_single_invocation_per_disc(monkeypatch, tmp_path):
    """The DVD/BD branch invokes rip_disc exactly once for the whole
    disc. The lifecycle hooks fire per-title from the stream callbacks."""
    fake_result = RipDiscResult(
        overall_error=None,
        titles={
            0: RipResult(ok=True, output_path=tmp_path / "title_t00.mkv", size_bytes=100),
            1: RipResult(ok=True, output_path=tmp_path / "title_t01.mkv", size_bytes=200),
            2: RipResult(ok=True, output_path=tmp_path / "title_t02.mkv", size_bytes=300),
        },
    )
    captured: dict[str, Any] = {}
    _stub_rip_disc(monkeypatch, fake_result, captured=captured)

    started: list[str] = []
    done: list[tuple[str, bool, str | None]] = []

    async def on_start(track: TrackView) -> None:
        started.append(track.id)

    async def on_done(track: TrackView, result: RipResult) -> None:
        done.append((track.id, result.ok, result.error))

    tracks = [_track(0), _track(1), _track(2)]
    await rip_all(
        disc_type=DiscType.BLURAY,
        device_path="/dev/sr0",
        tracks=tracks,
        output_dir=tmp_path,
        on_track_start=on_start,
        on_track_done=on_done,
        min_length_seconds=600,
    )

    assert captured["device_path"] == "/dev/sr0"
    assert captured["output_dir"] == tmp_path
    assert captured["minlength_seconds"] == 600
    assert started == ["trk_0", "trk_1", "trk_2"]
    assert [t for t, ok, _ in done] == ["trk_0", "trk_1", "trk_2"]
    assert all(ok for _, ok, _ in done)


async def test_rip_all_marks_skipped_titles_failed(monkeypatch, tmp_path):
    """A track the user selected whose duration is below `--minlength`
    never reaches MakeMKV's output. The dispatcher must mark it FAILED
    with a clear reason rather than silently dropping it."""
    fake_result = RipDiscResult(
        overall_error=None,
        titles={
            0: RipResult(ok=True, output_path=tmp_path / "vol_t00.mkv", size_bytes=100),
        },
    )
    _stub_rip_disc(monkeypatch, fake_result)

    done: list[tuple[str, bool, str | None]] = []

    async def noop(*_args: Any, **_kwargs: Any) -> None:
        return None

    async def on_done(track: TrackView, result: RipResult) -> None:
        done.append((track.id, result.ok, result.error))

    # Track 1 is 60s — below the 600s minlength, so the dispatcher
    # filters it from the eligible list and reports it FAILED.
    short_track = _track(1, duration_seconds=60)
    await rip_all(
        disc_type=DiscType.DVD,
        device_path="/dev/sr0",
        tracks=[_track(0), short_track],
        output_dir=tmp_path,
        on_track_start=noop,
        on_track_done=on_done,
        min_length_seconds=600,
    )

    assert [d for d in done if d[0] == "trk_0"] == [("trk_0", True, None)]
    failed = [d for d in done if d[0] == "trk_1"][0]
    assert failed[1] is False
    assert "below minlength=600s" in failed[2]


async def test_rip_all_passes_eligible_source_indexes_to_rip_disc(monkeypatch, tmp_path):
    """The dispatcher must compute the eligible-source-indexes list
    (those whose duration meets minlength) and pass it to rip_disc
    so attribution can pair output files positionally to source
    title indexes."""
    fake_result = RipDiscResult(overall_error=None, titles={})
    captured: dict[str, Any] = {}
    _stub_rip_disc(monkeypatch, fake_result, captured=captured)

    async def noop(*_args: Any, **_kwargs: Any) -> None:
        return None

    tracks = [
        _track(0, duration_seconds=6708),
        _track(1, duration_seconds=314),  # below 600 → skipped
        _track(2, duration_seconds=852),
        _track(3, duration_seconds=315),  # below 600 → skipped
        _track(4, duration_seconds=1800),
    ]
    await rip_all(
        disc_type=DiscType.BLURAY,
        device_path="/dev/sr0",
        tracks=tracks,
        output_dir=tmp_path,
        on_track_start=noop,
        on_track_done=noop,
        min_length_seconds=600,
    )

    assert captured["eligible_source_indexes"] == [0, 2, 4]


async def test_rip_all_filters_on_the_scan_duration_before_the_rip(monkeypatch, tmp_path):
    """Before a rip only the scan estimate is known (`duration_seconds` is None). A short extra between two
    feature-length titles must not be counted as eligible, or the `_tNN` files shift onto the wrong titles
    (seen on a UHD disc: a 979 s extra was credited with the second 2 h 24 min file)."""
    fake_result = RipDiscResult(overall_error=None, titles={})
    captured: dict[str, Any] = {}
    _stub_rip_disc(monkeypatch, fake_result, captured=captured)

    async def noop(*_args: Any, **_kwargs: Any) -> None:
        return None

    scanned = [8673, 979, 8673, 8673, 460, 518]
    tracks = [_track(i, duration_seconds=None, expected_duration_seconds=d) for i, d in enumerate(scanned)]
    await rip_all(
        disc_type=DiscType.BLURAY,
        device_path="/dev/sr0",
        tracks=tracks,
        output_dir=tmp_path,
        on_track_start=noop,
        on_track_done=noop,
        min_length_seconds=1100,
    )

    assert captured["eligible_source_indexes"] == [0, 2, 3]


async def test_rip_all_propagates_disc_level_error(monkeypatch, tmp_path):
    """rip_disc reporting overall_error → every selected track FAILED
    with that error string."""
    fake_result = RipDiscResult(
        overall_error="makemkvcon failed: SCSI error",
        titles={},
    )
    _stub_rip_disc(monkeypatch, fake_result)

    done: list[tuple[str, bool, str | None]] = []

    async def noop(*_args: Any, **_kwargs: Any) -> None:
        return None

    async def on_done(track: TrackView, result: RipResult) -> None:
        done.append((track.id, result.ok, result.error))

    await rip_all(
        disc_type=DiscType.BLURAY,
        device_path="/dev/sr0",
        tracks=[_track(0), _track(1)],
        output_dir=tmp_path,
        on_track_start=noop,
        on_track_done=on_done,
        min_length_seconds=600,
    )

    assert all(d[1] is False for d in done)
    assert all("SCSI error" in (d[2] or "") for d in done)


async def test_rip_all_invalid_source_ref_fails_fast(monkeypatch, tmp_path):
    """A track whose source_ref isn't an int never reaches makemkvcon."""
    fake_result = RipDiscResult(overall_error=None, titles={})
    _stub_rip_disc(monkeypatch, fake_result)

    done: list[tuple[str, bool, str | None]] = []

    async def noop(*_args: Any, **_kwargs: Any) -> None:
        return None

    async def on_done(track: TrackView, result: RipResult) -> None:
        done.append((track.id, result.ok, result.error))

    bad = _track(5, source_ref="not-an-int")
    await rip_all(
        disc_type=DiscType.DVD,
        device_path="/dev/sr0",
        tracks=[bad],
        output_dir=tmp_path,
        on_track_start=noop,
        on_track_done=on_done,
    )

    assert done == [("trk_5", False, "MakeMKV has no title number for source_ref 'not-an-int'")]


async def test_rip_all_synthesises_start_when_prgt_misses(monkeypatch, tmp_path):
    """In `mkv all` mode MakeMKV emits a single overall "Saving all
    titles to MKV files" PRGT instead of per-title milestones, so
    `on_title_start` never fires from the stream. The dispatcher must
    synthesise `on_track_start` before each `on_track_done` so the
    backend's QUEUED → IN_PROGRESS → DONE state machine sees a legal
    transition. This is the regression that broke job_01KQX2EE...:
    the post-rip PATCH `done` got 409'd and aborted the pipeline."""
    fake_result = RipDiscResult(
        overall_error=None,
        titles={
            0: RipResult(ok=True, output_path=tmp_path / "title_t00.mkv", size_bytes=100),
            2: RipResult(ok=True, output_path=tmp_path / "title_t02.mkv", size_bytes=200),
        },
    )
    _stub_rip_disc(monkeypatch, fake_result, fire_per_title_start=False)

    events: list[tuple[str, str]] = []

    async def on_start(track: TrackView) -> None:
        events.append(("start", track.id))

    async def on_done(track: TrackView, result: RipResult) -> None:
        events.append(("done", track.id))

    # 8 selected tracks, only indexes 0 and 2 ripped (rest skipped by minlength).
    tracks = [_track(i) for i in range(8)]
    await rip_all(
        disc_type=DiscType.BLURAY,
        device_path="/dev/sr0",
        tracks=tracks,
        output_dir=tmp_path,
        on_track_start=on_start,
        on_track_done=on_done,
        min_length_seconds=600,
    )

    # Every track must see a `start` followed by a `done` in that order.
    by_track: dict[str, list[str]] = {}
    for kind, tid in events:
        by_track.setdefault(tid, []).append(kind)
    assert len(by_track) == 8
    for tid, seq in by_track.items():
        assert seq == ["start", "done"], f"track {tid} had bad lifecycle: {seq}"


async def test_rip_all_disc_progress_names_the_title_being_ripped(monkeypatch, tmp_path):
    """Disc-wide progress names the first eligible title MakeMKV has not finished: title 0 until its file is
    finalised mid-rip, then title 2. The figure stays the disc-wide fraction."""

    async def fake_rip_disc(
        *, output_dir: Path, on_disc_progress: Any, on_title_done: Any, **_kw: Any
    ) -> RipDiscResult:
        await on_disc_progress(0.2)
        (output_dir / "title_t00.mkv").write_bytes(b"x" * 100)
        await on_title_done(0)
        await on_disc_progress(0.6)
        return RipDiscResult(overall_error=None, titles={})

    monkeypatch.setattr(optical_rip_module, "rip_disc", fake_rip_disc)
    progress: list[tuple[str, float]] = []

    async def on_progress(track: TrackView, fraction: float, stats: Any = None) -> None:
        if stats is None:
            progress.append((track.id, fraction))

    _events, on_start, on_done = _recorders()
    await rip_all(
        disc_type=DiscType.BLURAY,
        device_path="/dev/sr0",
        tracks=[_track(0), _track(2)],
        output_dir=tmp_path,
        on_track_start=on_start,
        on_track_done=on_done,
        on_track_progress=on_progress,
    )

    assert progress == [("trk_0", 0.2), ("trk_2", 0.6)]


async def test_rip_all_disc_progress_with_no_eligible_title_reports_nothing(monkeypatch, tmp_path):
    """Every selected title is below the minimum length, so no title carries the disc-wide progress."""

    async def fake_rip_disc(*, on_disc_progress: Any, **_kw: Any) -> RipDiscResult:
        await on_disc_progress(0.5)
        return RipDiscResult(overall_error=None, titles={})

    monkeypatch.setattr(optical_rip_module, "rip_disc", fake_rip_disc)
    progress: list[float] = []

    async def on_progress(_track: TrackView, fraction: float, stats: Any = None) -> None:
        progress.append(fraction)

    _events, on_start, on_done = _recorders()
    await rip_all(
        disc_type=DiscType.BLURAY,
        device_path="/dev/sr0",
        tracks=[_track(0, duration_seconds=30)],
        output_dir=tmp_path,
        on_track_start=on_start,
        on_track_done=on_done,
        on_track_progress=on_progress,
        min_length_seconds=120,
    )

    assert progress == []


async def test_rip_all_disc_progress_attributes_to_first_eligible_track(monkeypatch, tmp_path):
    """The dispatcher surfaces PRGV's `total/max` (disc-overall)
    channel via `on_disc_progress`, so the bar advances 0 → 100 %
    across the rip. No title finishes mid-rip
    here, so every report names the first eligible track."""
    fake_result = RipDiscResult(
        overall_error=None,
        titles={
            0: RipResult(ok=True, output_path=tmp_path / "title_t00.mkv", size_bytes=100),
            2: RipResult(ok=True, output_path=tmp_path / "title_t01.mkv", size_bytes=200),
        },
    )
    _stub_rip_disc(
        monkeypatch,
        fake_result,
        fire_per_title_start=False,
        fire_disc_progress=[0.05, 0.4, 0.7, 1.0],
    )

    progress: list[tuple[str, float]] = []

    async def on_progress(track: TrackView, fraction: float, stats: Any = None) -> None:
        progress.append((track.id, fraction))

    async def noop_start(_track: TrackView) -> None:
        return None

    async def noop_done(_track: TrackView, _result: RipResult) -> None:
        return None

    # 4 selected tracks; first eligible is track index 0 (`trk_0`).
    tracks = [_track(i) for i in range(4)]
    await rip_all(
        disc_type=DiscType.BLURAY,
        device_path="/dev/sr0",
        tracks=tracks,
        output_dir=tmp_path,
        on_track_start=noop_start,
        on_track_done=noop_done,
        on_track_progress=on_progress,
        min_length_seconds=600,
    )

    # Every disc-progress sample lands on the first eligible track,
    # in order, with the supplied fractions intact.
    assert progress == [("trk_0", 0.05), ("trk_0", 0.4), ("trk_0", 0.7), ("trk_0", 1.0)]


async def test_rip_all_disc_progress_no_op_when_no_progress_callback(monkeypatch, tmp_path):
    """If the caller doesn't wire `on_track_progress`, the dispatcher's
    disc-progress fallback must be a silent no-op rather than crashing
    on a None call."""
    fake_result = RipDiscResult(
        overall_error=None,
        titles={
            0: RipResult(ok=True, output_path=tmp_path / "title_t00.mkv", size_bytes=100),
        },
    )
    _stub_rip_disc(
        monkeypatch,
        fake_result,
        fire_per_title_start=False,
        fire_disc_progress=[0.5, 1.0],
    )

    async def noop_start(_track: TrackView) -> None:
        return None

    async def noop_done(_track: TrackView, _result: RipResult) -> None:
        return None

    await rip_all(
        disc_type=DiscType.BLURAY,
        device_path="/dev/sr0",
        tracks=[_track(0)],
        output_dir=tmp_path,
        on_track_start=noop_start,
        on_track_done=noop_done,
        on_track_progress=None,
        min_length_seconds=600,
    )
    # No assertions on progress because no callback was wired; reaching
    # here without raising is the success criterion.


async def test_rip_all_disc_error_path_drives_full_lifecycle(monkeypatch, tmp_path):
    """When rip_disc reports an overall_error every selected track must
    be FAILED — and each must transit IN_PROGRESS first per the
    backend state machine."""
    fake_result = RipDiscResult(overall_error="makemkvcon failed: SCSI error", titles={})
    _stub_rip_disc(monkeypatch, fake_result, fire_per_title_start=False)

    events: list[tuple[str, str]] = []

    async def on_start(track: TrackView) -> None:
        events.append(("start", track.id))

    async def on_done(track: TrackView, result: RipResult) -> None:
        events.append(("done", track.id))

    tracks = [_track(0), _track(1), _track(2)]
    await rip_all(
        disc_type=DiscType.BLURAY,
        device_path="/dev/sr0",
        tracks=tracks,
        output_dir=tmp_path,
        on_track_start=on_start,
        on_track_done=on_done,
        min_length_seconds=600,
    )

    by_track: dict[str, list[str]] = {}
    for kind, tid in events:
        by_track.setdefault(tid, []).append(kind)
    for tid in ("trk_0", "trk_1", "trk_2"):
        assert by_track[tid] == ["start", "done"]


async def test_rip_all_does_not_double_start_when_prgt_fires(monkeypatch, tmp_path):
    """If the per-title PRGT *did* fire and called on_track_start, the
    post-rip ensure-started shim must not call it again. Prevents a
    409 on the second IN_PROGRESS PATCH."""
    fake_result = RipDiscResult(
        overall_error=None,
        titles={0: RipResult(ok=True, output_path=tmp_path / "t.mkv", size_bytes=10)},
    )
    _stub_rip_disc(monkeypatch, fake_result, fire_per_title_start=True)

    starts = 0

    async def on_start(track: TrackView) -> None:
        nonlocal starts
        starts += 1

    async def on_done(track: TrackView, result: RipResult) -> None:
        pass

    await rip_all(
        disc_type=DiscType.BLURAY,
        device_path="/dev/sr0",
        tracks=[_track(0)],
        output_dir=tmp_path,
        on_track_start=on_start,
        on_track_done=on_done,
        min_length_seconds=600,
    )

    assert starts == 1


async def test_rip_all_carries_duration_from_track_view(monkeypatch, tmp_path):
    """rip_disc has no scan-side duration info; the dispatcher must
    forward TrackView.duration_seconds onto the success result so the
    backend track row gets populated."""
    fake_result = RipDiscResult(
        overall_error=None,
        titles={
            0: RipResult(ok=True, output_path=tmp_path / "t.mkv", size_bytes=100),
        },
    )
    _stub_rip_disc(monkeypatch, fake_result)

    seen_duration: list[int | None] = []

    async def noop(*_args: Any, **_kwargs: Any) -> None:
        return None

    async def on_done(track: TrackView, result: RipResult) -> None:
        seen_duration.append(result.duration_seconds)

    track = TrackView(
        id="trk_0",
        job_id="j",
        kind=TrackKind.VIDEO_TITLE,
        index=0,
        source_ref="0",
        status=TrackStatus.QUEUED,
        output_path=None,
        size_bytes=None,
        duration_seconds=7321,
        attempts=0,
        last_error=None,
    )
    await rip_all(
        disc_type=DiscType.BLURAY,
        device_path="/dev/sr0",
        tracks=[track],
        output_dir=tmp_path,
        on_track_start=noop,
        on_track_done=on_done,
    )

    assert seen_duration == [7321]


async def test_rip_all_falls_back_to_expected_duration(monkeypatch, tmp_path):
    """At rip-start, `track.duration_seconds` is null (it's the post-rip
    actual). `track.expected_duration_seconds` carries the scan-time
    estimate. The dispatcher must fall back to the latter so the
    backend's PATCH-DONE row gets a non-null duration. (This was the
    ripped-but-null bug surfaced by job_01KQXA9JM3RX2SV8SB7S4CP6NX.)"""
    fake_result = RipDiscResult(
        overall_error=None,
        titles={
            0: RipResult(ok=True, output_path=tmp_path / "t.mkv", size_bytes=100),
        },
    )
    _stub_rip_disc(monkeypatch, fake_result)

    seen_duration: list[int | None] = []

    async def noop(*_args: Any, **_kwargs: Any) -> None:
        return None

    async def on_done(track: TrackView, result: RipResult) -> None:
        seen_duration.append(result.duration_seconds)

    track = TrackView(
        id="trk_0",
        job_id="j",
        kind=TrackKind.VIDEO_TITLE,
        index=0,
        source_ref="0",
        status=TrackStatus.QUEUED,
        output_path=None,
        size_bytes=None,
        duration_seconds=None,
        expected_duration_seconds=6708,
        attempts=0,
        last_error=None,
    )
    await rip_all(
        disc_type=DiscType.BLURAY,
        device_path="/dev/sr0",
        tracks=[track],
        output_dir=tmp_path,
        on_track_start=noop,
        on_track_done=on_done,
    )

    assert seen_duration == [6708]


async def test_rip_all_live_per_title_done_patches_via_streamer_callback(monkeypatch, tmp_path):
    """When the streamer fires on_title_done mid-rip (the new path),
    the dispatcher's `_on_title_done` stats the file and PATCHes the
    track DONE before rip_disc returns. The post-rip attribution loop
    must then skip those tracks rather than emitting a duplicate
    on_track_done."""
    # Files MakeMKV would have produced — positional `_tNN.mkv` suffix
    # matches eligible_source_indexes[N].
    (tmp_path / "Disc_t00.mkv").write_bytes(b"x" * 100)
    (tmp_path / "Disc_t01.mkv").write_bytes(b"y" * 200)

    fake_result = RipDiscResult(overall_error=None, titles={})
    _stub_rip_disc(monkeypatch, fake_result, fire_per_title_start=True, fire_per_title_done=True)

    events: list[tuple[str, str, int | None]] = []

    async def on_start(track: TrackView) -> None:
        events.append(("start", track.id, None))

    async def on_done(track: TrackView, result: RipResult) -> None:
        events.append(("done", track.id, result.size_bytes))

    # The fake fires on_title_done with the source idx (which our stub
    # passes from `fake_result.titles` keys). Seed those so the fake
    # has something to iterate.
    fake_result.titles[0] = RipResult(ok=True, output_path=None, size_bytes=None)
    fake_result.titles[1] = RipResult(ok=True, output_path=None, size_bytes=None)

    await rip_all(
        disc_type=DiscType.BLURAY,
        device_path="/dev/sr0",
        tracks=[_track(0), _track(1)],
        output_dir=tmp_path,
        on_track_start=on_start,
        on_track_done=on_done,
        min_length_seconds=600,
    )

    # Each track exactly one start + one done — no duplicate from the
    # post-rip attribution loop. Sizes come from the on-disk file
    # (stat'd by `_on_title_done`), not from `fake_result.titles`.
    by_track: dict[str, list[tuple[str, int | None]]] = {}
    for kind, tid, size in events:
        by_track.setdefault(tid, []).append((kind, size))
    assert by_track["trk_0"] == [("start", None), ("done", 100)]
    assert by_track["trk_1"] == [("start", None), ("done", 200)]


async def test_a_live_done_report_cancelled_mid_call_is_sent_after_the_rip(monkeypatch, tmp_path):
    """A title's live DONE report that is cancelled while it waits (the output reader is cancelled at the drain
    timeout, or when the drive drops, during a Backend outage) does not count as sent: the pass after the rip sends
    it."""
    first = tmp_path / "Disc_t00.mkv"
    first.write_bytes(b"x" * 100)
    (tmp_path / "Disc_t01.mkv").write_bytes(b"y" * 200)
    blocked = asyncio.Event()

    async def fake_rip_disc(*, on_title_start: Any, on_title_done: Any, **_kw: Any) -> RipDiscResult:
        await on_title_start(0)
        reader = asyncio.create_task(on_title_done(0))
        await blocked.wait()
        reader.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await reader
        return RipDiscResult(
            overall_error=None,
            titles={
                0: RipResult(ok=True, output_path=first, size_bytes=100),
                1: RipResult(ok=True, output_path=tmp_path / "Disc_t01.mkv", size_bytes=200),
            },
        )

    monkeypatch.setattr(optical_rip_module, "rip_disc", fake_rip_disc)
    done: list[str] = []

    async def on_done(track: TrackView, result: RipResult) -> None:
        if not done and not blocked.is_set():
            blocked.set()
            await asyncio.Event().wait()  # the Backend is down: the first live report never returns
        done.append(track.id)

    async def on_start(_track: TrackView) -> None:
        return None

    await rip_all(
        disc_type=DiscType.BLURAY,
        device_path="/dev/sr0",
        tracks=[_track(0), _track(1)],
        output_dir=tmp_path,
        on_track_start=on_start,
        on_track_done=on_done,
        min_length_seconds=600,
    )

    assert sorted(done) == ["trk_0", "trk_1"]


async def test_a_live_start_report_cancelled_mid_call_is_sent_before_the_done(monkeypatch, tmp_path):
    """A live IN_PROGRESS report cancelled while it waits does not count as sent: the pass after the rip sends it
    before the title's DONE, so the track never jumps from QUEUED to DONE."""
    first = tmp_path / "Disc_t00.mkv"
    first.write_bytes(b"x" * 100)
    blocked = asyncio.Event()

    async def fake_rip_disc(*, on_title_start: Any, **_kw: Any) -> RipDiscResult:
        reader = asyncio.create_task(on_title_start(0))
        await blocked.wait()
        reader.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await reader
        return RipDiscResult(overall_error=None, titles={0: RipResult(ok=True, output_path=first, size_bytes=100)})

    monkeypatch.setattr(optical_rip_module, "rip_disc", fake_rip_disc)
    events: list[str] = []

    async def on_start(_track: TrackView) -> None:
        if not blocked.is_set():
            blocked.set()
            await asyncio.Event().wait()  # the Backend is down: the first live report never returns
        events.append("start")

    async def on_done(_track: TrackView, _result: RipResult) -> None:
        events.append("done")

    await rip_all(
        disc_type=DiscType.BLURAY,
        device_path="/dev/sr0",
        tracks=[_track(0)],
        output_dir=tmp_path,
        on_track_start=on_start,
        on_track_done=on_done,
        min_length_seconds=600,
    )

    assert events == ["start", "done"]


async def test_rip_all_disc_error_keeps_already_done_tracks_done(monkeypatch, tmp_path):
    """If the rip fails partway, tracks that already finalised via the
    live path keep their DONE status — partial success is still
    success for those files. Only the unfinished tracks transition to
    FAILED with the disc-level reason."""
    (tmp_path / "Disc_t00.mkv").write_bytes(b"x" * 100)

    # rip_disc failure path — but on_title_done was already called for
    # source idx 0 before the disc-level error fired.
    fake_result = RipDiscResult(
        overall_error="makemkvcon failed mid-rip",
        titles={0: RipResult(ok=True, output_path=None, size_bytes=None)},
    )
    _stub_rip_disc(monkeypatch, fake_result, fire_per_title_start=True, fire_per_title_done=True)

    events: list[tuple[str, str, str | None]] = []

    async def on_start(track: TrackView) -> None:
        events.append(("start", track.id, None))

    async def on_done(track: TrackView, result: RipResult) -> None:
        events.append(("done", track.id, result.error if not result.ok else None))

    await rip_all(
        disc_type=DiscType.BLURAY,
        device_path="/dev/sr0",
        tracks=[_track(0), _track(1)],
        output_dir=tmp_path,
        on_track_start=on_start,
        on_track_done=on_done,
        min_length_seconds=600,
    )

    # Track 0 was finalised via the live path and stays DONE.
    # Track 1 hadn't finalised; it gets the disc-level FAILED reason.
    assert ("done", "trk_0", None) in events
    failures = [e for e in events if e[0] == "done" and e[1] == "trk_1"]
    assert len(failures) == 1
    assert failures[0][2] == "makemkvcon failed mid-rip"


async def test_rip_all_live_done_handles_unselected_titles_gracefully(monkeypatch, tmp_path):
    """If MakeMKV's stream announces a title that isn't in the user's
    track selection (rare but possible if `mkv all` picks up extras),
    the dispatcher's `_on_title_done` no-ops cleanly without
    crashing or PATCHing a non-existent track."""
    fake_result = RipDiscResult(
        overall_error=None,
        titles={0: RipResult(ok=True), 5: RipResult(ok=True)},  # 5 not in track list
    )
    _stub_rip_disc(monkeypatch, fake_result, fire_per_title_start=True, fire_per_title_done=True)
    (tmp_path / "Disc_t00.mkv").write_bytes(b"x" * 50)

    events: list[str] = []

    async def on_start(track: TrackView) -> None:
        events.append(f"start-{track.id}")

    async def on_done(track: TrackView, result: RipResult) -> None:
        events.append(f"done-{track.id}")

    await rip_all(
        disc_type=DiscType.BLURAY,
        device_path="/dev/sr0",
        tracks=[_track(0)],  # only track 0 selected
        output_dir=tmp_path,
        on_track_start=on_start,
        on_track_done=on_done,
        min_length_seconds=600,
    )

    # Track 0 went start → done. Title 5 was unselected; no events for it.
    assert events == ["start-trk_0", "done-trk_0"]


async def test_rip_all_dump_track_uses_data_rip_even_on_a_bluray_scan(monkeypatch, tmp_path):
    """The backend routes an ISO image MakeMKV could not open to the full-disc
    dump session: its single DATA_DUMP track must go through rip_data, never
    back into makemkvcon, even though the scan still says bluray."""
    data_calls: list[str] = []

    async def fake_rip_data(*, device_path, output_dir, on_progress=None):
        data_calls.append(device_path)
        if on_progress is not None:
            await on_progress(512, 1024)
        return RipResult(ok=True, output_path=output_dir / "dump.iso", size_bytes=1)

    async def fake_rip_disc(**_kwargs):
        raise AssertionError("makemkvcon must not be invoked for a dump track")

    monkeypatch.setattr(dispatcher_module, "rip_data", fake_rip_data)
    monkeypatch.setattr(optical_rip_module, "rip_disc", fake_rip_disc)
    dump = _track(0, source_ref="full")
    dump = dump.model_copy(update={"kind": TrackKind.DATA_DUMP})
    done: list[tuple[str, bool]] = []

    async def on_start(_t):
        pass

    async def on_done(t, result):
        done.append((t.id, result.ok))

    await dispatcher_module.rip_all(
        disc_type=DiscType.BLURAY,
        device_path="/source/movie.iso",
        tracks=[dump],
        output_dir=tmp_path,
        on_track_start=on_start,
        on_track_done=on_done,
        title_numbers={},
    )
    assert data_calls == ["/source/movie.iso"]
    assert done == [("trk_0", True)]


async def test_rip_all_dump_progress_carries_transfer_stats(monkeypatch, tmp_path):
    """The full-disc copy reports a fraction plus bytes done, total and rate."""

    async def fake_rip_data(*, device_path, output_dir, on_progress=None):
        await on_progress(256, 1024)
        await on_progress(1024, 1024)
        return RipResult(ok=True, output_path=output_dir / "dump.iso", size_bytes=1024)

    monkeypatch.setattr(dispatcher_module, "rip_data", fake_rip_data)
    dump = _track(0, source_ref="full").model_copy(update={"kind": TrackKind.DATA_DUMP})
    ticks: list[tuple[float, dict]] = []

    async def on_progress(_t, fraction, stats=None):
        ticks.append((fraction, stats))

    async def _noop(*_a):
        pass

    await dispatcher_module.rip_all(
        disc_type=DiscType.DATA,
        device_path="/source/movie.iso",
        tracks=[dump],
        output_dir=tmp_path,
        on_track_start=_noop,
        on_track_done=_noop,
        title_numbers={},
        on_track_progress=on_progress,
    )
    assert [round(f, 2) for f, _s in ticks] == [0.25, 1.0]
    assert ticks[0][1]["bytes_done"] == 256 and ticks[0][1]["bytes_total"] == 1024
    assert ticks[-1][1]["rate_bps"] is None or ticks[-1][1]["rate_bps"] > 0


async def test_rip_all_disc_backup_track_uses_rip_backup(monkeypatch, tmp_path):
    backup_calls: list[str] = []

    async def fake_rip_backup(*, device_path, output_dir, on_progress=None):
        backup_calls.append(device_path)
        if on_progress is not None:
            await on_progress(0.5)
        return RipResult(ok=True, output_path=output_dir / "backup", size_bytes=7)

    async def must_not_run(**_kwargs):
        raise AssertionError("a disc backup must not reach rip_disc or rip_data")

    monkeypatch.setattr(dispatcher_module, "rip_backup", fake_rip_backup)
    monkeypatch.setattr(optical_rip_module, "rip_disc", must_not_run)
    monkeypatch.setattr(dispatcher_module, "rip_data", must_not_run)
    backup = _track(0, source_ref="full").model_copy(update={"kind": TrackKind.DISC_BACKUP})
    events: list[tuple[str, Any]] = []

    async def on_start(t):
        events.append(("start", t.id))

    async def on_progress(t, fraction, stats=None):
        events.append(("progress", (t.id, fraction, stats)))

    async def on_done(t, result):
        events.append(("done", (t.id, result.ok, result.size_bytes)))

    await dispatcher_module.rip_all(
        disc_type=DiscType.BLURAY,
        device_path="/dev/sr0",
        tracks=[backup],
        output_dir=tmp_path,
        on_track_start=on_start,
        on_track_done=on_done,
        title_numbers={},
        on_track_progress=on_progress,
    )
    assert backup_calls == ["/dev/sr0"]
    assert events == [
        ("start", "trk_0"),
        ("progress", ("trk_0", 0.5, None)),
        ("done", ("trk_0", True, 7)),
    ]


async def test_rip_all_patches_a_live_title_done_before_the_rip_ends(monkeypatch, tmp_path):
    """A title whose file makemkvcon has closed is reported DONE with its size and path right then, while the rip is
    still running; the title attributed after the rip follows."""
    (tmp_path / "title_t00.mkv").write_bytes(b"main feature")
    (tmp_path / "title_t01.mkv").write_bytes(b"extra")
    fake_result = RipDiscResult(
        overall_error=None,
        titles={
            0: RipResult(ok=True, output_path=tmp_path / "title_t00.mkv", size_bytes=12),
            1: RipResult(ok=True, output_path=tmp_path / "title_t01.mkv", size_bytes=5),
        },
    )
    _stub_rip_disc(monkeypatch, fake_result, fire_per_title_start=False)

    real_stub = optical_rip_module.rip_disc
    order: list[str] = []

    async def live_then_post(**kwargs: Any) -> RipDiscResult:
        await kwargs["on_title_done"](0)
        order.append("rip_disc returns")
        return await real_stub(**kwargs)

    monkeypatch.setattr(optical_rip_module, "rip_disc", live_then_post)

    done: dict[str, RipResult] = {}

    async def noop_start(_track: TrackView) -> None:
        return None

    async def on_done(track: TrackView, result: RipResult) -> None:
        order.append(track.id)
        done[track.id] = result

    await rip_all(
        disc_type=DiscType.BLURAY,
        device_path="/dev/sr0",
        tracks=[_track(0), _track(1)],
        output_dir=tmp_path,
        on_track_start=noop_start,
        on_track_done=on_done,
        on_track_progress=None,
        min_length_seconds=600,
    )

    assert order == ["trk_0", "rip_disc returns", "trk_1"]
    assert (done["trk_0"].ok, done["trk_0"].output_path, done["trk_0"].size_bytes) == (
        True,
        tmp_path / "title_t00.mkv",
        12,
    )
    assert (done["trk_1"].ok, done["trk_1"].size_bytes) == (True, 5)


async def test_rip_all_resume_pass_skips_titles_an_earlier_pass_settled(monkeypatch, tmp_path):
    """A resume after the drive dropped off the bus runs one more
    `mkv all`, which rips every title again. Titles already settled get no
    callbacks and their duplicate files are deleted; the rest attribute by
    position exactly as in a first pass."""
    for pos in range(3):
        (tmp_path / f"Disc_t{pos:02d}.mkv").write_bytes(b"x" * (10 + pos))
    fake_result = RipDiscResult(
        overall_error=None,
        titles={
            0: RipResult(ok=True, output_path=tmp_path / "Disc_t00.mkv", size_bytes=10),
            1: RipResult(ok=True, output_path=tmp_path / "Disc_t01.mkv", size_bytes=11),
            2: RipResult(ok=True, output_path=tmp_path / "Disc_t02.mkv", size_bytes=12),
        },
    )
    captured: dict[str, Any] = {}
    stop = asyncio.Event()
    _stub_rip_disc(monkeypatch, fake_result, captured=captured, fire_per_title_start=True, fire_per_title_done=True)

    events: list[tuple[str, str]] = []

    async def on_start(track: TrackView) -> None:
        events.append(("start", track.id))

    async def on_done(track: TrackView, result: RipResult) -> None:
        assert result.ok
        events.append(("done", track.id))

    await rip_all(
        disc_type=DiscType.BLURAY,
        device_path="/dev/sr1",
        tracks=[_track(0), _track(1), _track(2)],
        output_dir=tmp_path,
        on_track_start=on_start,
        on_track_done=on_done,
        min_length_seconds=600,
        stop=stop,
        skip_track_ids={"trk_0"},
    )

    # Positions still line up with every eligible title, skipped or not.
    assert captured["eligible_source_indexes"] == [0, 1, 2]
    assert {e[1] for e in events} == {"trk_1", "trk_2"}
    assert sorted(f.name for f in tmp_path.glob("*.mkv")) == ["Disc_t01.mkv", "Disc_t02.mkv"]


async def test_rip_all_stopped_pass_reports_the_rest_without_touching_settled_tracks(monkeypatch, tmp_path):
    """A pass stopped by the lost drive reports its unfinished tracks with
    the stop error (the controller holds them for the resume), never the
    ones an earlier pass settled."""
    from arm_ripper.rip.makemkv_process import STOPPED_ERROR

    _stub_rip_disc(monkeypatch, RipDiscResult(overall_error=STOPPED_ERROR, titles={}), fire_per_title_start=False)
    done: list[tuple[str, str | None]] = []

    async def on_start(track: TrackView) -> None:
        pass

    async def on_done(track: TrackView, result: RipResult) -> None:
        done.append((track.id, result.error))

    await rip_all(
        disc_type=DiscType.DVD,
        device_path="/dev/sr0",
        tracks=[_track(0), _track(1), _track(2, source_ref="bad")],
        output_dir=tmp_path,
        on_track_start=on_start,
        on_track_done=on_done,
        min_length_seconds=600,
        skip_track_ids={"trk_0", "trk_2"},
    )
    assert done == [("trk_1", STOPPED_ERROR)]


async def test_rip_all_does_not_finalise_a_title_the_drive_dropped_under(monkeypatch, tmp_path):
    """makemkvcon moves on from the title the drive dropped under (a
    PRGC transition) before the poll loop notices. That title's file is cut
    short, so it and the rest are reported stopped, never DONE, and `stop` is
    set to kill makemkvcon."""
    from arm_ripper.rip.makemkv_process import STOPPED_ERROR

    for pos in range(3):
        (tmp_path / f"Disc_t{pos:02d}.mkv").write_bytes(b"x" * (10 + pos))
    fake_result = RipDiscResult(
        overall_error=None,
        titles={idx: RipResult(ok=True, output_path=tmp_path / f"Disc_t{idx:02d}.mkv") for idx in range(3)},
    )
    _stub_rip_disc(monkeypatch, fake_result, fire_per_title_start=True, fire_per_title_done=True)
    asked: list[int] = []

    def drive_lost() -> bool:
        # Still there when title 0 finishes; gone by the time title 1 does.
        asked.append(1)
        return len(asked) > 1

    stop = asyncio.Event()
    done: list[tuple[str, bool, str | None]] = []

    async def on_start(track: TrackView) -> None:
        pass

    async def on_done(track: TrackView, result: RipResult) -> None:
        done.append((track.id, result.ok, result.error))

    await rip_all(
        disc_type=DiscType.BLURAY,
        device_path="/dev/sr0",
        tracks=[_track(0), _track(1), _track(2)],
        output_dir=tmp_path,
        on_track_start=on_start,
        on_track_done=on_done,
        min_length_seconds=600,
        stop=stop,
        drive_lost=drive_lost,
    )

    assert stop.is_set()
    assert sorted(done) == [("trk_0", True, None), ("trk_1", False, STOPPED_ERROR), ("trk_2", False, STOPPED_ERROR)]


async def test_rip_all_with_the_drive_present_finalises_every_title(monkeypatch, tmp_path):
    for pos in range(2):
        (tmp_path / f"Disc_t{pos:02d}.mkv").write_bytes(b"x" * (10 + pos))
    fake_result = RipDiscResult(
        overall_error=None,
        titles={idx: RipResult(ok=True, output_path=tmp_path / f"Disc_t{idx:02d}.mkv") for idx in range(2)},
    )
    _stub_rip_disc(monkeypatch, fake_result, fire_per_title_start=True, fire_per_title_done=True)
    stop = asyncio.Event()
    done: list[tuple[str, bool]] = []

    async def on_start(track: TrackView) -> None:
        pass

    async def on_done(track: TrackView, result: RipResult) -> None:
        done.append((track.id, result.ok))

    await rip_all(
        disc_type=DiscType.DVD,
        device_path="/dev/sr0",
        tracks=[_track(0), _track(1)],
        output_dir=tmp_path,
        on_track_start=on_start,
        on_track_done=on_done,
        min_length_seconds=600,
        stop=stop,
        drive_lost=lambda: False,
    )
    assert not stop.is_set()
    assert sorted(done) == [("trk_0", True), ("trk_1", True)]


# --- _on_title_done early exits ----------------------------------------------


async def _fire_on_title_done_once(monkeypatch, tmp_path, tracks: list[TrackView], title_idx: int) -> dict[str, Any]:
    """Run rip_all with a fake rip_disc that fires `on_title_done(title_idx)`
    once and snapshots, right after the closure returns, what
    which lifecycle callbacks had fired by then."""
    seen: dict[str, Any] = {"events": []}

    async def fake_rip_disc(**kwargs: Any) -> RipDiscResult:
        await kwargs["on_title_done"](title_idx)
        seen["events_in_closure"] = list(seen["events"])
        return RipDiscResult(overall_error=None, titles={})

    monkeypatch.setattr(optical_rip_module, "rip_disc", fake_rip_disc)

    async def on_start(track: TrackView) -> None:
        seen["events"].append(("start", track.id))

    async def on_done(track: TrackView, result: RipResult) -> None:
        seen["events"].append(("done", track.id))

    async def on_progress(track: TrackView, fraction: float, stats: Any = None) -> None:
        seen["events"].append(("progress", track.id))

    await rip_all(
        disc_type=DiscType.BLURAY,
        device_path="/dev/sr0",
        tracks=tracks,
        output_dir=tmp_path,
        on_track_start=on_start,
        on_track_done=on_done,
        on_track_progress=on_progress,
        min_length_seconds=600,
    )
    return seen


async def test_on_title_done_ignores_a_title_missing_from_the_eligible_list(monkeypatch, tmp_path, caplog):
    """Track 5 is selected but shorter than the minimum length, so it is
    not in the eligible list: the closure returns before touching the disk."""
    (tmp_path / "Disc_t00.mkv").write_bytes(b"x" * 10)
    tracks = [_track(0), _track(5, duration_seconds=60)]

    with caplog.at_level(logging.DEBUG, logger=optical_rip_module.logger.name):
        seen = await _fire_on_title_done_once(monkeypatch, tmp_path, tracks, 5)

    assert seen["events_in_closure"] == []
    assert not [r for r in caplog.records if r.name == optical_rip_module.logger.name and "on_title_done" in r.message]


async def test_on_title_done_defers_a_title_whose_file_is_not_on_disk_yet(monkeypatch, tmp_path, caplog):
    """No `_tNN.mkv` exists for the title's position: the closure logs at
    debug and returns without PATCHing anything."""
    with caplog.at_level(logging.DEBUG, logger=optical_rip_module.logger.name):
        seen = await _fire_on_title_done_once(monkeypatch, tmp_path, [_track(0)], 0)

    assert seen["events_in_closure"] == []
    records = [r for r in caplog.records if r.name == optical_rip_module.logger.name and "deferring" in r.message]
    assert len(records) == 1
    assert records[0].levelno == logging.DEBUG
    assert records[0].getMessage() == "on_title_done: file for source_idx=0 position=0 not on disk yet; deferring"


async def test_on_title_done_warns_and_skips_a_title_whose_file_cannot_be_stat_ed(monkeypatch, tmp_path, caplog):
    """A dangling symlink named like the output is listed by the glob but
    `stat` fails: the closure logs a warning and reports nothing."""
    dangling = tmp_path / "Disc_t00.mkv"
    dangling.symlink_to(tmp_path / "missing_target.mkv")

    with caplog.at_level(logging.DEBUG, logger=optical_rip_module.logger.name):
        seen = await _fire_on_title_done_once(monkeypatch, tmp_path, [_track(0)], 0)

    assert seen["events_in_closure"] == []
    records = [r for r in caplog.records if r.name == optical_rip_module.logger.name and "stat failed" in r.message]
    assert len(records) == 1
    assert records[0].levelno == logging.WARNING
    assert records[0].getMessage().startswith(f"on_title_done: stat failed source_idx=0 path={dangling} err=")


# --- rip_optical post-rip attribution, failures and progress ----------------


async def _run_rip_all_recording_events(tmp_path, tracks: list[TrackView]) -> list[tuple[Any, ...]]:
    """Run rip_all over DVD/BD tracks and return every lifecycle callback in order."""
    events: list[tuple[Any, ...]] = []

    async def on_start(track: TrackView) -> None:
        events.append(("start", track.id))

    async def on_done(track: TrackView, result: RipResult) -> None:
        events.append(("done", track.id, result))

    async def on_progress(track: TrackView, fraction: float, stats: Any = None) -> None:
        events.append(("progress", track.id, fraction))

    await rip_all(
        disc_type=DiscType.BLURAY,
        device_path="/dev/sr0",
        tracks=tracks,
        output_dir=tmp_path,
        on_track_start=on_start,
        on_track_done=on_done,
        on_track_progress=on_progress,
        min_length_seconds=600,
    )
    return events


async def test_rip_all_reports_a_failed_title_result_as_is_after_starting_the_track(monkeypatch, tmp_path):
    """A title rip_disc reports as not ok, or ok without an output path, gets
    on_track_start then on_track_done with that very RipResult object."""
    failed = RipResult(ok=False, error="title 0 write error")
    no_path = RipResult(ok=True, output_path=None, size_bytes=5)
    _stub_rip_disc(
        monkeypatch,
        RipDiscResult(overall_error=None, titles={0: failed, 1: no_path}),
        fire_per_title_start=False,
    )

    events = await _run_rip_all_recording_events(tmp_path, [_track(0), _track(1)])

    assert events == [
        ("start", "trk_0"),
        ("done", "trk_0", failed),
        ("start", "trk_1"),
        ("done", "trk_1", no_path),
    ]
    assert events[1][2] is failed
    assert events[3][2] is no_path


async def test_rip_all_keeps_the_duration_a_title_result_already_has(monkeypatch, tmp_path):
    """A successful title result that carries its own duration is not rebuilt
    with the track's duration: on_track_done reports the same duration, output
    path and size."""
    mkv = tmp_path / "title_t00.mkv"
    mkv.write_bytes(b"main feature")
    result = RipResult(ok=True, output_path=mkv, size_bytes=12, duration_seconds=42)
    _stub_rip_disc(
        monkeypatch,
        RipDiscResult(overall_error=None, titles={0: result}),
        fire_per_title_start=False,
    )

    events = await _run_rip_all_recording_events(tmp_path, [_track(0, duration_seconds=1800)])

    lifecycle = [e for e in events if e[0] != "progress"]
    assert [e[:2] for e in lifecycle] == [("start", "trk_0"), ("done", "trk_0")]
    reported = lifecycle[1][2]
    assert reported.ok is True
    assert reported.output_path == mkv
    assert reported.size_bytes == 12
    assert reported.duration_seconds == 42


@pytest.mark.parametrize("exc", [RuntimeError("rip blew up"), asyncio.CancelledError()], ids=["error", "cancel"])
async def test_rip_all_propagates_an_exception_raised_mid_rip(monkeypatch, tmp_path, exc):
    """Anything raised inside the rip reaches the caller of rip_all as the same exception object."""

    async def raising_rip_disc(**kwargs: Any) -> RipDiscResult:
        raise exc

    monkeypatch.setattr(optical_rip_module, "rip_disc", raising_rip_disc)

    with pytest.raises(type(exc)) as caught:
        await _run_rip_all_recording_events(tmp_path, [_track(0)])

    assert caught.value is exc


# --- rip_all (CD, DATA, fallback, backup progress) ---------------------------


def _stub_rip_cd(
    monkeypatch,
    *,
    fire_done: list[int] | None = None,
    returned: dict[int, RipResult] | None = None,
) -> dict[str, Any]:
    """Replace dispatcher's rip_cd with a fake that records its kwargs, fires
    `on_track_done` for each index in `fire_done` (known to the dispatcher or
    not) with an ok result, and returns `returned`."""
    captured: dict[str, Any] = {}

    async def fake_rip_cd(**kwargs: Any) -> dict[int, RipResult]:
        captured.update(kwargs)
        for idx in fire_done or []:
            await kwargs["on_track_done"](idx, RipResult(ok=True, size_bytes=idx))
        return returned or {}

    monkeypatch.setattr(dispatcher_module, "rip_cd", fake_rip_cd)
    return captured


def _recorders() -> tuple[list[tuple[Any, ...]], Any, Any]:
    events: list[tuple[Any, ...]] = []

    async def on_start(track: TrackView) -> None:
        events.append(("start", track.id))

    async def on_done(track: TrackView, result: RipResult) -> None:
        events.append(("done", track.id, result.ok, result.error, result.size_bytes))

    return events, on_start, on_done


async def test_rip_all_cd_starts_every_track_then_reports_what_rip_cd_fires(monkeypatch, tmp_path):
    captured = _stub_rip_cd(
        monkeypatch,
        fire_done=[1, 2],
        returned={1: RipResult(ok=True, size_bytes=1), 2: RipResult(ok=True, size_bytes=2)},
    )
    events, on_start, on_done = _recorders()

    await rip_all(
        disc_type=DiscType.CD,
        device_path="/dev/sr0",
        tracks=[_track(1), _track(2)],
        output_dir=tmp_path,
        on_track_start=on_start,
        on_track_done=on_done,
    )

    assert events == [
        ("start", "trk_1"),
        ("start", "trk_2"),
        ("done", "trk_1", True, None, 1),
        ("done", "trk_2", True, None, 2),
    ]
    assert set(captured) == {
        "device_path",
        "output_dir",
        "track_indexes",
        "on_track_done",
        "on_progress",
        "expected_bytes",
    }
    assert captured["device_path"] == "/dev/sr0"
    assert captured["output_dir"] == tmp_path
    assert captured["track_indexes"] == [1, 2]


async def test_rip_all_cd_reports_wav_bytes_as_the_first_tracks_progress_against_the_expected_total(
    monkeypatch, tmp_path
):
    captured = _stub_rip_cd(monkeypatch)
    _events, on_start, on_done = _recorders()
    ticks: list[tuple[str, float, Any]] = []

    async def on_progress(track: TrackView, fraction: float, stats: Any = None, transfer: Any = None) -> None:
        ticks.append((track.id, fraction, stats))

    first = _track(1).model_copy(update={"expected_duration_seconds": 10})
    second = _track(2).model_copy(update={"expected_duration_seconds": 30})
    await rip_all(
        disc_type=DiscType.CD,
        device_path="/dev/sr0",
        tracks=[first, second],
        output_dir=tmp_path,
        on_track_start=on_start,
        on_track_done=on_done,
        on_track_progress=on_progress,
    )

    assert captured["expected_bytes"] == 40 * 176_400
    await captured["on_progress"](1_764_000, captured["expected_bytes"], 1, 882_000)
    assert ticks[0][0] == "trk_1"
    assert ticks[0][1] == 0.25
    assert ticks[0][2]["bytes_done"] == 1_764_000


async def test_rip_all_cd_names_the_track_rip_cd_reports_as_being_read(monkeypatch, tmp_path):
    """Progress goes to the track rip_cd names as being read."""
    ticks: list[str] = []

    async def fake_rip_cd(**kwargs: Any) -> dict[int, RipResult]:
        await kwargs["on_progress"](10, 100, 1, 10)
        await kwargs["on_track_done"](1, RipResult(ok=True, size_bytes=1))
        await kwargs["on_progress"](60, 100, 2, 60)
        await kwargs["on_track_done"](2, RipResult(ok=True, size_bytes=2))
        await kwargs["on_progress"](100, 100, 2, 100)
        return {1: RipResult(ok=True, size_bytes=1), 2: RipResult(ok=True, size_bytes=2)}

    monkeypatch.setattr(dispatcher_module, "rip_cd", fake_rip_cd)
    _events, on_start, on_done = _recorders()

    async def on_progress(track: TrackView, _fraction: float, _stats: Any = None, _transfer: Any = None) -> None:
        ticks.append(track.id)

    await rip_all(
        disc_type=DiscType.CD,
        device_path="/dev/sr0",
        tracks=[_track(1), _track(2)],
        output_dir=tmp_path,
        on_track_start=on_start,
        on_track_done=on_done,
        on_track_progress=on_progress,
    )

    assert ticks == ["trk_1", "trk_2", "trk_2"]


async def test_rip_all_cd_with_an_unknown_track_length_reports_no_total(monkeypatch, tmp_path):
    captured = _stub_rip_cd(monkeypatch)
    _events, on_start, on_done = _recorders()

    await rip_all(
        disc_type=DiscType.CD,
        device_path="/dev/sr0",
        tracks=[_track(1).model_copy(update={"expected_duration_seconds": 10}), _track(2)],
        output_dir=tmp_path,
        on_track_start=on_start,
        on_track_done=on_done,
    )

    assert captured["expected_bytes"] is None


async def test_rip_all_cd_ignores_a_done_index_that_is_not_a_requested_track(monkeypatch, tmp_path):
    _stub_rip_cd(monkeypatch, fire_done=[9, 1], returned={1: RipResult(ok=True, size_bytes=1)})
    events, on_start, on_done = _recorders()

    await rip_all(
        disc_type=DiscType.CD,
        device_path="/dev/sr0",
        tracks=[_track(1)],
        output_dir=tmp_path,
        on_track_start=on_start,
        on_track_done=on_done,
    )

    assert events == [("start", "trk_1"), ("done", "trk_1", True, None, 1)]


async def test_rip_all_cd_fails_a_track_rip_cd_left_out(monkeypatch, tmp_path):
    _stub_rip_cd(monkeypatch, fire_done=[1], returned={1: RipResult(ok=True, size_bytes=1)})
    events, on_start, on_done = _recorders()

    await rip_all(
        disc_type=DiscType.CD,
        device_path="/dev/sr0",
        tracks=[_track(1), _track(2)],
        output_dir=tmp_path,
        on_track_start=on_start,
        on_track_done=on_done,
    )

    assert events == [
        ("start", "trk_1"),
        ("start", "trk_2"),
        ("done", "trk_1", True, None, 1),
        ("done", "trk_2", False, "abcde produced no entry for track 2", None),
    ]


async def test_rip_all_cd_with_no_tracks_still_calls_rip_cd_and_fires_nothing(monkeypatch, tmp_path):
    captured = _stub_rip_cd(monkeypatch)
    events, on_start, on_done = _recorders()

    await rip_all(
        disc_type=DiscType.CD,
        device_path="/dev/sr0",
        tracks=[],
        output_dir=tmp_path,
        on_track_start=on_start,
        on_track_done=on_done,
    )

    assert events == []
    assert captured["track_indexes"] == []


async def test_rip_all_data_with_no_tracks_returns_without_a_callback(monkeypatch, tmp_path):
    async def must_not_run(**_kwargs: Any) -> RipResult:
        raise AssertionError("rip_data must not run without a track")

    monkeypatch.setattr(dispatcher_module, "rip_data", must_not_run)
    events, on_start, on_done = _recorders()

    await rip_all(
        disc_type=DiscType.DATA,
        device_path="/dev/sr0",
        tracks=[],
        output_dir=tmp_path,
        on_track_start=on_start,
        on_track_done=on_done,
    )

    assert events == []


async def test_rip_all_data_progress_is_dropped_without_a_progress_callback(monkeypatch, tmp_path):
    async def fake_rip_data(*, device_path, output_dir, on_progress=None):
        await on_progress(10, 100)
        return RipResult(ok=True, size_bytes=10)

    monkeypatch.setattr(dispatcher_module, "rip_data", fake_rip_data)
    events, on_start, on_done = _recorders()

    await rip_all(
        disc_type=DiscType.DATA,
        device_path="/dev/sr0",
        tracks=[_track(0)],
        output_dir=tmp_path,
        on_track_start=on_start,
        on_track_done=on_done,
    )

    assert events == [("start", "trk_0"), ("done", "trk_0", True, None, 10)]


async def test_rip_all_data_progress_has_zero_fraction_and_no_rate_for_unknown_total_and_no_elapsed(
    monkeypatch, tmp_path
):
    """With an unknown total the fraction is 0.0, and with no time elapsed the
    rate is None."""

    async def fake_rip_data(*, device_path, output_dir, on_progress=None):
        await on_progress(10, None)
        return RipResult(ok=True)

    class _FrozenTime:
        @staticmethod
        def monotonic() -> float:
            return 5.0

    monkeypatch.setattr(dispatcher_module, "rip_data", fake_rip_data)
    monkeypatch.setattr(track_callbacks_module, "time", _FrozenTime)
    ticks: list[tuple[str, float, Any]] = []

    async def on_progress(track: TrackView, fraction: float, stats: Any = None) -> None:
        ticks.append((track.id, fraction, stats))

    _events, on_start, on_done = _recorders()
    await rip_all(
        disc_type=DiscType.DATA,
        device_path="/dev/sr0",
        tracks=[_track(0)],
        output_dir=tmp_path,
        on_track_start=on_start,
        on_track_done=on_done,
        on_track_progress=on_progress,
    )

    assert ticks == [("trk_0", 0.0, {"bytes_done": 10, "bytes_total": None, "rate_bps": None})]


async def test_rip_all_unknown_disc_type_fails_every_track_with_no_rip_path(monkeypatch, tmp_path):
    events, on_start, on_done = _recorders()

    await rip_all(
        disc_type=DiscType.UNKNOWN,
        device_path="/dev/sr0",
        tracks=[_track(0), _track(1)],
        output_dir=tmp_path,
        on_track_start=on_start,
        on_track_done=on_done,
    )

    assert events == [
        ("done", "trk_0", False, "no rip path for disc_type=unknown", None),
        ("done", "trk_1", False, "no rip path for disc_type=unknown", None),
    ]


async def test_rip_all_unknown_disc_type_with_no_tracks_fires_nothing(monkeypatch, tmp_path):
    events, on_start, on_done = _recorders()

    await rip_all(
        disc_type=DiscType.UNKNOWN,
        device_path="/dev/sr0",
        tracks=[],
        output_dir=tmp_path,
        on_track_start=on_start,
        on_track_done=on_done,
    )

    assert events == []


async def test_rip_all_disc_backup_progress_is_dropped_without_a_progress_callback(monkeypatch, tmp_path):
    async def fake_rip_backup(*, device_path, output_dir, on_progress=None):
        await on_progress(0.5)
        return RipResult(ok=True, size_bytes=7)

    monkeypatch.setattr(dispatcher_module, "rip_backup", fake_rip_backup)
    backup = _track(0, source_ref="full").model_copy(update={"kind": TrackKind.DISC_BACKUP})
    events, on_start, on_done = _recorders()

    await rip_all(
        disc_type=DiscType.BLURAY,
        device_path="/dev/sr0",
        tracks=[backup],
        output_dir=tmp_path,
        on_track_start=on_start,
        on_track_done=on_done,
    )

    assert events == [("start", "trk_0"), ("done", "trk_0", True, None, 7)]


def test_index_tracks_maps_a_valid_source_ref_to_its_track() -> None:
    track = _track(1, source_ref="7")
    assert _index_tracks([track], set(), {"7": 7}) == ({7: track}, [])


def test_index_tracks_skips_an_invalid_source_ref_in_skip_track_ids() -> None:
    bad = _track(1, source_ref="x")
    assert _index_tracks([bad], {bad.id}, {}) == ({}, [])


def test_index_tracks_returns_invalid_source_refs_in_input_order() -> None:
    first, good, second = _track(1, source_ref="x"), _track(2), _track(3, source_ref="y")
    assert _index_tracks([first, good, second], set(), {good.source_ref: 2}) == ({2: good}, [first, second])


def test_eligible_source_indexes_leave_out_a_track_shorter_than_the_minimum() -> None:
    assert _eligible_source_indexes({1: _track(1, duration_seconds=59)}, 60) == []


def test_eligible_source_indexes_keep_tracks_at_or_above_the_minimum() -> None:
    by_index = {1: _track(1, duration_seconds=60), 2: _track(2, duration_seconds=61)}
    assert _eligible_source_indexes(by_index, 60) == [1, 2]


def test_eligible_source_indexes_keep_a_track_of_unknown_length() -> None:
    assert _eligible_source_indexes({1: _track(1, duration_seconds=None)}, 60) == [1]


def test_eligible_source_indexes_leave_out_a_track_whose_scan_estimate_is_too_short() -> None:
    by_index = {1: _track(1, duration_seconds=None, expected_duration_seconds=59)}
    assert _eligible_source_indexes(by_index, 60) == []


def test_eligible_source_indexes_prefer_the_scan_estimate_over_the_measured_length() -> None:
    by_index = {1: _track(1, duration_seconds=30, expected_duration_seconds=60)}
    assert _eligible_source_indexes(by_index, 60) == [1]


def test_scan_duration_is_the_scan_estimate_when_known() -> None:
    assert _scan_duration(_track(1, duration_seconds=10, expected_duration_seconds=20)) == 20


def test_scan_duration_falls_back_to_the_measured_length() -> None:
    assert _scan_duration(_track(1, duration_seconds=10, expected_duration_seconds=None)) == 10


def test_scan_duration_is_none_when_nothing_is_known() -> None:
    assert _scan_duration(_track(1, duration_seconds=None, expected_duration_seconds=None)) is None


def test_meets_min_length_counts_an_unknown_length_as_kept() -> None:
    assert _meets_min_length(None, 60) is True


def test_meets_min_length_keeps_a_length_at_the_minimum() -> None:
    assert _meets_min_length(60, 60) is True


def test_meets_min_length_drops_a_length_below_the_minimum() -> None:
    assert _meets_min_length(59, 60) is False


def test_eligible_source_indexes_are_sorted_whatever_the_insertion_order() -> None:
    by_index = {5: _track(5), 2: _track(2), 9: _track(9)}
    assert _eligible_source_indexes(by_index, 60) == [2, 5, 9]


def test_first_eligible_track_is_none_when_nothing_is_eligible() -> None:
    assert _first_eligible_track({1: _track(1)}, []) is None


def test_first_eligible_track_is_the_track_of_the_first_eligible_index() -> None:
    by_index = {1: _track(1), 4: _track(4), 7: _track(7)}
    assert _first_eligible_track(by_index, [4, 7]) is by_index[4]


def test_no_output_error_says_a_too_short_track_was_skipped() -> None:
    track = _track(3, duration_seconds=59)
    assert _no_output_error(3, track, 60, [3]) == "track duration 59s below minlength=60s; makemkvcon skipped it"


def test_no_output_error_says_a_track_with_a_too_short_scan_estimate_was_skipped() -> None:
    track = _track(3, duration_seconds=None, expected_duration_seconds=979)
    assert _no_output_error(3, track, 1100, [0]) == "track duration 979s below minlength=1100s; makemkvcon skipped it"


def test_no_output_error_treats_a_track_at_the_minimum_as_producing_nothing() -> None:
    track = _track(3, duration_seconds=60)
    assert _no_output_error(3, track, 60, [3]) == "makemkvcon produced no output for title 3 (eligible=True)"


def test_no_output_error_treats_a_track_of_unknown_length_as_producing_nothing() -> None:
    track = _track(3, duration_seconds=None)
    assert _no_output_error(3, track, 60, [3]) == "makemkvcon produced no output for title 3 (eligible=True)"


def test_no_output_error_reports_an_ineligible_title_as_not_eligible() -> None:
    track = _track(3, duration_seconds=None)
    assert _no_output_error(3, track, 60, [1]) == "makemkvcon produced no output for title 3 (eligible=False)"


def test_finished_file_returns_the_file_at_the_position_and_its_size(tmp_path) -> None:
    (tmp_path / "Disc_t00.mkv").write_bytes(b"abc")
    assert _finished_file(tmp_path, 0, 0) == (tmp_path / "Disc_t00.mkv", 3)


def test_finished_file_indexes_the_files_in_their_tnn_order(tmp_path) -> None:
    (tmp_path / "Disc_t01.mkv").write_bytes(b"second")
    (tmp_path / "Disc_t00.mkv").write_bytes(b"1st")
    assert _finished_file(tmp_path, 7, 1) == (tmp_path / "Disc_t01.mkv", 6)


def test_finished_file_is_none_and_logs_when_the_position_is_past_the_end(tmp_path, caplog) -> None:
    (tmp_path / "Disc_t00.mkv").write_bytes(b"abc")
    with caplog.at_level(logging.DEBUG, logger=optical_rip_module.logger.name):
        assert _finished_file(tmp_path, 4, 1) is None
    assert [r.getMessage() for r in caplog.records if r.levelno == logging.DEBUG] == [
        "on_title_done: file for source_idx=4 position=1 not on disk yet; deferring"
    ]


def test_finished_file_is_none_and_warns_when_the_file_cannot_be_stat_ed(tmp_path, caplog) -> None:
    dangling = tmp_path / "Disc_t00.mkv"
    dangling.symlink_to(tmp_path / "missing_target.mkv")
    with caplog.at_level(logging.DEBUG, logger=optical_rip_module.logger.name):
        assert _finished_file(tmp_path, 0, 0) is None
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1
    assert warnings[0].getMessage().startswith(f"on_title_done: stat failed source_idx=0 path={dangling} err=")


def test_active_index_is_the_first_key_not_finished() -> None:
    assert track_callbacks_module.active_index([3, 5, 9], {3}) == 5


def test_active_index_is_the_last_key_once_all_are_finished() -> None:
    assert track_callbacks_module.active_index([3, 5, 9], {3, 5, 9}) == 9


@pytest.mark.parametrize(
    ("disc_type", "kinds", "tool"),
    [
        (DiscType.CD, [TrackKind.AUDIO_TRACK], "abcde"),
        (DiscType.DVD, [TrackKind.VIDEO_TITLE], "makemkv"),
        (DiscType.BLURAY, [TrackKind.VIDEO_TITLE], "makemkv"),
        (DiscType.BLURAY, [TrackKind.DISC_BACKUP], "makemkv"),
        (DiscType.DATA, [TrackKind.DATA_DUMP], "dd"),
        (DiscType.BLURAY, [TrackKind.DATA_DUMP], "dd"),
        (DiscType.UNKNOWN, [TrackKind.VIDEO_TITLE], NO_RIP_TOOL),
    ],
)
def test_rip_tool_names_the_tool_the_dispatcher_runs(disc_type, kinds, tool) -> None:
    tracks = [_track(i).model_copy(update={"kind": k}) for i, k in enumerate(kinds)]
    assert rip_tool(disc_type, tracks) == tool


# --- the audit of a finished output ------------------------------------------

_CLOSED_MKV = bytes.fromhex("1a45dfa3") + b"\x84abcd" + bytes.fromhex("18538067") + b"\x88" + b"x" * 8


def _audited_track(expected: int) -> TrackView:
    return _track(0).model_copy(update={"expected_size_bytes": expected})


async def _rip_one_and_collect(monkeypatch, tmp_path, *, live: bool, expected: int) -> None:
    out = tmp_path / "Disc_t00.mkv"
    out.write_bytes(_CLOSED_MKV)
    fake = RipDiscResult(
        overall_error=None, titles={0: RipResult(ok=True, output_path=out, size_bytes=out.stat().st_size)}
    )
    _stub_rip_disc(monkeypatch, fake, fire_per_title_start=True, fire_per_title_done=live)

    async def on_start(track: TrackView) -> None:
        pass

    async def on_done(track: TrackView, result: RipResult) -> None:
        pass

    await rip_all(
        disc_type=DiscType.DVD,
        device_path="/dev/sr0",
        tracks=[_audited_track(expected)],
        output_dir=tmp_path,
        on_track_start=on_start,
        on_track_done=on_done,
        min_length_seconds=600,
    )


def _suspect(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [r.getMessage() for r in caplog.records if "looks suspect" in r.getMessage()]


@pytest.mark.parametrize("live", [True, False], ids=["live", "post-rip"])
async def test_a_finished_output_far_short_of_the_scan_is_logged_as_suspect(monkeypatch, tmp_path, caplog, live):
    caplog.set_level(logging.WARNING, logger="arm_ripper.rip.dispatcher")
    await _rip_one_and_collect(monkeypatch, tmp_path, live=live, expected=len(_CLOSED_MKV) * 2)
    (message,) = _suspect(caplog)
    assert "Disc_t00.mkv" in message and "under 90%" in message


@pytest.mark.parametrize("live", [True, False], ids=["live", "post-rip"])
async def test_a_closed_output_of_the_expected_size_is_not_logged(monkeypatch, tmp_path, caplog, live):
    caplog.set_level(logging.WARNING, logger="arm_ripper.rip.dispatcher")
    await _rip_one_and_collect(monkeypatch, tmp_path, live=live, expected=len(_CLOSED_MKV))
    assert _suspect(caplog) == []


async def test_a_finished_output_with_no_recorded_size_is_not_audited(monkeypatch, tmp_path, caplog):
    caplog.set_level(logging.WARNING, logger="arm_ripper.rip.dispatcher")
    out = tmp_path / "Disc_t00.mkv"
    out.write_bytes(b"\x00" * 8)
    fake = RipDiscResult(overall_error=None, titles={0: RipResult(ok=True, output_path=out, size_bytes=None)})
    _stub_rip_disc(monkeypatch, fake, fire_per_title_start=True, fire_per_title_done=False)
    done: list[bool] = []

    async def on_start(track: TrackView) -> None:
        pass

    async def on_done(track: TrackView, result: RipResult) -> None:
        done.append(result.ok)

    await rip_all(
        disc_type=DiscType.DVD,
        device_path="/dev/sr0",
        tracks=[_audited_track(100)],
        output_dir=tmp_path,
        on_track_start=on_start,
        on_track_done=on_done,
        min_length_seconds=600,
    )
    assert done == [True]
    assert _suspect(caplog) == []


def _optical(tracks: list[TrackView], seen: list[Any], clock: Any, tmp_path: Path) -> optical_rip_module._OpticalRip:
    async def on_progress(track: TrackView, fraction: float, stats: Any = None, transfer: Any = None) -> None:
        seen.append((track.id, fraction, stats, transfer))

    async def noop(*_a: Any) -> None:
        return None

    track_by_index = {int(t.source_ref): t for t in tracks}
    return optical_rip_module._OpticalRip(
        device_path="/dev/sr0",
        output_dir=tmp_path,
        track_by_index=track_by_index,
        eligible=sorted(track_by_index),
        skipped=set(),
        on_track_start=noop,
        on_track_done=noop,
        on_track_progress=on_progress,
        min_length_seconds=120,
        stop=None,
        drive_lost=None,
        clock=clock,
    )


def _sized(idx: int, size: int | None) -> TrackView:
    return _track(idx).model_copy(update={"expected_size_bytes": size})


async def test_one_report_per_prgv_line_carries_both_figures(tmp_path):
    """The title's figures ride on the disc-wide report: one call, disc fraction 0.5, title fraction 0.25."""
    seen: list[Any] = []
    rip = _optical([_sized(0, 1000)], seen, lambda: 0.0, tmp_path)
    rip._on_title_progress(0, 0.25)
    await rip._on_disc_progress(0.5)
    assert len(seen) == 1
    track_id, fraction, stats, transfer = seen[0]
    assert (track_id, fraction, stats) == ("trk_0", 0.5, None)
    assert transfer["track_fraction"] == 0.25
    assert transfer["track_bytes_done"] == 250
    assert transfer["track_bytes_total"] == 1000


async def test_title_bytes_come_from_the_expected_size_and_are_omitted_without_it(tmp_path):
    seen: list[Any] = []
    rip = _optical([_sized(0, None)], seen, lambda: 0.0, tmp_path)
    rip._on_title_progress(0, 0.25)
    await rip._on_disc_progress(0.5)
    assert seen[0][3] == {"track_fraction": 0.25}


async def test_a_disc_report_without_a_title_fraction_carries_no_title_figures(tmp_path):
    seen: list[Any] = []
    rip = _optical([_sized(0, 1000)], seen, lambda: 0.0, tmp_path)
    await rip._on_disc_progress(0.5)
    assert seen == [("trk_0", 0.5, None, None)]


async def test_a_title_fraction_is_used_for_one_disc_report_only(tmp_path):
    seen: list[Any] = []
    rip = _optical([_sized(0, 1000)], seen, lambda: 0.0, tmp_path)
    rip._on_title_progress(0, 0.25)
    await rip._on_disc_progress(0.5)
    await rip._on_disc_progress(0.6)
    assert seen[1][3] is None


async def test_a_new_title_starts_its_own_rate_window(tmp_path):
    """Title 0 moves at 100 B/s; once title 2 is active its first report carries no speed from title 0."""
    seen: list[Any] = []
    now = [0.0]
    rip = _optical([_sized(0, 1000), _sized(2, 1000)], seen, lambda: now[0], tmp_path)
    for t, frac in [(0.0, 0.1), (1.0, 0.2)]:
        now[0] = t
        rip._on_title_progress(0, frac)
        await rip._on_disc_progress(frac / 2)
    assert seen[1][3]["track_rate_bps"] == 100.0
    assert seen[1][3]["track_eta_seconds"] == 8
    rip._done_emitted.add(0)
    now[0] = 2.0
    rip._on_title_progress(2, 0.0)
    await rip._on_disc_progress(0.5)
    assert seen[2][0] == "trk_2"
    assert seen[2][3]["track_rate_bps"] == 0.0
    assert seen[2][3]["track_eta_seconds"] is None


def test_the_meter_clamps_done_to_the_total_and_restarts_when_the_track_changes():
    now = [0.0]
    meter = track_callbacks_module.TrackTransferMeter(lambda: now[0])
    assert meter.measure("a", 0.5, 100)["track_bytes_done"] == 50
    now[0] = 1.0
    over = meter.measure("a", 1.2, 100)
    assert over["track_bytes_done"] == 100
    assert over["track_eta_seconds"] == 0
    now[0] = 2.0
    assert meter.measure("b", 0.5, 100)["track_rate_bps"] == 0.0
    assert meter.measure("b", 0.5, 0) == {"track_fraction": 0.5}


async def _stream_into(rip: optical_rip_module._OpticalRip, lines: list[bytes], settle: set[int] | None = None) -> None:
    """Feed makemkvcon robot lines through the real stream into the rip's callbacks; `settle` titles are marked done
    as the stream moves off them (the file-on-disk step of `_on_title_done` is not under test here)."""
    from arm_ripper.rip import makemkv_stream

    async def on_done(title_idx: int) -> None:
        if settle is not None and title_idx in settle:
            rip._done_emitted.add(title_idx)

    class _Lines:
        def __init__(self) -> None:
            self._lines = [ln + b"\n" for ln in lines]

        async def readline(self) -> bytes:
            return self._lines.pop(0) if self._lines else b""

    class _Proc:
        stdout = _Lines()

    callbacks = makemkv_stream.RipCallbacks(
        on_title_start=rip._on_title_start,
        on_title_progress=rip._on_title_progress,
        on_disc_progress=rip._on_disc_progress,
        on_title_done=on_done,
    )
    await makemkv_stream.stream_output(
        _Proc(), makemkv_stream.ParserState(), callbacks, eligible_source_indexes=rip._eligible
    )  # type: ignore[arg-type]


async def test_a_new_title_in_the_stream_starts_its_own_figures_from_zero(tmp_path):
    """PRGC position 0, PRGV, PRGC position 1, PRGV: the second title starts at 0 with a fresh window."""
    seen: list[Any] = []
    now = [0.0]
    rip = _optical([_sized(0, 1000), _sized(2, 1000)], seen, lambda: now[0], tmp_path)
    await _stream_into(
        rip,
        [
            b'PRGT:5024,0,"Saving all titles"',
            b'PRGC:5017,0,"Saving"',
            b"PRGV:900,450,1000",
            b"PRGV:1000,500,1000",
            b'PRGC:5017,1,"Saving"',
            b"PRGV:0,500,1000",
        ],
        settle={0},
    )
    assert [r[0] for r in seen] == ["trk_0", "trk_0", "trk_2"]
    assert seen[1][3]["track_bytes_done"] == 1000
    assert seen[2][3]["track_fraction"] == 0.0
    assert seen[2][3]["track_bytes_done"] == 0
    assert seen[2][3]["track_rate_bps"] == 0.0


async def test_a_settled_titles_progress_is_never_reported_under_the_active_track(tmp_path):
    """On a resume pass `mkv all` re-rips settled title 0 while title 2 is the active track: no title figures go out
    for it, and title 2's first figures start a fresh window with a non-negative rate."""
    seen: list[Any] = []
    now = [0.0]
    rip = _optical([_sized(0, 1000), _sized(2, 1000)], seen, lambda: now[0], tmp_path)
    rip._done_emitted.add(0)
    await _stream_into(
        rip,
        [
            b'PRGT:5024,0,"Saving all titles"',
            b'PRGC:5017,0,"Saving"',
            b"PRGV:900,450,1000",
            b"PRGV:1000,500,1000",
            b'PRGC:5017,1,"Saving"',
            b"PRGV:100,500,1000",
            b"PRGV:200,600,1000",
        ],
    )
    assert [r[0] for r in seen] == ["trk_2"] * 4
    assert [r[3] for r in seen[:2]] == [None, None]
    assert seen[2][3]["track_bytes_done"] == 100
    assert seen[2][3]["track_rate_bps"] == 0.0
    assert seen[3][3]["track_bytes_done"] == 200
    assert seen[3][3]["track_rate_bps"] >= 0.0


async def test_a_title_fraction_with_no_known_title_is_reported_for_the_active_track(tmp_path):
    seen: list[Any] = []
    rip = _optical([_sized(0, 1000)], seen, lambda: 0.0, tmp_path)
    rip._on_title_progress(None, 0.25)
    await rip._on_disc_progress(0.5)
    assert seen[0][3]["track_bytes_done"] == 250


async def test_a_held_title_fraction_is_dropped_when_nothing_reports(tmp_path):
    seen: list[Any] = []
    rip = _optical([_sized(0, 1000)], seen, lambda: 0.0, tmp_path)
    rip._on_track_progress = None
    rip._on_title_progress(0, 0.25)
    await rip._on_disc_progress(0.5)
    assert rip._title_progress is None
    assert seen == []


def test_the_meter_never_reports_a_negative_rate_when_the_bytes_go_backwards():
    now = [0.0]
    meter = track_callbacks_module.TrackTransferMeter(lambda: now[0])
    meter.measure("a", 0.9, 1000)
    now[0] = 1.0
    back = meter.measure("a", 0.1, 1000)
    assert back["track_rate_bps"] == 0.0
    assert back["track_eta_seconds"] is None
    now[0] = 2.0
    assert meter.measure("a", 0.2, 1000)["track_rate_bps"] == 100.0


def _cd_tracks() -> dict[int, TrackView]:
    return {
        1: _track(1).model_copy(update={"expected_duration_seconds": 10}),
        2: _track(2).model_copy(update={"expected_duration_seconds": 20}),
        3: _track(3),
    }


async def test_rip_cd_reports_the_active_tracks_bytes_against_its_expected_size():
    seen: list[tuple[str, float, Any, Any]] = []

    async def on_progress(track: TrackView, fraction: float, stats: Any = None, transfer: Any = None) -> None:
        seen.append((track.id, fraction, stats, transfer))

    now = [0.0]
    report = track_callbacks_module.cd_byte_progress(_cd_tracks(), on_progress, lambda: now[0])
    await report(441_000, 9_999_999, 1, 441_000)
    now[0] = 2.0
    await report(1_323_000, 9_999_999, 1, 882_000)

    assert [s[0] for s in seen] == ["trk_1", "trk_1"]
    assert seen[1][2]["bytes_done"] == 1_323_000
    assert seen[1][3] == {
        "track_fraction": 0.5,
        "track_bytes_done": 882_000,
        "track_bytes_total": 1_764_000,
        "track_rate_bps": 220_500.0,
        "track_eta_seconds": 4,
    }


async def test_a_cd_track_change_starts_a_new_rate_window():
    seen: list[Any] = []

    async def on_progress(_track: TrackView, _fraction: float, _stats: Any = None, transfer: Any = None) -> None:
        seen.append(transfer)

    now = [0.0]
    report = track_callbacks_module.cd_byte_progress(_cd_tracks(), on_progress, lambda: now[0])
    await report(0, 1, 1, 0)
    now[0] = 1.0
    await report(1_000_000, 1, 1, 1_000_000)
    now[0] = 2.0
    await report(1_764_100, 1, 2, 100)

    assert seen[1]["track_rate_bps"] == 1_000_000.0
    assert seen[2]["track_rate_bps"] == 0.0
    assert seen[2]["track_bytes_done"] == 100
    assert seen[2]["track_bytes_total"] == 3_528_000


async def test_a_track_without_a_duration_reports_no_track_bytes():
    seen: list[Any] = []

    async def on_progress(_track: TrackView, fraction: float, stats: Any = None, transfer: Any = None) -> None:
        seen.append((fraction, stats["bytes_done"], transfer))

    report = track_callbacks_module.cd_byte_progress(_cd_tracks(), on_progress)
    await report(50, 100, 3, 50)

    assert seen == [(0.5, 50, None)]


async def test_cd_byte_progress_does_nothing_without_a_listener():
    await track_callbacks_module.cd_byte_progress(_cd_tracks(), None)(1, 2, 1, 1)


# --- title numbers: structure-keyed tracks are ripped by the number the backend gives their ref ---


async def test_rip_all_pairs_structure_keyed_tracks_by_the_backends_title_numbers(monkeypatch, tmp_path):
    """Tracks keyed `00334.mpls:1` and `00334.mpls:2` are MakeMKV titles 4 and 7: eligibility, `_tNN` pairing and the
    reported results all follow those numbers."""
    pick, other = _track(1, source_ref="00334.mpls:1"), _track(2, source_ref="00334.mpls:2")
    captured: dict[str, Any] = {}
    fake_result = RipDiscResult(
        overall_error=None,
        titles={
            4: RipResult(ok=True, output_path=tmp_path / "t00.mkv", size_bytes=10),
            7: RipResult(ok=True, output_path=tmp_path / "t01.mkv", size_bytes=20),
        },
    )
    _stub_rip_disc(monkeypatch, fake_result, captured=captured, fire_per_title_start=False)
    done: list[tuple[str, bool]] = []

    async def noop(*_args: Any, **_kwargs: Any) -> None:
        return None

    async def on_done(track: TrackView, result: RipResult) -> None:
        done.append((track.id, result.ok))

    await rip_all(
        disc_type=DiscType.BLURAY,
        device_path="/dev/sr0",
        tracks=[pick, other],
        output_dir=tmp_path,
        on_track_start=noop,
        on_track_done=on_done,
        min_length_seconds=600,
        title_numbers={"00334.mpls:1": 4, "00334.mpls:2": 7},
    )

    assert captured["eligible_source_indexes"] == [4, 7]
    assert sorted(done) == [("trk_1", True), ("trk_2", True)]


async def test_rip_all_fails_a_track_the_backend_gave_no_title_number(monkeypatch, tmp_path):
    """A playlist MakeMKV does not list has no number: it fails up front instead of reaching makemkvcon."""
    _stub_rip_disc(monkeypatch, RipDiscResult(overall_error=None, titles={}))
    done: list[tuple[str, bool, str | None]] = []

    async def noop(*_args: Any, **_kwargs: Any) -> None:
        return None

    async def on_done(track: TrackView, result: RipResult) -> None:
        done.append((track.id, result.ok, result.error))

    await rip_all(
        disc_type=DiscType.BLURAY,
        device_path="/dev/sr0",
        tracks=[_track(1, source_ref="00102.mpls")],
        output_dir=tmp_path,
        on_track_start=noop,
        on_track_done=on_done,
        title_numbers={},
    )

    assert done == [("trk_1", False, "MakeMKV has no title number for source_ref '00102.mpls'")]
