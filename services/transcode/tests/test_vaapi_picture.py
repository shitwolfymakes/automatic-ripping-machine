"""Tests for arm_transcode.engines.vaapi_picture: the size, padding and bit depth of a VAAPI encode."""

from __future__ import annotations

import pytest

from arm_common.encoders import get_encoder
from arm_transcode.engines import vaapi_picture
from arm_transcode.engines.vaapi_picture import (
    Picture,
    filter_chain,
    fit_within,
    plan_picture,
    supports_ten_bit,
    trim_args,
)
from arm_transcode.picture_limit import NO_LIMIT, Size
from arm_transcode.tool_run import ToolResult

H264, H265, AV1 = (get_encoder(f"vaapi_{codec}") for codec in ("h264", "h265", "av1"))


@pytest.mark.parametrize(
    ("size", "limit", "expected"),
    [
        (Size(3840, 2160), Size(1920, 1080), Size(1920, 1080)),
        (Size(3840, 1600), Size(1920, 1080), Size(1920, 800)),
        (Size(4096, 2160), Size(3840, 2160), Size(3840, 2024)),  # 2025 is odd
        (Size(1440, 1080), Size(1280, 720), Size(960, 720)),
        (Size(720, 576), Size(1920, 1080), Size(720, 576)),  # never enlarged
        (Size(1920, 1080), Size(1920, 1080), Size(1920, 1080)),
        (Size(3840, 2160), NO_LIMIT, Size(3840, 2160)),
        (Size(3840, 2160), Size(0, 720), Size(1280, 720)),
        (Size(3840, 2160), Size(1280, 0), Size(1280, 720)),
        (Size(853, 480), Size(1920, 1080), Size(853, 480)),
    ],
)
def test_fit_within_shrinks_to_the_limit_and_keeps_the_shape(size, limit, expected):
    assert fit_within(size, limit) == expected


def test_h265_is_padded_to_the_block_size_and_trimmed_back():
    picture = plan_picture(Size(1920, 1080), NO_LIMIT, H265, ten_bit=False)
    assert picture == Picture(scale=None, pad=Size(1920, 1088), trim=Size(0, 8), pixel_format="nv12")


def test_pal_h265_is_padded_sideways():
    picture = plan_picture(Size(720, 576), NO_LIMIT, H265, ten_bit=False)
    assert (picture.pad, picture.trim) == (Size(768, 576), Size(48, 0))


def test_the_scaled_size_is_the_one_padded():
    picture = plan_picture(Size(3840, 2160), Size(1920, 1080), H265, ten_bit=True)
    assert picture == Picture(scale=Size(1920, 1080), pad=Size(1920, 1088), trim=Size(0, 8), pixel_format="p010")


def test_an_odd_h265_size_trims_to_an_even_one():
    """H.265 stores the trim in pairs of pixels, so 853 becomes 852 rather than a rejected value."""
    picture = plan_picture(Size(853, 480), NO_LIMIT, H265, ten_bit=False)
    assert (picture.pad, picture.trim) == (Size(896, 480), Size(44, 0))


@pytest.mark.parametrize(
    ("spec", "size"),
    [(H264, Size(1920, 1080)), (AV1, Size(1920, 1080)), (H265, Size(3840, 2160)), (H265, Size(1920, 800))],
)
def test_no_padding_where_the_encoder_already_writes_the_right_size(spec, size):
    picture = plan_picture(size, NO_LIMIT, spec, ten_bit=False)
    assert (picture.pad, picture.trim) == (None, None)


def test_filter_chain_scales_then_pads_then_uploads():
    picture = Picture(scale=Size(1920, 1080), pad=Size(1920, 1088), trim=Size(0, 8), pixel_format="p010")
    assert filter_chain(picture) == "scale=1920:1080:flags=lanczos,pad=1920:1088:0:0,format=p010,hwupload"


def test_filter_chain_without_scaling_or_padding_only_uploads():
    picture = Picture(scale=None, pad=None, trim=None, pixel_format="nv12")
    assert filter_chain(picture) == "format=nv12,hwupload"


def test_trim_args_name_both_edges():
    picture = Picture(scale=None, pad=Size(768, 576), trim=Size(48, 0), pixel_format="nv12")
    assert trim_args(picture) == ["-bsf:v", "hevc_metadata=crop_right=48:crop_bottom=0"]


def test_trim_args_are_empty_without_padding():
    assert trim_args(Picture(scale=None, pad=None, trim=None, pixel_format="nv12")) == []


@pytest.mark.parametrize(("returncode", "supported"), [(0, True), (218, False)])
def test_ten_bit_support_is_what_a_trial_encode_says(monkeypatch, returncode, supported):
    calls = []

    def fake_run_tool(argv, timeout):
        calls.append(argv)
        return ToolResult(returncode, "", "No usable encoding profile found")

    monkeypatch.setattr(vaapi_picture, "run_tool", fake_run_tool)
    assert supports_ten_bit(H265, "/dev/dri/renderD129") is supported
    argv = calls[0]
    assert argv[argv.index("-vaapi_device") + 1] == "/dev/dri/renderD129"
    assert argv[argv.index("-c:v") + 1] == "hevc_vaapi"
    assert argv[argv.index("-vf") + 1] == "format=p010,hwupload"


def test_h264_is_never_tried_in_ten_bit(monkeypatch):
    """No AMD card encodes 10-bit H.264, so there is nothing to try."""

    def must_not_run(argv, timeout):
        raise AssertionError("no trial encode expected")

    monkeypatch.setattr(vaapi_picture, "run_tool", must_not_run)
    assert supports_ten_bit(H264, "/dev/dri/renderD128") is False
