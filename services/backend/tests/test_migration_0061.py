"""0061_drop_rip_preset_identification_mode: the unread column goes away,
and the downgrade restores it NOT NULL with existing rows set to 'required'."""

from __future__ import annotations

from arm_common import RipPreset
from tests.test_migration_chain import _render_sql

_PARENT = "0060_config_max_parallel_stages"
_REV = "0061_drop_rip_preset_identification_mode"


def test_0061_drops_the_column() -> None:
    sql = _render_sql(_PARENT, _REV)
    assert "ALTER TABLE rip_presets DROP COLUMN identification_mode" in sql


def test_0061_matches_the_model() -> None:
    assert "identification_mode" not in RipPreset.__table__.columns  # type: ignore[attr-defined]


def test_0061_downgrade_restores_the_column_then_drops_its_default() -> None:
    sql = _render_sql(_REV, _PARENT, downgrade=True)
    add = sql.index("ALTER TABLE rip_presets ADD COLUMN identification_mode VARCHAR DEFAULT 'required' NOT NULL")
    drop_default = sql.index("ALTER TABLE rip_presets ALTER COLUMN identification_mode DROP DEFAULT")
    assert add < drop_default
