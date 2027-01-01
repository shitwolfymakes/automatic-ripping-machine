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


def _update(sql: str, table: str) -> str:
    stmt = re.search(rf"UPDATE {table} SET tick_one_version.*?;", sql, re.DOTALL)
    assert stmt is not None
    return stmt.group(0)


def _db(config_rows: list[tuple[int, int]]) -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE config (id INTEGER, tick_one_version BOOLEAN)")
    conn.executemany("INSERT INTO config VALUES (?, ?)", config_rows)
    conn.execute(
        "CREATE TABLE sessions (id TEXT, is_builtin BOOLEAN DEFAULT 0, media_type TEXT, tick_one_version BOOLEAN DEFAULT 1)"
    )
    return conn


@pytest.mark.parametrize("config_value", [1, 0])
def test_0082_copies_the_global_value_into_every_session(config_value: int) -> None:
    conn = _db([(1, config_value)])
    conn.executemany("INSERT INTO sessions (id) VALUES (?)", [("builtin",), ("user",), ("music",)])
    conn.execute(_update(_render_sql(_PARENT, _REV), "sessions"))
    assert [v for (v,) in conn.execute("SELECT tick_one_version FROM sessions")] == [config_value] * 3


def test_0082_with_no_config_row_leaves_the_sessions_on_one_version() -> None:
    """A fresh install seeds its config after the migrations run: the copy must not null the column."""
    conn = _db([])
    conn.execute("INSERT INTO sessions (id) VALUES ('builtin')")
    conn.execute(_update(_render_sql(_PARENT, _REV), "sessions"))
    assert [v for (v,) in conn.execute("SELECT tick_one_version FROM sessions")] == [1]


@pytest.mark.parametrize(
    "sessions, expected",
    [
        pytest.param([("ses_b_movie", 1, "movie", 0), ("ses_a_movie", 1, "movie", 1)], 1, id="first built-in movie"),
        pytest.param([("ses_user", 0, "movie", 0), ("ses_tv", 1, "tv", 0)], 1, id="none: true"),
        pytest.param([("ses_movie", 1, "movie", 0)], 0, id="the one built-in movie"),
    ],
)
def test_0082_downgrade_restores_the_global_value_from_the_first_builtin_movie_session(
    sessions: list[tuple[str, int, str, int]], expected: int
) -> None:
    conn = _db([(1, 1)])
    conn.executemany("INSERT INTO sessions VALUES (?, ?, ?, ?)", sessions)
    conn.execute(_update(_render_sql(_REV, _PARENT, downgrade=True), "config"))
    assert [v for (v,) in conn.execute("SELECT tick_one_version FROM config")] == [expected]


def test_0082_matches_the_models() -> None:
    assert not Session.__table__.columns["tick_one_version"].nullable  # type: ignore[attr-defined]
    assert "tick_one_version" not in Config.__table__.columns  # type: ignore[attr-defined]


def test_0082_downgrade_restores_the_global_column() -> None:
    sql = _render_sql(_REV, _PARENT, downgrade=True)
    assert "ALTER TABLE config ADD COLUMN tick_one_version BOOLEAN DEFAULT 'true' NOT NULL" in sql
    assert "ALTER TABLE sessions DROP COLUMN tick_one_version" in sql
