"""AMD (Mesa VAAPI) encode path. No preset settings model: container and
maximum picture size from the preset, fixed defaults below, and
preset.extra_args for tuning.

Defaults: only the first video stream is mapped (`-map 0:v:0`, HandBrake
parity) so the single filter chain never has to apply to more than one
stream; a bare `-map 0` would also pull in extra angles and
attached-picture "video" streams. Audio is copied, except that MP4 output
gets AAC for the lossless codecs MP4 cannot hold. Subtitles are copied only
for MKV because MP4 cannot mux bitmap subtitle codecs (Blu-ray PGS
`hdmv_pgs_subtitle`, DVD `dvd_subtitle`) and would abort the encode; MP4
output instead drops subtitles entirely (`-sn`). There is no settings model
to choose burn-in/convert instead; that is deliberate for this engine.

An encode is one ffmpeg, or two joined by a pipe when the picture is padded
(see `vaapi_picture`): ffmpeg writes the encoder's padded size into the
container, and only a second ffmpeg that reads the finished stream sees the
trimmed size to write instead. In that case `extra_args` go to the encoding
ffmpeg, and the ones that shape the file go to the one that writes it
(`_split_for_copier`): `-movflags` and the video's codec tag move there, and
`-strict` is given to both. Any other muxer option ends up on the pipe's
Matroska stream instead.
"""

from __future__ import annotations

import asyncio
import dataclasses
import logging
import os
from asyncio.subprocess import PIPE, Process
from pathlib import Path

from arm_common import ContainerFormat
from arm_common.encoders import EncoderSpec
from arm_transcode.engines.vaapi_picture import Picture, filter_chain, plan_picture, supports_ten_bit, trim_args
from arm_transcode.ffmpeg_progress import ProgressCallback, consume_progress, drain_stderr
from arm_transcode.picture_limit import Size
from arm_transcode.source_info import AudioTrack, SourceInfo, probe_source
from arm_transcode.stop import run_until_stopped, stop_process, wait_or_stopped

logger = logging.getLogger("arm_transcode.engines.ffmpeg_vaapi")

FFMPEG_MUXER: dict[ContainerFormat, str] = {ContainerFormat.MKV: "matroska", ContainerFormat.MP4: "mp4"}
PIPE_MUXER = FFMPEG_MUXER[ContainerFormat.MKV]

DEFAULT_QUALITY = ("-qp", "22")
# av1_vaapi ignores -qp. Its scale is AV1's own 0-255, where 90 lands near the others' 22.
QUALITY_BY_CODEC = {"av1": ("-global_quality", "90")}

MP4_UNSUPPORTED_AUDIO = frozenset({"truehd", "mlp"})
AAC_KBPS_PER_CHANNEL = 80

# extra_args options that replace the filter, encoder or stream format the padding is planned for.
_VIDEO_OPTIONS = frozenset({"-vf", "-vcodec", "-filter", "-filter_complex", "-c", "-codec", "-bsf", "-s", "-f"})
_OTHER_STREAMS = frozenset({"a", "s", "d"})

_FFMPEG = ["ffmpeg", "-hide_banner", "-nostats", "-loglevel", "error"]
_PROGRESS = ["-progress", "pipe:1"]


def _replaces_video(option: str) -> bool:
    """Whether an extra_args token is an option that sets the video's filter, encoder or format."""
    name, _, specifier = option.partition(":")
    return name in _VIDEO_OPTIONS and specifier.partition(":")[0] not in _OTHER_STREAMS


def _without_padding(picture: Picture) -> Picture:
    return dataclasses.replace(picture, pad=None, trim=None)


def _writes_the_file(option: str) -> bool:
    """Whether an extra_args option only means something to the ffmpeg that writes the file: the MP4 muxer's
    flags, and the video's codec tag (`-tag:v hvc1`), which the pipe's Matroska stream does not carry."""
    name, _, specifier = option.partition(":")
    return option in ("-movflags", "-vtag") or (name == "-tag" and specifier.partition(":")[0] == "v")


