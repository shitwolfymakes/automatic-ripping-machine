"""Unit tests for arm_transcode.main helpers."""

from __future__ import annotations

import asyncio
import functools
import json
import logging
from pathlib import Path

import pytest

from arm_common import ContainerFormat, MediaType, TranscodeTool
from arm_common.handbrake_schema.family_bases import STOCK_GPU_BASES
from arm_common.handbrake_schema.loader import load_schema
from arm_common.handbrake_schema.types import HandbrakeSchema
from arm_common.schemas import MusicTags, TranscodePresetView
from arm_common.schemas.handbrake import HandbrakeSettings
from arm_common.transcode_behaviours import ResolvedBehaviours
from arm_transcode import handbrake_preset_file
from arm_transcode.heartbeat import ProgressState
from arm_transcode.main import _MAX_ERROR_CHARS, _clip_error
from arm_transcode.stop import EncodeStopped, StopRequest


def test_clip_error_passes_short_messages_through() -> None:
    msg = "HandBrakeCLI exited rc=3\nstderr tail:\nDriver does not support nvenc"
    assert _clip_error(msg) == msg


def test_clip_error_keeps_the_tail_not_the_head() -> None:
    # The decisive encoder error is the LAST line; the historical str(exc)[:500]
    # kept the head and dropped exactly this line. Verify we keep the tail.
    head = "x" * (_MAX_ERROR_CHARS * 2)
    msg = head + "\nDriver does not support the required nvenc API version"
    clipped = _clip_error(msg)
    assert len(clipped) <= _MAX_ERROR_CHARS + len("…(truncated)…\n")
    assert clipped.startswith("…(truncated)…\n")
    assert "Driver does not support the required nvenc API version" in clipped


def test_clip_error_at_exact_boundary_is_unchanged() -> None:
    msg = "y" * _MAX_ERROR_CHARS
    assert _clip_error(msg) == msg


def test_probe_device_mode_prints_json(monkeypatch, capsys) -> None:
    import json

    import arm_transcode.main as m

    monkeypatch.setattr(m.sys, "argv", ["arm_transcode", "--probe-device"])
    monkeypatch.setenv("ARM_GPU_VENDOR", "qsv")
    monkeypatch.setenv("ARM_GPU_DEVICE", "/dev/dri/renderD129")
    monkeypatch.setattr(m, "probe_device", lambda v, d: {"verified": ["h265"], "errors": {}})
    rc = m.main()
    assert rc == 0
    out = capsys.readouterr().out.strip()
    assert json.loads(out) == {"verified": ["h265"], "errors": {}}
    assert "\n" not in out  # exactly one JSON line


def test_probe_device_mode_requires_env(monkeypatch, capsys) -> None:
    import arm_transcode.main as m

    monkeypatch.setattr(m.sys, "argv", ["arm_transcode", "--probe-device"])
    monkeypatch.delenv("ARM_GPU_VENDOR", raising=False)
    monkeypatch.delenv("ARM_GPU_DEVICE", raising=False)
    rc = m.main()
    assert rc == 2
    assert capsys.readouterr().err.strip()


def test_probe_device_mode_reports_setup_error(monkeypatch, capsys) -> None:
    import arm_transcode.main as m

    monkeypatch.setattr(m.sys, "argv", ["arm_transcode", "--probe-device"])
    monkeypatch.setenv("ARM_GPU_VENDOR", "qsv")
    monkeypatch.setenv("ARM_GPU_DEVICE", "/dev/dri/renderD129")

    def boom(vendor, device):
        raise m.ProbeSetupError("could not generate the test clip: clip failed")

    monkeypatch.setattr(m, "probe_device", boom)
    rc = m.main()
    assert rc == 3
    assert "could not generate the test clip" in capsys.readouterr().err


def test_probe_device_mode_rejects_unknown_vendor(monkeypatch, capsys) -> None:
    import arm_transcode.main as m

    monkeypatch.setattr(m.sys, "argv", ["arm_transcode", "--probe-device"])
    monkeypatch.setenv("ARM_GPU_VENDOR", "not-a-real-vendor")
    monkeypatch.setenv("ARM_GPU_DEVICE", "/dev/dri/renderD129")

    def must_not_call(vendor, device):
        raise AssertionError("probe_device should not run for an unknown vendor")

    monkeypatch.setattr(m, "probe_device", must_not_call)
    rc = m.main()
    assert rc == 2
    err = capsys.readouterr().err
    assert "not-a-real-vendor" in err
    assert "qsv" in err  # names a valid vendor


def test_probe_encoders_mode_is_deprecated_and_empty(monkeypatch, capsys) -> None:
    import json

    import arm_transcode.main as m

    monkeypatch.setattr(m.sys, "argv", ["arm_transcode", "--probe-encoders"])
    rc = m.main()
    assert rc == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out.strip()) == {}
    assert "deprecated" in captured.err.lower()
    assert "--probe-device" in captured.err


