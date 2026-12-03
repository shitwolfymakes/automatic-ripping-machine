"""0053_drop_rip_preset_identification_mode: the unread column goes away,
and the downgrade restores it NOT NULL with existing rows set to 'required'."""

from __future__ import annotations

from arm_common import RipPreset
from tests.test_migration_chain import _render_sql

_PARENT = "0052_config_min_title_length"
_REV = "0053_drop_rip_preset_identification_mode"


def test_0053_drops_the_column() -> None:
    sql = _render_sql(_PARENT, _REV)
    assert "ALTER TABLE rip_presets DROP COLUMN identification_mode" in sql


def test_0053_matches_the_model() -> None:
    assert "identification_mode" not in RipPreset.__table__.columns  # type: ignore[attr-defined]


def test_0053_downgrade_restores_the_column_then_drops_its_default() -> None:
    sql = _render_sql(_REV, _PARENT, downgrade=True)
    add = sql.index("ALTER TABLE rip_presets ADD COLUMN identification_mode VARCHAR DEFAULT 'required' NOT NULL")
    drop_default = sql.index("ALTER TABLE rip_presets ALTER COLUMN identification_mode DROP DEFAULT")
    assert add < drop_default
