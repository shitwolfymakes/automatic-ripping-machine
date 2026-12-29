"""Wire models of a transcode profile shared between ARM installs as a file."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

from arm_common.schemas.handbrake import ImportParseResponse, SettingIssue
from arm_common.schemas.sessions import TranscodePresetCreateRequest


class TranscodeProfileFile(BaseModel):
    """The file itself. ``profile`` is the request that creates the same profile on another install."""

    format: Literal["arm-transcode-profile"] = "arm-transcode-profile"
    version: int = 1
    handbrake_version: str | None
    profile: TranscodePresetCreateRequest


class SharedProfileView(BaseModel):
    """A profile file as the review step shows it: the profile to create and what is different here."""

    profile: TranscodePresetCreateRequest
    warnings: list[str]
    issues: list[SettingIssue]


class TranscodeImportResponse(ImportParseResponse):
    """What an import file holds: HandBrake presets, or one ARM profile in ``shared``."""

    shared: SharedProfileView | None = None
