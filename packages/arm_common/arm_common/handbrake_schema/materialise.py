"""Turns a preset's base, HandBrake settings and resolved encoder family into a one-preset file and CLI flags."""

from __future__ import annotations

import copy
import logging
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from arm_common.enums import ContainerFormat
from arm_common.handbrake_schema.effective import UnknownBasePreset, base_preset
from arm_common.handbrake_schema.overlay import FLAG_KEYS
from arm_common.handbrake_schema.reach import family_of_variant
from arm_common.handbrake_schema.types import EncoderVariant, HandbrakeSchema
from arm_common.schemas.handbrake import HandbrakeSettings

__all__ = [
    "Materialised",
    "UnknownBasePreset",
    "base_encoder_args",
    "file_format",
    "language_fill",
    "materialise",
    "needs_ten_bit",
    "resolve_depth",
]

logger = logging.getLogger("arm_common.handbrake_schema")

_DEFAULT_DEPTH = 8
_FILE_FORMATS: dict[ContainerFormat, str] = {
    ContainerFormat.MKV: "av_mkv",
    ContainerFormat.MP4: "av_mp4",
    ContainerFormat.WEBM: "av_webm",
}
# Block keys checked against the variant's value lists, with the variant attribute listing them.
_LISTED_KEYS = {"VideoPreset": "presets", "VideoTune": "tunes", "VideoProfile": "profiles", "VideoLevel": "levels"}
_LANGUAGE_KEYS = {"audio": "AudioLanguageList", "subtitle": "SubtitleLanguageList"}
# Output choices that say nothing about the encoder: a run on another family's base takes them from the
# profile's own base, so the stock GPU presets neither stop cropping nor drop foreign-audio subtitles.
OWN_BASE_KEYS = (
    "PictureCropMode",
    "SubtitleAddForeignAudioSearch",
    "SubtitleBurnBehavior",
    "SubtitleBurnBDSub",
    "SubtitleBurnDVDSub",
    "AudioEncoderFallback",
)
# Keys whose meaning differs per encoder and which HandBrake does not clear on an encoder switch.
_BLOCK_SCALARS = (
    "VideoQualitySlider",
    "VideoMultiPass",
    "VideoTurboMultiPass",
    "x264UseAdvancedOptions",
    "x264Option",
)


@dataclass(frozen=True)
class Materialised:
    preset_file: dict[str, Any]
    flags: list[str]


def resolve_depth(schema: HandbrakeSchema, family: str, base_ref: str | None, block: dict[str, Any]) -> int:
    """The block's ``bit_depth``; else the base's depth when its encoder is in ``family``; else 8."""
    if "bit_depth" in block:
        depth: int = block["bit_depth"]
        return depth
    encoder = base_preset(schema, base_ref).get("VideoEncoder")
    if encoder is None or family not in family_of_variant(schema, encoder):
        return _DEFAULT_DEPTH
    return next(v.depth for v in schema.families[family].variants.values() if v.encoder == encoder)


def file_format(container: ContainerFormat) -> str | None:
    """HandBrake's name for the container's format; None for one HandBrake does not write."""
    return _FILE_FORMATS.get(container)


def _start_from_base(schema: HandbrakeSchema, base_ref: str | None) -> dict[str, Any]:
    return copy.deepcopy(base_preset(schema, base_ref))


def _keep_own_base_output(preset: dict[str, Any], schema: HandbrakeSchema, own_ref: str | None) -> None:
    if own_ref is None:
        return
    own = base_preset(schema, own_ref)
    preset.update({key: own[key] for key in OWN_BASE_KEYS})


def _layer_common(preset: dict[str, Any], settings: HandbrakeSettings) -> None:
    preset.update(copy.deepcopy(settings.common))


def _apply_arm_keys(preset: dict[str, Any], container: ContainerFormat) -> None:
    preset.update(PresetName="arm", Type=1)
    format_name = file_format(container)
    if format_name is not None:
        preset["FileFormat"] = format_name


def _apply_block_scalars(preset: dict[str, Any], block: dict[str, Any]) -> None:
    preset.update({key: block[key] for key in _BLOCK_SCALARS if key in block})


def _encoder_flag(schema: HandbrakeSchema, family: str, base_ref: str | None, depth: int) -> list[str]:
    """``--encoder`` and the family's variant at ``depth``, unless the base already encodes with it."""
    variant = schema.families[family].variants[depth].encoder
    if variant == base_preset(schema, base_ref).get("VideoEncoder"):
        return []
    return ["--encoder", variant]


