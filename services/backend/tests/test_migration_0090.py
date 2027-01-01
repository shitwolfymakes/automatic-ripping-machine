"""0090_thediscdb_episode_rank: a saved TV shows list gets TheDiscDB first, so its placements keep their place now
that list membership switches them; downgrade takes it out.

Offline only: the statements use PostgreSQL array operators (`array_prepend`, `array_remove`, `= ANY`) on the
`varchar[]` column, which SQLite has no equivalent for, so the unit suite checks the rendered SQL and the guard it
carries (a list that already holds `thediscdb` is left alone; a NULL list reads as the default order and is skipped).
The three row shapes (lacking, holding, NULL) run against PostgreSQL in the migration CI job, not here."""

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