def _split_for_copier(extra: list[str]) -> tuple[list[str], list[str]]:
    """`extra` for the encoding ffmpeg, and the option pairs for the copying one.

    The pairs that shape the file move (`_writes_the_file`). `-strict` goes to both: the encoder needs it for
    what it encodes, the copier for what it lets into the file. Every other option stays with the encoder
    (see the module doc).
    """
    encoder: list[str] = []
    copier: list[str] = []
    at = 0
    while at < len(extra):
        option = extra[at]
        if _writes_the_file(option):
            copier += extra[at : at + 2]
            at += 2
        elif option == "-strict":
            encoder += extra[at : at + 2]
            copier += extra[at : at + 2]
            at += 2
        else:
            encoder.append(option)
            at += 1
    return encoder, copier


def _audio_args(container: ContainerFormat, audio: tuple[AudioTrack, ...]) -> list[str]:
    """Copy every track; for MP4, convert the ones it cannot hold to AAC."""
    args = ["-c:a", "copy"]
    if container != ContainerFormat.MP4:
        return args
    for index, track in enumerate(audio):
        if track.codec in MP4_UNSUPPORTED_AUDIO:
            args += [f"-c:a:{index}", "aac", f"-b:a:{index}", f"{track.channels * AAC_KBPS_PER_CHANNEL}k"]
    return args


def _encode_args(
    *,
    input_path: Path,
    spec: EncoderSpec,
    device: str,
    container: ContainerFormat,
    picture: Picture,
    audio: tuple[AudioTrack, ...],
) -> list[str]:
    """The encoder's arguments from its input up to, not including, the output format."""
    keeps_subtitles = container == ContainerFormat.MKV
    return [
        "-y",
        "-vaapi_device",
        device,
        "-i",
        str(input_path),
        "-map",
        "0:v:0",
        "-map",
        "0:a?",
        *(["-map", "0:s?"] if keeps_subtitles else []),
        "-vf",
        filter_chain(picture),
        "-c:v",
        str(spec.engine_encoder),
        "-rc_mode",
        "CQP",
        *QUALITY_BY_CODEC.get(str(spec.codec), DEFAULT_QUALITY),
        *trim_args(picture),
        *_audio_args(container, audio),
        *(["-c:s", "copy"] if keeps_subtitles else ["-sn"]),
    ]


def build_commands(
    *,
    input_path: Path,
    output_path: Path,
    spec: EncoderSpec,
    device: str,
    container: ContainerFormat,
    extra_args: str | None,
    picture: Picture,
    audio: tuple[AudioTrack, ...],
) -> list[list[str]]:
    """The ffmpeg command, or the encoding and the copying one to join with a pipe when the picture is padded."""
    muxer = FFMPEG_MUXER.get(container)
    if muxer is None:
        raise ValueError(f"ffmpeg_vaapi does not support container {container.value}")
    extra = (extra_args or "").split()
    if any(_replaces_video(token) for token in extra):
        picture = _without_padding(picture)
    encode = _encode_args(
        input_path=input_path, spec=spec, device=device, container=container, picture=picture, audio=audio
    )
    if picture.pad is None:
        return [[*_FFMPEG, *_PROGRESS, *encode, "-f", muxer, *extra, str(output_path)]]
    extra, for_file = _split_for_copier(extra)
    copy = ["-y", "-i", "pipe:0", "-map", "0", "-c", "copy", "-f", muxer, *for_file, str(output_path)]
    return [[*_FFMPEG, *encode, "-f", PIPE_MUXER, *extra, "pipe:1"], [*_FFMPEG, *_PROGRESS, *copy]]


async def _start(commands: list[list[str]]) -> list[Process]:
    """Launch the one command, or both with the first one's stdout feeding the second."""
    if len(commands) == 1:
        return [await asyncio.create_subprocess_exec(*commands[0], stdout=PIPE, stderr=PIPE)]
    encode, copy = commands
    read_end, write_end = os.pipe()
    try:
        encoder = await asyncio.create_subprocess_exec(*encode, stdout=write_end, stderr=PIPE)
        try:
            copier = await asyncio.create_subprocess_exec(*copy, stdin=read_end, stdout=PIPE, stderr=PIPE)
        except BaseException:
            # Nobody would ever read or reap the encoder otherwise.
            await stop_process(encoder)
            raise
        return [encoder, copier]
    finally:
        # Ours stay open otherwise, and neither side would ever see the other end.
        os.close(read_end)
        os.close(write_end)


