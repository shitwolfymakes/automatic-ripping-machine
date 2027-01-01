"""0092_transcode_bases_behaviours: per-family base presets, behaviours and
the import marker on transcode_presets, plus the two behaviour columns on config.
Rendered offline like test_migration_chain, so the DDL and the backfill statements
are checked as SQL text and the model parity as column metadata."""

from __future__ import annotations

import json

from arm_common import Config, TranscodePreset
from arm_common.handbrake_schema.family_bases import STOCK_GPU_BASES
from tests.test_migration_chain import _render_sql, _script_directory

_PARENT = "0090_thediscdb_episode_rank"
_REV = "0092_transcode_bases_behaviours"

# The policy 0092 wrote, frozen in the migration itself: later migrations extend the live constant.
_POLICY_0092 = _script_directory().get_revision(_REV).module._BUILTIN_VIDEO_POLICY

_BUILTIN_IDS = (
    "tpr_builtin_plex_1080p_h265",
    "tpr_builtin_plex_1080p_h265_gpu",
    "tpr_builtin_plex_2160p_hevc",
    "tpr_builtin_tv_plex_1080p_h265",
)


def test_0092_upgrade_adds_the_five_columns() -> None:
    sql = _render_sql(_PARENT, _REV)
    assert "ALTER TABLE transcode_presets ADD COLUMN family_bases JSONB" in sql
    assert "ALTER TABLE transcode_presets ADD COLUMN behaviours JSONB" in sql
    assert "ALTER TABLE transcode_presets ADD COLUMN imported BOOLEAN DEFAULT false NOT NULL" in sql
    assert "ALTER TABLE config ADD COLUMN transcode_deinterlace VARCHAR DEFAULT 'auto' NOT NULL" in sql
    assert "ALTER TABLE config ADD COLUMN transcode_hw_decode VARCHAR DEFAULT 'auto' NOT NULL" in sql
    assert "CREATE TYPE" not in sql


def test_0092_gives_the_builtins_gpu_bases_and_the_video_policy() -> None:
    sql = _render_sql(_PARENT, _REV)
    policy = json.dumps({"common": _POLICY_0092, "encoders": {}})
    for preset_id, preset_ref in (
        ("tpr_builtin_plex_1080p_h265", "H.265 MKV 1080p30"),
        ("tpr_builtin_plex_1080p_h265_gpu", "H.265 MKV 1080p30"),
        ("tpr_builtin_plex_2160p_hevc", "H.265 MKV 2160p60 4K"),
        ("tpr_builtin_tv_plex_1080p_h265", "H.265 MKV 1080p30"),
    ):
        assert preset_id in sql
        assert json.dumps(STOCK_GPU_BASES[preset_ref]) in sql
    assert policy in sql
    assert "'PictureDeinterlaceFilter': 'off'" not in sql  # JSON, not a Python repr
    assert '"PictureDeinterlaceFilter": "off"' in sql


def test_0092_backfills_handbrake_profiles_on_a_stock_base_only() -> None:
    sql = _render_sql(_PARENT, _REV)
    for preset_ref, bases in STOCK_GPU_BASES.items():
        assert f"preset_ref = '{preset_ref}' AND tool = 'handbrake'" in sql
        assert json.dumps(bases) in sql
    assert sql.count("family_bases IS NULL") == len(STOCK_GPU_BASES)
    assert sql.index("ALTER TABLE transcode_presets ADD COLUMN family_bases") < sql.index("UPDATE transcode_presets")


def test_0092_downgrade_drops_the_columns() -> None:
    sql = _render_sql(_REV, _PARENT, downgrade=True)
    for table, column in (
        ("transcode_presets", "family_bases"),
        ("transcode_presets", "behaviours"),
        ("transcode_presets", "imported"),
        ("config", "transcode_deinterlace"),
        ("config", "transcode_hw_decode"),
    ):
        assert f"ALTER TABLE {table} DROP COLUMN {column}" in sql


def test_0092_matches_the_models() -> None:
    presets = TranscodePreset.__table__.columns  # type: ignore[attr-defined]
    assert presets["family_bases"].nullable
    assert presets["behaviours"].nullable
    assert not presets["imported"].nullable
    assert presets["imported"].server_default.arg == "false"
    config = Config.__table__.columns  # type: ignore[attr-defined]
    for name in ("transcode_deinterlace", "transcode_hw_decode"):
        assert not config[name].nullable
        assert config[name].server_default.arg == "auto"
