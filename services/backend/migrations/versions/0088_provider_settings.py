"""Move each metadata provider's settings into one JSON column, `config.provider_settings`.

The settings are stored by provider id, each as the provider's own settings object:

- tmdb_api_key, omdb_api_key, tvdb_api_key -> provider_settings.<tmdb|omdb|tvdb>.api_key
- thediscdb_enabled, thediscdb_refresh_days, thediscdb_refreshed_at -> provider_settings.thediscdb.enabled,
  .refresh_days, .refreshed_at
- crc64service_enabled -> provider_settings.arm_server.enabled

Only non-null values are copied, then the columns are dropped. `musicbrainz_user_agent` is dropped without a copy:
nothing read it (MusicBrainz is always called with the backend's own User-Agent).

The provider lists (`episode_sources`, `movie_sources`, `music_sources`, `search_provider_movie|tv|music`) lose
their provider-naming server defaults and become nullable: a NULL list is the registered providers in their order,
resolved by the backend. Stored lists are the operator's choice and are left as they are.

Downgrade re-adds the columns, copies the values back (a switch or interval with no stored value takes the column's
old default, and the MusicBrainz User-Agent its old default), and drops `provider_settings`; a NULL provider list
takes its old default, and the lists get their old server defaults and NOT NULL back.

Revision ID: 0088_provider_settings
Revises: 0087_external_ids_mapping
Create Date: 2026-12-11
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0088_provider_settings"
down_revision: Union[str, None] = "0087_external_ids_mapping"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Each moved column: (provider id, settings field, column, its column type, its old server default, its SQL type).
_MOVED: tuple[tuple[str, str, str, sa.types.TypeEngine, str | None, str], ...] = (
    ("tmdb", "api_key", "tmdb_api_key", sa.String(), None, "text"),
    ("omdb", "api_key", "omdb_api_key", sa.String(), None, "text"),
    ("tvdb", "api_key", "tvdb_api_key", sa.String(), None, "text"),
    ("thediscdb", "enabled", "thediscdb_enabled", sa.Boolean(), "true", "boolean"),
    ("thediscdb", "refresh_days", "thediscdb_refresh_days", sa.Integer(), "7", "integer"),
    ("thediscdb", "refreshed_at", "thediscdb_refreshed_at", sa.DateTime(timezone=True), None, "timestamptz"),
    ("arm_server", "enabled", "crc64service_enabled", sa.Boolean(), "true", "boolean"),
)
_UNREAD = "musicbrainz_user_agent"
# Each provider list and its old server default.
_LISTS: tuple[tuple[str, sa.types.TypeEngine, str], ...] = (
    ("episode_sources", postgresql.ARRAY(sa.String()), "'{tmdb,tvmaze,tvdb}'::text[]"),
    ("movie_sources", postgresql.ARRAY(sa.String()), "'{tmdb,omdb}'::text[]"),
    ("music_sources", postgresql.ARRAY(sa.String()), "'{musicbrainz}'::text[]"),
    ("search_provider_movie", sa.String(), "'tmdb'"),
    ("search_provider_tv", sa.String(), "'tmdb'"),
    ("search_provider_music", sa.String(), "'musicbrainz'"),
)
_OLD_USER_AGENT = "ARM/3.0.0 ( https://github.com/automatic-ripping-machine/automatic-ripping-machine )"


def copy_into_json_sql() -> str:
    """The UPDATE that writes each row's non-null moved values into `provider_settings`, grouped by provider."""
    values = ", ".join(f"('{pid}', '{field}', to_jsonb({column}))" for pid, field, column, *_ in _MOVED)
    return (
        "UPDATE config SET provider_settings = ("
        "SELECT COALESCE(jsonb_object_agg(provider, fields), '{}'::jsonb) FROM ("
        "SELECT provider, jsonb_object_agg(field, value) AS fields "
        f"FROM (VALUES {values}) AS moved(provider, field, value) "
        "WHERE value IS NOT NULL GROUP BY provider) AS per_provider)"
    )


def _restored(pid: str, field: str, default: str | None, sql_type: str) -> str:
    stored = f"(provider_settings #>> '{{{pid},{field}}}')::{sql_type}"
    return f"COALESCE({stored}, {default})" if default is not None else stored


def copy_back_sql() -> str:
    """The UPDATE that writes each moved value back into its column."""
    sets = ", ".join(
        f"{column} = {_restored(pid, field, default, sql_type)}" for pid, field, column, _, default, sql_type in _MOVED
    )
    return f"UPDATE config SET {sets}, {_UNREAD} = '{_OLD_USER_AGENT}'"


def upgrade() -> None:
    op.add_column(
        "config",
        sa.Column("provider_settings", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
    )
    op.execute(copy_into_json_sql())
    for _pid, _field, column, *_ in _MOVED:
        op.drop_column("config", column)
    op.drop_column("config", _UNREAD)
    for column, column_type, _default in _LISTS:
        op.alter_column("config", column, existing_type=column_type, nullable=True, server_default=None)


def downgrade() -> None:
    for _pid, _field, column, column_type, default, _sql in _MOVED:
        server_default = sa.text(default) if default is not None else None
        op.add_column(
            "config",
            sa.Column(column, column_type, nullable=default is None, server_default=server_default),
        )
    op.add_column("config", sa.Column(_UNREAD, sa.String(), nullable=True))
    op.execute(copy_back_sql())
    op.drop_column("config", "provider_settings")
    for column, column_type, default in _LISTS:
        op.execute(f"UPDATE config SET {column} = {default} WHERE {column} IS NULL")
        op.alter_column("config", column, existing_type=column_type, nullable=False, server_default=sa.text(default))