def _handbrake_preset(*, preset_ref: str | None, extra_args: str | None = None) -> TranscodePresetView:
    return TranscodePresetView(
        id="p1",
        name="AMD HEVC",
        media_type=MediaType.MOVIE,
        is_builtin=True,
        tool=TranscodeTool.HANDBRAKE,
        preset_ref=preset_ref,
        handbrake_settings=None,
        family_bases=None,
        behaviours=None,
        imported=False,
        container=ContainerFormat.MKV,
        encoder="vaapi_h265",
        extra_args=extra_args,
        created_by_user_id=None,
        created_at=None,
        updated_at=None,
    )


@pytest.mark.asyncio
async def test_run_encoder_ffmpeg_vaapi_routes_without_preset_ref(monkeypatch, tmp_path) -> None:
    """A HandBrake-tool preset with a vaapi encoder and no preset_ref routes
    to transcode_ffmpeg_vaapi instead of raising the "requires a preset_ref"
    guard meant for HandBrake/ABCDE."""
    import arm_transcode.main as m

    monkeypatch.setenv("ARM_TRANSCODE_ENCODER", "vaapi_h265")
    monkeypatch.setenv("ARM_GPU_DEVICE", "/dev/dri/renderD128")

    called: dict = {}

    async def fake_transcode_ffmpeg_vaapi(**kwargs):
        called.update(kwargs)
        kwargs["output_path"].write_bytes(b"z" * 99)
        return 99

    monkeypatch.setattr(m, "transcode_ffmpeg_vaapi", fake_transcode_ffmpeg_vaapi)

    preset = _handbrake_preset(preset_ref=None)
    state = ProgressState()
    size = await m._run_encoder(
        tool=TranscodeTool.HANDBRAKE,
        preset=preset,
        raw_input=tmp_path / "in.mkv",
        final_output=tmp_path / "out.mkv",
        duration_seconds=100,
        state=state,
        stop=asyncio.Event(),
    )
    assert size == 99
    assert state.pct == 100
    assert called["device"] == "/dev/dri/renderD128"
    assert called["container"] == ContainerFormat.MKV
    assert called["spec"].id == "vaapi_h265"


@pytest.mark.asyncio
async def test_run_encoder_ffmpeg_vaapi_gets_the_presets_maximum_size(monkeypatch, tmp_path) -> None:
    import arm_transcode.main as m

    monkeypatch.setenv("ARM_TRANSCODE_ENCODER", "vaapi_h265")
    monkeypatch.setenv("ARM_GPU_DEVICE", "/dev/dri/renderD128")
    called: dict = {}

    async def fake_transcode_ffmpeg_vaapi(**kwargs):
        called.update(kwargs)
        kwargs["output_path"].write_bytes(b"z")
        return 1

    monkeypatch.setattr(m, "transcode_ffmpeg_vaapi", fake_transcode_ffmpeg_vaapi)
    monkeypatch.setattr(m, "picture_limit", lambda preset: (preset.preset_ref, "limit"))
    await _call_run_encoder(
        tmp_path, tool=TranscodeTool.HANDBRAKE, preset=_handbrake_preset(preset_ref="H.265 MKV 1080p30")
    )
    assert called["limit"] == ("H.265 MKV 1080p30", "limit")


@pytest.mark.asyncio
async def test_run_encoder_progress_callback_records_frame_rates(monkeypatch, tmp_path) -> None:
    """Every field the engine reports lands on the ProgressState the heartbeat
    pump reads, the frame rates included."""
    import arm_transcode.main as m

    monkeypatch.setenv("ARM_TRANSCODE_ENCODER", "vaapi_h265")
    monkeypatch.setenv("ARM_GPU_DEVICE", "/dev/dri/renderD128")

    async def fake_transcode_ffmpeg_vaapi(**kwargs):
        await kwargs["progress_callback"](42, 600, "1/2", 45.67, 23.45)
        kwargs["output_path"].write_bytes(b"z")
        return 1

    monkeypatch.setattr(m, "transcode_ffmpeg_vaapi", fake_transcode_ffmpeg_vaapi)
    state = ProgressState()
    await m._run_encoder(
        tool=TranscodeTool.HANDBRAKE,
        preset=_handbrake_preset(preset_ref=None),
        raw_input=tmp_path / "in.mkv",
        final_output=tmp_path / "out.mkv",
        duration_seconds=100,
        state=state,
        stop=asyncio.Event(),
    )
    assert (state.eta_seconds, state.current_pass, state.fps, state.avg_fps) == (600, "1/2", 45.67, 23.45)
    assert state.pct == 100


