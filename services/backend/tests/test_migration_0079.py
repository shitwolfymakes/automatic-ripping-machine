"""0079_iso_name_hint_source: `iso_name` joins `config.disc_hint_sources`, on by
default and appended to installs that never listed it. Rendered offline like
test_migration_chain."""

from __future__ import annotations

from arm_common import Config
from tests.test_migration_chain import _render_sql

_PARENT = "0075_tv_session_extras_templates"
_REV = "0079_iso_name_hint_source"


def test_0079_sets_the_new_server_default() -> None:
    sql = _render_sql(_PARENT, _REV)
    assert "ALTER TABLE config ALTER COLUMN disc_hint_sources SET DEFAULT '{bd_title,iso_name,label}'::text[]" in sql


def test_0079_appends_iso_name_where_missing() -> None:
    sql = _render_sql(_PARENT, _REV)
    assert (
        "UPDATE config SET disc_hint_sources = array_append(disc_hint_sources, 'iso_name') "
        "WHERE NOT ('iso_name' = ANY(disc_hint_sources))"
    ) in sql


def test_0079_matches_the_model_default() -> None:
    column = Config.__table__.columns["disc_hint_sources"]  # type: ignore[attr-defined]
    assert column.server_default.arg == "{bd_title,iso_name,label}"


def test_0079_downgrade_removes_iso_name() -> None:
    sql = _render_sql(_REV, _PARENT, downgrade=True)
    assert "UPDATE config SET disc_hint_sources = array_remove(disc_hint_sources, 'iso_name')" in sql
    assert "ALTER TABLE config ALTER COLUMN disc_hint_sources SET DEFAULT '{bd_title,label}'::text[]" in sql
