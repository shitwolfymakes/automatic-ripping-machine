"""0083_task_encoder_choice: three nullable claim-outcome columns on transcode_tasks."""

from __future__ import annotations

from tests.test_migration_chain import _render_sql

_PARENT = "0082_session_tick_one_version"
_REV = "0083_task_encoder_choice"


def test_0083_adds_the_claim_outcome_columns() -> None:
    sql = _render_sql(_PARENT, _REV)
    for column in ("encoder", "encoder_device", "cpu_fallback_reason"):
        assert f"ALTER TABLE transcode_tasks ADD COLUMN {column} VARCHAR" in sql


def test_0083_downgrade_drops_them() -> None:
    sql = _render_sql(_REV, _PARENT, downgrade=True)
    for column in ("encoder", "encoder_device", "cpu_fallback_reason"):
        assert f"ALTER TABLE transcode_tasks DROP COLUMN {column}" in sql