@pytest.mark.asyncio
async def test_run_encoder_ffmpeg_vaapi_requires_gpu_device(monkeypatch, tmp_path) -> None:
    import arm_transcode.main as m

    monkeypatch.setenv("ARM_TRANSCODE_ENCODER", "vaapi_h265")
    monkeypatch.delenv("ARM_GPU_DEVICE", raising=False)

    async def must_not_call(**_kwargs):
        raise AssertionError("transcode_ffmpeg_vaapi should not be invoked without ARM_GPU_DEVICE")

    monkeypatch.setattr(m, "transcode_ffmpeg_vaapi", must_not_call)

    preset = _handbrake_preset(preset_ref=None)
    state = ProgressState()
    with pytest.raises(RuntimeError, match="ffmpeg_vaapi encoder requires ARM_GPU_DEVICE"):
        await m._run_encoder(
            tool=TranscodeTool.HANDBRAKE,
            preset=preset,
            raw_input=tmp_path / "in.mkv",
            final_output=tmp_path / "out.mkv",
            duration_seconds=100,
            state=state,
            stop=asyncio.Event(),
        )


FIXTURE = Path(__file__).parents[3] / "packages/arm_common/tests/fixtures/handbrake-schema-1.11.1.json"


@functools.cache
def _schema() -> HandbrakeSchema:
    return load_schema(json.loads(FIXTURE.read_text()))


