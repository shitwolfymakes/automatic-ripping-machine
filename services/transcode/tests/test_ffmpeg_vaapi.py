"""Tests for the ffmpeg VAAPI (AMD/Mesa) engine.

`build_commands` is pure: the encoder's quality, stream mapping, audio
conversion and extra_args, and the second, copying ffmpeg a padded H.265
picture needs. `transcode_ffmpeg_vaapi` runs against a faked ffmpeg: a fake
process for progress and errors, and stub programs joined by a real pipe for
the two-command run.
"""

from __future__ import annotations

import asyncio
import os
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from arm_common import ContainerFormat
from arm_common.encoders import get_encoder
from arm_transcode.engines import ffmpeg_vaapi
from arm_transcode.engines.ffmpeg_vaapi import build_commands, transcode_ffmpeg_vaapi
from arm_transcode.engines.vaapi_picture import Picture
from arm_transcode.picture_limit import NO_LIMIT, Size
from arm_transcode.source_info import AudioTrack, SourceInfo
from arm_transcode.stop import EncodeStopped


STEREO = AudioTrack("ac3", 2)
PLAIN = Picture(scale=None, pad=None, trim=None, pixel_format="nv12")
PADDED = Picture(scale=None, pad=Size(1920, 1088), trim=Size(0, 8), pixel_format="nv12")


def _commands(
    *,
    encoder: str = "vaapi_h265",
    container: ContainerFormat = ContainerFormat.MKV,
    extra_args: str | None = None,
    picture: Picture = PLAIN,
    audio: tuple[AudioTrack, ...] = (STEREO,),
) -> list[list[str]]:
    return build_commands(
        input_path=Path("/raw/t.mkv"),
        output_path=Path("/media/o.arm-inprogress"),
        spec=get_encoder(encoder),
        device="/dev/dri/renderD128",
        container=container,
        extra_args=extra_args,
        picture=picture,
        audio=audio,
    )


def _values(cmd: list[str], option: str) -> list[str]:
    return [cmd[i + 1] for i, token in enumerate(cmd) if token == option]


def test_unpadded_encode_is_one_command():
    (cmd,) = _commands()
    assert cmd[:2] == ["ffmpeg", "-hide_banner"]
    assert _values(cmd, "-vaapi_device") == ["/dev/dri/renderD128"]
    assert _values(cmd, "-vf") == ["format=nv12,hwupload"]
    assert _values(cmd, "-c:v") == ["hevc_vaapi"]
    assert _values(cmd, "-map") == ["0:v:0", "0:a?", "0:s?"]  # a bare `0` would add extra angles and cover art
    assert _values(cmd, "-c:a") == ["copy"]
    assert _values(cmd, "-c:s") == ["copy"]
    assert _values(cmd, "-progress") == ["pipe:1"]
    assert _values(cmd, "-f") == ["matroska"]
    assert cmd[-1] == "/media/o.arm-inprogress"


@pytest.mark.parametrize(
    ("encoder", "quality"),
    [
        ("vaapi_h264", ["-rc_mode", "CQP", "-qp", "22"]),
        ("vaapi_h265", ["-rc_mode", "CQP", "-qp", "22"]),
        # av1_vaapi ignores -qp and takes AV1's own 0-255 scale here.
        ("vaapi_av1", ["-rc_mode", "CQP", "-global_quality", "90"]),
    ],
)
def test_quality_is_given_in_the_form_the_encoder_reads(encoder, quality):
    (cmd,) = _commands(encoder=encoder)
    start = cmd.index("-rc_mode")
    assert cmd[start : start + 4] == quality


def test_mp4_drops_subtitles():
    """MP4 cannot hold Blu-ray or DVD bitmap subtitles; mapping them aborts the encode."""
    (cmd,) = _commands(container=ContainerFormat.MP4)
    assert _values(cmd, "-map") == ["0:v:0", "0:a?"]
    assert "-c:s" not in cmd
    assert "-sn" in cmd
    assert _values(cmd, "-f") == ["mp4"]


