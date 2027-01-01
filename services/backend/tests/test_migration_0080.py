"""0080_auto_pick_best: the per-media-type "pick the best" switches, NOT NULL and off by default. Rendered offline
like test_migration_chain."""

from __future__ import annotations

from arm_common import Config
from tests.test_migration_chain import _render_sql

_PARENT = "0082_session_tick_one_version"
_REV = "0080_auto_pick_best"


def test_0080_adds_the_auto_pick_best_switches_off_by_default() -> None:
    sql = _render_sql(_PARENT, _REV)
    for name in ("movie_auto_pick_best", "episode_auto_pick_best"):
        assert f"ALTER TABLE config ADD COLUMN {name} BOOLEAN DEFAULT false NOT NULL" in sql
    # 0084 renamed episode_auto_pick_best to tv_auto_pick_best; the model carries the current names.
    for name in ("movie_auto_pick_best", "tv_auto_pick_best"):
        column = Config.__table__.columns[name]  # type: ignore[attr-defined]
        assert not column.nullable and column.server_default is not None


def test_0080_downgrade_drops_both() -> None:
    down = _render_sql(_REV, _PARENT, downgrade=True)
    assert "ALTER TABLE config DROP COLUMN movie_auto_pick_best" in down
    assert "ALTER TABLE config DROP COLUMN episode_auto_pick_best" in down