@pytest.fixture
def baked(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(handbrake_preset_file, "load_baked_schema", _schema)


def _clear_encoder_env(monkeypatch) -> None:
    for name in ("ARM_TRANSCODE_ENCODER", "ARM_GPU_VENDOR", "ARM_GPU_CODEC"):
        monkeypatch.delenv(name, raising=False)


def _audio_preset(*, preset_ref: str | None) -> TranscodePresetView:
    return _handbrake_preset(preset_ref=preset_ref).model_copy(
        update={"tool": TranscodeTool.ABCDE, "container": ContainerFormat.FLAC}
    )


async def _call_run_encoder(tmp_path, *, tool, preset, state=None, stop=None, duration_seconds=100, behaviours=None):
    import arm_transcode.main as m

    return await m._run_encoder(
        tool=tool,
        preset=preset,
        raw_input=tmp_path / "in.mkv",
        final_output=tmp_path / "out.mkv",
        duration_seconds=duration_seconds,
        state=state if state is not None else ProgressState(),
        stop=stop if stop is not None else asyncio.Event(),
        behaviours=behaviours,
    )


@pytest.mark.asyncio
async def test_run_encoder_handbrake_gpu_spec_runs_the_family_base(monkeypatch, tmp_path, baked) -> None:
    import arm_transcode.main as m

    monkeypatch.setenv("ARM_TRANSCODE_ENCODER", "nvenc_h265")
    called: dict = {}

    async def fake_transcode_handbrake(**kwargs):
        called.update(kwargs)
        kwargs["output_path"].write_bytes(b"h" * 7)
        return 7

    monkeypatch.setattr(m, "transcode_handbrake", fake_transcode_handbrake)
    state = ProgressState()
    preset = _handbrake_preset(preset_ref="H.265 MKV 1080p30", extra_args="--foo").model_copy(
        update={"family_bases": STOCK_GPU_BASES["H.265 MKV 1080p30"]}
    )
    behaviours = ResolvedBehaviours(deinterlace=True, hw_decode=True)
    size = await _call_run_encoder(
        tmp_path, tool=TranscodeTool.HANDBRAKE, preset=preset, state=state, behaviours=behaviours
    )
    assert size == 7
    assert state.pct == 100
    assert called["input_path"] == tmp_path / "in.mkv"
    assert called["output_path"] == tmp_path / "out.mkv.arm-inprogress"
    assert called["preset_file"].name == "arm-preset.json"
    assert called["extra_args"] == "--foo"
    assert called["encoder_args"] == []
    assert called["behaviours"] == behaviours
    assert called["family"] == "nvenc_h265"
    assert (tmp_path / "out.mkv").read_bytes() == b"h" * 7
    assert not (tmp_path / "out.mkv.arm-inprogress").exists()


@pytest.mark.asyncio
async def test_run_encoder_handbrake_without_encoder_spec_uses_the_bases_family(monkeypatch, tmp_path, baked) -> None:
    import arm_transcode.main as m

    _clear_encoder_env(monkeypatch)
    called: dict = {}

    async def fake_transcode_handbrake(**kwargs):
        called.update(kwargs)
        kwargs["output_path"].write_bytes(b"h")
        return 1

    monkeypatch.setattr(m, "transcode_handbrake", fake_transcode_handbrake)
    await _call_run_encoder(tmp_path, tool=TranscodeTool.HANDBRAKE, preset=_handbrake_preset(preset_ref="Fast 1080p30"))
    assert called["preset_ref"] == "Fast 1080p30"
    assert called["encoder_args"] == ["--format", "av_mkv"]
    assert called["family"] == "x264"
    assert called["behaviours"] is None


@pytest.mark.asyncio
async def test_run_encoder_handbrake_without_baked_schema_fails(monkeypatch, tmp_path) -> None:
    import arm_transcode.main as m

    _clear_encoder_env(monkeypatch)
    monkeypatch.setattr(handbrake_preset_file, "load_baked_schema", lambda: None)

    async def must_not_call(**_kwargs):
        raise AssertionError("HandBrake must not launch without the baked schema")

    monkeypatch.setattr(m, "transcode_handbrake", must_not_call)
    with pytest.raises(RuntimeError, match="no HandBrake schema"):
        await _call_run_encoder(
            tmp_path, tool=TranscodeTool.HANDBRAKE, preset=_handbrake_preset(preset_ref="Fast 1080p30")
        )


@pytest.mark.asyncio
async def test_run_encoder_behaviours_do_not_reach_the_audio_engine(monkeypatch, tmp_path) -> None:
    import arm_transcode.main as m

    _clear_encoder_env(monkeypatch)
    called: dict = {}

    async def fake_transcode_audio(**kwargs):
        called.update(kwargs)
        kwargs["output_path"].write_bytes(b"a")
        return 1

    monkeypatch.setattr(m, "transcode_audio", fake_transcode_audio)
    await _call_run_encoder(
        tmp_path,
        tool=TranscodeTool.ABCDE,
        preset=_audio_preset(preset_ref="mp3"),
        behaviours=ResolvedBehaviours(deinterlace=True, hw_decode=True),
    )
    assert "behaviours" not in called


@pytest.mark.asyncio
async def test_run_encoder_handbrake_requires_preset_ref(monkeypatch, tmp_path) -> None:
    _clear_encoder_env(monkeypatch)
    with pytest.raises(RuntimeError, match="transcode tool=handbrake requires a preset_ref"):
        await _call_run_encoder(tmp_path, tool=TranscodeTool.HANDBRAKE, preset=_handbrake_preset(preset_ref=None))


@pytest.mark.asyncio
async def test_run_encoder_handbrake_with_empty_settings_still_requires_preset_ref(monkeypatch, tmp_path) -> None:
    _clear_encoder_env(monkeypatch)
    preset = _handbrake_preset(preset_ref=None).model_copy(update={"handbrake_settings": HandbrakeSettings()})
    with pytest.raises(RuntimeError, match="transcode tool=handbrake requires a preset_ref"):
        await _call_run_encoder(tmp_path, tool=TranscodeTool.HANDBRAKE, preset=preset)


@pytest.mark.asyncio
async def test_run_encoder_abcde_with_settings_still_requires_preset_ref(monkeypatch, tmp_path) -> None:
    _clear_encoder_env(monkeypatch)
    settings = HandbrakeSettings(common={"PictureWidth": 1280})
    preset = _audio_preset(preset_ref=None).model_copy(update={"handbrake_settings": settings})
    with pytest.raises(RuntimeError, match="transcode tool=abcde requires a preset_ref"):
        await _call_run_encoder(tmp_path, tool=TranscodeTool.ABCDE, preset=preset)


@pytest.mark.asyncio
async def test_run_encoder_abcde_requires_a_preset(monkeypatch, tmp_path) -> None:
    _clear_encoder_env(monkeypatch)
    with pytest.raises(RuntimeError, match="transcode tool=abcde requires a preset_ref"):
        await _call_run_encoder(tmp_path, tool=TranscodeTool.ABCDE, preset=None)


@pytest.mark.asyncio
async def test_run_encoder_abcde_encodes_audio_with_preset_ref(monkeypatch, tmp_path) -> None:
    import arm_transcode.main as m

    _clear_encoder_env(monkeypatch)
    called: dict = {}

    async def fake_transcode_audio(**kwargs):
        called.update(kwargs)
        kwargs["output_path"].write_bytes(b"a" * 5)
        return 5

    monkeypatch.setattr(m, "transcode_audio", fake_transcode_audio)
    state = ProgressState()
    size = await _call_run_encoder(
        tmp_path,
        tool=TranscodeTool.ABCDE,
        preset=_audio_preset(preset_ref="mp3"),
        state=state,
        duration_seconds=321,
    )
    assert size == 5
    assert state.pct == 100
    assert called["input_path"] == tmp_path / "in.mkv"
    assert called["output_path"] == tmp_path / "out.mkv.arm-inprogress"
    assert called["preset_ref"] == "mp3"
    assert called["duration_seconds"] == 321
    assert called["tags"] is None
    assert called["cover_path"] is None
    assert (tmp_path / "out.mkv").read_bytes() == b"a" * 5


@pytest.mark.asyncio
async def test_run_encoder_abcde_passes_music_tags(monkeypatch, tmp_path) -> None:
    import arm_transcode.main as m

    _clear_encoder_env(monkeypatch)
    called: dict = {}

    async def fake_transcode_audio(**kwargs):
        called.update(kwargs)
        kwargs["output_path"].write_bytes(b"a")
        return 1

    monkeypatch.setattr(m, "transcode_audio", fake_transcode_audio)
    tags = MusicTags(title="Airbag", track_number=1)
    await m._run_encoder(
        tool=TranscodeTool.ABCDE,
        preset=_audio_preset(preset_ref="flac"),
        raw_input=tmp_path / "in.wav",
        final_output=tmp_path / "out.flac",
        duration_seconds=10,
        state=ProgressState(),
        stop=asyncio.Event(),
        music_tags=tags,
        cover_path=tmp_path / "cover.jpg",
    )
    assert called["tags"] is tags
    assert called["cover_path"] == tmp_path / "cover.jpg"


@pytest.mark.asyncio
async def test_run_encoder_abcde_retries_without_a_cover_ffmpeg_rejects(monkeypatch, tmp_path) -> None:
    """A cover ffmpeg cannot embed costs the file its picture, not the encode."""
    import arm_transcode.main as m

    _clear_encoder_env(monkeypatch)
    covers: list = []

    async def fake_transcode_audio(**kwargs):
        covers.append(kwargs["cover_path"])
        if kwargs["cover_path"] is not None:
            raise RuntimeError("ffmpeg exited rc=234")
        kwargs["output_path"].write_bytes(b"a" * 3)
        return 3

    monkeypatch.setattr(m, "transcode_audio", fake_transcode_audio)
    tags = MusicTags(title="Airbag", track_number=1)
    size = await m._run_encoder(
        tool=TranscodeTool.ABCDE,
        preset=_audio_preset(preset_ref="flac"),
        raw_input=tmp_path / "in.wav",
        final_output=tmp_path / "out.flac",
        duration_seconds=10,
        state=ProgressState(),
        stop=asyncio.Event(),
        music_tags=tags,
        cover_path=tmp_path / "cover.jpg",
    )
    assert size == 3
    assert covers == [tmp_path / "cover.jpg", None]
    assert (tmp_path / "out.flac").read_bytes() == b"a" * 3


@pytest.mark.asyncio
async def test_run_encoder_abcde_failure_without_a_cover_is_not_retried(monkeypatch, tmp_path) -> None:
    import arm_transcode.main as m

    _clear_encoder_env(monkeypatch)
    calls: list = []

    async def fake_transcode_audio(**kwargs):
        calls.append(kwargs["cover_path"])
        raise RuntimeError("ffmpeg exited rc=1")

    monkeypatch.setattr(m, "transcode_audio", fake_transcode_audio)
    with pytest.raises(RuntimeError, match="rc=1"):
        await _call_run_encoder(tmp_path, tool=TranscodeTool.ABCDE, preset=_audio_preset(preset_ref="mp3"))
    assert calls == [None]


@pytest.mark.asyncio
async def test_run_encoder_abcde_empty_preset_ref_falls_back_to_container(monkeypatch, tmp_path) -> None:
    import arm_transcode.main as m

    _clear_encoder_env(monkeypatch)
    called: dict = {}

    async def fake_transcode_audio(**kwargs):
        called.update(kwargs)
        kwargs["output_path"].write_bytes(b"a")
        return 1

    monkeypatch.setattr(m, "transcode_audio", fake_transcode_audio)
    await _call_run_encoder(tmp_path, tool=TranscodeTool.ABCDE, preset=_audio_preset(preset_ref=""))
    assert called["preset_ref"] == "flac"


@pytest.mark.asyncio
async def test_run_encoder_abcde_ignores_vaapi_encoder(monkeypatch, tmp_path) -> None:
    import arm_transcode.main as m

    monkeypatch.setenv("ARM_TRANSCODE_ENCODER", "vaapi_h265")
    monkeypatch.setenv("ARM_GPU_DEVICE", "/dev/dri/renderD128")
    called: dict = {}

    async def fake_transcode_audio(**kwargs):
        called.update(kwargs)
        kwargs["output_path"].write_bytes(b"a")
        return 1

    async def must_not_call(**_kwargs):
        raise AssertionError("the vaapi route is HANDBRAKE-only")

    monkeypatch.setattr(m, "transcode_audio", fake_transcode_audio)
    monkeypatch.setattr(m, "transcode_ffmpeg_vaapi", must_not_call)
    size = await _call_run_encoder(tmp_path, tool=TranscodeTool.ABCDE, preset=_audio_preset(preset_ref="mp3"))
    assert size == 1
    assert called["preset_ref"] == "mp3"


@pytest.mark.asyncio
async def test_run_encoder_stopped_encode_is_never_renamed_into_place(monkeypatch, tmp_path, baked) -> None:
    import arm_transcode.main as m

    _clear_encoder_env(monkeypatch)
    seen_stop: list[asyncio.Event] = []

    async def fake_transcode_handbrake(**kwargs):
        kwargs["output_path"].write_bytes(b"partial")
        seen_stop.append(kwargs["stop"])
        raise EncodeStopped("encode stopped on request")

    monkeypatch.setattr(m, "transcode_handbrake", fake_transcode_handbrake)
    stop = asyncio.Event()
    with pytest.raises(EncodeStopped):
        await _call_run_encoder(
            tmp_path, tool=TranscodeTool.HANDBRAKE, preset=_handbrake_preset(preset_ref="Fast 1080p30"), stop=stop
        )
    assert seen_stop == [stop]
    assert not (tmp_path / "out.mkv").exists()
    assert (tmp_path / "out.mkv.arm-inprogress").read_bytes() == b"partial"


@pytest.mark.asyncio
async def test_run_encoder_unknown_tool_raises(monkeypatch, tmp_path) -> None:
    import types

    _clear_encoder_env(monkeypatch)
    bogus = types.SimpleNamespace(value="bogus")
    with pytest.raises(RuntimeError, match="unknown transcode tool=bogus"):
        await _call_run_encoder(
            tmp_path,
            tool=bogus,  # type: ignore[arg-type]
            preset=_handbrake_preset(preset_ref="x"),
        )


async def test_progress_recorder_records_all_fields() -> None:
    import arm_transcode.main as m

    state = ProgressState()
    on_progress = m._progress_recorder(state)

    result = await on_progress(42, 90, "pass 1", 24.5, 23.0)

    assert result is None
    assert (state.pct, state.eta_seconds, state.current_pass, state.fps, state.avg_fps) == (
        42,
        90,
        "pass 1",
        24.5,
        23.0,
    )


def test_require_gpu_device_returns_the_configured_path(monkeypatch: pytest.MonkeyPatch) -> None:
    import arm_transcode.main as m

    monkeypatch.setenv("ARM_GPU_DEVICE", "/dev/dri/renderD128")

    assert m._require_gpu_device() == "/dev/dri/renderD128"


def test_require_gpu_device_raises_when_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    import arm_transcode.main as m

    monkeypatch.delenv("ARM_GPU_DEVICE", raising=False)

    with pytest.raises(RuntimeError, match="ffmpeg_vaapi encoder requires ARM_GPU_DEVICE"):
        m._require_gpu_device()


def test_require_gpu_device_raises_when_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    import arm_transcode.main as m

    monkeypatch.setenv("ARM_GPU_DEVICE", "")

    with pytest.raises(RuntimeError, match="ffmpeg_vaapi encoder requires ARM_GPU_DEVICE"):
        m._require_gpu_device()


def test_main_runs_the_task_when_no_mode_flag_is_given(monkeypatch: pytest.MonkeyPatch) -> None:
    from arm_transcode import main as m

    async def fake_run() -> int:
        return 7

    monkeypatch.setattr(m.sys, "argv", ["arm_transcode.main"])
    monkeypatch.setattr(m, "run", fake_run)
    assert m.main() == 7


def test_dump_schema_mode_needs_no_backend_env(monkeypatch: pytest.MonkeyPatch) -> None:
    from arm_transcode import main as m

    calls: list[str] = []
    monkeypatch.setattr(m.sys, "argv", ["arm_transcode.main", "--dump-schema"])
    monkeypatch.setattr(m, "dump_schema", lambda: calls.append("dump") or 0)
    monkeypatch.setattr(m, "run", lambda: pytest.fail("must not start the task"))
    assert m.main() == 0
    assert calls == ["dump"]


# --- log shipping wiring -----------------------------------------------------


class _RecordingApi:
    """A `BackendClient` stand-in that appends each report call to a shared log."""

    def __init__(self, calls: list[str]) -> None:
        self._calls = calls

    async def complete(self, *_args, **_kwargs) -> None:
        self._calls.append("complete")

    async def fail(self, *_args, **_kwargs) -> None:
        self._calls.append("fail")


class _NoPump:
    def __init__(self, **_kwargs) -> None:
        pass

    async def __aenter__(self) -> _NoPump:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        return None


def _registered(preset: TranscodePresetView | None):
    from types import SimpleNamespace

    return SimpleNamespace(
        task=SimpleNamespace(output_path="Movies/film.mkv", source_track_id="trk1", session_application_id="sa1"),
        source_track=SimpleNamespace(job_id="job1", duration_seconds=10, index=1, kind="video_title"),
        transcode_preset=preset,
        behaviours=None,
        source_path="/staging/in.mkv",
        media_root="/media",
        music_tags=None,
    )


async def _encode_and_report_with_flush(
    monkeypatch,
    *,
    encoder_exc: BaseException | None,
    preset: TranscodePresetView | None = None,
    stop: StopRequest | None = None,
) -> list[str]:
    from arm_transcode import main as m

    calls: list[str] = []

    async def fake_run_encoder(**_kwargs) -> int:
        if encoder_exc is not None:
            raise encoder_exc
        return 1

    async def flush_logs() -> None:
        calls.append("flush_logs")

    monkeypatch.setattr(m, "HeartbeatPump", _NoPump)
    monkeypatch.setattr(m, "_run_encoder", fake_run_encoder)
    await m._encode_and_report(
        api=_RecordingApi(calls),  # type: ignore[arg-type]
        ws=object(),  # type: ignore[arg-type]
        task_id="t1",
        registered=_registered(preset or _handbrake_preset(preset_ref="Fast 1080p30")),  # type: ignore[arg-type]
        stop=stop or StopRequest(),
        flush_logs=flush_logs,
    )
    return calls


async def test_logs_are_flushed_before_complete(monkeypatch) -> None:
    assert await _encode_and_report_with_flush(monkeypatch, encoder_exc=None) == ["flush_logs", "complete"]


async def test_logs_are_flushed_before_fail(monkeypatch) -> None:
    calls = await _encode_and_report_with_flush(monkeypatch, encoder_exc=RuntimeError("boom"))
    assert calls == ["flush_logs", "fail"]


async def test_logs_are_flushed_before_a_cancel_is_reported(monkeypatch) -> None:
    calls = await _encode_and_report_with_flush(monkeypatch, encoder_exc=EncodeStopped("encode stopped on request"))
    assert calls == ["flush_logs", "fail"]


async def test_logs_are_flushed_before_a_passthrough_task_is_refused(monkeypatch) -> None:
    passthrough = _handbrake_preset(preset_ref=None).model_copy(update={"tool": TranscodeTool.NONE})
    calls = await _encode_and_report_with_flush(monkeypatch, encoder_exc=None, preset=passthrough)
    assert calls == ["flush_logs", "fail"]


async def test_a_lost_claim_reports_nothing_and_needs_no_flush(monkeypatch) -> None:
    stop = StopRequest()
    stop.lose_claim()
    calls = await _encode_and_report_with_flush(
        monkeypatch, encoder_exc=EncodeStopped("encode stopped on request"), stop=stop
    )
    assert calls == []


class _ShippedRecords(logging.Handler):
    """The fake shipper's handler: records each line in the shipper's call log as ("log:<msg>", None)."""

    def __init__(self, calls: list[tuple[str, float | None]]) -> None:
        super().__init__()
        self._calls = calls
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)
        self._calls.append((f"log:{record.getMessage()}", None))


