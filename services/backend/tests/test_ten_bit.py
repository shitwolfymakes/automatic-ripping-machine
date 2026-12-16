"""The Require 10-bit rule and the HandBrake schema wait (arm_backend.ten_bit)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest

from arm_backend.ten_bit import (
    SCHEMA_WAIT_DETAIL,
    claimed_device_lacks_ten_bit,
    preset_needs_ten_bit,
    requires_ten_bit_on,
    schema_wait_refusal,
    ten_bit_refusal,
)
from arm_common import Gpu, GpuStatus, GpuVendor, TranscodePreset
from arm_common.enums import ContainerFormat, MediaType, TenBitBehaviour, TranscodeTool
from arm_common.handbrake_schema.family_bases import STOCK_GPU_BASES
from arm_common.transcode_behaviours import GlobalBehaviours
from tests._fakes import FakeSession
from tests._hb_schema import fixture_schema

BASE = "H.265 MKV 1080p30"
REQUIRE = GlobalBehaviours(ten_bit=TenBitBehaviour.REQUIRE_10BIT)


def _preset(
    settings: dict[str, Any] | None = None,
    *,
    tool: TranscodeTool = TranscodeTool.HANDBRAKE,
    preset_ref: str | None = BASE,
    behaviours: dict[str, Any] | None = None,
) -> TranscodePreset:
    return TranscodePreset(
        id="tpr_x",
        name="p",
        media_type=MediaType.MOVIE,
        is_builtin=False,
        tool=tool,
        preset_ref=preset_ref,
        container=ContainerFormat.MKV,
        encoder="any_h265",
        handbrake_settings=settings,
        family_bases=STOCK_GPU_BASES[BASE],
        behaviours=behaviours,
    )


def _ten_bit_block(family: str = "nvenc_h265") -> dict[str, Any]:
    return {"common": {}, "encoders": {family: {"bit_depth": 10}}}


def _nvenc(*kinds: str) -> Gpu:
    return Gpu(
        id="gpu_0",
        vendor=GpuVendor.NVENC,
        device_path="nvidia://0",
        encoder_kinds=list(kinds),
        status=GpuStatus.AVAILABLE,
        probed_at=datetime.now(UTC),
    )


def test_schema_wait_holds_only_a_handbrake_profile_with_settings() -> None:
    assert schema_wait_refusal(_preset(_ten_bit_block()), None) == SCHEMA_WAIT_DETAIL
    assert schema_wait_refusal(_preset(_ten_bit_block()), fixture_schema()) is None
    assert schema_wait_refusal(_preset(None), None) is None
    assert schema_wait_refusal(_preset({"common": {}, "encoders": {}}), None) is None
    assert schema_wait_refusal(_preset(_ten_bit_block(), tool=TranscodeTool.NONE), None) is None


@pytest.mark.parametrize(
    ("settings", "family", "expected"),
    [
        (_ten_bit_block(), "nvenc_h265", True),
        (None, "nvenc_h265", False),  # the stock NVENC base is 8-bit
        (None, "x265", True),  # the profile's own base encodes x265_10bit
        ({"common": {}, "encoders": {"x265": {"bit_depth": 8}}}, "x265", False),
    ],
)
def test_preset_needs_ten_bit_resolves_the_family_depth(
    settings: dict[str, Any] | None, family: str, expected: bool
) -> None:
    assert preset_needs_ten_bit(fixture_schema(), _preset(settings), family) is expected


def test_preset_needs_ten_bit_is_false_for_other_tools_and_unknown_bases() -> None:
    assert (
        preset_needs_ten_bit(fixture_schema(), _preset(_ten_bit_block(), tool=TranscodeTool.NONE), "nvenc_h265")
        is False
    )
    unknown = _preset(None, preset_ref="No Such Preset")
    unknown.family_bases = None
    assert preset_needs_ten_bit(fixture_schema(), unknown, "x265") is False


def test_requires_ten_bit_on_an_eight_bit_device_under_require() -> None:
    preset = _preset(_ten_bit_block())
    assert requires_ten_bit_on(fixture_schema(), preset, REQUIRE, "h265", _nvenc("h265")) is True
    assert requires_ten_bit_on(fixture_schema(), preset, REQUIRE, "h265", _nvenc("h265", "h265_10")) is False
    assert requires_ten_bit_on(fixture_schema(), preset, GlobalBehaviours(), "h265", _nvenc("h265")) is False


def test_the_profile_override_decides_the_rule() -> None:
    preset = _preset(_ten_bit_block(), behaviours={"ten_bit": "require_10bit"})
    assert requires_ten_bit_on(fixture_schema(), preset, GlobalBehaviours(), "h265", _nvenc("h265")) is True
    preset.behaviours = {"ten_bit": "allow_8bit"}
    assert requires_ten_bit_on(fixture_schema(), preset, REQUIRE, "h265", _nvenc("h265")) is False


def test_no_schema_means_no_ten_bit_rule() -> None:
    assert requires_ten_bit_on(None, _preset(None), REQUIRE, "h265", _nvenc("h265")) is False


async def test_an_unknown_encoder_is_left_to_the_claim() -> None:
    preset = _preset(_ten_bit_block())
    preset.encoder = "vce_h265"
    assert await ten_bit_refusal(FakeSession(), preset, fixture_schema(), lambda _gpu: False) is None
    assert claimed_device_lacks_ten_bit(preset, [_nvenc("h265")], "tsk_1") is False
