"""0084_tv_auto_apply: config.tv_auto_apply starts from episode_auto_apply and episode_auto_pick_best is renamed.
The data copy is executed against in-memory SQLite by value."""

from __future__ import annotations

import re
import sqlite3

import pytest

from arm_common import Config
from tests.test_migration_chain import _render_sql

_PARENT = "0082_session_tick_one_version"
_REV = "0084_tv_auto_apply"


def test_0084_adds_the_column_not_null_true() -> None:
    sql = _render_sql(_PARENT, _REV)
    assert "ALTER TABLE config ADD COLUMN tv_auto_apply BOOLEAN DEFAULT true NOT NULL" in sql
    column = Config.__table__.columns["tv_auto_apply"]  # type: ignore[attr-defined]
    assert not column.nullable and column.server_default is not None


@pytest.mark.parametrize("episode_value", [1, 0])
def test_0084_copies_episode_auto_apply(episode_value: int) -> None:
    sql = _render_sql(_PARENT, _REV)
    stmt = re.search(r"UPDATE config SET tv_auto_apply.*?;", sql, re.DOTALL)
    assert stmt is not None
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE config (id INTEGER, episode_auto_apply BOOLEAN, tv_auto_apply BOOLEAN DEFAULT 1)")
    conn.execute("INSERT INTO config (id, episode_auto_apply) VALUES (1, ?)", (episode_value,))
    conn.execute(stmt.group(0))
    assert conn.execute("SELECT tv_auto_apply FROM config").fetchone() == (episode_value,)


def test_0084_renames_pick_best() -> None:
    sql = _render_sql(_PARENT, _REV)
    assert "ALTER TABLE config RENAME episode_auto_pick_best TO tv_auto_pick_best" in sql
    assert "tv_auto_pick_best" in Config.__table__.columns  # type: ignore[attr-defined]
    assert "episode_auto_pick_best" not in Config.__table__.columns  # type: ignore[attr-defined]


def test_0084_downgrade() -> None:
    sql = _render_sql(_REV, _PARENT, downgrade=True)
    assert "ALTER TABLE config RENAME tv_auto_pick_best TO episode_auto_pick_best" in sql
    assert "ALTER TABLE config DROP COLUMN tv_auto_apply" in sql
