"""Picard's Minimal genre usage per music session: the model default and migration 0059."""

from arm_common import MediaType, Session
from tests.test_migration_chain import _render_sql

_PARENT = "0058_session_music_genre_limit"
_REV = "0059_session_music_genre_usage"


def test_a_new_session_uses_picards_default() -> None:
    sess = Session(name="Music", media_type=MediaType.MUSIC, rip_preset_id="rpr", output_path_template="{album}")
    assert sess.music_genre_min_usage == 90


def test_the_column_default_matches_the_model() -> None:
    column = Session.__table__.columns["music_genre_min_usage"]  # type: ignore[attr-defined]
    assert not column.nullable
    assert column.server_default.arg == "90"


def test_0059_adds_the_column_at_90_for_every_session() -> None:
    sql = _render_sql(_PARENT, _REV)
    assert "ALTER TABLE sessions ADD COLUMN music_genre_min_usage INTEGER DEFAULT '90' NOT NULL" in sql


def test_0059_downgrade_drops_the_column() -> None:
    sql = _render_sql(_REV, _PARENT, downgrade=True)
    assert "ALTER TABLE sessions DROP COLUMN music_genre_min_usage" in sql
