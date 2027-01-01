"""What the review of an imported ARM profile file says: a free name and the differences on this install."""

from __future__ import annotations

from collections.abc import Collection
from itertools import count

from arm_common.enums import TranscodeTool
from arm_common.handbrake_schema.types import HandbrakeSchema
from arm_common.schemas import SettingIssue, TranscodePresetCreateRequest


def free_name(name: str, taken: Collection[str]) -> str:
    """The name, or the name with `(imported)`, `(imported 2)`... when a profile here already has it."""
    if name not in taken:
        return name
    suffixes = ("(imported)" if n == 1 else f"(imported {n})" for n in count(1))
    return next(candidate for suffix in suffixes if (candidate := f"{name} {suffix}") not in taken)


def version_warnings(exported: str | None, schema: HandbrakeSchema | None) -> list[str]:
    if exported is None or schema is None or exported == schema.handbrake_tag:
        return []
    return [f"Exported with HandBrake {exported}; this ARM uses {schema.handbrake_tag}. Some settings may differ."]


def unknown_base_issues(profile: TranscodePresetCreateRequest, schema: HandbrakeSchema | None) -> list[SettingIssue]:
    """The issue of a base preset this HandBrake does not have."""
    ref = profile.preset_ref
    if profile.tool != TranscodeTool.HANDBRAKE or ref is None or schema is None or ref in schema.builtin_presets:
        return []
    return [SettingIssue(key="preset_ref", code="unknown_base_preset", message=f"{ref!r} is not a built-in preset")]