class _FakeShipper:
    instances: list[_FakeShipper] = []

    def __init__(self, **kwargs) -> None:
        self.kwargs = kwargs
        self.calls: list[tuple[str, float | None]] = []
        self.handler = _ShippedRecords(self.calls)
        _FakeShipper.instances.append(self)

    def start(self) -> None:
        self.calls.append(("start", None))

    def flush(self, timeout: float) -> bool:
        self.calls.append(("flush", timeout))
        return True

    def close(self, timeout: float) -> None:
        self.calls.append(("close", timeout))


@pytest.fixture
def run_env(monkeypatch):
    """Patch `run()`'s collaborators; restore the root logger and the crash hooks afterwards."""
    import sys
    import threading

    from arm_transcode import main as m

    from arm_common.logging import QUIET_LOGGERS

    root = logging.getLogger()
    saved_handlers, saved_level = list(root.handlers), root.level
    # The real configure_service_logging runs and re-levels these; put them back afterwards.
    for name in QUIET_LOGGERS:
        monkeypatch.setattr(logging.getLogger(name), "level", logging.getLogger(name).level)
    monkeypatch.setattr(sys, "excepthook", lambda *_a: None)
    monkeypatch.setattr(threading, "excepthook", lambda _args: None)
    monkeypatch.setenv("ARM_TRANSCODE_TASK_ID", "t1")
    monkeypatch.setenv("ARM_BACKEND_URL", "https://backend:8443")
    monkeypatch.setenv("ARM_SERVICE_TOKEN", "tok")
    monkeypatch.setenv("HOSTNAME", "host1")
    monkeypatch.delenv("ARM_SERVICE_NAME", raising=False)

    calls: list[str] = []
    seen: dict[str, object] = {}

    class FakeApi:
        def __init__(self, **_kwargs) -> None:
            pass

        async def close(self) -> None:
            calls.append("api.close")
            if "api_close_exc" in seen:
                raise seen["api_close_exc"]  # type: ignore[misc]

    async def fake_run_task(*, cfg, api, ssl_ctx, start_log_shipping, flush_logs) -> int:
        seen["flush_logs"] = flush_logs
        seen["handlers"] = list(logging.getLogger().handlers)
        calls.append("run_task")
        start_log_shipping()  # the real _run_task does this once the claim succeeded
        return 0

    _FakeShipper.instances.clear()
    monkeypatch.setattr(m, "BackendClient", FakeApi)
    monkeypatch.setattr(m, "LogShipper", _FakeShipper)
    monkeypatch.setattr(m, "_run_task", fake_run_task)
    yield calls, seen
    for handler in list(root.handlers):
        root.removeHandler(handler)
    for handler in saved_handlers:
        root.addHandler(handler)
    root.setLevel(saved_level)


