"""0093_languages_ten_bit: language preference and 10-bit columns on config,
the imported-profile backfill, and the GPU probe reset. Rendered offline like
test_migration_0092, so the DDL and the backfill are checked as SQL text and
the model parity as column metadata."""

from __future__ import annotations

from arm_common import Config, Gpu
from tests.test_migration_chain import _render_sql

_PARENT = "0092_transcode_bases_behaviours"
_REV = "0093_languages_ten_bit"


def test_0093_adds_the_config_columns() -> None:
    sql = _render_sql(_PARENT, _REV)
    assert "ALTER TABLE config ADD COLUMN transcode_ten_bit VARCHAR DEFAULT 'allow_8bit' NOT NULL" in sql
    assert "ALTER TABLE config ADD COLUMN transcode_language_lists VARCHAR DEFAULT 'fill' NOT NULL" in sql
    assert "ALTER TABLE config ADD COLUMN audio_languages VARCHAR[] DEFAULT '{}' NOT NULL" in sql
    assert "ALTER TABLE config ADD COLUMN subtitle_languages VARCHAR[] DEFAULT '{}' NOT NULL" in sql


def test_0093_starts_existing_imports_at_leave() -> None:
    sql = _render_sql(_PARENT, _REV)
    assert '"language_lists": "leave"' in sql and "WHERE imported" in sql
    assert "behaviours->'language_lists' IS NULL" in sql
    # A stored JSON null is not an object; it is replaced, not merged into an array.
    assert "CASE WHEN jsonb_typeof(behaviours) = 'object' THEN behaviours ELSE CAST('{}' AS JSONB) END ||" in sql


def test_0093_clears_gpu_probe_results() -> None:
    sql = _render_sql(_PARENT, _REV)
    update = sql.split("UPDATE gpus")[1].split(";")[0]
    assert "probed_at" in update and "probe_encoder_errors" in update and "encoder_kinds" not in update


def test_0093_adds_probe_encoder_errors() -> None:
    sql = _render_sql(_PARENT, _REV)
    assert "ALTER TABLE gpus ADD COLUMN probe_encoder_errors JSONB DEFAULT '{}' NOT NULL" in sql


def test_0093_downgrade_strips_the_new_override_keys() -> None:
    sql = _render_sql(_REV, _PARENT, downgrade=True)
    for table, column in (
        ("config", "transcode_ten_bit"),
        ("config", "transcode_language_lists"),
        ("config", "audio_languages"),
        ("config", "subtitle_languages"),
        ("gpus", "probe_encoder_errors"),
    ):
        assert f"ALTER TABLE {table} DROP COLUMN {column}" in sql
    assert "- 'language_lists' - 'ten_bit'" in sql
    assert "WHERE jsonb_typeof(behaviours) = 'object'" in sql
    assert "array_remove(array_remove(encoder_kinds, 'h265_10'), 'av1_10')" in sql


def test_0093_matches_the_models() -> None:
    config = Config.__table__.columns  # type: ignore[attr-defined]
    for name, default in (
        ("transcode_ten_bit", "allow_8bit"),
        ("transcode_language_lists", "fill"),
        ("audio_languages", "{}"),
        ("subtitle_languages", "{}"),
    ):
        assert not config[name].nullable
        assert config[name].server_default.arg == default
    errors = Gpu.__table__.columns["probe_encoder_errors"]  # type: ignore[attr-defined]
    assert not errors.nullable
    assert errors.server_default.arg == "{}"
