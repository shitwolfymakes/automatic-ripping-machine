"""0095_rip_auto_full_disc_percent: the Auto threshold turned round, from the unticked share that rips title by
title to the ticked share that rips the whole disc. Rendered offline like test_migration_chain."""

from __future__ import annotations

from arm_common import Config, Job
from tests.test_migration_chain import _render_sql

_PARENT = "0094_rip_auto_skip_percent"
_REV = "0095_rip_auto_full_disc_percent"


def test_0095_renames_both_columns() -> None:
    sql = _render_sql(_PARENT, _REV)
    for table in ("config", "jobs"):
        assert f"ALTER TABLE {table} RENAME rip_auto_skip_percent TO rip_auto_full_disc_percent" in sql


def test_0095_turns_the_values_round_and_moves_the_default_to_50() -> None:
    sql = _render_sql(_PARENT, _REV)
    assert "UPDATE config SET rip_auto_full_disc_percent = CASE WHEN rip_auto_full_disc_percent = 25 THEN 50" in sql
    assert "ELSE 100 - rip_auto_full_disc_percent END" in sql
    assert "ALTER TABLE config ALTER COLUMN rip_auto_full_disc_percent SET DEFAULT '50'" in sql
    # A job keeps the choice it was created with: its value turned round, NULL left NULL.
    assert "UPDATE jobs SET rip_auto_full_disc_percent = 100 - rip_auto_full_disc_percent" in sql
    assert "WHERE rip_auto_full_disc_percent IS NOT NULL" in sql


def test_0095_downgrade_turns_them_back() -> None:
    sql = _render_sql(_REV, _PARENT, downgrade=True)
    for table in ("config", "jobs"):
        assert f"ALTER TABLE {table} RENAME rip_auto_full_disc_percent TO rip_auto_skip_percent" in sql
    assert "ALTER TABLE config ALTER COLUMN rip_auto_full_disc_percent SET DEFAULT '25'" in sql


def test_0095_matches_the_models() -> None:
    config = Config.__table__.columns["rip_auto_full_disc_percent"]  # type: ignore[attr-defined]
    assert not config.nullable
    assert config.server_default.arg == "50"
    assert Job.__table__.columns["rip_auto_full_disc_percent"].nullable  # type: ignore[attr-defined]