async def test_run_flushes_with_the_report_timeout(run_env) -> None:
    from arm_transcode import main as m

    _calls, seen = run_env
    assert await m.run() == 0
    (shipper,) = _FakeShipper.instances
    shipper.calls.clear()

    await seen["flush_logs"]()

    assert shipper.calls == [("flush", 10.0)]


async def test_run_installs_the_shipper_and_no_file_handler(run_env) -> None:
    import logging.handlers

    from arm_transcode import main as m

    calls, seen = run_env
    assert await m.run() == 0

    (shipper,) = _FakeShipper.instances
    assert shipper.kwargs == {
        "base_url": "https://backend:8443",
        "service_token": "tok",
        "hostname": "host1",
        "task_id": "t1",
        "service_name": "arm-transcode",
    }
    handlers = seen["handlers"]
    assert shipper.handler in handlers
    assert [h for h in handlers if h is not shipper.handler and type(h) is logging.StreamHandler]
    assert not [h for h in handlers if isinstance(h, logging.handlers.RotatingFileHandler)]
    assert shipper.calls[0] == ("start", None)
    assert shipper.calls[-1] == ("close", 5.0)
    assert calls == ["run_task", "api.close"]


async def test_shipper_closes_after_the_api_when_the_task_raises(run_env, monkeypatch) -> None:
    from arm_transcode import main as m

    calls, _seen = run_env

    async def boom(**_kwargs) -> int:
        raise RuntimeError("register failed")

    monkeypatch.setattr(m, "_run_task", boom)
    with pytest.raises(RuntimeError, match="register failed"):
        await m.run()
    (shipper,) = _FakeShipper.instances
    assert calls == ["api.close"]
    assert shipper.calls[-1] == ("close", 5.0)


