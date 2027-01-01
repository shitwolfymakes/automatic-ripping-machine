"""The HandBrakeCLI argv the transcoder launches, with and without a preset's HandBrake settings."""

from __future__ import annotations

import asyncio
import dataclasses
import functools
import json
import logging
from pathlib import Path
from typing import Any

import pytest

import arm_transcode.main as m
from arm_common import ContainerFormat, MediaType, TranscodeTool
from arm_common.handbrake_schema.family_bases import BUILTIN_VIDEO_POLICY, STOCK_GPU_BASES
from arm_common.handbrake_schema.loader import load_schema
from arm_common.handbrake_schema.materialise import UnknownBasePreset
from arm_common.handbrake_schema.types import HandbrakeSchema
from arm_common.schemas import TranscodePresetView
from arm_common.schemas.handbrake import HandbrakeSettings
from arm_common.transcode_behaviours import ResolvedBehaviours
from arm_transcode import handbrake_preset_file
from arm_transcode.handbrake_preset_file import SettingsRejected, describe_audio, describe_subtitles, write_preset_file
from arm_transcode.heartbeat import ProgressState

FIXTURE = Path(__file__).parents[3] / "packages/arm_common/tests/fixtures/handbrake-schema-1.11.1.json"

# The Plex export's settings as stored: common keys plus an nvenc_h264 block.
PLEX = HandbrakeSettings(
    common={
        "PictureWidth": 1280,
        "PictureHeight": 720,
        "VideoFramerateMode": "cfr",
        "AudioList": [{"AudioEncoder": "av_aac", "AudioMixdown": "5point1", "AudioBitrate": 384}],
    },
    encoders={
        "nvenc_h264": {
            "bit_depth": 8,
            "VideoPreset": "slower",
            "VideoProfile": "main",
            "VideoLevel": "4.0",
            "VideoQualitySlider": 18,
        }
    },
)


@functools.cache
def _schema() -> HandbrakeSchema:
    return load_schema(json.loads(FIXTURE.read_text()))


class _Proc:
    """A HandBrakeCLI run that exits 0 at once with no output."""

    def __init__(self) -> None:
        self.stdout = asyncio.StreamReader()
        self.stdout.feed_eof()
        self.stderr = asyncio.StreamReader()
        self.stderr.feed_eof()

    async def wait(self) -> int:
        return 0


class _Spawns:
    """Records each launched argv and writes the output file HandBrake would."""

    def __init__(self) -> None:
        self.argvs: list[list[str]] = []
        self.preset_files: list[dict[str, Any]] = []

    async def __call__(self, *argv: str, **_kwargs: Any) -> _Proc:
        self.argvs.append(list(argv))
        if "--preset-import-file" in argv:
            self.preset_files.append(json.loads(Path(argv[argv.index("--preset-import-file") + 1]).read_text()))
        Path(argv[argv.index("-o") + 1]).write_bytes(b"x")
        return _Proc()


@pytest.fixture
def spawns(monkeypatch: pytest.MonkeyPatch) -> _Spawns:
    recorder = _Spawns()
    monkeypatch.setattr(asyncio, "create_subprocess_exec", recorder)
    return recorder