def test_mp4_converts_only_the_audio_it_cannot_hold():
    audio = (AudioTrack("truehd", 8), AudioTrack("ac3", 6), AudioTrack("mlp", 2))
    (cmd,) = _commands(container=ContainerFormat.MP4, audio=audio)
    start = cmd.index("-c:a")
    assert cmd[start : start + 10] == [
        "-c:a",
        "copy",
        "-c:a:0",
        "aac",
        "-b:a:0",
        "640k",
        "-c:a:2",
        "aac",
        "-b:a:2",
        "160k",
    ]


def test_mkv_copies_truehd():
    (cmd,) = _commands(audio=(AudioTrack("truehd", 8),))
    assert "aac" not in cmd


def test_extra_args_come_last_before_the_output():
    (cmd,) = _commands(encoder="vaapi_h264", extra_args="-qp 18")
    assert cmd[-3:] == ["-qp", "18", "/media/o.arm-inprogress"]


def test_unsupported_container_rejected():
    with pytest.raises(ValueError, match="container"):
        _commands(container=ContainerFormat.FLAC)


@pytest.mark.parametrize(("container", "muxer"), [(ContainerFormat.MKV, "matroska"), (ContainerFormat.MP4, "mp4")])
def test_padded_encode_pipes_into_a_copy_that_writes_the_output(container, muxer):
    """The encoder only knows the padded size, so a second ffmpeg reads the trimmed one into the file header."""
    encode, copy = _commands(container=container, picture=PADDED)
    assert _values(encode, "-vf") == ["pad=1920:1088:0:0,format=nv12,hwupload"]
    assert _values(encode, "-bsf:v") == ["hevc_metadata=crop_right=0:crop_bottom=8"]
    assert encode[-3:] == ["-f", "matroska", "pipe:1"]
    assert "-progress" not in encode  # its stdout carries the video
    assert _values(copy, "-i") == ["pipe:0"]
    assert _values(copy, "-map") == ["0"]
    assert _values(copy, "-c") == ["copy"]
    assert _values(copy, "-progress") == ["pipe:1"]
    assert copy[-3:] == ["-f", muxer, "/media/o.arm-inprogress"]


def test_padded_encode_keeps_extra_args_on_the_encoder():
    encode, copy = _commands(picture=PADDED, extra_args="-qp 18")
    assert encode[-3:] == ["-qp", "18", "pipe:1"]
    assert "-qp" not in copy


def test_movflags_go_to_the_command_that_writes_the_mp4():
    encode, copy = _commands(container=ContainerFormat.MP4, picture=PADDED, extra_args="-movflags +faststart -qp 18")
    assert "-movflags" not in encode
    assert encode[-3:] == ["-qp", "18", "pipe:1"]
    assert copy[-3:] == ["-movflags", "+faststart", "/media/o.arm-inprogress"]


@pytest.mark.parametrize("tag", ["-tag:v hvc1", "-vtag hvc1", "-tag:v:0 hvc1"])
def test_the_video_codec_tag_goes_to_the_command_that_writes_the_file(tag):
    """The pipe's Matroska stream does not carry the tag, so on the encoder `hvc1` was lost without a word."""
    encode, copy = _commands(container=ContainerFormat.MP4, picture=PADDED, extra_args=f"{tag} -qp 18")
    assert tag.split()[0] not in encode
    assert encode[-3:] == ["-qp", "18", "pipe:1"]
    assert copy[-3:] == [*tag.split(), "/media/o.arm-inprogress"]


def test_an_audio_codec_tag_stays_on_the_encoder():
    encode, copy = _commands(container=ContainerFormat.MP4, picture=PADDED, extra_args="-tag:a mp4a")
    assert encode[-3:] == ["-tag:a", "mp4a", "pipe:1"]
    assert "-tag:a" not in copy


def test_strict_goes_to_both_commands():
    """A profile that copies TrueHD into MP4 needs it where the file is written, and the encoder may too."""
    encode, copy = _commands(container=ContainerFormat.MP4, picture=PADDED, extra_args="-c:a copy -strict -2")
    assert encode[-5:] == ["-c:a", "copy", "-strict", "-2", "pipe:1"]
    assert copy[-3:] == ["-strict", "-2", "/media/o.arm-inprogress"]


