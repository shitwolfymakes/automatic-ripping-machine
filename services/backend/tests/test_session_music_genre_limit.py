"""How many genres a music session writes: the model default."""

from arm_common import MediaType, Session
from arm_common.enums import MusicGenreLimit


def test_a_new_session_writes_five_genres() -> None:
    sess = Session(name="Music", media_type=MediaType.MUSIC, rip_preset_id="rpr", output_path_template="{album}")
    assert sess.music_genre_limit == MusicGenreLimit.G_5


def test_the_column_default_matches_the_model() -> None:
    column = Session.__table__.columns["music_genre_limit"]  # type: ignore[attr-defined]
    assert not column.nullable
    assert column.server_default.arg == MusicGenreLimit.G_5.value