@pytest.fixture
def baked(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(handbrake_preset_file, "load_baked_schema", _schema)


def _preset(**update: Any) -> TranscodePresetView:
    base = TranscodePresetView(
        id="tpr_builtin_plex_1080p_h265",
        name="Plex 1080p H.265",
        media_type=MediaType.MOVIE,
        is_builtin=True,
        tool=TranscodeTool.HANDBRAKE,
        preset_ref="H.265 MKV 1080p30",
        handbrake_settings=None,
        family_bases=None,
        behaviours=None,
        imported=False,
        container=ContainerFormat.MKV,
        encoder="cpu_h265",
        extra_args=None,
        created_by_user_id=None,
        created_at=None,
        updated_at=None,
    )
    return base.model_copy(update=update)


async def _run(tmp_path: Path, preset: TranscodePresetView, behaviours: ResolvedBehaviours | None = None) -> int:
    return await m._run_encoder(
        tool=TranscodeTool.HANDBRAKE,
        preset=preset,
        raw_input=tmp_path / "in.mkv",
        final_output=tmp_path / "out.mkv",
        duration_seconds=100,
        state=ProgressState(),
        stop=asyncio.Event(),
        behaviours=behaviours,
    )


# The builtin Plex TV profile as seeded: a CPU base, stock GPU bases and a common-only policy.
BUILTIN_TV_PLEX = dict(
    id="tpr_builtin_tv_plex_1080p_h265",
    name="Plex TV 1080p H.265",
    media_type=MediaType.TV,
    preset_ref="H.265 MKV 1080p30",
    family_bases=STOCK_GPU_BASES["H.265 MKV 1080p30"],
    handbrake_settings=HandbrakeSettings(common={"PictureWidth": 1920, "PictureHeight": 1080}),
    encoder="any_h265",
)

# The builtin Plex 1080p movie profile as seeded: the same bases with the built-in track policy as its settings.
BUILTIN_PLEX_1080P = dict(
    id="tpr_builtin_plex_1080p_h265",
    name="Plex 1080p H.265",
    media_type=MediaType.MOVIE,
    preset_ref="H.265 MKV 1080p30",
    family_bases=STOCK_GPU_BASES["H.265 MKV 1080p30"],
    handbrake_settings=HandbrakeSettings(common=BUILTIN_VIDEO_POLICY),
    encoder="any_h265",
)


@pytest.mark.asyncio
async def test_plain_profile_on_cpu_keeps_the_presets_10_bit_encoder(monkeypatch, tmp_path, spawns, baked) -> None:
    """The plain run starts from the base preset alone: no `--encoder` downgrades x265_10bit to x265."""
    monkeypatch.setenv("ARM_TRANSCODE_ENCODER", "cpu_h265")
    await _run(tmp_path, _preset(extra_args="--quality 20"))
    assert spawns.argvs == [
        [
            "HandBrakeCLI",
            "-i",
            str(tmp_path / "in.mkv"),
            "-o",
            str(tmp_path / "out.mkv.arm-inprogress"),
            "--preset",
            "H.265 MKV 1080p30",
            "--format",
            "av_mkv",
            "--quality",
            "20",
        ]
    ]


@pytest.mark.asyncio
async def test_plain_profile_on_nvenc_runs_the_family_base(monkeypatch, tmp_path, spawns, baked) -> None:
    monkeypatch.setenv("ARM_TRANSCODE_ENCODER", "nvenc_h265")
    preset = _preset(**{**BUILTIN_TV_PLEX, "handbrake_settings": None})
    await _run(tmp_path, preset, ResolvedBehaviours(deinterlace=None, hw_decode=True))
    assert spawns.argvs[0][7:] == ["--preset", "arm", "--enable-hw-decoding", "nvdec"]
    [written] = spawns.preset_files[0]["PresetList"]
    assert written["VideoEncoder"] == "nvenc_h265"
    assert written["VideoQualitySlider"] == 27.0


# What a profile's own CPU base decides about the output, whichever family runs it.
_OWN_BASE_OUTPUT = {
    "FileFormat": "av_mkv",
    "PictureCropMode": 0,
    "SubtitleAddForeignAudioSearch": True,
    "SubtitleBurnBehavior": "foreign",
    "SubtitleBurnBDSub": True,
    "SubtitleBurnDVDSub": True,
    "AudioEncoderFallback": "av_aac",
}


@pytest.mark.asyncio
@pytest.mark.parametrize("encoder", ["nvenc_h265", "qsv_h265"])
@pytest.mark.parametrize("settings", [None, BUILTIN_TV_PLEX["handbrake_settings"]], ids=["plain", "settings"])
async def test_a_gpu_run_keeps_the_output_of_the_profiles_own_base(
    monkeypatch, tmp_path, spawns, baked, encoder, settings
) -> None:
    """The GPU presets write MP4, do not crop and drop foreign-audio subtitles; the profile's CPU base does not."""
    monkeypatch.setenv("ARM_TRANSCODE_ENCODER", encoder)
    await _run(tmp_path, _preset(**{**BUILTIN_TV_PLEX, "handbrake_settings": settings}))
    [written] = spawns.preset_files[0]["PresetList"]
    assert {key: written[key] for key in _OWN_BASE_OUTPUT} == _OWN_BASE_OUTPUT


@pytest.mark.asyncio
async def test_the_profiles_own_settings_win_over_its_base(monkeypatch, tmp_path, spawns, baked) -> None:
    monkeypatch.setenv("ARM_TRANSCODE_ENCODER", "nvenc_h265")
    settings = HandbrakeSettings(common={"SubtitleBurnBehavior": "none", "PictureCropMode": 2})
    await _run(tmp_path, _preset(**{**BUILTIN_TV_PLEX, "handbrake_settings": settings}))
    [written] = spawns.preset_files[0]["PresetList"]
    assert (written["SubtitleBurnBehavior"], written["PictureCropMode"]) == ("none", 2)


@pytest.mark.asyncio
async def test_a_plain_run_leaves_the_format_to_the_preset_for_a_container_handbrake_has_no_format_for(
    monkeypatch, tmp_path, spawns, baked
) -> None:
    monkeypatch.setenv("ARM_TRANSCODE_ENCODER", "cpu_h265")
    await _run(tmp_path, _preset(container=ContainerFormat.OGG))
    assert "--format" not in spawns.argvs[0]


@pytest.mark.asyncio
async def test_plain_profile_without_a_base_for_the_family_fails_before_launch(
    monkeypatch, tmp_path, spawns, baked
) -> None:
    monkeypatch.setenv("ARM_TRANSCODE_ENCODER", "nvenc_h265")
    with pytest.raises(RuntimeError, match="^no nvenc_h265 base preset for this profile$"):
        await _run(tmp_path, _preset())
    assert spawns.argvs == []


@pytest.mark.asyncio
async def test_settings_profile_without_a_base_for_the_family_fails_before_launch(
    monkeypatch, tmp_path, spawns, baked
) -> None:
    monkeypatch.setenv("ARM_TRANSCODE_ENCODER", "cpu_h264")
    with pytest.raises(RuntimeError, match="^no x264 base preset for this profile$"):
        await _run(tmp_path, _preset(handbrake_settings=PLEX))
    assert spawns.argvs == []


@pytest.mark.asyncio
async def test_builtin_on_nvenc_runs_the_nvenc_preset_without_encoder_flag(
    monkeypatch, tmp_path, spawns, baked
) -> None:
    monkeypatch.setenv("ARM_TRANSCODE_ENCODER", "nvenc_h265")
    await _run(tmp_path, _preset(**BUILTIN_TV_PLEX), ResolvedBehaviours(deinterlace=False, hw_decode=True))
    [cmd] = spawns.argvs
    assert "--encoder" not in cmd
    assert cmd[cmd.index("--preset") + 1] == "arm"
    [preset] = spawns.preset_files[0]["PresetList"]
    assert preset["VideoEncoder"] == "nvenc_h265"
    assert preset["PictureWidth"] == 1920
    assert cmd[-4:] == ["--no-comb-detect", "--no-decomb", "--enable-hw-decoding", "nvdec"]


@pytest.mark.asyncio
async def test_builtin_on_cpu_runs_the_cpu_base_without_hw_decoding(monkeypatch, tmp_path, spawns, baked) -> None:
    monkeypatch.setenv("ARM_TRANSCODE_ENCODER", "cpu_h265")
    await _run(tmp_path, _preset(**BUILTIN_TV_PLEX), ResolvedBehaviours(deinterlace=True, hw_decode=True))
    [cmd] = spawns.argvs
    assert "--encoder" not in cmd
    [preset] = spawns.preset_files[0]["PresetList"]
    assert preset["VideoEncoder"] == "x265_10bit"
    assert cmd[-2:] == ["--comb-detect", "--decomb"]


@pytest.mark.asyncio
async def test_behaviour_flags_precede_extra_args(monkeypatch, tmp_path, spawns, baked) -> None:
    monkeypatch.setenv("ARM_TRANSCODE_ENCODER", "qsv_h265")
    preset = _preset(**{**BUILTIN_TV_PLEX, "extra_args": "--decomb=bob"})
    await _run(tmp_path, preset, ResolvedBehaviours(deinterlace=None, hw_decode=True))
    assert spawns.argvs[0][-3:] == ["--enable-hw-decoding", "qsv", "--decomb=bob"]


@pytest.mark.asyncio
async def test_preset_encoder_hw_decodes_on_the_bases_gpu_family(monkeypatch, tmp_path, spawns, baked) -> None:
    """The profile's own encoder takes its family from the base preset."""
    monkeypatch.setenv("ARM_TRANSCODE_ENCODER", "preset")
    preset = _preset(preset_ref="H.265 QSV 1080p", encoder="preset")
    await _run(tmp_path, preset, ResolvedBehaviours(deinterlace=None, hw_decode=True))
    assert spawns.argvs[0][5:] == [
        "--preset",
        "H.265 QSV 1080p",
        "--format",
        "av_mkv",
        "--enable-hw-decoding",
        "qsv",
    ]


def _import_argv(tmp_path: Path, preset_file: str, *tail: str) -> list[str]:
    return [
        "HandBrakeCLI",
        "-i",
        str(tmp_path / "in.mkv"),
        "-o",
        str(tmp_path / "out.mkv.arm-inprogress"),
        "--preset-import-file",
        preset_file,
        "--preset",
        "arm",
        *tail,
    ]


def _launched_preset_file(spawns: _Spawns) -> str:
    argv = spawns.argvs[0]
    return argv[argv.index("--preset-import-file") + 1]


@pytest.mark.asyncio
async def test_empty_settings_run_the_plain_preset(monkeypatch, tmp_path, spawns, baked) -> None:
    monkeypatch.setenv("ARM_TRANSCODE_ENCODER", "cpu_h265")
    await _run(tmp_path, _preset(handbrake_settings=HandbrakeSettings(encoders={"x265": {}})))
    assert spawns.argvs[0][5:] == ["--preset", "H.265 MKV 1080p30", "--format", "av_mkv"]


@pytest.mark.asyncio
async def test_plex_on_x264_sets_only_the_encoder(monkeypatch, tmp_path, spawns, baked) -> None:
    """Spike run 1: the block is for another family, so only --encoder x264 follows the import."""
    monkeypatch.setenv("ARM_TRANSCODE_ENCODER", "cpu_h264")
    await _run(tmp_path, _preset(preset_ref=None, encoder="cpu_h264", handbrake_settings=PLEX))
    assert spawns.argvs == [_import_argv(tmp_path, _launched_preset_file(spawns), "--encoder", "x264")]


@pytest.mark.asyncio
async def test_plex_on_nvenc_h264_adds_block_flags_then_extra_args(monkeypatch, tmp_path, spawns, baked) -> None:
    """Spike run 6 shape: the block's encoder keys become flags; extra_args still come last."""
    monkeypatch.setenv("ARM_TRANSCODE_ENCODER", "nvenc_h264")
    preset = _preset(preset_ref=None, encoder="nvenc_h264", handbrake_settings=PLEX, extra_args="-q 22")
    await _run(tmp_path, preset)
    flags = ["--encoder", "nvenc_h264", "--encoder-preset", "slower", "--encoder-profile", "main"]
    flags += ["--encoder-level", "4.0", "-q", "22"]
    assert spawns.argvs == [_import_argv(tmp_path, _launched_preset_file(spawns), *flags)]


@pytest.mark.asyncio
async def test_x265_ten_bit_block_picks_the_ten_bit_encoder(monkeypatch, tmp_path, spawns, baked) -> None:
    """Spike run 7: a 10-bit x265 block runs x265_10bit."""
    monkeypatch.setenv("ARM_TRANSCODE_ENCODER", "cpu_h265")
    settings = HandbrakeSettings(encoders={"x265": {"bit_depth": 10}})
    await _run(tmp_path, _preset(preset_ref=None, handbrake_settings=settings))
    assert spawns.argvs == [_import_argv(tmp_path, _launched_preset_file(spawns), "--encoder", "x265_10bit")]


@pytest.mark.asyncio
async def test_preset_encoder_runs_without_encoder_flag(monkeypatch, tmp_path, spawns, baked) -> None:
    monkeypatch.setenv("ARM_TRANSCODE_ENCODER", "preset")
    await _run(tmp_path, _preset(encoder="preset", handbrake_settings=PLEX))
    assert spawns.argvs == [_import_argv(tmp_path, _launched_preset_file(spawns))]


@pytest.mark.asyncio
async def test_preset_encoder_applies_the_base_family_block_without_encoder_flag(
    monkeypatch, tmp_path, spawns, baked
) -> None:
    """The base's x265 block is written and flagged; the base keeps its own encoder."""
    monkeypatch.setenv("ARM_TRANSCODE_ENCODER", "preset")
    settings = HandbrakeSettings(encoders={"x265": {"VideoPreset": "slow", "VideoQualitySlider": 20}})
    await _run(tmp_path, _preset(encoder="preset", handbrake_settings=settings))
    assert spawns.argvs == [_import_argv(tmp_path, _launched_preset_file(spawns), "--encoder-preset", "slow")]
    [preset] = spawns.preset_files[0]["PresetList"]
    assert preset["VideoQualitySlider"] == 20
    assert preset["VideoEncoder"] == "x265_10bit"


@pytest.mark.asyncio
async def test_preset_encoder_without_base_has_no_block_flags(monkeypatch, tmp_path, spawns, baked) -> None:
    monkeypatch.setenv("ARM_TRANSCODE_ENCODER", "preset")
    settings = HandbrakeSettings(encoders={"x265": {"VideoPreset": "slow"}})
    await _run(tmp_path, _preset(preset_ref=None, encoder="preset", handbrake_settings=settings))
    assert spawns.argvs == [_import_argv(tmp_path, _launched_preset_file(spawns))]


@pytest.mark.asyncio
async def test_preset_encoder_invalid_base_family_block_is_rejected(monkeypatch, tmp_path, spawns, baked) -> None:
    monkeypatch.setenv("ARM_TRANSCODE_ENCODER", "preset")
    bad = HandbrakeSettings(encoders={"x265": {"VideoPreset": "bogus"}})
    with pytest.raises(SettingsRejected, match="bogus"):
        await _run(tmp_path, _preset(encoder="preset", handbrake_settings=bad))
    assert spawns.argvs == []


@pytest.mark.asyncio
async def test_preset_file_is_written_to_a_temp_work_dir_and_removed(monkeypatch, tmp_path, spawns, baked) -> None:
    monkeypatch.setenv("ARM_TRANSCODE_ENCODER", "cpu_h264")
    await _run(tmp_path, _preset(preset_ref=None, encoder="cpu_h264", handbrake_settings=PLEX))
    launched = Path(_launched_preset_file(spawns))
    assert launched.name == "arm-preset.json"
    assert launched.parent.name.startswith("arm-hb-")
    assert not launched.parent.exists()
    [preset] = spawns.preset_files[0]["PresetList"]
    assert preset["PresetName"] == "arm"
    assert preset["PictureWidth"] == 1280


@pytest.mark.asyncio
async def test_invalid_block_is_rejected_before_launch(monkeypatch, tmp_path, spawns, baked) -> None:
    monkeypatch.setenv("ARM_TRANSCODE_ENCODER", "nvenc_h264")
    bad = HandbrakeSettings(encoders={"nvenc_h264": {"VideoPreset": "bogus", "VideoProfile": "nope"}})
    with pytest.raises(SettingsRejected, match=r"^HandBrake settings rejected: .*bogus.*; .*nope"):
        await _run(tmp_path, _preset(preset_ref=None, encoder="nvenc_h264", handbrake_settings=bad))
    assert spawns.argvs == []


@pytest.mark.asyncio
async def test_unknown_base_fails_before_launch(monkeypatch, tmp_path, spawns, baked) -> None:
    monkeypatch.setenv("ARM_TRANSCODE_ENCODER", "preset")
    with pytest.raises(UnknownBasePreset, match="has no built-in preset named 'Nope'"):
        await _run(tmp_path, _preset(preset_ref="Nope", encoder="preset", handbrake_settings=PLEX))
    assert spawns.argvs == []


@pytest.mark.asyncio
async def test_settings_without_baked_schema_fail_before_launch(monkeypatch, tmp_path, spawns) -> None:
    monkeypatch.setattr(handbrake_preset_file, "load_baked_schema", lambda: None)
    monkeypatch.setenv("ARM_TRANSCODE_ENCODER", "cpu_h264")
    with pytest.raises(RuntimeError, match="^this transcode image has no HandBrake schema; rebuild or pull it$"):
        await _run(tmp_path, _preset(preset_ref=None, encoder="cpu_h264", handbrake_settings=PLEX))
    assert spawns.argvs == []


def test_write_preset_file_writes_arm_preset_json(tmp_path) -> None:
    path = write_preset_file(tmp_path, {"PresetList": [{"PresetName": "arm"}]})
    assert path == tmp_path / "arm-preset.json"
    assert json.loads(path.read_text()) == {"PresetList": [{"PresetName": "arm"}]}


def _stale_schema() -> HandbrakeSchema:
    """The baked schema of an image that predates `PictureWidth` (version skew)."""
    schema = _schema()
    keys = {name: spec for name, spec in schema.keys.items() if name != "PictureWidth"}
    return dataclasses.replace(schema, keys=keys)


@pytest.mark.asyncio
async def test_common_key_unknown_to_the_baked_schema_is_rejected(monkeypatch, tmp_path, spawns) -> None:
    """libhb would drop the key silently; the transcoder fails the task naming it."""
    monkeypatch.setattr(handbrake_preset_file, "load_baked_schema", _stale_schema)
    monkeypatch.setenv("ARM_TRANSCODE_ENCODER", "cpu_h264")
    with pytest.raises(SettingsRejected, match=r"^HandBrake settings rejected: .*PictureWidth"):
        await _run(tmp_path, _preset(preset_ref=None, encoder="cpu_h264", handbrake_settings=PLEX))
    assert spawns.argvs == []


@pytest.mark.asyncio
async def test_common_and_block_issues_are_joined(monkeypatch, tmp_path, spawns) -> None:
    monkeypatch.setattr(handbrake_preset_file, "load_baked_schema", _stale_schema)
    monkeypatch.setenv("ARM_TRANSCODE_ENCODER", "nvenc_h264")
    bad = PLEX.model_copy(update={"encoders": {"nvenc_h264": {"VideoPreset": "bogus"}}})
    with pytest.raises(SettingsRejected, match=r"^HandBrake settings rejected: .*PictureWidth.*; .*bogus"):
        await _run(tmp_path, _preset(preset_ref=None, encoder="nvenc_h264", handbrake_settings=bad))
    assert spawns.argvs == []


@pytest.mark.asyncio
async def test_valid_common_and_block_launch(monkeypatch, tmp_path, spawns, baked) -> None:
    monkeypatch.setenv("ARM_TRANSCODE_ENCODER", "nvenc_h264")
    await _run(tmp_path, _preset(preset_ref=None, encoder="nvenc_h264", handbrake_settings=PLEX))
    assert len(spawns.argvs) == 1


def _behaviours(**update: Any) -> ResolvedBehaviours:
    return ResolvedBehaviours(deinterlace=None, hw_decode=False, **update)


@pytest.mark.asyncio
async def test_settings_run_on_an_eight_bit_gpu_drops_to_eight_bit(
    monkeypatch, tmp_path, spawns, baked, caplog
) -> None:
    monkeypatch.setenv("ARM_TRANSCODE_ENCODER", "nvenc_h265")
    caplog.set_level(logging.INFO)
    settings = HandbrakeSettings(common={"PictureWidth": 1920}, encoders={"nvenc_h265": {"bit_depth": 10}})
    preset = _preset(**{**BUILTIN_TV_PLEX, "handbrake_settings": settings})
    await _run(tmp_path, preset, _behaviours(eight_bit_only=True))
    [cmd] = spawns.argvs
    assert "nvenc_h265_10bit" not in cmd
    assert caplog.text.count("encoding at 8-bit (Allow 8-bit)") == 1


@pytest.mark.asyncio
async def test_plain_10_bit_base_on_8_bit_gpu_emits_the_8_bit_variant(
    monkeypatch, tmp_path, spawns, baked, caplog
) -> None:
    monkeypatch.setenv("ARM_TRANSCODE_ENCODER", "qsv_av1")
    caplog.set_level(logging.INFO)
    preset = _preset(preset_ref="AV1 QSV 2160p 4K", encoder="qsv_av1")
    await _run(tmp_path, preset, _behaviours(eight_bit_only=True))
    [cmd] = spawns.argvs
    assert cmd[cmd.index("--encoder") : cmd.index("--encoder") + 2] == ["--encoder", "qsv_av1"]
    assert "10-bit not verified on this GPU for qsv_av1; encoding at 8-bit (Allow 8-bit)" in caplog.text


@pytest.mark.asyncio
async def test_plain_run_keeps_the_base_encoder_without_eight_bit_only(
    monkeypatch, tmp_path, spawns, baked, caplog
) -> None:
    monkeypatch.setenv("ARM_TRANSCODE_ENCODER", "qsv_av1")
    preset = _preset(preset_ref="AV1 QSV 2160p 4K", encoder="qsv_av1")
    caplog.set_level(logging.INFO)
    await _run(tmp_path, preset, _behaviours())
    assert "--encoder" not in spawns.argvs[0]
    assert "10-bit not verified" not in caplog.text


@pytest.mark.asyncio
async def test_preferences_fill_the_materialised_file(monkeypatch, tmp_path, spawns, baked, caplog) -> None:
    monkeypatch.setenv("ARM_TRANSCODE_ENCODER", "cpu_h265")
    caplog.set_level(logging.INFO)
    await _run(tmp_path, _preset(**BUILTIN_TV_PLEX), _behaviours(audio_languages=["eng"]))
    [preset] = spawns.preset_files[0]["PresetList"]
    assert preset["AudioLanguageList"] == ["eng"]
    assert "language lists from preferences: audio=eng subtitle=-" in caplog.text


@pytest.mark.asyncio
async def test_no_preferences_log_no_language_line(monkeypatch, tmp_path, spawns, baked, caplog) -> None:
    monkeypatch.setenv("ARM_TRANSCODE_ENCODER", "cpu_h265")
    caplog.set_level(logging.INFO)
    await _run(tmp_path, _preset(**BUILTIN_TV_PLEX), _behaviours())
    assert "language lists from preferences" not in caplog.text


@pytest.mark.asyncio
async def test_plain_run_with_preferences_logs_languages_profile(monkeypatch, tmp_path, spawns, baked, caplog) -> None:
    monkeypatch.setenv("ARM_TRANSCODE_ENCODER", "cpu_h265")
    caplog.set_level(logging.INFO)
    await _run(tmp_path, _preset(), _behaviours(audio_languages=["eng"]))
    assert "languages=profile" in caplog.text


@pytest.mark.asyncio
async def test_plain_run_on_a_gpu_base_leaves_the_language_lists_like_the_cpu_run(
    monkeypatch, tmp_path, spawns, baked, caplog
) -> None:
    monkeypatch.setenv("ARM_TRANSCODE_ENCODER", "nvenc_h265")
    caplog.set_level("INFO")
    plain = _preset(**{**BUILTIN_TV_PLEX, "handbrake_settings": None})
    await _run(tmp_path, plain, _behaviours(audio_languages=["eng"]))
    [written] = spawns.preset_files[0]["PresetList"]
    assert written["AudioLanguageList"] == _schema().builtin_presets["H.265 NVENC 1080p"]["AudioLanguageList"]
    assert "languages=profile" in caplog.text


@pytest.mark.asyncio
async def test_settings_run_that_fills_logs_languages_preferences(monkeypatch, tmp_path, spawns, baked, caplog) -> None:
    monkeypatch.setenv("ARM_TRANSCODE_ENCODER", "cpu_h265")
    caplog.set_level(logging.INFO)
    await _run(tmp_path, _preset(**BUILTIN_TV_PLEX), _behaviours(audio_languages=["eng"]))
    assert "languages=preferences" in caplog.text


@pytest.mark.asyncio
async def test_plain_run_on_an_eight_bit_base_logs_no_ten_bit_fallback(
    monkeypatch, tmp_path, spawns, baked, caplog
) -> None:
    monkeypatch.setenv("ARM_TRANSCODE_ENCODER", "nvenc_h265")
    caplog.set_level(logging.INFO)
    preset = _preset(preset_ref="H.265 NVENC 1080p", encoder="nvenc_h265")
    await _run(tmp_path, preset, _behaviours(eight_bit_only=True))
    assert "encoding at 8-bit" not in caplog.text


def test_describe_subtitles_reads_the_materialised_preset() -> None:
    preset = {
        "SubtitleTrackSelectionBehavior": "all",
        "SubtitleBurnBehavior": "none",
        "SubtitleAddForeignAudioSearch": True,
    }
    assert describe_subtitles(preset) == "tracks=all burn=none foreign_audio_search=on"


def test_describe_audio_reads_the_materialised_preset() -> None:
    preset = {
        "AudioTrackSelectionBehavior": "all",
        "AudioCopyMask": ["copy:aac", "copy:ac3"],
        "AudioEncoderFallback": "av_aac",
    }
    assert describe_audio(preset) == "tracks=all passthru=aac,ac3 fallback=av_aac"


def test_describe_missing_keys_read_as_the_template_defaults() -> None:
    assert describe_subtitles({}) == "tracks=none burn=none foreign_audio_search=off"
    assert describe_audio({}) == "tracks=none passthru=- fallback=none"


def test_describe_for_a_plain_run() -> None:
    assert describe_subtitles(None) == "tracks=base-preset"
    assert describe_audio(None) == "tracks=base-preset"


@pytest.mark.asyncio
async def test_builtin_run_logs_the_track_choice(monkeypatch, tmp_path, spawns, baked, caplog) -> None:
    monkeypatch.setenv("ARM_TRANSCODE_ENCODER", "cpu_h265")
    caplog.set_level(logging.INFO, logger="arm_transcode.handbrake_preset_file")
    await _run(tmp_path, _preset(**BUILTIN_PLEX_1080P))
    assert "subtitle selection: tracks=all burn=none foreign_audio_search=on" in caplog.text
    assert "audio selection: tracks=all passthru=aac,ac3,eac3,dts,dtshd,truehd fallback=av_aac" in caplog.text


@pytest.mark.asyncio
async def test_plain_run_logs_the_base_preset_choice(monkeypatch, tmp_path, spawns, baked, caplog) -> None:
    monkeypatch.setenv("ARM_TRANSCODE_ENCODER", "cpu_h265")
    caplog.set_level(logging.INFO, logger="arm_transcode.handbrake_preset_file")
    await _run(tmp_path, _preset())
    assert "subtitle selection: tracks=base-preset" in caplog.text
    assert "audio selection: tracks=base-preset" in caplog.text
