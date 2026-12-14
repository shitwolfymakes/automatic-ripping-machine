"""Per-family base presets: which base a family uses and whether the base serves it."""

from __future__ import annotations

from arm_common.handbrake_schema.family_bases import (
    STOCK_GPU_BASES,
    base_for_family,
    base_serves_family,
    family_bases_issues,
)

CPU_BASE = "H.265 MKV 1080p30"
NVENC_BASE = "H.265 NVENC 1080p"


def test_base_for_family_prefers_the_family_base(hb_schema):
    assert base_for_family(hb_schema, CPU_BASE, {"nvenc_h265": NVENC_BASE}, "nvenc_h265") == NVENC_BASE
    assert base_for_family(hb_schema, CPU_BASE, {"nvenc_h265": NVENC_BASE}, "x265") == CPU_BASE
    assert base_for_family(hb_schema, CPU_BASE, None, "nvenc_h265") == CPU_BASE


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
