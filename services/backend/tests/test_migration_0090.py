"""0090_thediscdb_episode_rank: a saved TV shows list gets TheDiscDB first, so its placements keep their place now
that list membership switches them; downgrade takes it out. Rendered in Alembic's offline mode (the PostgreSQL run
is verified outside the unit suite)."""

from __future__ import annotations

from tests.test_migration_chain import _render_sql

_PARENT = "0089_claims_null_job"
_REV = "0090_thediscdb_episode_rank"


def test_0090_upgrade_prepends_thediscdb_to_saved_lists_that_lack_it() -> None:
    sql = _render_sql(_PARENT, _REV)
    assert (
        "UPDATE config SET episode_sources = array_prepend('thediscdb'::varchar, episode_sources) "
        "WHERE episode_sources IS NOT NULL AND NOT ('thediscdb' = ANY (episode_sources))"
    ) in sql


def test_0090_downgrade_removes_thediscdb_from_saved_lists() -> None:
    sql = _render_sql(_REV, _PARENT, downgrade=True)
    assert (
        "UPDATE config SET episode_sources = array_remove(episode_sources, 'thediscdb'::varchar) "
        "WHERE episode_sources IS NOT NULL"
    ) in sql
