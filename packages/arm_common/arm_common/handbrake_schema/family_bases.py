"""Per-family base presets: the built-in a profile starts from for each HandBrake encoder family."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from arm_common.encoders import get_encoder
from arm_common.handbrake_schema.effective import UnknownBasePreset
from arm_common.handbrake_schema.reach import base_families, reachable_families, unserved_families
from arm_common.handbrake_schema.types import HandbrakeSchema
from arm_common.schemas.handbrake import SettingIssue

# Stock CPU preset -> {GPU family: the built-in GPU preset of the same resolution tier}.
STOCK_GPU_BASES: dict[str, dict[str, str]] = {
    "H.265 MKV 1080p30": {"nvenc_h265": "H.265 NVENC 1080p", "qsv_h265": "H.265 QSV 1080p"},
    "H.265 MKV 2160p60 4K": {"nvenc_h265": "H.265 NVENC 2160p 4K", "qsv_h265": "H.265 QSV 2160p 4K"},
}

# Policy the built-in H.265 profiles carry as common settings, so it holds on every family base.
# Picture: what the stock GPU presets give (source frame rate, no deinterlace filter, automatic crop);
# deinterlacing comes from the deinterlace behaviour instead. Subtitles: every track of the disc is kept,
# nothing is burned in, and the foreign-audio scan runs and adds what it finds as a forced track (the stock
# presets select no subtitle track at all, and the GPU ones skip the scan). Audio: every track of the disc
# is kept, and each becomes a stereo AAC track plus a copy of the original when its codec is in the
# passthru mask, else a second AAC track (the stock presets keep one track per language as stereo AAC,
# give only the first track a second entry, and the GPU ones have no fallback encoder). Which languages are kept is left to the Language lists
# behaviour, which fills AudioLanguageList and SubtitleLanguageList from the preferences.
_AUDIO_ITEM_DEFAULTS: dict[str, Any] = {
    "AudioSamplerate": "auto",
    "AudioTrackQualityEnable": False,
    "AudioTrackQuality": -1.0,
    "AudioTrackGainSlider": 0.0,
    "AudioTrackDRCSlider": 0.0,
    "AudioCompressionLevel": -1.0,
    "AudioDitherMethod": "auto",
    "AudioNormalizeMixLevel": False,
}
BUILTIN_VIDEO_POLICY: dict[str, Any] = {
    "PictureCropMode": 0,
    "VideoFramerate": "auto",
    "VideoFramerateMode": "vfr",
    "PictureDeinterlaceFilter": "off",
    "PictureCombDetectPreset": "off",
    "SubtitleTrackSelectionBehavior": "all",
    "SubtitleBurnBehavior": "none",
    "SubtitleBurnDVDSub": False,
    "SubtitleBurnBDSub": False,
    "SubtitleAddForeignAudioSearch": True,
    "AudioTrackSelectionBehavior": "all",
    "AudioCopyMask": ["copy:aac", "copy:ac3", "copy:eac3", "copy:dts", "copy:dtshd", "copy:truehd"],
    "AudioEncoderFallback": "av_aac",
    # The stock presets set this true, which confines the list's second entry to the first selected track.
    "AudioSecondaryEncoderMode": False,
    "AudioList": [
        {"AudioEncoder": "av_aac", "AudioMixdown": "stereo", "AudioBitrate": 160, **_AUDIO_ITEM_DEFAULTS},
        {"AudioEncoder": "copy", "AudioMixdown": "none", "AudioBitrate": 640, **_AUDIO_ITEM_DEFAULTS},
    ],
}


def base_serves_family(schema: HandbrakeSchema, base_ref: str | None, family: str) -> bool:
    """True for an empty base (the settings carry everything) or a base whose encoder is a variant of ``family``."""
    if base_ref is None:
        return True
    return family in base_families(schema, base_ref)


def family_bases_issues(schema: HandbrakeSchema, family_bases: Mapping[str, str]) -> list[SettingIssue]:
    """One issue per entry whose preset is unknown or encodes with a different family than its key."""
    issues: list[SettingIssue] = []
    for family, preset in family_bases.items():
        field = f"family_bases.{family}"
        try:
            serves = base_serves_family(schema, preset, family)
        except UnknownBasePreset:
            issues.append(
                SettingIssue(key=field, code="unknown_base_preset", message=f"{preset!r} is not a built-in preset")
            )
            continue
        if not serves:
            issues.append(
                SettingIssue(
                    key=field, code="base_family_mismatch", message=f"{preset!r} does not encode with {family}"
                )
            )
    return issues


def families_by_base(schema: HandbrakeSchema) -> dict[str, list[str]]:
    """Each built-in preset -> the families a profile on it can run: its own, then its stock GPU bases'."""
    return {name: [*base_families(schema, name), *STOCK_GPU_BASES.get(name, {})] for name in schema.builtin_presets}


def base_for_encoder(schema: HandbrakeSchema, encoder_id: str) -> str | None:
    """A built-in preset that encodes with the encoder (the CPU family of an ``any_*`` one), a stock base first;
    None when HandBrake has none, as for H.264 on NVENC or QSV."""
    family = reachable_families(schema, encoder_id, None, None)[-1]
    names = [*STOCK_GPU_BASES, *schema.builtin_presets]
    return next((name for name in names if family in base_families(schema, name)), None)


def missing_base_issue(encoder_id: str, preset_ref: str | None, *, has_settings: bool) -> SettingIssue | None:
    """The issue of a HandBrake profile with neither a base preset nor settings, which gives HandBrake nothing to
    encode with; None for the ``vaapi_*`` encoders, which run ffmpeg and need neither."""
    if preset_ref is not None or has_settings or get_encoder(encoder_id).engine != "handbrake":
        return None
    return SettingIssue(key="preset_ref", code="missing_base", message="No base preset or setting is chosen")


def base_mismatch_issue(
    schema: HandbrakeSchema, encoder_id: str, preset_ref: str | None, family_bases: Mapping[str, str] | None
) -> SettingIssue | None:
    """The issue of a HandBrake profile no family can run, because no base encodes with any family its encoder
    can resolve to; None when at least one can. Raises UnknownBasePreset for a bad ``preset_ref``."""
    reachable = reachable_families(schema, encoder_id, preset_ref, family_bases)
    if not reachable or unserved_families(schema, encoder_id, preset_ref, family_bases) != reachable:
        return None
    return SettingIssue(
        key="preset_ref",
        code="no_base_for_family",
        message=f"{preset_ref!r} does not encode with {' or '.join(reachable)}",
    )
