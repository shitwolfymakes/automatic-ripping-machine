"""Tests for arm_transcode.source_info: reading what an encode needs to know about its source."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from arm_transcode import source_info
from arm_transcode.source_info import AudioTrack, SourceInfo, probe_source
from arm_transcode.tool_run import ToolResult


def _ffprobe_answers(monkeypatch, result: ToolResult) -> list[list[str]]:
    calls: list[list[str]] = []

    def fake_run_tool(argv, timeout):
        calls.append(argv)
        return result

    monkeypatch.setattr(source_info, "run_tool", fake_run_tool)
    return calls


def _streams(*streams: dict) -> ToolResult:
    return ToolResult(0, json.dumps({"streams": list(streams)}), "")


_VIDEO = {"codec_type": "video", "codec_name": "hevc", "width": 3840, "height": 2160, "pix_fmt": "yuv420p10le"}


def test_reads_the_first_video_stream_and_every_audio_track(monkeypatch):
    calls = _ffprobe_answers(
        monkeypatch,
        _streams(
            _VIDEO,
            {"codec_type": "audio", "codec_name": "truehd", "channels": 8},
            {"codec_type": "subtitle", "codec_name": "hdmv_pgs_subtitle"},
            {"codec_type": "audio", "codec_name": "ac3", "channels": 6},
            {"codec_type": "video", "codec_name": "mjpeg", "width": 600, "height": 900, "pix_fmt": "yuvj420p"},
        ),
    )
    assert probe_source(Path("/raw/t.mkv")) == SourceInfo(
        width=3840,
        height=2160,
        ten_bit=True,
        audio=(AudioTrack("truehd", 8), AudioTrack("ac3", 6)),
    )
    assert calls[0][0] == "ffprobe"
    assert calls[0][-1] == "/raw/t.mkv"


@pytest.mark.parametrize(
    ("pix_fmt", "ten_bit"),
    [
        ("yuv420p", False),
        ("nv12", False),
        ("yuvj420p", False),
        ("yuv420p10le", True),
        ("yuv422p10be", True),
        ("yuv420p12le", True),
        ("p010le", True),
        (None, False),
    ],
)
def test_ten_bit_means_more_than_eight_bits_a_sample(monkeypatch, pix_fmt, ten_bit):
    _ffprobe_answers(monkeypatch, _streams({**_VIDEO, "pix_fmt": pix_fmt}))
    assert probe_source(Path("t.mkv")).ten_bit is ten_bit


def test_audio_without_a_name_or_channel_count_is_kept_in_order(monkeypatch):
    """Output track numbers follow this list, so an odd track must not drop out of it."""
    _ffprobe_answers(
        monkeypatch, _streams(_VIDEO, {"codec_type": "audio"}, {"codec_type": "audio", "codec_name": "mlp"})
    )
    assert probe_source(Path("t.mkv")).audio == (AudioTrack("", 2), AudioTrack("mlp", 2))


def test_ffprobe_failure_is_an_error_that_names_the_cause(monkeypatch):
    _ffprobe_answers(monkeypatch, ToolResult(1, "{}", "t.mkv: Invalid data found when processing input\n"))
    with pytest.raises(RuntimeError, match="Invalid data found"):
        probe_source(Path("t.mkv"))


def test_a_source_without_video_is_an_error(monkeypatch):
    _ffprobe_answers(monkeypatch, _streams({"codec_type": "audio", "codec_name": "ac3", "channels": 2}))
    with pytest.raises(RuntimeError, match="no video stream"):
        probe_source(Path("t.mkv"))
