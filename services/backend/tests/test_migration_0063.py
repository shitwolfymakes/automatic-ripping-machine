"""0063_session_extras_templates: the column is added and every movie session gets the folder defaults, built-in
or user-made; other media types stay NULL. The UPDATE is executed against in-memory SQLite by value."""

from __future__ import annotations

import json
import re
import sqlite3

from arm_backend.path_template import DEFAULT_EXTRAS_TEMPLATES, DEFAULT_EXTRAS_TEMPLATES_NO_PRESET
from tests.test_migration_chain import _render_sql

_PARENT = "0062_track_roles_widened"
_REV = "0063_session_extras_templates"


def test_0063_adds_the_column() -> None:
    sql = _render_sql(_PARENT, _REV)
    assert re.search(r"ALTER TABLE sessions ADD COLUMN extras_templates JSONB", sql)


def test_0063_gives_movie_sessions_the_folder_defaults_and_leaves_tv_alone() -> None:
    sql = _render_sql(_PARENT, _REV)
    stmts = re.findall(r"UPDATE sessions SET.*?;", sql, re.DOTALL)
    assert len(stmts) == 2
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE sessions (id TEXT, media_type TEXT, transcode_preset_id TEXT, extras_templates TEXT)")
    conn.executemany(
        "INSERT INTO sessions (id, media_type, transcode_preset_id) VALUES (?, ?, ?)",
        [
            ("builtin", "movie", "tpr_a"),
            ("user", "movie", "tpr_b"),
            ("rip_only", "movie", None),
            ("tv", "tv", "tpr_c"),
            ("tv_rip_only", "tv", None),
            ("music", "music", "tpr_d"),
        ],
    )
    for stmt in stmts:
        conn.execute(re.sub(r"CAST\((.*?) AS JSONB\)", r"\1", stmt, flags=re.DOTALL))
    got = dict(conn.execute("SELECT id, extras_templates FROM sessions"))
    assert json.loads(got["builtin"]) == DEFAULT_EXTRAS_TEMPLATES
    assert json.loads(got["user"]) == DEFAULT_EXTRAS_TEMPLATES
    assert json.loads(got["rip_only"]) == DEFAULT_EXTRAS_TEMPLATES_NO_PRESET
    assert got["tv"] is None
    assert got["tv_rip_only"] is None
    assert got["music"] is None


def test_0063_downgrade_drops_the_column() -> None:
    sql = _render_sql(_REV, _PARENT, downgrade=True)
    assert "DROP COLUMN extras_templates" in sql
