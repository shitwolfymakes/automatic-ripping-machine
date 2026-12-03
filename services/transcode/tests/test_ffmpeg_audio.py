"""Tests for `transcode_audio` against a faked ffmpeg subprocess.

ffmpeg streams `key=value` progress lines on stdout (when launched with
`-progress pipe:1`). `transcode_audio` parses `out_time_us=` and fires
the progress callback with a percent computed against the source
`duration_seconds`. The fake replaces `asyncio.create_subprocess_exec`
so the test can stream a canned progress trace and control exit code +
stderr without depending on a real ffmpeg binary or a real WAV file.

Covers:

  - Happy path FLAC: progress percentages tick monotonically and end at
    100; the final return is the size of the output_path file.
  - Happy path MP3: same as above, distinct preset_ref.
  - Unknown preset_ref: rejected before the subprocess is spawned.
  - Non-zero exit: raises RuntimeError including the stderr tail.
  - duration_seconds=None: progress branch is skipped; the callback is
    never fired but transcode_audio still returns the file size.
  - progress_callback raising: the exception is swallowed at DEBUG; the
    transcode itself isn't disturbed.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import pytest

import arm_transcode.ffmpeg_audio as ffmpeg_audio
from arm_common.schemas import MusicTags
from arm_transcode.ffmpeg_audio import build_audio_command, transcode_audio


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

    async def wait(self) -> int:
        await asyncio.sleep(0)
        self.returncode = self._final_returncode
        return self.returncode

    def kill(self) -> None:
        self.returncode = -9


def _stub_subprocess(
    monkeypatch,
    *,
    stdout_lines: list[str],
    stderr_lines: list[str] | None = None,
    returncode: int = 0,
    captured_args: list[tuple] | None = None,
) -> _FakeProc:
    encoded_out = [(line + "\n").encode() for line in stdout_lines]
    encoded_err = [(line + "\n").encode() for line in (stderr_lines or [])]
    fake = _FakeProc(encoded_out, stderr_lines=encoded_err, returncode=returncode)

    async def fake_create(*a: Any, **_kw: Any) -> _FakeProc:
        if captured_args is not None:
            captured_args.append(a)
        return fake

    monkeypatch.setattr(ffmpeg_audio.asyncio, "create_subprocess_exec", fake_create)
    return fake


def _progress_lines(out_times_us: list[int]) -> list[str]:
    """ffmpeg emits its progress as a multi-line block per snapshot; we
    only key off `out_time_us=`. The rest of the keys are noise that
    transcode_audio skips."""
    out: list[str] = []
    for t in out_times_us:
        out += [
            f"out_time_us={t}",
            "bitrate=128.0kbits/s",
            "progress=continue",
        ]
    out.append("progress=end")
    return out


@pytest.mark.asyncio
async def test_transcode_audio_flac_emits_monotonic_progress_and_returns_size(monkeypatch, tmp_path):
    # 60s source, 3 progress snapshots at 20s / 40s / 60s → 33% / 66% / 100%.
    _stub_subprocess(
        monkeypatch,
        stdout_lines=_progress_lines([20_000_000, 40_000_000, 60_000_000]),
    )
    out_path = tmp_path / "out.flac"
    out_path.write_bytes(b"fLaC" + b"\x00" * 96)  # synthetic 100-byte file

    progress: list[tuple[int, int | None, str | None]] = []

    async def cb(pct: int, tcount: int | None, note: str | None, fps: float | None, avg_fps: float | None) -> None:
        progress.append((pct, tcount, note))

    size = await transcode_audio(
        input_path=tmp_path / "in.wav",
        output_path=out_path,
        preset_ref="flac",
        duration_seconds=60,
        progress_callback=cb,
    )
    assert size == out_path.stat().st_size
    # Percentages tick up; final emission lands at 100.
    pcts = [p[0] for p in progress]
    assert pcts == sorted(pcts)
    assert pcts[-1] == 100
    # All emissions carry the encoding note.
    assert all(p[2] == "encoding" for p in progress)


@pytest.mark.asyncio
@pytest.mark.parametrize(("preset", "expected_fmt"), [("flac", "flac"), ("mp3", "mp3")])
async def test_transcode_audio_passes_explicit_format_flag(monkeypatch, tmp_path, preset, expected_fmt):
    """Regression: the atomic-rename flow writes to `<final>.arm-inprogress`,
    so ffmpeg can't infer the container from the filename. Without `-f
    <fmt>`, ffmpeg exits with "Unable to find a suitable output format"
    before encoding anything and the whole transcode session fails."""
    captured: list[tuple] = []
    _stub_subprocess(monkeypatch, stdout_lines=_progress_lines([10_000_000]), captured_args=captured)
    out_path = tmp_path / f"out.{preset}.arm-inprogress"
    out_path.write_bytes(b"x" * 20)

    async def cb(_p: int, _t: int | None, _n: str | None, _f: float | None, _a: float | None) -> None:
        return None

    await transcode_audio(
        input_path=tmp_path / "in.wav",
        output_path=out_path,
        preset_ref=preset,
        duration_seconds=10,
        progress_callback=cb,
    )
    assert captured, "subprocess fake never invoked"
    cmd = list(captured[0])
    assert "-f" in cmd, f"cmd missing `-f` flag: {cmd}"
    assert cmd[cmd.index("-f") + 1] == expected_fmt


@pytest.mark.asyncio
async def test_transcode_audio_mp3_succeeds(monkeypatch, tmp_path):
    _stub_subprocess(monkeypatch, stdout_lines=_progress_lines([10_000_000, 20_000_000]))
    out_path = tmp_path / "out.mp3"
    out_path.write_bytes(b"\xff\xfb" + b"\x00" * 100)

    async def cb(_p: int, _t: int | None, _n: str | None, _f: float | None, _a: float | None) -> None:
        return None

    size = await transcode_audio(
        input_path=tmp_path / "in.wav",
        output_path=out_path,
        preset_ref="mp3",
        duration_seconds=20,
        progress_callback=cb,
    )
    assert size == out_path.stat().st_size


@pytest.mark.asyncio
async def test_transcode_audio_logs_the_command_line_at_debug(monkeypatch, tmp_path, caplog):
    _stub_subprocess(monkeypatch, stdout_lines=_progress_lines([10_000_000]))
    out_path = tmp_path / "out.mp3"
    out_path.write_bytes(b"\xff\xfb" + b"\x00" * 100)

    async def cb(_p: int, _t: int | None, _n: str | None, _f: float | None, _a: float | None) -> None:
        return None

    with caplog.at_level(logging.DEBUG, logger="arm_transcode.ffmpeg_audio"):
        await transcode_audio(
            input_path=tmp_path / "in.wav",
            output_path=out_path,
            preset_ref="mp3",
            duration_seconds=10,
            progress_callback=cb,
        )

    [record] = [r for r in caplog.records if r.getMessage().startswith("ffmpeg launching")]
    assert record.levelno == logging.DEBUG


@pytest.mark.asyncio
async def test_transcode_audio_unknown_preset_rejects_before_spawn(monkeypatch, tmp_path):
    called = {"n": 0}

    async def must_not_call(*_a: Any, **_kw: Any) -> _FakeProc:
        called["n"] += 1
        return _FakeProc([])

    monkeypatch.setattr(ffmpeg_audio.asyncio, "create_subprocess_exec", must_not_call)

    async def cb(_p: int, _t: int | None, _n: str | None, _f: float | None, _a: float | None) -> None:
        return None

    with pytest.raises(RuntimeError, match="unsupported audio preset_ref"):
        await transcode_audio(
            input_path=tmp_path / "in.wav",
            output_path=tmp_path / "out.opus",
            preset_ref="opus",
            duration_seconds=10,
            progress_callback=cb,
        )
    assert called["n"] == 0


@pytest.mark.asyncio
async def test_transcode_audio_nonzero_exit_raises_with_stderr_tail(monkeypatch, tmp_path):
    _stub_subprocess(
        monkeypatch,
        stdout_lines=_progress_lines([10_000_000]),
        stderr_lines=[
            "[error] something broke at frame 1234",
            "[error] aborting",
        ],
        returncode=1,
    )

    async def cb(_p: int, _t: int | None, _n: str | None, _f: float | None, _a: float | None) -> None:
        return None

    with pytest.raises(RuntimeError) as exc:
        await transcode_audio(
            input_path=tmp_path / "in.wav",
            output_path=tmp_path / "out.flac",
            preset_ref="flac",
            duration_seconds=10,
            progress_callback=cb,
        )
    assert "rc=1" in str(exc.value)
    assert "something broke" in str(exc.value)


@pytest.mark.asyncio
async def test_transcode_audio_duration_none_skips_progress_callback(monkeypatch, tmp_path):
    _stub_subprocess(monkeypatch, stdout_lines=_progress_lines([10_000_000, 20_000_000]))
    out_path = tmp_path / "out.flac"
    out_path.write_bytes(b"x" * 50)

    called = {"n": 0}

    async def cb(_p: int, _t: int | None, _n: str | None, _f: float | None, _a: float | None) -> None:
        called["n"] += 1

    size = await transcode_audio(
        input_path=tmp_path / "in.wav",
        output_path=out_path,
        preset_ref="flac",
        duration_seconds=None,
        progress_callback=cb,
    )
    assert size == 50
    # No progress was emitted because we can't compute a percentage.
    assert called["n"] == 0


@pytest.mark.asyncio
async def test_transcode_audio_progress_callback_exception_does_not_propagate(monkeypatch, tmp_path):
    _stub_subprocess(monkeypatch, stdout_lines=_progress_lines([10_000_000, 20_000_000]))
    out_path = tmp_path / "out.flac"
    out_path.write_bytes(b"x" * 20)

    async def cb(_p: int, _t: int | None, _n: str | None, _f: float | None, _a: float | None) -> None:
        raise ValueError("cb-bug")

    # No raise → cb's exception is swallowed at the call site (logged at debug).
    size = await transcode_audio(
        input_path=tmp_path / "in.wav",
        output_path=out_path,
        preset_ref="flac",
        duration_seconds=10,
        progress_callback=cb,
    )
    assert size == 20


_ARGV_HEAD = ["ffmpeg", "-hide_banner", "-nostats", "-loglevel", "error", "-progress", "pipe:1", "-y", "-i"]


def test_build_audio_command_flac_full_argv(tmp_path):
    cmd = build_audio_command(input_path=tmp_path / "in.wav", output_path=tmp_path / "out.flac", preset_ref="flac")
    assert cmd == [
        *_ARGV_HEAD,
        str(tmp_path / "in.wav"),
        "-c:a",
        "flac",
        "-compression_level",
        "8",
        "-f",
        "flac",
        str(tmp_path / "out.flac"),
    ]


def test_build_audio_command_mp3_full_argv(tmp_path):
    cmd = build_audio_command(input_path=tmp_path / "in.wav", output_path=tmp_path / "out.mp3", preset_ref="mp3")
    assert cmd == [
        *_ARGV_HEAD,
        str(tmp_path / "in.wav"),
        "-c:a",
        "libmp3lame",
        "-q:a",
        "0",
        "-id3v2_version",
        "3",
        "-f",
        "mp3",
        str(tmp_path / "out.mp3"),
    ]


_FULL_TAGS = MusicTags(
    artist="Sigur Rós",
    album_artist="Sigur Rós",
    album='Ágætis byrjun / "Live"',
    title="Svefn-g-englar",
    year=1999,
    genre=["Post-Rock", "Ambient"],
    disc_number=1,
    track_number=4,
    track_total=10,
    musicbrainz_release_id="mb-rel-1",
)


def _metadata_pairs(cmd: list[str]) -> list[str]:
    return [cmd[i + 1] for i, arg in enumerate(cmd) if arg == "-metadata"]


def test_build_audio_command_flac_writes_vorbis_comments(tmp_path):
    out = tmp_path / "out.flac"
    cmd = build_audio_command(input_path=tmp_path / "in.wav", output_path=out, preset_ref="flac", tags=_FULL_TAGS)

    assert _metadata_pairs(cmd) == [
        "ARTIST=Sigur Rós",
        "ALBUMARTIST=Sigur Rós",
        'ALBUM=Ágætis byrjun / "Live"',
        "TITLE=Svefn-g-englar",
        "TRACKNUMBER=4",
        "TRACKTOTAL=10",
        "DISCNUMBER=1",
        "DATE=1999",
        "GENRE=Post-Rock; Ambient",
        "MUSICBRAINZ_ALBUMID=mb-rel-1",
    ]
    # Each pair is its own argv item, and the output path stays last.
    assert cmd[-1] == str(out)
    assert cmd.index("-metadata") > cmd.index("-f")


def test_build_audio_command_mp3_writes_id3v2_3_frames(tmp_path):
    out = tmp_path / "out.mp3"
    cmd = build_audio_command(input_path=tmp_path / "in.wav", output_path=out, preset_ref="mp3", tags=_FULL_TAGS)

    assert _metadata_pairs(cmd) == [
        "artist=Sigur Rós",
        "album_artist=Sigur Rós",
        'album=Ágætis byrjun / "Live"',
        "title=Svefn-g-englar",
        "track=4/10",
        "disc=1",
        "date=1999",
        "genre=Post-Rock; Ambient",
        "MusicBrainz Album Id=mb-rel-1",
    ]
    assert cmd[-1] == str(out)


def test_build_audio_command_mp3_track_without_total(tmp_path):
    cmd = build_audio_command(
        input_path=tmp_path / "in.wav", output_path=tmp_path / "o", preset_ref="mp3", tags=MusicTags(track_number=7)
    )
    assert _metadata_pairs(cmd) == ["track=7"]


def test_build_audio_command_flac_omits_unknown_fields(tmp_path):
    cmd = build_audio_command(
        input_path=tmp_path / "in.wav",
        output_path=tmp_path / "o",
        preset_ref="flac",
        tags=MusicTags(album="Homogenic", track_total=10),
    )
    assert _metadata_pairs(cmd) == ["ALBUM=Homogenic", "TRACKTOTAL=10"]


@pytest.mark.parametrize(
    ("preset", "pair"), [("flac", "ALBUMARTIST=Various Artists"), ("mp3", "album_artist=Various Artists")]
)
def test_build_audio_command_album_artist_comes_from_its_own_field(tmp_path, preset, pair):
    # ARTIST and ALBUMARTIST are separate tags: switching one off leaves the other.
    cmd = build_audio_command(
        input_path=tmp_path / "in.wav",
        output_path=tmp_path / "o",
        preset_ref=preset,
        tags=MusicTags(album_artist="Various Artists"),
    )
    assert _metadata_pairs(cmd) == [pair]


def test_build_audio_command_empty_tags_add_nothing(tmp_path):
    bare = build_audio_command(input_path=tmp_path / "in.wav", output_path=tmp_path / "o", preset_ref="flac")
    empty = build_audio_command(
        input_path=tmp_path / "in.wav", output_path=tmp_path / "o", preset_ref="flac", tags=MusicTags()
    )
    assert empty == bare


_COVER_ARGS = [
    "-map",
    "0:a",
    "-map",
    "1:v",
    "-c:v",
    "copy",
    "-disposition:v",
    "attached_pic",
    "-metadata:s:v",
    "title=Album cover",
    "-metadata:s:v",
    "comment=Cover (front)",
]


@pytest.mark.parametrize("preset", ["flac", "mp3"])
def test_build_audio_command_embeds_the_cover_as_a_front_cover_picture(tmp_path, preset):
    wav, cover, out = tmp_path / "in.wav", tmp_path / "cover.jpg", tmp_path / "out"
    cmd = build_audio_command(
        input_path=wav, output_path=out, preset_ref=preset, tags=MusicTags(title="Airbag"), cover_path=cover
    )

    # The cover is the second input, copied untouched as the attached picture.
    assert cmd[cmd.index("-i") : cmd.index("-i") + 4] == ["-i", str(wav), "-i", str(cover)]
    start = cmd.index("-map")
    assert cmd[start : start + len(_COVER_ARGS)] == _COVER_ARGS
    assert cmd[-1] == str(out)
    assert len(_metadata_pairs(cmd)) == 1


def test_build_audio_command_without_a_cover_reads_one_input(tmp_path):
    cmd = build_audio_command(input_path=tmp_path / "in.wav", output_path=tmp_path / "o", preset_ref="flac")
    assert cmd.count("-i") == 1
    assert "-map" not in cmd


@pytest.mark.asyncio
async def test_transcode_audio_passes_the_cover_to_ffmpeg(monkeypatch, tmp_path):
    captured: list[tuple] = []
    _stub_subprocess(monkeypatch, stdout_lines=_progress_lines([10_000_000]), captured_args=captured)
    out_path = tmp_path / "out.flac"
    out_path.write_bytes(b"x")

    async def cb(_p: int, _t: int | None, _n: str | None, _f: float | None, _a: float | None) -> None:
        return None

    await transcode_audio(
        input_path=tmp_path / "in.wav",
        output_path=out_path,
        preset_ref="flac",
        duration_seconds=10,
        progress_callback=cb,
        cover_path=tmp_path / "cover.png",
    )
    assert str(tmp_path / "cover.png") in list(captured[0])


@pytest.mark.asyncio
async def test_transcode_audio_passes_tags_to_ffmpeg(monkeypatch, tmp_path):
    captured: list[tuple] = []
    _stub_subprocess(monkeypatch, stdout_lines=_progress_lines([10_000_000]), captured_args=captured)
    out_path = tmp_path / "out.flac"
    out_path.write_bytes(b"x")

    async def cb(_p: int, _t: int | None, _n: str | None, _f: float | None, _a: float | None) -> None:
        return None

    await transcode_audio(
        input_path=tmp_path / "in.wav",
        output_path=out_path,
        preset_ref="flac",
        duration_seconds=10,
        progress_callback=cb,
        tags=MusicTags(title="Hunter"),
    )
    assert _metadata_pairs(list(captured[0])) == ["TITLE=Hunter"]


def test_build_audio_command_preset_is_case_insensitive(tmp_path):
    upper = build_audio_command(input_path=tmp_path / "in.wav", output_path=tmp_path / "o", preset_ref="FLAC")
    lower = build_audio_command(input_path=tmp_path / "in.wav", output_path=tmp_path / "o", preset_ref="flac")
    assert upper == lower


def test_build_audio_command_unknown_preset_raises(tmp_path):
    with pytest.raises(RuntimeError, match="unsupported audio preset_ref='opus'"):
        build_audio_command(input_path=tmp_path / "in.wav", output_path=tmp_path / "o", preset_ref="opus")


@pytest.mark.parametrize(("preset", "key"), [("flac", "GENRE"), ("mp3", "genre")])
def test_build_audio_command_writes_one_genre_as_is(tmp_path, preset, key):
    cmd = build_audio_command(
        input_path=tmp_path / "in.wav", output_path=tmp_path / "o", preset_ref=preset, tags=MusicTags(genre=["Dub"])
    )
    assert _metadata_pairs(cmd) == [f"{key}=Dub"]


@pytest.mark.parametrize("preset", ["flac", "mp3"])
def test_build_audio_command_writes_no_genre_for_an_empty_list(tmp_path, preset):
    cmd = build_audio_command(
        input_path=tmp_path / "in.wav", output_path=tmp_path / "o", preset_ref=preset, tags=MusicTags(genre=[])
    )
    assert _metadata_pairs(cmd) == []
