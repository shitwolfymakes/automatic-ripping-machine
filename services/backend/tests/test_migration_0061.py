"""0061_drive_scan_idle_timeout: a nullable per-drive column, no default (NULL follows the 180 s default)."""

from __future__ import annotations

from arm_common import Drive
from tests.test_migration_chain import _render_sql

_PARENT = "0060_config_min_title_length"
_REV = "0061_drive_scan_idle_timeout"


def test_0061_adds_a_nullable_column_without_a_default() -> None:
    sql = _render_sql(_PARENT, _REV)
    assert "ALTER TABLE drives ADD COLUMN scan_idle_timeout_seconds INTEGER" in sql
    assert "NOT NULL" not in sql
    assert "DEFAULT" not in sql


def test_0061_matches_the_model() -> None:
    column = Drive.__table__.columns["scan_idle_timeout_seconds"]  # type: ignore[attr-defined]
    assert column.nullable
    assert column.server_default is None


def test_0061_downgrade_drops_the_column() -> None:
    sql = _render_sql(_REV, _PARENT, downgrade=True)
    assert "ALTER TABLE drives DROP COLUMN scan_idle_timeout_seconds" in sql