def test_every_file_option_moves_in_the_order_given():
    extra_args = "-movflags +faststart -qp 18 -strict -2 -tag:v hvc1 -movflags +frag_keyframe"
    encode, copy = _commands(container=ContainerFormat.MP4, picture=PADDED, extra_args=extra_args)
    assert encode[-5:] == ["-qp", "18", "-strict", "-2", "pipe:1"]
    assert copy[copy.index("mp4") + 1 :] == [
        "-movflags",
        "+faststart",
        "-strict",
        "-2",
        "-tag:v",
        "hvc1",
        "-movflags",
        "+frag_keyframe",
        "/media/o.arm-inprogress",
    ]


def test_a_file_option_with_no_value_moves_alone():
    encode, copy = _commands(container=ContainerFormat.MP4, picture=PADDED, extra_args="-qp 18 -movflags")
    assert encode[-3:] == ["-qp", "18", "pipe:1"]
    assert copy[-2:] == ["-movflags", "/media/o.arm-inprogress"]


def test_one_process_keeps_every_extra_arg_where_it_was():
    (cmd,) = _commands(container=ContainerFormat.MP4, extra_args="-tag:v hvc1 -strict -2 -movflags +faststart")
    assert cmd[-7:] == ["-tag:v", "hvc1", "-strict", "-2", "-movflags", "+faststart", "/media/o.arm-inprogress"]


@pytest.mark.parametrize(
    "extra_args", ["-vf format=nv12,hwupload", "-filter:v null", "-c:v h264_vaapi", "-bsf:v null", "-f matroska"]
)
def test_extra_args_that_replace_our_video_settings_turn_padding_off(extra_args):
    """The trim belongs to the padding; against someone's own filter or encoder it would cut the picture."""
    (cmd,) = _commands(picture=PADDED, extra_args=extra_args)
    assert "pad=" not in " ".join(cmd)
    assert "hevc_metadata" not in " ".join(cmd)


@pytest.mark.parametrize("extra_args", ["-c:a aac", "-filter:a loudnorm", "-bsf:a null", "-c:s:0 copy"])
def test_extra_args_about_other_streams_keep_padding(extra_args):
    assert len(_commands(picture=PADDED, extra_args=extra_args)) == 2


def _source(width: int = 1920, height: int = 800, *, ten_bit: bool = False) -> SourceInfo:
    """1920x800 by default: a size H.265 needs no padding for, so one command."""
    return SourceInfo(width=width, height=height, ten_bit=ten_bit, audio=(STEREO,))


@pytest.fixture(autouse=True)
def plain_source(monkeypatch):
    monkeypatch.setattr(ffmpeg_vaapi, "probe_source", lambda path: _source())


class _FakeStream:
    def __init__(self, lines: list[bytes]) -> None:
        self._lines = list(lines)

    async def readline(self) -> bytes:
        if not self._lines:
            return b""
        return self._lines.pop(0)


class _FakeProc:
    def __init__(
        self,
        stdout_lines: list[bytes],
        stderr_lines: list[bytes] | None = None,
        returncode: int = 0,
    ) -> None:
        self.stdout = _FakeStream(stdout_lines)
        self.stderr = _FakeStream(stderr_lines or [])
        self._final_returncode = returncode
        self.returncode: int | None = None
        self.terminated = False

    def terminate(self) -> None:
        self.terminated = True

    async def wait(self) -> int:
        await asyncio.sleep(0)
        self.returncode = self._final_returncode
        return self.returncode


def _stub_subprocess(
    monkeypatch,
    *,
    stdout_lines: list[str],
    stderr_lines: list[str] | None = None,
    returncode: int = 0,
) -> _FakeProc:
    encoded_out = [(line + "\n").encode() for line in stdout_lines]
    encoded_err = [(line + "\n").encode() for line in (stderr_lines or [])]
    fake = _FakeProc(encoded_out, stderr_lines=encoded_err, returncode=returncode)

    async def fake_create(*_a: Any, **_kw: Any) -> _FakeProc:
        return fake

    monkeypatch.setattr(ffmpeg_vaapi.asyncio, "create_subprocess_exec", fake_create)
    return fake


