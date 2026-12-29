"""0063_session_music_tags: the music settings each session carries."""

from __future__ import annotations

from arm_common.music_tags import MUSIC_TAG_CHOICES
from tests.test_migration_chain import _render_sql

_PARENT = "0082_session_tick_one_version"
_REV = "0063_session_music_tags"
_ALL_TAGS_SQL = "'{" + ",".join(MUSIC_TAG_CHOICES) + "}'::text[]"
_ALL_TAGS_BUT_GENRE_SQL = "'{" + ",".join(c for c in MUSIC_TAG_CHOICES if c != "genre") + "}'::text[]"


def test_existing_sessions_start_with_every_tag_but_genre_and_new_ones_get_every_tag() -> None:
    sql = _render_sql(_PARENT, _REV)
    add = f"ALTER TABLE sessions ADD COLUMN music_tag_fields VARCHAR[] DEFAULT {_ALL_TAGS_BUT_GENRE_SQL} NOT NULL"
    default = f"ALTER TABLE sessions ALTER COLUMN music_tag_fields SET DEFAULT {_ALL_TAGS_SQL}"
    assert add in sql and default in sql
    assert sql.index(add) < sql.index(default)


def test_only_the_builtin_music_sessions_get_genre() -> None:
    sql = _render_sql(_PARENT, _REV)
    update = (
        "UPDATE sessions SET music_tag_fields = array_append(music_tag_fields, 'genre') "
        "WHERE is_builtin AND media_type = 'music'"
    )
    assert update in sql
    assert sql.index("ADD COLUMN music_tag_fields") < sql.index(update)


def test_the_cover_and_genre_settings_start_at_their_defaults() -> None:
    sql = _render_sql(_PARENT, _REV)
    assert "ALTER TABLE sessions ADD COLUMN music_cover_size VARCHAR DEFAULT '500' NOT NULL" in sql
    assert "ALTER TABLE sessions ADD COLUMN music_cover_max_size VARCHAR DEFAULT '2mb' NOT NULL" in sql
    assert "ALTER TABLE sessions ADD COLUMN music_genre_limit VARCHAR DEFAULT '5' NOT NULL" in sql
    assert "ALTER TABLE sessions ADD COLUMN music_genre_min_usage INTEGER DEFAULT '90' NOT NULL" in sql


def test_nothing_is_added_to_config() -> None:
    sql = _render_sql(_PARENT, _REV)
    assert "ALTER TABLE config" not in sql
    assert "FROM config" not in sql


def test_downgrade_drops_every_column() -> None:
    sql = _render_sql(_REV, _PARENT, downgrade=True)
    for column in (
        "music_genre_min_usage",
        "music_genre_limit",
        "music_cover_max_size",
        "music_cover_size",
        "music_tag_fields",
    ):
        assert f"ALTER TABLE sessions DROP COLUMN {column}" in sql
