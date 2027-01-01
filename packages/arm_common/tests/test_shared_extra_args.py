"""Which extra arguments of a shared profile could reach other files."""

import pytest

from arm_common.shared_extra_args import encoder_options_reach_files, reaches_files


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
        "-x dump-yuv=x.yuv",
        "--encopts=ref=4:stats=x.log:pass=1",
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
    [
        "-i other.mkv",
        "-y /media/a.mkv",
        "-vf movie=/etc/a",
        "-passlogfile p",
        "-attach a",
        "-an out.mkv",
        "-report",
        # A flag this list does not know takes no value, so the word after it is another output.
        "-copyts tcp:example.org:9000 -f matroska -c copy",
        "-bitexact x.mkv",
        "-- x.mkv",
        "-stats_enc_post x",
        "-fpre x",
        "-qp 22 out.mkv",
        "out.mkv",
    ],
)
def test_ffmpeg_arguments_that_reach_files(text: str) -> None:
    assert reaches_files(text, "ffmpeg_vaapi")


@pytest.mark.parametrize(
    "text", ["", "-qp 22 -r 24000/1001", "-compression_level 1 -b:v 8M", "-bf -1", "-an -preset slow -hide_banner"]
)
def test_ffmpeg_arguments_that_do_not(text: str) -> None:
    assert not reaches_files(text, "ffmpeg_vaapi")


@pytest.mark.parametrize(
    "text",
    [
        "csv=/media/a.csv",
        "dump-yuv=x.yuv",
        "dump_yuv=x.yuv",
        "ref=4:STATS=x.log",
        "qpfile=q.txt",
        "keyint=24:analysis-save=a.dat",
        "aom-film-grain=grain.tbl",
    ],
)
def test_encoder_options_that_reach_files(text: str) -> None:
    assert encoder_options_reach_files(text)


@pytest.mark.parametrize(
    "text", ["", "ref=4:bframes=3", "rc-lookahead=20", "fps=24000/1001", "csv-log-level=2", "film-grain=8"]
)
def test_encoder_options_that_do_not(text: str) -> None:
    assert not encoder_options_reach_files(text)
