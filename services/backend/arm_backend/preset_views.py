"""The read side of a transcode preset: the settings normaliser, the host note and the view with its issues.

Pure functions: the router loads the schema and the GPU rows, these decide.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from arm_common import Gpu, GpuVendor, TranscodePreset, TranscodeTool
from arm_common.encoders import get_encoder, gpu_is_eligible
from arm_common.handbrake_schema.effective import UnknownBasePreset
from arm_common.handbrake_schema.family_bases import BUILTIN_VIDEO_POLICY, base_mismatch_issue, missing_base_issue
from arm_common.handbrake_schema.types import HandbrakeSchema
from arm_common.handbrake_schema.validate import validate_settings
from arm_common.schemas import HandbrakeSettings, SettingIssue, TranscodePresetView


def normalise_settings(settings: HandbrakeSettings | None) -> dict[str, Any] | None:
    """The stored form of a preset's settings: empty encoder blocks dropped; None for none or for settings
    with no value in them."""
    if settings is None or settings.is_empty():
        return None
    stored = settings.model_dump()
    stored["encoders"] = {family: block for family, block in stored["encoders"].items() if block}
    return stored


def has_handbrake_settings(preset: TranscodePreset) -> bool:
    """Whether the preset carries any HandBrake setting (an empty dict or empty blocks count as none)."""
    if not preset.handbrake_settings:
        return False
    return not HandbrakeSettings.model_validate(preset.handbrake_settings).is_empty()


def _carries_only_builtin_policy(preset: TranscodePreset) -> bool:
    """Whether the preset's settings are exactly the built-in video policy, as a clone of a built-in holds."""
    settings = HandbrakeSettings.model_validate(preset.handbrake_settings or {})
    return settings.common == BUILTIN_VIDEO_POLICY and not any(settings.encoders.values())


def needs_handbrake_engine(preset: TranscodePreset) -> bool:
    """Whether a user preset has HandBrake settings the ffmpeg VAAPI engine (AMD devices) cannot apply.
    The built-in video policy only restates what that engine already does, so a built-in, or a preset
    carrying nothing but that policy, does not."""
    return not (preset.is_builtin or not has_handbrake_settings(preset) or _carries_only_builtin_policy(preset))


def host_notes(preset: TranscodePreset, gpus: Sequence[Gpu]) -> list[str]:
    """`encodes_on_cpu_here` when the preset has settings only HandBrake can apply (`needs_handbrake_engine`),
    may use a GPU (`any_<codec>`), and no verified non-AMD device on this host can take its codec (AMD
    devices run ffmpeg, so the claim keeps such a preset off them)."""
    if not needs_handbrake_engine(preset):
        return []
    spec = get_encoder(preset.encoder)
    if spec.kind != "any" or spec.codec is None:
        return []
    codec = spec.codec
    if any(gpu.vendor != GpuVendor.VAAPI and gpu_is_eligible(gpu, codec) for gpu in gpus):
        return []
    return ["encodes_on_cpu_here"]


def saved_mismatch(issue: SettingIssue) -> SettingIssue:
    """A base preset issue for a profile saved before ARM refused it: ARM does not convert it."""
    guidance = "so this profile cannot run. Delete it, then import it or create it again."
    return issue.model_copy(update={"message": f"{issue.message}, {guidance}"})


def _base_issue(preset: TranscodePreset, schema: HandbrakeSchema) -> SettingIssue | None:
    """Why a HandBrake profile's base preset cannot run at all: unknown, or made for other encoders."""
    if preset.tool != TranscodeTool.HANDBRAKE:
        return None
    try:
        mismatch = base_mismatch_issue(schema, preset.encoder, preset.preset_ref, preset.family_bases)
    except UnknownBasePreset as error:
        return SettingIssue(key="preset_ref", code="not_in_list", message=str(error))
    return saved_mismatch(mismatch) if mismatch is not None else None


def _issues(preset: TranscodePreset, schema: HandbrakeSchema | None) -> list[SettingIssue]:
    if preset.tool == TranscodeTool.HANDBRAKE:
        settings = HandbrakeSettings.model_validate(preset.handbrake_settings or {})
        missing = missing_base_issue(preset.encoder, preset.preset_ref, has_settings=not settings.is_empty())
        if missing is not None:
            return [saved_mismatch(missing)]
    if schema is None:
        return []
    base_issue = _base_issue(preset, schema)
    if base_issue is not None:
        return [base_issue]
    if not preset.handbrake_settings:
        return []
    return validate_settings(
        schema,
        tool=preset.tool,
        encoder_id=preset.encoder,
        preset_ref=preset.preset_ref,
        family_bases=preset.family_bases,
        settings=HandbrakeSettings.model_validate(preset.handbrake_settings),
    )


def preset_view(preset: TranscodePreset, schema: HandbrakeSchema | None, gpus: Sequence[Gpu]) -> TranscodePresetView:
    """The wire view of a stored preset, with its issues against `schema` (none without one) and its host note."""
    view = TranscodePresetView.model_validate(preset)
    return view.model_copy(update={"issues": _issues(preset, schema), "host_notes": host_notes(preset, gpus)})
