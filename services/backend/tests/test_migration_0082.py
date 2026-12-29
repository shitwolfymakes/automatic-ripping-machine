"""0082_session_tick_one_version: every session takes the value `config.tick_one_version` has, then the global column
goes. The UPDATE is executed against in-memory SQLite by value."""

from __future__ import annotations

import re
import sqlite3

import pytest

from arm_common import Config, Session
from tests.test_migration_chain import _render_sql

_PARENT = "0079_iso_name_hint_source"
_REV = "0082_session_tick_one_version"


def test_0082_adds_the_session_default_not_null_true() -> None:
    sql = _render_sql(_PARENT, _REV)
    assert "ALTER TABLE sessions ADD COLUMN tick_one_version BOOLEAN DEFAULT 'true' NOT NULL" in sql
    assert "ALTER TABLE config DROP COLUMN tick_one_version" in sql


@pytest.mark.parametrize("config_value", [1, 0])
def test_0082_copies_the_global_value_into_every_session(config_value: int) -> None:
    sql = _render_sql(_PARENT, _REV)
    stmt = re.search(r"UPDATE sessions SET tick_one_version.*?;", sql, re.DOTALL)
    assert stmt is not None
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE config (id INTEGER, tick_one_version BOOLEAN)")
    conn.execute("INSERT INTO config VALUES (1, ?)", (config_value,))
    conn.execute("CREATE TABLE sessions (id TEXT, tick_one_version BOOLEAN DEFAULT 1)")
    conn.executemany("INSERT INTO sessions (id) VALUES (?)", [("builtin",), ("user",), ("music",)])
    conn.execute(stmt.group(0))
    assert [v for (v,) in conn.execute("SELECT tick_one_version FROM sessions")] == [config_value] * 3


def test_0082_matches_the_models() -> None:
    assert not Session.__table__.columns["tick_one_version"].nullable  # type: ignore[attr-defined]
    assert "tick_one_version" not in Config.__table__.columns  # type: ignore[attr-defined]


def test_0082_downgrade_restores_the_global_column() -> None:
    sql = _render_sql(_REV, _PARENT, downgrade=True)
    assert "ALTER TABLE config ADD COLUMN tick_one_version BOOLEAN DEFAULT 'true' NOT NULL" in sql
    assert "ALTER TABLE sessions DROP COLUMN tick_one_version" in sql
