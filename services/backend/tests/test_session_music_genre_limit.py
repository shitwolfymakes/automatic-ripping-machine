"""How many genres a music session writes: the model default and migration 0058."""

from arm_common import MediaType, Session
from arm_common.enums import MusicGenreLimit
from tests.test_migration_chain import _render_sql

_PARENT = "0057_session_music_genre_tag"
_REV = "0058_session_music_genre_limit"


def test_a_new_session_writes_five_genres() -> None:
    sess = Session(name="Music", media_type=MediaType.MUSIC, rip_preset_id="rpr", output_path_template="{album}")
    assert sess.music_genre_limit == MusicGenreLimit.G_5


def test_the_column_default_matches_the_model() -> None:
    column = Session.__table__.columns["music_genre_limit"]  # type: ignore[attr-defined]
    assert not column.nullable
    assert column.server_default.arg == MusicGenreLimit.G_5.value


def test_0058_adds_the_column_at_five_for_every_session() -> None:
    sql = _render_sql(_PARENT, _REV)
    assert "ALTER TABLE sessions ADD COLUMN music_genre_limit VARCHAR DEFAULT '5' NOT NULL" in sql


def test_0058_downgrade_drops_the_column() -> None:
    sql = _render_sql(_REV, _PARENT, downgrade=True)
    assert "ALTER TABLE sessions DROP COLUMN music_genre_limit" in sql
