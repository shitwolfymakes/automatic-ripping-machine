"""0073_track_roles_widened: stored `other` roles fold into `extra` on the track
rows, executed against in-memory SQLite by value. An `other` inside a job's
stored identity claims is read as `extra` by `TrackClaim` (arm_common tests),
so the migration leaves the JSON alone."""

from __future__ import annotations

import re
import sqlite3

from tests.test_migration_chain import _render_sql

_PARENT = "0076_drive_scanning"
_REV = "0073_track_roles_widened"


def _updates(sql: str, table: str) -> list[str]:
    return re.findall(rf"UPDATE {table} SET.*?;", sql, re.DOTALL)


def test_0073_rewrites_other_to_extra_on_tracks() -> None:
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


def test_0073_leaves_the_jobs_json_alone() -> None:
    assert _updates(_render_sql(_PARENT, _REV), "jobs") == []


def test_0073_downgrade_folds_new_roles_into_extra() -> None:
    sql = _render_sql(_REV, _PARENT, downgrade=True)
    (stmt,) = _updates(sql, "tracks")
    for role in ("featurette", "deleted_scene", "behind_the_scenes", "interview", "short"):
        assert f"'{role}'" in stmt
    assert "'trailer'" not in stmt
