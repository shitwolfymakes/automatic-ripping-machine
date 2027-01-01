"""The base preset a HandBrake encode starts from, and the one-preset file it imports when its preset carries settings.

Resolving the run's family and base, deciding whether a preset has
settings, checking them against the image's baked schema, materialising
the file and flags, and writing the file are separate functions; `main`
owns the temp directory and the launch.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from arm_common.encoders import EncoderSpec
from arm_common.handbrake_schema.family_bases import base_serves_family
from arm_common.handbrake_schema.materialise import (
    Materialised,
    base_encoder_args,
    language_fill,
    materialise,
    needs_ten_bit,
)
from arm_common.handbrake_schema.reach import base_families, base_for_family
from arm_common.handbrake_schema.types import HandbrakeSchema
from arm_common.handbrake_schema.validate import validate_common, validate_family
from arm_common.schemas import TranscodePresetView
from arm_common.schemas.handbrake import HandbrakeSettings, SettingIssue
from arm_common.transcode_behaviours import ResolvedBehaviours

from arm_transcode.schema_file import load_baked_schema

logger = logging.getLogger(__name__)

PRESET_FILE_NAME = "arm-preset.json"
NO_SCHEMA_MESSAGE = "this transcode image has no HandBrake schema; rebuild or pull it"


class SettingsRejected(RuntimeError):
    """The preset's settings are invalid against this image's schema; raised before HandBrake launches."""

    def __init__(self, issues: list[SettingIssue]) -> None:
        super().__init__("HandBrake settings rejected: " + "; ".join(issue.message for issue in issues))


def settings_of(preset: TranscodePresetView) -> HandbrakeSettings | None:
    """The preset's HandBrake settings when it carries any (it then runs from a materialised file); else None."""
    settings = preset.handbrake_settings
    return None if settings is None or settings.is_empty() else settings


def family_of(schema: HandbrakeSchema, spec: EncoderSpec | None, preset_ref: str | None) -> str | None:
    """The family whose block applies: the resolved spec's; for the preset's own encoder (no spec), its base's.

    None for the preset's own encoder without a base. Raises `UnknownBasePreset` for a bad `preset_ref`.
    """
    if spec is not None:
        return spec.engine_encoder
    return next(iter(base_families(schema, preset_ref)), None)


def run_base(schema: HandbrakeSchema, preset: TranscodePresetView, family: str | None) -> str | None:
    """The base preset a run on `family` starts from; the profile's own base without a family.

    Raises `RuntimeError` when that base encodes with another family: the run never swaps the base's encoder.
    """
    if family is None:
        return preset.preset_ref
    base_ref = base_for_family(preset.preset_ref, preset.family_bases, family)
    if not base_serves_family(schema, base_ref, family):
        raise RuntimeError(f"no {family} base preset for this profile")
    return base_ref


def require_baked_schema() -> HandbrakeSchema:
    """The image's baked schema; a HandBrake run cannot proceed without one."""
    schema = load_baked_schema()
    if schema is None:
        raise RuntimeError(NO_SCHEMA_MESSAGE)
    return schema


def resolve_run(
    preset: TranscodePresetView, spec: EncoderSpec | None
) -> tuple[HandbrakeSchema, str | None, str | None]:
    """The baked schema, the run's encoder family and the base preset it starts from.

    Raises `RuntimeError` when the image has no schema or the profile has no base for the family,
    `UnknownBasePreset` for a bad `preset_ref`.
    """
    schema = require_baked_schema()
    family = family_of(schema, spec, preset.preset_ref)
    return schema, family, run_base(schema, preset, family)


def _family_issues(
    schema: HandbrakeSchema, family: str | None, preset_ref: str | None, settings: HandbrakeSettings
) -> list[SettingIssue]:
    """Rules for the resolved family's block; none without a family (the preset's own encoder, no base)."""
    if family is None:
        return []
    return validate_family(schema, family=family, preset_ref=preset_ref, settings=settings)


def check_settings(
    schema: HandbrakeSchema, family: str | None, preset_ref: str | None, settings: HandbrakeSettings
) -> None:
    """Raise `SettingsRejected` when `common` or the family's block is invalid against this image's schema.

    `UnknownBasePreset` from either check propagates unchanged.
    """
    issues = validate_common(schema, preset_ref, settings.common)
    issues += _family_issues(schema, family, preset_ref, settings)
    if issues:
        raise SettingsRejected(issues)