def _progress_lines(out_times_us: list[int]) -> list[str]:
    out: list[str] = []
    for t in out_times_us:
        out += [f"out_time_us={t}", "bitrate=0kbits/s", "progress=continue"]
    out.append("progress=end")
    return out


@pytest.mark.asyncio
async def test_transcode_ffmpeg_vaapi_success_returns_size_and_emits_progress(monkeypatch, tmp_path):
    _stub_subprocess(monkeypatch, stdout_lines=_progress_lines([30_000_000, 60_000_000]))
    out_path = tmp_path / "out.mkv"
    out_path.write_bytes(b"x" * 42)

    progress: list[tuple[int, int | None, str | None]] = []

    async def cb(pct: int, eta: int | None, note: str | None, fps: float | None, avg_fps: float | None) -> None:
        progress.append((pct, eta, note))

    size = await transcode_ffmpeg_vaapi(
        input_path=tmp_path / "in.mkv",
        output_path=out_path,
        spec=get_encoder("vaapi_h265"),
        device="/dev/dri/renderD128",
        container=ContainerFormat.MKV,
        extra_args=None,
        limit=NO_LIMIT,
        duration_seconds=60,
        progress_callback=cb,
        stop=asyncio.Event(),
    )
    assert size == 42
    assert progress
    assert progress[-1][0] == 100


@pytest.mark.asyncio
async def test_transcode_ffmpeg_vaapi_nonzero_exit_raises_with_stderr_tail(monkeypatch, tmp_path):
    _stub_subprocess(
        monkeypatch,
        stdout_lines=_progress_lines([10_000_000]),
        stderr_lines=["[error] vaapi init failed", "[error] aborting"],
        returncode=1,
    )

    async def cb(_p: int, _e: int | None, _n: str | None, _f: float | None, _a: float | None) -> None:
        return None

    with pytest.raises(RuntimeError) as exc:
        await transcode_ffmpeg_vaapi(
            input_path=tmp_path / "in.mkv",
            output_path=tmp_path / "out.mkv",
            spec=get_encoder("vaapi_h265"),
            device="/dev/dri/renderD128",
            container=ContainerFormat.MKV,
            extra_args=None,
            limit=NO_LIMIT,
            duration_seconds=10,
            progress_callback=cb,
            stop=asyncio.Event(),
        )
    assert "ffmpeg_vaapi exited 1" in str(exc.value)
    assert "vaapi init failed" in str(exc.value)


@pytest.mark.asyncio
async def test_transcode_ffmpeg_vaapi_duration_none_completes_with_no_progress(monkeypatch, tmp_path):
    _stub_subprocess(monkeypatch, stdout_lines=_progress_lines([10_000_000, 20_000_000]))
    out_path = tmp_path / "out.mkv"
    out_path.write_bytes(b"y" * 7)

    called = {"n": 0}

    async def cb(_p: int, _e: int | None, _n: str | None, _f: float | None, _a: float | None) -> None:
        called["n"] += 1

    size = await transcode_ffmpeg_vaapi(
        input_path=tmp_path / "in.mkv",
        output_path=out_path,
        spec=get_encoder("vaapi_h265"),
        device="/dev/dri/renderD128",
        container=ContainerFormat.MKV,
        extra_args=None,
        limit=NO_LIMIT,
        duration_seconds=None,
        progress_callback=cb,
        stop=asyncio.Event(),
    )
    assert size == 7
    assert called["n"] == 0


async def _ignore_progress(*_args: Any) -> None:
    return None


async def _transcode(
    tmp_path: Path, *, encoder: str = "vaapi_h265", limit: Size = NO_LIMIT, stop: asyncio.Event | None = None
) -> int:
    return await transcode_ffmpeg_vaapi(
        input_path=tmp_path / "in.mkv",
        output_path=tmp_path / "out.mkv",
        spec=get_encoder(encoder),
        device="/dev/dri/renderD128",
        container=ContainerFormat.MKV,
        extra_args=None,
        limit=limit,
        duration_seconds=None,
        progress_callback=_ignore_progress,
        stop=stop or asyncio.Event(),
    )