def _names(count: int) -> list[str]:
    """What each process is called in a failure: the one ffmpeg, or the encoder and the copier."""
    return ["ffmpeg_vaapi"] if count == 1 else ["ffmpeg_vaapi encoder", "ffmpeg_vaapi copier"]


async def _finish(proc: Process, name: str) -> str | None:
    """Wait for `proc`; why it failed, or None when it succeeded."""
    assert proc.stderr is not None
    stderr_buf: list[str] = []
    await drain_stderr(proc.stderr, stderr_buf)
    rc = await proc.wait()
    return None if rc == 0 else f"{name} exited {rc}: {' | '.join(stderr_buf[-30:])}"


async def _failures(
    procs: list[Process], duration_seconds: int | None, progress_callback: ProgressCallback
) -> list[str]:
    """Follow the processes until they exit; why each failed one did."""
    progress = procs[-1].stdout
    assert progress is not None
    _, *outcomes = await asyncio.gather(
        consume_progress(progress, duration_seconds, progress_callback),
        *(_finish(proc, name) for proc, name in zip(procs, _names(len(procs)), strict=True)),
    )
    return [outcome for outcome in outcomes if outcome is not None]


async def _run(
    commands: list[list[str]],
    duration_seconds: int | None,
    progress_callback: ProgressCallback,
    stop: asyncio.Event,
) -> None:
    """Run the commands to completion. Raises RuntimeError when any of them failed and `EncodeStopped`
    once `stop` is set; none of them outlives the call."""
    procs = await _start(commands)
    try:
        failures = await run_until_stopped(procs[-1], _failures(procs, duration_seconds, progress_callback), stop)
    finally:
        # `run_until_stopped` ends the last process only; an encoder stuck in the driver outlives its reader.
        for proc in procs[:-1]:
            await stop_process(proc)
    if failures:
        raise RuntimeError("; ".join(failures))


async def _plan(source: SourceInfo, limit: Size, spec: EncoderSpec, device: str, stop: asyncio.Event) -> Picture:
    ten_bit = source.ten_bit and await wait_or_stopped(asyncio.to_thread(supports_ten_bit, spec, device), stop)
    if source.ten_bit and not ten_bit:
        logger.warning("%s on %s has no 10-bit support; encoding in 8-bit", spec.engine_encoder, device)
    return plan_picture(Size(source.width, source.height), limit, spec, ten_bit=ten_bit)


async def transcode_ffmpeg_vaapi(
    *,
    input_path: Path,
    output_path: Path,
    spec: EncoderSpec,
    device: str,
    container: ContainerFormat,
    extra_args: str | None,
    limit: Size,
    duration_seconds: int | None,
    progress_callback: ProgressCallback,
    stop: asyncio.Event,
) -> int:
    """Encode `input_path`, shrunk to fit `limit`, and return the output's size in bytes.

    Raises `RuntimeError` when ffmpeg fails and `EncodeStopped` once `stop` is set, ending ffmpeg first. A
    stop during the ffprobe of the source or the 10-bit trial ends the run as well, without waiting for them.
    """
    source = await wait_or_stopped(asyncio.to_thread(probe_source, input_path), stop)
    picture = await _plan(source, limit, spec, device, stop)
    commands = build_commands(
        input_path=input_path,
        output_path=output_path,
        spec=spec,
        device=device,
        container=container,
        extra_args=extra_args,
        picture=picture,
        audio=source.audio,
    )
    logger.info("ffmpeg_vaapi start encoder=%s device=%s", spec.engine_encoder, device)
    logger.debug("ffmpeg launching: %s", commands)
    await _run(commands, duration_seconds, progress_callback, stop)
    return output_path.stat().st_size
