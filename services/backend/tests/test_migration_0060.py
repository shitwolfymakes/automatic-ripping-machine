"""0060_config_max_parallel_stages: a NOT NULL column with a DB default of 1, so existing rows get 1."""

from __future__ import annotations

from arm_common import Config
from tests.test_migration_chain import _render_sql

_PARENT = "0059_task_side_gpu_claims"
_REV = "0060_config_max_parallel_stages"


def test_0060_adds_the_column_not_null_with_a_default_of_one() -> None:
    sql = _render_sql(_PARENT, _REV)
    assert "ALTER TABLE config ADD COLUMN max_parallel_stages INTEGER DEFAULT '1' NOT NULL" in sql


def test_0060_matches_the_model() -> None:
    column = Config.__table__.columns["max_parallel_stages"]  # type: ignore[attr-defined]
    assert not column.nullable
    assert column.server_default is not None
    assert column.server_default.arg == "1"


def test_0060_downgrade_drops_the_column() -> None:
    sql = _render_sql(_REV, _PARENT, downgrade=True)
    assert "ALTER TABLE config DROP COLUMN max_parallel_stages" in sql
