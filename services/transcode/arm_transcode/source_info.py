"""What an ffmpeg encode needs to know about its source: picture size, bit depth and audio tracks."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from arm_transcode.tool_run import run_tool

PROBE_TIMEOUT_S = 120.0

# The sample size ffmpeg puts at the end of a pixel format name: yuv420p10le, p010le.
_HIGH_BIT_DEPTH_RE = re.compile(r"(?:10|12|14|16)(?:le|be)$")


@dataclass(frozen=True)
class AudioTrack:
    codec: str
    channels: int


@dataclass(frozen=True)
class SourceInfo:
    width: int
    height: int
    ten_bit: bool
    """More than 8 bits a sample, so 12-bit video counts too."""
    audio: tuple[AudioTrack, ...]


def _read_streams(path: Path) -> list[dict[str, Any]]:
    """ffprobe's stream list for `path`; raises RuntimeError when it cannot read the file."""
    argv = ["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(path)]
    result = run_tool(argv, PROBE_TIMEOUT_S)
    if result.returncode != 0:
        raise RuntimeError(f"could not read the source with ffprobe: {result.stderr.strip()}")
    streams: list[dict[str, Any]] = json.loads(result.stdout).get("streams", [])
    return streams


def _of_type(streams: list[dict[str, Any]], codec_type: str) -> list[dict[str, Any]]:
    return [stream for stream in streams if stream.get("codec_type") == codec_type]


def _audio_track(stream: dict[str, Any]) -> AudioTrack:
    return AudioTrack(codec=stream.get("codec_name", ""), channels=stream.get("channels") or 2)


def probe_source(path: Path) -> SourceInfo:
    """Describe the first video stream and every audio track, in file order."""
    streams = _read_streams(path)
    video = next(iter(_of_type(streams, "video")), None)
    if video is None:
        raise RuntimeError(f"{path.name} has no video stream")
    return SourceInfo(
        width=video["width"],
        height=video["height"],
        ten_bit=_HIGH_BIT_DEPTH_RE.search(video.get("pix_fmt") or "") is not None,
        audio=tuple(_audio_track(stream) for stream in _of_type(streams, "audio")),
    )