def materialise_run(
    schema: HandbrakeSchema,
    family: str | None,
    base_ref: str | None,
    preset: TranscodePresetView,
    settings: HandbrakeSettings,
    behaviours: ResolvedBehaviours | None,
) -> Materialised:
    """Validate `settings` against the run `resolve_run` gave (its family and base), then build the preset file
    and encoder flags. `behaviours` supplies the 8-bit cap and the preferred language lists (none without it).
    Raises `SettingsRejected`."""
    check_settings(schema, family, base_ref, settings)
    log_language_fill(settings, behaviours)
    return materialise(
        schema,
        base_ref,
        settings,
        family,
        preset.container,
        preset.preset_ref,
        eight_bit_only=behaviours is not None and behaviours.eight_bit_only,
        audio_languages=None if behaviours is None else behaviours.audio_languages,
        subtitle_languages=None if behaviours is None else behaviours.subtitle_languages,
    )


def plain_encoder_args(
    schema: HandbrakeSchema, family: str | None, base_ref: str | None, behaviours: ResolvedBehaviours | None
) -> list[str]:
    """`--encoder` flags for a run without settings: the 8-bit variant when the GPU cannot do 10-bit."""
    eight_bit_only = behaviours is not None and behaviours.eight_bit_only
    return base_encoder_args(schema, family, base_ref, eight_bit_only=eight_bit_only)


def log_ten_bit_fallback(
    schema: HandbrakeSchema,
    family: str | None,
    base_ref: str | None,
    behaviours: ResolvedBehaviours | None,
) -> None:
    """Log at INFO when a plain run drops a 10-bit base to 8-bit."""
    if behaviours is None or not behaviours.eight_bit_only or family is None:
        return
    if needs_ten_bit(schema, family, base_ref, {}):
        logger.info("10-bit not verified on this GPU for %s; encoding at 8-bit (Allow 8-bit)", family)


def without_language_fill(behaviours: ResolvedBehaviours | None) -> ResolvedBehaviours | None:
    """The behaviours for a profile without settings, whose language lists are its base preset's on every encoder."""
    if behaviours is None:
        return None
    return behaviours.model_copy(update={"audio_languages": None, "subtitle_languages": None})


def fills_languages(settings: HandbrakeSettings, behaviours: ResolvedBehaviours | None) -> bool:
    """Whether the preferred language lists fill a key the profile leaves unset."""
    if behaviours is None:
        return False
    return bool(language_fill(settings, behaviours.audio_languages, behaviours.subtitle_languages))


def log_language_fill(settings: HandbrakeSettings, behaviours: ResolvedBehaviours | None) -> None:
    """Log at INFO the language lists taken from preferences, when any fill applies."""
    if behaviours is None or not fills_languages(settings, behaviours):
        return
    audio = ",".join(behaviours.audio_languages or []) or "-"
    subtitle = ",".join(behaviours.subtitle_languages or []) or "-"
    logger.info("language lists from preferences: audio=%s subtitle=%s", audio, subtitle)


_BASE_PRESET_CHOICE = "tracks=base-preset"


def describe_subtitles(preset: Mapping[str, Any] | None) -> str:
    """The subtitle choice a materialised preset makes, in one log-friendly line; the base preset's for a plain run.

    A missing key reads as libhb's template default: no track selected, nothing burned, no foreign-audio scan."""
    if preset is None:
        return _BASE_PRESET_CHOICE
    selection = preset.get("SubtitleTrackSelectionBehavior", "none")
    burn = preset.get("SubtitleBurnBehavior", "none")
    scan = "on" if preset.get("SubtitleAddForeignAudioSearch", False) else "off"
    return f"tracks={selection} burn={burn} foreign_audio_search={scan}"


def describe_audio(preset: Mapping[str, Any] | None) -> str:
    """The audio choice a materialised preset makes: selection, the codecs passed through, the fallback encoder."""
    if preset is None:
        return _BASE_PRESET_CHOICE
    selection = preset.get("AudioTrackSelectionBehavior", "none")
    passthru = ",".join(codec.removeprefix("copy:") for codec in preset.get("AudioCopyMask", [])) or "-"
    fallback = preset.get("AudioEncoderFallback", "none")
    return f"tracks={selection} passthru={passthru} fallback={fallback}"


def log_track_choice(preset: Mapping[str, Any] | None) -> None:
    """Log at INFO the subtitle and audio selection this encode runs with, so a job log answers "where did my
    subtitles go" without the preset file."""
    logger.info("subtitle selection: %s", describe_subtitles(preset))
    logger.info("audio selection: %s", describe_audio(preset))


def write_preset_file(work_dir: Path, preset_file: dict[str, Any]) -> Path:
    """Write the preset file as `arm-preset.json` in `work_dir` and return its path."""
    path = work_dir / PRESET_FILE_NAME
    path.write_text(json.dumps(preset_file))
    return path