def _record_launches(monkeypatch) -> list[tuple[str, ...]]:
    launched: list[tuple[str, ...]] = []

    async def fake_create(*argv: str, **_kw: Any) -> _FakeProc:
        launched.append(argv)
        return _FakeProc([])

    monkeypatch.setattr(ffmpeg_vaapi.asyncio, "create_subprocess_exec", fake_create)
    return launched


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("source_ten_bit", "supported", "pixel_format"),
    [(True, True, "p010"), (True, False, "nv12"), (False, True, "nv12")],
)
async def test_ten_bit_is_kept_when_the_source_has_it_and_the_device_can(
    monkeypatch, tmp_path, source_ten_bit, supported, pixel_format
):
    monkeypatch.setattr(ffmpeg_vaapi, "probe_source", lambda path: _source(ten_bit=source_ten_bit))
    monkeypatch.setattr(ffmpeg_vaapi, "supports_ten_bit", lambda spec, device: supported)
    launched = _record_launches(monkeypatch)
    (tmp_path / "out.mkv").write_bytes(b"x")
    await _transcode(tmp_path)
    assert _values(list(launched[0]), "-vf") == [f"format={pixel_format},hwupload"]


@pytest.mark.asyncio
async def test_a_device_without_ten_bit_is_logged_when_the_source_has_it(monkeypatch, tmp_path, caplog):
    monkeypatch.setattr(ffmpeg_vaapi, "probe_source", lambda path: _source(ten_bit=True))
    monkeypatch.setattr(ffmpeg_vaapi, "supports_ten_bit", lambda spec, device: False)
    _record_launches(monkeypatch)
    (tmp_path / "out.mkv").write_bytes(b"x")
    with caplog.at_level("WARNING", logger="arm_transcode.engines.ffmpeg_vaapi"):
        await _transcode(tmp_path)
    assert "hevc_vaapi on /dev/dri/renderD128 has no 10-bit support; encoding in 8-bit" in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize("tool", ["probe_source", "supports_ten_bit"])
async def test_a_stop_during_the_source_probe_or_the_trial_ends_the_run_at_once(monkeypatch, tmp_path, tool):
    """Neither tool watches the stop event itself; the run must not wait for it to finish."""
    started, release = threading.Event(), threading.Event()

    def blocking(*_args: Any) -> Any:
        started.set()
        release.wait()
        return _source(ten_bit=True) if tool == "probe_source" else True

    monkeypatch.setattr(ffmpeg_vaapi, "probe_source", lambda path: _source(ten_bit=True))
    monkeypatch.setattr(ffmpeg_vaapi, "supports_ten_bit", lambda spec, device: True)
    monkeypatch.setattr(ffmpeg_vaapi, tool, blocking)
    launched = _record_launches(monkeypatch)
    stop = asyncio.Event()
    run = asyncio.create_task(_transcode(tmp_path, stop=stop))
    try:
        await asyncio.wait_for(asyncio.to_thread(started.wait), timeout=5)
        stop.set()
        with pytest.raises(EncodeStopped):
            await asyncio.wait_for(run, timeout=5)
    finally:
        release.set()
    assert launched == []


@pytest.mark.asyncio
async def test_a_copier_that_fails_to_launch_leaves_no_encoder_behind(monkeypatch, tmp_path):
    monkeypatch.setattr(ffmpeg_vaapi, "probe_source", lambda path: _source(1920, 1080))
    encoder = _FakeProc([])
    launches: list[tuple[str, ...]] = []

    async def fake_create(*argv: str, **_kw: Any) -> _FakeProc:
        launches.append(argv)
        if len(launches) == 2:
            raise FileNotFoundError("ffmpeg")
        return encoder

    monkeypatch.setattr(ffmpeg_vaapi.asyncio, "create_subprocess_exec", fake_create)
    with pytest.raises(FileNotFoundError):
        await _transcode(tmp_path)
    assert len(launches) == 2
    assert encoder.terminated and encoder.returncode is not None


