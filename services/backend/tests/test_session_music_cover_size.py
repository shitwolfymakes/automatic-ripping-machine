"""The cover art size a music session embeds: the model default."""

from arm_common import MediaType, Session
from arm_common.enums import MusicCoverSize


def test_a_new_session_embeds_the_500px_cover() -> None:
    sess = Session(name="Music", media_type=MediaType.MUSIC, rip_preset_id="rpr", output_path_template="{album}")
    assert sess.music_cover_size == MusicCoverSize.PX_500


def test_the_column_default_matches_the_model() -> None:
    column = Session.__table__.columns["music_cover_size"]  # type: ignore[attr-defined]
    assert not column.nullable
    assert column.server_default.arg == MusicCoverSize.PX_500.value
