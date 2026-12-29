"""Tests for arm_transcode.picture_limit: the maximum picture size a preset asks for."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from arm_common import ContainerFormat, MediaType
from arm_common.enums import TranscodeTool
from arm_common.handbrake_schema.loader import load_schema
from arm_common.schemas import TranscodePresetView
from arm_common.schemas.handbrake import HandbrakeSettings
from arm_transcode import picture_limit as module
from arm_transcode.picture_limit import Size, picture_limit

_FIXTURE = Path(__file__).parents[3] / "packages/arm_common/tests/fixtures/handbrake-schema-1.11.1.json"


def _preset(preset_ref: str | None, common: dict | None = None) -> TranscodePresetView:
    return TranscodePresetView(
        id="tpr",
        name="n",
        media_type=MediaType.MOVIE,
        is_builtin=False,
        tool=TranscodeTool.HANDBRAKE,
        preset_ref=preset_ref,
        handbrake_settings=None if common is None else HandbrakeSettings(common=common),
        family_bases=None,
        behaviours=None,
        imported=False,
        container=ContainerFormat.MKV,
        encoder="any_h265",
        extra_args=None,
        created_by_user_id=None,
        created_at=None,
        updated_at=None,
    )


@pytest.fixture
def baked_schema(monkeypatch):
    schema = load_schema(json.loads(_FIXTURE.read_text()))
    monkeypatch.setattr(module, "load_baked_schema", lambda: schema)


@pytest.mark.parametrize(
    ("preset_ref", "common", "expected"),
    [
        ("H.265 MKV 1080p30", None, Size(1920, 1080)),
        ("H.265 MKV 2160p60 4K", None, Size(3840, 2160)),
        ("H.265 MKV 1080p30", {"PictureWidth": 1280, "PictureHeight": 720}, Size(1280, 720)),
        (None, {"PictureHeight": 720}, Size(0, 720)),
        (None, None, Size(0, 0)),
        ("Production Standard", None, Size(0, 0)),
    ],
)
def test_limit_is_the_presets_effective_maximum_size(baked_schema, preset_ref, common, expected):
    assert picture_limit(_preset(preset_ref, common)) == expected


def test_unknown_base_preset_means_no_limit(baked_schema, caplog):
    """The VAAPI engine never needed the base preset to exist, so a bad name must not start failing encodes."""
    assert picture_limit(_preset("No Such Preset")) == Size(0, 0)
    assert "No Such Preset" in caplog.text


def test_image_without_a_schema_means_no_limit(monkeypatch):
    monkeypatch.setattr(module, "load_baked_schema", lambda: None)
    assert picture_limit(_preset("H.265 MKV 1080p30")) == Size(0, 0)