@pytest.mark.asyncio
async def test_the_picture_is_shrunk_to_the_limit(monkeypatch, tmp_path):
    monkeypatch.setattr(ffmpeg_vaapi, "probe_source", lambda path: _source(3840, 1600))
    launched = _record_launches(monkeypatch)
    (tmp_path / "out.mkv").write_bytes(b"x")
    await _transcode(tmp_path, limit=Size(1920, 1080))
    assert _values(list(launched[0]), "-vf") == ["scale=1920:800:flags=lanczos,format=nv12,hwupload"]


def _stub_ffmpeg(monkeypatch, tmp_path: Path, *, encode: str, copy: str) -> None:
    """Put an `ffmpeg` on PATH that runs `encode` or, when it reads the pipe, `copy` (shell, `$out` is the output)."""
    stub = tmp_path / "bin" / "ffmpeg"
    stub.parent.mkdir()
    stub.write_text(
        f'#!/bin/sh\nfor out in "$@"; do :; done\ncase " $* " in *" pipe:0 "*) {copy} ;; *) {encode} ;; esac\n'
    )
    stub.chmod(0o755)
    monkeypatch.setenv("PATH", str(stub.parent), prepend=":")
    monkeypatch.setattr(ffmpeg_vaapi, "probe_source", lambda path: _source(1920, 1080))


@pytest.mark.asyncio
async def test_padded_encode_reaches_the_output_through_the_copy(monkeypatch, tmp_path):
    _stub_ffmpeg(monkeypatch, tmp_path, encode="printf encoded", copy='cat > "$out"')
    assert await _transcode(tmp_path) == len("encoded")
    assert (tmp_path / "out.mkv").read_text() == "encoded"


@pytest.mark.asyncio
async def test_a_failed_encoder_fails_the_task_though_the_copy_succeeds(monkeypatch, tmp_path):
    """The copy sees an early end of input as a finished file, so a truncated film would pass for a good one."""
    _stub_ffmpeg(monkeypatch, tmp_path, encode="printf half; echo context is lost >&2; exit 5", copy='cat > "$out"')
    with pytest.raises(RuntimeError, match="ffmpeg_vaapi encoder exited 5: .*context is lost"):
        await _transcode(tmp_path)


@pytest.mark.asyncio
async def test_a_failed_copy_fails_the_task_and_names_its_cause(monkeypatch, tmp_path):
    """A copy that stops reading must end the encoder too, not leave it blocked on a full pipe."""
    _stub_ffmpeg(monkeypatch, tmp_path, encode="cat /dev/zero", copy="echo No space left on device >&2; exit 7")
    with pytest.raises(RuntimeError, match="ffmpeg_vaapi copier exited 7: .*No space left on device"):
        await asyncio.wait_for(_transcode(tmp_path), timeout=20)


def _is_running(pid_file: Path) -> bool:
    try:
        os.kill(int(pid_file.read_text()), 0)
    except ProcessLookupError:
        return False
    return True


async def _until(condition: Callable[[], bool]) -> None:
    while not condition():
        await asyncio.sleep(0.01)


@pytest.mark.asyncio
async def test_a_stop_ends_the_encoder_as_well_as_the_copy(monkeypatch, tmp_path):
    """An encoder that writes nothing never notices its reader is gone, so it must be ended itself."""
    encoder_pid, copy_pid = tmp_path / "encoder.pid", tmp_path / "copy.pid"
    _stub_ffmpeg(
        monkeypatch,
        tmp_path,
        encode=f"echo $$ > {encoder_pid}; exec sleep 60",
        copy=f"echo $$ > {copy_pid}; exec cat > /dev/null",
    )
    stop = asyncio.Event()
    run = asyncio.create_task(_transcode(tmp_path, stop=stop))
    await asyncio.wait_for(
        _until(lambda: all(f.exists() and f.read_text().strip() for f in (encoder_pid, copy_pid))), timeout=10
    )
    stop.set()
    with pytest.raises(EncodeStopped):
        await asyncio.wait_for(run, timeout=10)
    assert not _is_running(encoder_pid)
    assert not _is_running(copy_pid)
