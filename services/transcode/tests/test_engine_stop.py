"""Every engine stops its child process on a stop request or a failing progress callback (#412)."""

from __future__ import annotations

import asyncio
import signal
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import pytest

from arm_common import ContainerFormat
from arm_common.encoders import get_encoder
from arm_transcode.engines import ffmpeg_vaapi
from arm_transcode.engines.ffmpeg_vaapi import transcode_ffmpeg_vaapi
from arm_transcode.ffmpeg_audio import transcode_audio
from arm_transcode.handbrake import ProgressCallback, transcode_handbrake
from arm_transcode.picture_limit import NO_LIMIT
from arm_transcode.source_info import SourceInfo
from arm_transcode.stop import EncodeStopped


class _LiveProcess:
    """A running child: its pipes stay open until it is signalled."""

    def __init__(self) -> None:
        self.stdout = asyncio.StreamReader()
        self.stderr = asyncio.StreamReader()
        self.returncode: int | None = None
        self.signals: list[int] = []
        self.waited = False
        self._exited = asyncio.Event()

    def terminate(self) -> None:
        self.signals.append(signal.SIGTERM)
        self._exit(-signal.SIGTERM)

    def kill(self) -> None:  # pragma: no cover - this child always honours SIGTERM
        self.signals.append(signal.SIGKILL)
        self._exit(-signal.SIGKILL)

    def _exit(self, rc: int) -> None:
        self.returncode = rc
        self.stdout.feed_eof()
        self.stderr.feed_eof()
        self._exited.set()

    async def wait(self) -> int:
        await self._exited.wait()
        self.waited = True
        assert self.returncode is not None
        return self.returncode


Engine = Callable[[Path, ProgressCallback, asyncio.Event], Awaitable[int]]


def _handbrake(tmp: Path, cb: ProgressCallback, stop: asyncio.Event) -> Awaitable[int]:
    return transcode_handbrake(
        input_path=tmp / "in.mkv",
        output_path=tmp / "out.mkv.arm-inprogress",
        preset_ref="Fast 1080p30",
        extra_args=None,
        encoder_args=[],
        behaviours=None,
        family=None,
        progress_callback=cb,
        stop=stop,
    )


def _audio(tmp: Path, cb: ProgressCallback, stop: asyncio.Event) -> Awaitable[int]:
    return transcode_audio(
        input_path=tmp / "in.wav",
        output_path=tmp / "out.flac.arm-inprogress",
        preset_ref="flac",
        duration_seconds=10,
        progress_callback=cb,
        stop=stop,
    )


def _vaapi(tmp: Path, cb: ProgressCallback, stop: asyncio.Event) -> Awaitable[int]:
    return transcode_ffmpeg_vaapi(
        input_path=tmp / "in.mkv",
        output_path=tmp / "out.mkv.arm-inprogress",
        spec=get_encoder("vaapi_h265"),
        device="/dev/dri/renderD128",
        container=ContainerFormat.MKV,
        extra_args=None,
        limit=NO_LIMIT,
        duration_seconds=10,
        progress_callback=cb,
        stop=stop,
    )


# One progress tick in each engine's own output format.
_ENGINES: list[tuple[Engine, str]] = [
    (_handbrake, "Encoding: task 1 of 1, 30.00 %\r"),
    (_audio, "out_time_us=3000000\n"),
    (_vaapi, "out_time_us=3000000\n"),
]
_IDS = ["handbrake", "ffmpeg_audio", "ffmpeg_vaapi"]


@pytest.fixture
async def proc(monkeypatch: pytest.MonkeyPatch) -> _LiveProcess:
    live = _LiveProcess()

    async def fake_exec(*_args: Any, **_kwargs: Any) -> _LiveProcess:
        return live

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)
    # 1920x800 needs no H.265 padding, so the VAAPI engine runs one process like the others.
    source = SourceInfo(width=1920, height=800, ten_bit=False, audio=())
    monkeypatch.setattr(ffmpeg_vaapi, "probe_source", lambda path: source)
    return live


async def _no_progress(*_args: object) -> None:
    return None


@pytest.mark.asyncio
@pytest.mark.parametrize(("engine", "tick"), _ENGINES, ids=_IDS)
async def test_a_stop_between_ticks_terminates_a_quiet_encoder(
    engine: Engine, tick: str, proc: _LiveProcess, tmp_path: Path
) -> None:
    stop = asyncio.Event()
    asyncio.get_running_loop().call_later(0.01, stop.set)

    with pytest.raises(EncodeStopped):
        await asyncio.wait_for(engine(tmp_path, _no_progress, stop), timeout=1.0)

    assert proc.signals == [signal.SIGTERM]
    assert proc.waited


@pytest.mark.asyncio
@pytest.mark.parametrize(("engine", "tick"), _ENGINES, ids=_IDS)
async def test_a_failing_progress_callback_propagates_and_terminates_the_encoder(
    engine: Engine, tick: str, proc: _LiveProcess, tmp_path: Path
) -> None:
    async def broken(*_args: object) -> None:
        raise ValueError("progress callback broke")

    proc.stdout.feed_data(tick.encode())

    with pytest.raises(ValueError, match="progress callback broke"):
        await asyncio.wait_for(engine(tmp_path, broken, asyncio.Event()), timeout=1.0)

    assert proc.signals == [signal.SIGTERM]
    assert proc.waited
