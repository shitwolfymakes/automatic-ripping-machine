"""0094_rip_auto_skip_percent: the Auto rip method's threshold on config (NOT NULL, default 25) and on jobs
(nullable, left NULL on existing rows). Rendered offline like test_migration_chain."""

from __future__ import annotations

from arm_common import Config, Job
from tests.test_migration_chain import _render_sql

_PARENT = "0093_languages_ten_bit"
_REV = "0094_rip_auto_skip_percent"


def test_0094_adds_the_columns_and_fills_no_job() -> None:
    sql = _render_sql(_PARENT, _REV)
    assert "ALTER TABLE config ADD COLUMN rip_auto_skip_percent INTEGER DEFAULT '25' NOT NULL" in sql
    assert "ALTER TABLE jobs ADD COLUMN rip_auto_skip_percent INTEGER;" in sql
    assert "UPDATE jobs" not in sql


def test_0094_downgrade_drops_them() -> None:
    sql = _render_sql(_REV, _PARENT, downgrade=True)
    for table in ("config", "jobs"):
        assert f"ALTER TABLE {table} DROP COLUMN rip_auto_skip_percent" in sql


def test_0094_matches_the_models() -> None:
    config = Config.__table__.columns["rip_auto_skip_percent"]  # type: ignore[attr-defined]
    assert not config.nullable
    assert config.server_default.arg == "25"
    assert Job.__table__.columns["rip_auto_skip_percent"].nullable  # type: ignore[attr-defined]
