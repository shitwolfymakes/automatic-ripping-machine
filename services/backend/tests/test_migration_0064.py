"""0064_tv_session_extras_templates: every TV session, built-in or user-made, gets the show-folder defaults; movie
sessions keep what 0063 gave them and music stays NULL. The UPDATE is executed against in-memory SQLite by value."""

from __future__ import annotations

import json
import re
import sqlite3

from arm_backend.path_template import DEFAULT_TV_EXTRAS_TEMPLATES, default_extras_templates
from arm_common import MediaType
from tests.test_migration_chain import _render_sql

_PARENT = "0063_session_extras_templates"
_REV = "0064_tv_session_extras_templates"


def test_0064_fills_tv_sessions_and_leaves_the_rest() -> None:
    sql = _render_sql(_PARENT, _REV)
    stmts = re.findall(r"UPDATE sessions SET.*?;", sql, re.DOTALL)
    assert len(stmts) == 2
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE sessions (id TEXT, media_type TEXT, transcode_preset_id TEXT, extras_templates TEXT)")
    conn.executemany(
        "INSERT INTO sessions (id, media_type, transcode_preset_id, extras_templates) VALUES (?, ?, ?, ?)",
        [
            ("builtin", "tv", "tpr_a", None),
            ("user", "tv", "tpr_b", None),
            ("rip_only", "tv", None, None),
            ("movie", "movie", "tpr_c", '{"kept": "yes"}'),
            ("music", "music", "tpr_d", None),
        ],
    )
    for stmt in stmts:
        conn.execute(re.sub(r"CAST\((.*?) AS JSONB\)", r"\1", stmt, flags=re.DOTALL))
    got = dict(conn.execute("SELECT id, extras_templates FROM sessions"))
    assert json.loads(got["builtin"]) == DEFAULT_TV_EXTRAS_TEMPLATES
    assert json.loads(got["user"]) == DEFAULT_TV_EXTRAS_TEMPLATES
    assert json.loads(got["rip_only"]) == default_extras_templates(MediaType.TV, False)
    assert json.loads(got["movie"]) == {"kept": "yes"}
    assert got["music"] is None


def test_0064_downgrade_clears_tv_only() -> None:
    sql = _render_sql(_REV, _PARENT, downgrade=True)
    assert "extras_templates = NULL WHERE media_type = 'tv'" in sql
