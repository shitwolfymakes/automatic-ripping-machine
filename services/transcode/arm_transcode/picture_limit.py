"""The maximum picture size a preset asks for, for an engine HandBrake does not size pictures for."""

from __future__ import annotations

import logging
from typing import NamedTuple

from arm_common.handbrake_schema.effective import UnknownBasePreset, effective_value
from arm_common.schemas import TranscodePresetView
from arm_common.schemas.handbrake import HandbrakeSettings

from arm_transcode.schema_file import load_baked_schema

logger = logging.getLogger("arm_transcode.picture_limit")


class Size(NamedTuple):
    width: int
    height: int


# HandBrake writes "no maximum" as 0.
NO_LIMIT = Size(0, 0)


def picture_limit(preset: TranscodePresetView) -> Size:
    """The preset's own maximum size, else its base preset's. A side of 0 is unlimited."""
    schema = load_baked_schema()
    if schema is None:
        return NO_LIMIT
    settings = preset.handbrake_settings or HandbrakeSettings()
    try:
        return Size(
            effective_value(schema, preset.preset_ref, settings, "PictureWidth"),
            effective_value(schema, preset.preset_ref, settings, "PictureHeight"),
        )
    except UnknownBasePreset as exc:
        logger.warning("no maximum picture size for this encode: %s", exc)
        return NO_LIMIT
