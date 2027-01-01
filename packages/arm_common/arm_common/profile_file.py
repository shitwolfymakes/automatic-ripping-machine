"""Writes a transcode profile as a file for another ARM install, and reads one back. Does no I/O."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ValidationError

from arm_common.encoders import get_encoder
from arm_common.handbrake_schema.family_bases import STOCK_GPU_BASES
from arm_common.models import TranscodePreset
from arm_common.schemas.handbrake import HandbrakeSettings
from arm_common.schemas.profile_file import TranscodeProfileFile
from arm_common.schemas.sessions import TranscodePresetCreateRequest
from arm_common.shared_extra_args import encoder_options_reach_files, reaches_files
from arm_common.transcode_behaviours import PresetBehaviours

PROFILE_FORMAT = "arm-transcode-profile"
PROFILE_VERSION = 1
# The settings that hold an encoder option string: every encoder's, and x264's advanced options.
_ENCODER_OPTION_KEYS = ("VideoOptionExtra", "x264Option")
# The parts of a profile that are objects of their own, with the model naming their keys.
_NESTED: dict[str, type[BaseModel]] = {"handbrake_settings": HandbrakeSettings, "behaviours": PresetBehaviours}


class ProfileFileNotReadable(ValueError):
    """The profile file cannot be imported. The message is shown to the user."""


def is_profile_file(body: Any) -> bool:
    return isinstance(body, dict) and body.get("format") == PROFILE_FORMAT


def _exported_family_bases(preset: TranscodePreset) -> dict[str, str] | None:
    """The stored bases. A stock base preset without any exports as empty: null would let ARM fill them in."""
    if preset.family_bases is None and preset.preset_ref in STOCK_GPU_BASES:
        return {}
    return preset.family_bases


def export_profile(preset: TranscodePreset, handbrake_version: str | None) -> TranscodeProfileFile:
    """The file for a stored profile, without anything that belongs to this install (id, owner, dates)."""
    fields = {name: getattr(preset, name) for name in TranscodePresetCreateRequest.model_fields}
    fields["family_bases"] = _exported_family_bases(preset)
    return TranscodeProfileFile(
        handbrake_version=handbrake_version, profile=TranscodePresetCreateRequest.model_validate(fields)
    )


def _check_version(version: Any) -> None:
    if type(version) is not int or version < 1:
        raise ProfileFileNotReadable("The profile file has no valid version")
    if version > PROFILE_VERSION:
        raise ProfileFileNotReadable("This profile was exported by a newer ARM. Update ARM to import it.")


def _known_part(model: type[BaseModel], part: dict[str, Any], prefix: str = "") -> tuple[dict[str, Any], list[str]]:
    """The keys of `part` the model has, and the names of the others."""
    known = {key: value for key, value in part.items() if key in model.model_fields}
    return known, [f"{prefix}{key}" for key in part if key not in known]


def _known_profile(raw: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """The profile's keys this ARM knows, and the names of the ones it does not."""
    profile, unknown = _known_part(TranscodePresetCreateRequest, raw)
    for name, model in _NESTED.items():
        if isinstance(profile.get(name), dict):
            profile[name], more = _known_part(model, profile[name], f"{name}.")
            unknown += more
    return profile, unknown


def _validated(profile: dict[str, Any]) -> TranscodePresetCreateRequest:
    try:
        request = TranscodePresetCreateRequest.model_validate(profile)
        get_encoder(request.encoder)
    except ValidationError as exc:
        first = exc.errors()[0]
        field = ".".join(str(part) for part in first["loc"])
        raise ProfileFileNotReadable(f"The profile file is not valid: {field}: {first['msg']}") from exc
    except ValueError as exc:
        raise ProfileFileNotReadable(f"The profile file is not valid: {exc}") from exc
    return request


def _engines(profile: TranscodePresetCreateRequest) -> tuple[str, ...]:
    """The engines that may run the profile: an `any_*` encoder runs on HandBrake, or on ffmpeg with an AMD GPU."""
    spec = get_encoder(profile.encoder)
    return ("handbrake", "ffmpeg_vaapi") if spec.kind == "any" else (spec.engine,)


def _drop_unsafe_arguments(profile: TranscodePresetCreateRequest) -> list[str]:
    """Clear extra arguments that could reach other files; the warning shows them, to add by hand if wanted."""
    text = profile.extra_args
    if not text or not any(reaches_files(text, engine) for engine in _engines(profile)):
        return []
    profile.extra_args = None
    return [f"Extra arguments left out because they can read or write other files: {text}"]


def _drop_unsafe_encoder_options(profile: TranscodePresetCreateRequest) -> list[str]:
    """Remove encoder option strings that can read or write other files, such as an x265 `csv=` log."""
    if profile.handbrake_settings is None:
        return []
    warnings = []
    for block in profile.handbrake_settings.encoders.values():
        for key in _ENCODER_OPTION_KEYS:
            options = block.get(key)
            if isinstance(options, str) and encoder_options_reach_files(options):
                del block[key]
                warnings.append(f"Encoder options left out because they can read or write other files: {options}")
    return warnings


def read_profile_file(body: dict[str, Any]) -> tuple[TranscodeProfileFile, list[str]]:
    """The file's profile and what was left out of it. Raises ProfileFileNotReadable."""
    _check_version(body.get("version"))
    raw = body.get("profile")
    if not isinstance(raw, dict):
        raise ProfileFileNotReadable("The file has no profile")
    known, unknown = _known_profile(raw)
    profile = _validated(known)
    warnings = [f"Not known to this ARM, left out: {', '.join(unknown)}"] if unknown else []
    warnings += _drop_unsafe_arguments(profile) + _drop_unsafe_encoder_options(profile)
    version = body.get("handbrake_version")
    file = TranscodeProfileFile(handbrake_version=version if isinstance(version, str) else None, profile=profile)
    return file, warnings
