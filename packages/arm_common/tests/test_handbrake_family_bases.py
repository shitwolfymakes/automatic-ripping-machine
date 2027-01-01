"""Per-family base presets: which base a family uses and whether the base serves it."""

from __future__ import annotations

from arm_common.handbrake_schema.reach import base_for_family
from arm_common.handbrake_schema.family_bases import (
    STOCK_GPU_BASES,
    base_for_encoder,
    base_serves_family,
    families_by_base,
    family_bases_issues,
)

CPU_BASE = "H.265 MKV 1080p30"
NVENC_BASE = "H.265 NVENC 1080p"


def test_base_for_family_prefers_the_family_base(hb_schema):
    assert base_for_family(CPU_BASE, {"nvenc_h265": NVENC_BASE}, "nvenc_h265") == NVENC_BASE
    assert base_for_family(CPU_BASE, {"nvenc_h265": NVENC_BASE}, "x265") == CPU_BASE
    assert base_for_family(CPU_BASE, None, "nvenc_h265") == CPU_BASE


def test_a_cpu_base_does_not_serve_a_gpu_family(hb_schema):
    assert base_serves_family(hb_schema, CPU_BASE, "x265") is True
    assert base_serves_family(hb_schema, CPU_BASE, "nvenc_h265") is False
    assert base_serves_family(hb_schema, NVENC_BASE, "nvenc_h265") is True
    assert base_serves_family(hb_schema, None, "nvenc_h265") is True


def test_every_stock_gpu_base_exists_and_matches_its_family(hb_schema):
    for bases in STOCK_GPU_BASES.values():
        assert family_bases_issues(hb_schema, bases) == []


def test_a_base_of_another_family_is_an_issue(hb_schema):
    [issue] = family_bases_issues(hb_schema, {"nvenc_h265": CPU_BASE})
    assert issue.code == "base_family_mismatch"
    assert issue.key == "family_bases.nvenc_h265"


def test_an_unknown_base_is_an_issue(hb_schema):
    [issue] = family_bases_issues(hb_schema, {"nvenc_h265": "No Such Preset"})
    assert issue.code == "unknown_base_preset"
    assert issue.key == "family_bases.nvenc_h265"


def test_families_by_base_adds_the_stock_gpu_bases_to_a_presets_own_family(hb_schema):
    by_base = families_by_base(hb_schema)
    assert list(by_base) == list(hb_schema.builtin_presets)
    assert by_base[CPU_BASE] == ["x265", "nvenc_h265", "qsv_h265"]
    assert by_base["H.265 MKV 720p30"] == ["x265"]
    assert by_base[NVENC_BASE] == ["nvenc_h265"]


def test_base_for_encoder_names_a_preset_that_encodes_with_it(hb_schema):
    assert base_for_encoder(hb_schema, "any_h265") == CPU_BASE
    assert base_for_encoder(hb_schema, "nvenc_h265") == NVENC_BASE
    assert base_for_encoder(hb_schema, "nvenc_h264") is None
