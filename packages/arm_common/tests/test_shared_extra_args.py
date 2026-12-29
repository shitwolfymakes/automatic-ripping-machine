"""Which extra arguments of a shared profile could reach other files."""

import pytest

from arm_common.shared_extra_args import reaches_files


@pytest.mark.parametrize(
    "text",
    [
        "-o out.mkv",
        "-oout.mkv",
        "-vo out.mkv",
        "-gOo out.mkv",
        "--output=x.mkv",
        "--outp x.mkv",
        "-i other.mkv",
        "--inp other.mkv",
        "-Z Fast",
        "--preset Fast",
        "--preset-import-file mine.json",
        "--preset-export-file mine",
        "--queue-import-file q.json",
        "--srt-file a.srt",
        "--ssa-file a.ssa",
        "--encopts stats=/media/a.log",
        "-x csv=../a.csv",
    ],
)
def test_handbrake_arguments_that_reach_files(text: str) -> None:
    assert reaches_files(text, "handbrake")


@pytest.mark.parametrize(
    "text",
    [
        "",
        "--optimize -O",
        "--encoder-preset slow --encopts rc-lookahead=20",
        "-5bob -q 20 -e x264 -Eopus",
        "--subtitle-burned=1 --no-decomb",
        "--ipod-atom",
    ],
)
def test_handbrake_arguments_that_do_not(text: str) -> None:
    assert not reaches_files(text, "handbrake")


@pytest.mark.parametrize(
    "text",
    ["-i other.mkv", "-y /media/a.mkv", "-vf movie=/etc/a", "-passlogfile p", "-attach a", "-an out.mkv", "-report"],
)
def test_ffmpeg_arguments_that_reach_files(text: str) -> None:
    assert reaches_files(text, "ffmpeg_vaapi")


@pytest.mark.parametrize("text", ["-qp 22 -r 24000/1001", "-compression_level 1 -b:v 8M", "-bf -1"])
def test_ffmpeg_arguments_that_do_not(text: str) -> None:
    assert not reaches_files(text, "ffmpeg_vaapi")
