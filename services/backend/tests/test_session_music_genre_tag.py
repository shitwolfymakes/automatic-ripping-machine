"""The genre music tag: the session model's default and migration 0057."""

from arm_common import MediaType, Session
from arm_common.music_tags import MUSIC_TAG_CHOICES
from tests.test_migration_chain import _render_sql

_PARENT = "0056_session_cover_max_size"
_REV = "0057_session_music_genre_tag"
_ALL_TAGS_SQL = (
    "'{artist,album_artist,album,title,track_number,track_total,disc_number,year,genre,"
    "musicbrainz_release_id,cover}'::text[]"
)
_TAGS_BEFORE_SQL = (
    "'{artist,album_artist,album,title,track_number,track_total,disc_number,year,musicbrainz_release_id,cover}'::text[]"
)


def test_a_new_music_session_writes_the_genre() -> None:
    sess = Session(name="Music", media_type=MediaType.MUSIC, rip_preset_id="rpr", output_path_template="{album}")
    assert "genre" in sess.music_tag_fields


def test_the_column_default_matches_the_model() -> None:
    column = Session.__table__.columns["music_tag_fields"]  # type: ignore[attr-defined]
    assert not column.nullable
    assert column.server_default.arg == "{" + ",".join(MUSIC_TAG_CHOICES) + "}"
    assert _ALL_TAGS_SQL.removesuffix("::text[]") == "'" + column.server_default.arg + "'"


def test_0057_adds_genre_to_the_default_and_the_builtin_music_sessions_only() -> None:
    sql = _render_sql(_PARENT, _REV)
    assert f"ALTER TABLE sessions ALTER COLUMN music_tag_fields SET DEFAULT {_ALL_TAGS_SQL}" in sql
    assert (
        "UPDATE sessions SET music_tag_fields = array_append(music_tag_fields, 'genre') "
        "WHERE is_builtin AND media_type = 'music' AND NOT ('genre' = ANY(music_tag_fields))"
    ) in sql


def test_0057_downgrade_takes_genre_out_of_every_session_and_the_default() -> None:
    sql = _render_sql(_REV, _PARENT, downgrade=True)
    assert (
        "UPDATE sessions SET music_tag_fields = array_remove(music_tag_fields, 'genre') "
        "WHERE 'genre' = ANY(music_tag_fields)"
    ) in sql
    assert f"ALTER TABLE sessions ALTER COLUMN music_tag_fields SET DEFAULT {_TAGS_BEFORE_SQL}" in sql