def needs_ten_bit(schema: HandbrakeSchema, family: str, base_ref: str | None, block: Mapping[str, Any]) -> bool:
    """Whether the run would encode ``family`` at 10 bits; False for a family the schema does not carry."""
    if family not in schema.families:
        return False
    return resolve_depth(schema, family, base_ref, dict(block)) >= 10


def base_encoder_args(
    schema: HandbrakeSchema, family: str | None, base_ref: str | None, *, eight_bit_only: bool
) -> list[str]:
    """``--encoder`` for a plain run whose base encodes ``family`` at 10 bits and must drop to 8."""
    if not eight_bit_only or family is None or family not in schema.families:
        return []
    return _encoder_flag(schema, family, base_ref, _DEFAULT_DEPTH)


def language_fill(
    settings: HandbrakeSettings, audio: list[str] | None, subtitle: list[str] | None
) -> dict[str, list[str]]:
    """The language-list keys to set: a list given here and not already set by the profile (even empty)."""
    wanted = {"audio": audio, "subtitle": subtitle}
    return {
        _LANGUAGE_KEYS[kind]: list(langs)
        for kind, langs in wanted.items()
        if langs is not None and _LANGUAGE_KEYS[kind] not in settings.common
    }


def _eight_bit_block(variant: EncoderVariant, block: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """The block without ``bit_depth`` and without listed values the 8-bit variant does not offer, and the dropped keys."""
    kept: dict[str, Any] = {}
    dropped: list[str] = []
    for key, value in block.items():
        if key == "bit_depth":
            continue
        allowed = getattr(variant, _LISTED_KEYS[key]) if key in _LISTED_KEYS else ()
        if allowed and isinstance(value, str) and value and value not in allowed:
            dropped.append(f"{key}={value}")
            continue
        kept[key] = value
    return kept, dropped


def _block_flags(block: dict[str, Any]) -> list[str]:
    """The block's encoder keys as ``--encoder-*`` / ``--encopts`` flags."""
    flags: list[str] = []
    for key, flag in FLAG_KEYS.items():
        if key in block:
            flags += [flag, str(block[key])]
    return flags


def _flags(schema: HandbrakeSchema, family: str | None, base_ref: str | None, block: dict[str, Any]) -> list[str]:
    if family is None:
        return []
    depth = resolve_depth(schema, family, base_ref, block)
    return _encoder_flag(schema, family, base_ref, depth) + _block_flags(block)


def materialise(
    schema: HandbrakeSchema,
    base_ref: str | None,
    settings: HandbrakeSettings,
    family: str | None,
    container: ContainerFormat,
    own_ref: str | None = None,
    *,
    eight_bit_only: bool = False,
    audio_languages: list[str] | None = None,
    subtitle_languages: list[str] | None = None,
) -> Materialised:
    """The one-preset file and flags for ``family``'s block (None: no block, no flags).

    ``base_ref`` is the chosen family's own base; ``own_ref`` is the profile's, which decides the
    ``OWN_BASE_KEYS`` unless the settings do. ``--encoder`` is emitted only when the variant at the
    resolved bit depth differs from the base's encoder. ``eight_bit_only`` encodes at 8 bits and drops block
    values the 8-bit variant does not offer. A language list fills only where the profile sets none.
    Does not validate; callers validate first.
    """
    block = settings.encoders.get(family, {}) if family is not None else {}
    if eight_bit_only and family is not None and family in schema.families:
        was_ten_bit = needs_ten_bit(schema, family, base_ref, block)
        block, dropped = _eight_bit_block(schema.families[family].variants[_DEFAULT_DEPTH], block)
        block = {**block, "bit_depth": _DEFAULT_DEPTH}
        if was_ten_bit or dropped:
            logger.info(
                "10-bit not verified on this GPU for %s; encoding at 8-bit (Allow 8-bit)%s",
                family,
                f"; dropped {', '.join(dropped)}" if dropped else "",
            )
    preset = _start_from_base(schema, base_ref)
    _keep_own_base_output(preset, schema, own_ref)
    _layer_common(preset, settings)
    preset.update(language_fill(settings, audio_languages, subtitle_languages))
    _apply_arm_keys(preset, container)
    _apply_block_scalars(preset, block)
    major, minor, micro = schema.preset_version
    preset_file = {"PresetList": [preset], "VersionMajor": major, "VersionMinor": minor, "VersionMicro": micro}
    return Materialised(preset_file, _flags(schema, family, base_ref, block))
