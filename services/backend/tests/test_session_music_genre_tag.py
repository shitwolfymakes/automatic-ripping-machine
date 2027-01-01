"""The genre music tag: the session model's default."""

from arm_common import MediaType, Session
from arm_common.music_tags import MUSIC_TAG_CHOICES


def test_a_new_music_session_writes_the_genre() -> None:
    sess = Session(name="Music", media_type=MediaType.MUSIC, rip_preset_id="rpr", output_path_template="{album}")
    assert "genre" in sess.music_tag_fields


def test_the_column_default_matches_the_model() -> None:
    column = Session.__table__.columns["music_tag_fields"]  # type: ignore[attr-defined]
    assert not column.nullable
    assert column.server_default.arg == "{" + ",".join(MUSIC_TAG_CHOICES) + "}"