async def test_a_crash_is_shipped_before_the_shipper_closes(run_env, monkeypatch) -> None:
    from arm_common.logging import JsonFormatter
    from arm_transcode import main as m

    async def boom(**_kwargs) -> int:
        raise RuntimeError("register failed")

    monkeypatch.setattr(m, "_run_task", boom)
    with pytest.raises(RuntimeError, match="register failed"):
        await m.run()

    (shipper,) = _FakeShipper.instances
    assert shipper.calls[-2:] == [("log:transcoder crashed", None), ("close", 5.0)]
    (record,) = [r for r in shipper.handler.records if r.levelno == logging.CRITICAL]
    assert "RuntimeError: register failed" in JsonFormatter("svc").format(record)


async def test_shipper_closes_even_when_the_api_close_raises(run_env) -> None:
    from arm_transcode import main as m

    calls, seen = run_env
    seen["api_close_exc"] = OSError("socket gone")

    with pytest.raises(OSError, match="socket gone"):
        await m.run()

    (shipper,) = _FakeShipper.instances
    assert calls == ["run_task", "api.close"]
    assert shipper.calls[-1] == ("close", 5.0)


async def test_uncaught_exception_is_logged(run_env) -> None:
    import sys
    import threading

    from arm_common.logging import JsonFormatter
    from arm_transcode import main as m

    previous: list[str] = []
    sys.excepthook = lambda *_a: previous.append("sys")
    threading.excepthook = lambda _args: previous.append("thread")
    assert await m.run() == 0

    records: list[logging.LogRecord] = []

    class Capture(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            records.append(record)

    logging.getLogger().addHandler(Capture())
    try:
        raise ValueError("boom")
    except ValueError:
        exc_info = sys.exc_info()
    sys.excepthook(*exc_info)
    thread = threading.Thread(target=lambda: None, name="worker")
    threading.excepthook(threading.ExceptHookArgs([exc_info[0], exc_info[1], exc_info[2], thread]))

    assert [r.levelno for r in records] == [logging.CRITICAL, logging.CRITICAL]
    formatter = JsonFormatter("svc")
    for record in records:
        assert '"exc": null' not in formatter.format(record)
        assert "ValueError: boom" in formatter.format(record)
    assert previous == ["sys", "thread"]


async def test_systemexit_in_a_thread_is_not_logged(run_env) -> None:
    import sys
    import threading

    from arm_transcode import main as m

    previous: list[str] = []
    threading.excepthook = lambda _args: previous.append("thread")
    assert await m.run() == 0

    records: list[logging.LogRecord] = []

    class Capture(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            records.append(record)

    logging.getLogger().addHandler(Capture())
    try:
        raise SystemExit(0)
    except SystemExit:
        exc_type, exc_value, exc_tb = sys.exc_info()
    thread = threading.Thread(target=lambda: None, name="worker")
    threading.excepthook(threading.ExceptHookArgs([exc_type, exc_value, exc_tb, thread]))

    assert records == []
    assert previous == ["thread"]
