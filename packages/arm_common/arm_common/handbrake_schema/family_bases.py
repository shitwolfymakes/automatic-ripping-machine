"""Per-family base presets: the built-in a profile starts from for each HandBrake encoder family."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from arm_common.handbrake_schema.effective import UnknownBasePreset
from arm_common.handbrake_schema.reach import base_families
from arm_common.handbrake_schema.types import HandbrakeSchema
from arm_common.schemas.handbrake import SettingIssue

# Stock CPU preset -> {GPU family: the built-in GPU preset of the same resolution tier}.
STOCK_GPU_BASES: dict[str, dict[str, str]] = {
    "H.265 MKV 1080p30": {"nvenc_h265": "H.265 NVENC 1080p", "qsv_h265": "H.265 QSV 1080p"},
    "H.265 MKV 2160p60 4K": {"nvenc_h265": "H.265 NVENC 2160p 4K", "qsv_h265": "H.265 QSV 2160p 4K"},
}

# Video policy the built-in H.265 profiles carry, the picture the stock GPU presets give: source frame
# rate, no deinterlace filter, automatic crop. Carried as common settings it holds on every family base,
# so a run looks the same on any encoder; deinterlacing comes from the deinterlace behaviour instead.
BUILTIN_VIDEO_POLICY: dict[str, Any] = {
    "PictureCropMode": 0,
    "VideoFramerate": "auto",
    "VideoFramerateMode": "vfr",
    "PictureDeinterlaceFilter": "off",
    "PictureCombDetectPreset": "off",
}


def base_for_family(
    schema: HandbrakeSchema,
    preset_ref: str | None,
    family_bases: Mapping[str, str] | None,
    family: str,
) -> str | None:
    """The base preset a run on ``family`` starts from: the family's own base, else the profile's."""
    if family_bases is not None and family in family_bases:
        return family_bases[family]
    return preset_ref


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
