"""Picard's Minimal genre usage per music session: the model default."""

from arm_common import MediaType, Session


def test_a_new_session_uses_picards_default() -> None:
    sess = Session(name="Music", media_type=MediaType.MUSIC, rip_preset_id="rpr", output_path_template="{album}")
    assert sess.music_genre_min_usage == 90


def test_the_column_default_matches_the_model() -> None:
    column = Session.__table__.columns["music_genre_min_usage"]  # type: ignore[attr-defined]
    assert not column.nullable
    assert column.server_default.arg == "90"
