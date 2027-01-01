"""0088_provider_settings: the provider columns move into `config.provider_settings` (non-null values only, grouped by
provider id) and are dropped, and the provider lists lose their provider-naming defaults; downgrade restores both. Rendered in Alembic's offline mode
(the copy is PostgreSQL JSON SQL; the PostgreSQL run is verified outside the unit suite)."""

from __future__ import annotations

from arm_common import Config as ConfigModel

from tests.test_migration_chain import _render_sql

_PARENT = "0087_external_ids_mapping"
_REV = "0088_provider_settings"
_MOVED = (
    "tmdb_api_key",
    "omdb_api_key",
    "tvdb_api_key",
    "thediscdb_enabled",
    "thediscdb_refresh_days",
    "thediscdb_refreshed_at",
    "crc64service_enabled",
)


def test_0088_upgrade_copies_the_columns_into_the_json_before_dropping_them() -> None:
    sql = _render_sql(_PARENT, _REV)
    added = "ALTER TABLE config ADD COLUMN provider_settings JSONB DEFAULT '{}'::jsonb NOT NULL"
    copy = sql.index("UPDATE config SET provider_settings = (")
    assert sql.index(added) < copy
    for pid, field, column in (
        ("tmdb", "api_key", "tmdb_api_key"),
        ("omdb", "api_key", "omdb_api_key"),
        ("tvdb", "api_key", "tvdb_api_key"),
        ("thediscdb", "enabled", "thediscdb_enabled"),
        ("thediscdb", "refresh_days", "thediscdb_refresh_days"),
        ("thediscdb", "refreshed_at", "thediscdb_refreshed_at"),
        ("arm_server", "enabled", "crc64service_enabled"),
    ):
        assert f"('{pid}', '{field}', to_jsonb({column}))" in sql
        assert sql.index(f"ALTER TABLE config DROP COLUMN {column}") > copy
    # Only non-null values are copied, and a row with none keeps an empty object.
    assert "WHERE value IS NOT NULL GROUP BY provider" in sql
    assert "COALESCE(jsonb_object_agg(provider, fields), '{}'::jsonb)" in sql
    assert "ALTER TABLE config DROP COLUMN musicbrainz_user_agent" in sql


def test_0088_downgrade_restores_the_columns_with_their_old_defaults() -> None:
    sql = _render_sql(_REV, _PARENT, downgrade=True)
    for column in ("tmdb_api_key", "omdb_api_key", "tvdb_api_key", "musicbrainz_user_agent"):
        assert f"ALTER TABLE config ADD COLUMN {column} VARCHAR;" in sql
    assert "ALTER TABLE config ADD COLUMN thediscdb_enabled BOOLEAN DEFAULT true NOT NULL" in sql
    assert "ALTER TABLE config ADD COLUMN thediscdb_refresh_days INTEGER DEFAULT 7 NOT NULL" in sql
    assert "ALTER TABLE config ADD COLUMN thediscdb_refreshed_at TIMESTAMP WITH TIME ZONE;" in sql
    assert "ALTER TABLE config ADD COLUMN crc64service_enabled BOOLEAN DEFAULT true NOT NULL" in sql
    copy = sql.index("UPDATE config SET tmdb_api_key = (provider_settings #>> '{tmdb,api_key}')::text")
    assert "thediscdb_enabled = COALESCE((provider_settings #>> '{thediscdb,enabled}')::boolean, true)" in sql
    assert "thediscdb_refresh_days = COALESCE((provider_settings #>> '{thediscdb,refresh_days}')::integer, 7)" in sql
    assert "thediscdb_refreshed_at = (provider_settings #>> '{thediscdb,refreshed_at}')::timestamptz" in sql
    assert "crc64service_enabled = COALESCE((provider_settings #>> '{arm_server,enabled}')::boolean, true)" in sql
    assert "musicbrainz_user_agent = 'ARM/3.0.0 ( https://github.com/" in sql
    assert sql.index("ALTER TABLE config DROP COLUMN provider_settings") > copy


_LISTS = {
    "episode_sources": "'{tmdb,tvmaze,tvdb}'::text[]",
    "movie_sources": "'{tmdb,omdb}'::text[]",
    "music_sources": "'{musicbrainz}'::text[]",
    "search_provider_movie": "'tmdb'",
    "search_provider_tv": "'tmdb'",
    "search_provider_music": "'musicbrainz'",
}


def test_0088_upgrade_drops_the_provider_list_defaults_and_keeps_stored_lists() -> None:
    sql = _render_sql(_PARENT, _REV)
    for column in _LISTS:
        assert f"ALTER TABLE config ALTER COLUMN {column} DROP NOT NULL" in sql
        assert f"ALTER TABLE config ALTER COLUMN {column} DROP DEFAULT" in sql
        # A stored list is the operator's choice: the upgrade never rewrites one.
        assert f"UPDATE config SET {column}" not in sql


def test_0088_downgrade_fills_unsaved_lists_and_restores_their_defaults() -> None:
    sql = _render_sql(_REV, _PARENT, downgrade=True)
    for column, default in _LISTS.items():
        filled = sql.index(f"UPDATE config SET {column} = {default} WHERE {column} IS NULL")
        assert sql.index(f"ALTER TABLE config ALTER COLUMN {column} SET NOT NULL") > filled
        assert f"ALTER TABLE config ALTER COLUMN {column} SET DEFAULT {default}" in sql


def test_0088_matches_the_config_model() -> None:
    columns = ConfigModel.__table__.columns
    settings = columns["provider_settings"]
    assert not settings.nullable and settings.server_default is not None
    assert not {*_MOVED, "musicbrainz_user_agent"} & set(columns.keys())
    for column in _LISTS:
        assert columns[column].nullable and columns[column].server_default is None, column
