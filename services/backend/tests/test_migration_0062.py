"""0062_track_roles_widened: stored `other` roles fold into `extra`, on the
track rows and inside the job's identity claims. The tracks rewrite is executed
against in-memory SQLite by value; the JSON rewrite is Postgres-only (jsonb), so
its shape is asserted on the rendered SQL."""

from __future__ import annotations

import re
import sqlite3

from tests.test_migration_chain import _render_sql

_PARENT = "0061_drive_scan_idle_timeout"
_REV = "0062_track_roles_widened"


def _updates(sql: str, table: str) -> list[str]:
    return re.findall(rf"UPDATE {table} SET.*?;", sql, re.DOTALL)


def test_0062_rewrites_other_to_extra_on_tracks() -> None:
    sql = _render_sql(_PARENT, _REV)
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE tracks (id TEXT, role TEXT)")
    conn.executemany(
        "INSERT INTO tracks VALUES (?, ?)",
        [("a", "other"), ("b", "extra"), ("c", "main"), ("d", "trailer"), ("e", None)],
    )
    for stmt in _updates(sql, "tracks"):
        conn.execute(stmt)
    got = dict(conn.execute("SELECT id, role FROM tracks").fetchall())
    assert got == {"a": "extra", "b": "extra", "c": "main", "d": "trailer", "e": None}


def test_0062_rewrites_other_inside_stored_claims() -> None:
    sql = _render_sql(_PARENT, _REV)
    (stmt,) = _updates(sql, "jobs")
    assert "'{identity_claims,sources}'" in stmt
    assert "jsonb_each(s.value -> 'tracks')" in stmt
    assert "t.value ->> 'role' = 'other'" in stmt
    assert """'"extra"'::jsonb""" in stmt
    # Only jobs that hold an `other` role are rewritten.
    assert """LIKE '%"role": "other"%'""" in stmt


def test_0062_downgrade_folds_new_roles_into_extra() -> None:
    sql = _render_sql(_REV, _PARENT, downgrade=True)
    (stmt,) = _updates(sql, "tracks")
    for role in ("featurette", "deleted_scene", "behind_the_scenes", "interview", "short"):
        assert f"'{role}'" in stmt
    assert "'trailer'" not in stmt
