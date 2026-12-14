"""Rules that hold a HandBrake profile back until it can run as configured, shared by the apply gate and the
GPU claim. The caller passes the loaded schema in."""

from __future__ import annotations

from arm_backend.gpu_claim import has_handbrake_settings
from arm_common import TranscodePreset, TranscodeTool
from arm_common.handbrake_schema.types import HandbrakeSchema

SCHEMA_WAIT_DETAIL = "waiting for the HandBrake schema"


def schema_wait_refusal(preset: TranscodePreset, schema: HandbrakeSchema | None) -> str | None:
    """`SCHEMA_WAIT_DETAIL` while no schema is loaded for a HandBrake profile with settings (they cannot be
    checked or applied without one); else None."""
    if preset.tool == TranscodeTool.HANDBRAKE and has_handbrake_settings(preset) and schema is None:
        return SCHEMA_WAIT_DETAIL
    return None
