"""Music file tags per session: the setting, the tags it keeps, and migrations 0053 and 0054."""

from __future__ import annotations

import pytest

from arm_backend.music_tag_settings import (
    cover_max_bytes,
    enabled_music_tags,
    genre_limit,
    limited_genres,
    music_tag_fields_setting,
    session_music_tags,
)
from arm_common import MediaType, Session
from arm_common.enums import MusicCoverMaxSize, MusicGenreLimit
from arm_common.music_tags import MUSIC_TAG_CHOICES
from arm_common.schemas import MusicTags
from tests.test_migration_chain import _render_sql

_FULL = MusicTags(
    artist="Radiohead",
    album_artist="Radiohead",
    album="OK Computer",
    title="Airbag",
    year=1997,
    genre=["Alternative Rock", "Art Rock", "Electronic"],
    disc_number=1,
    track_number=1,
    track_total=12,
    musicbrainz_release_id="mb-rel-1",
)
_ALL_TAGS_SQL = (
    "'{artist,album_artist,album,title,track_number,track_total,disc_number,year,musicbrainz_release_id,cover}'::text[]"
)


def _session(**kw: object) -> Session:
    return Session(
        id="ses_music",
        name="Music",
        media_type=MediaType.MUSIC,
        is_builtin=False,
        rip_preset_id="rpr_music",
        output_path_template="{artist}/{album}/{track}",
        **kw,
    )


# --- music_tag_fields_setting ---


def test_a_new_session_writes_every_tag() -> None:
    assert music_tag_fields_setting(_session()) == MUSIC_TAG_CHOICES


def test_setting_is_every_choice_for_a_row_with_no_value() -> None:
    sess = _session()
    sess.music_tag_fields = None  # type: ignore[assignment]
    assert music_tag_fields_setting(sess) == MUSIC_TAG_CHOICES


def test_setting_keeps_known_choices_in_their_own_order() -> None:
    sess = _session(music_tag_fields=["cover", "bogus", "title", "artist"])
    assert music_tag_fields_setting(sess) == ("artist", "title", "cover")


def test_setting_may_switch_every_choice_off() -> None:
    assert music_tag_fields_setting(_session(music_tag_fields=[])) == ()


# --- enabled_music_tags ---


def test_enabled_music_tags_keeps_everything_when_everything_is_on() -> None:
    assert enabled_music_tags(_FULL, MUSIC_TAG_CHOICES) == _FULL


def test_enabled_music_tags_clears_what_is_switched_off() -> None:
    kept = enabled_music_tags(_FULL, ("artist", "title", "track_number", "cover"))
    assert kept == MusicTags(artist="Radiohead", title="Airbag", track_number=1)
    assert _FULL.album == "OK Computer"  # the input is left alone


def test_enabled_music_tags_with_nothing_on_is_empty_not_none() -> None:
    # Still a music track: the transcoder asks for the cover by whether tags came back.
    assert enabled_music_tags(_FULL, ()) == MusicTags()


# --- session_music_tags ---


def test_session_music_tags_is_none_for_a_track_without_tags() -> None:
    assert session_music_tags(None, _session()) is None


def test_session_music_tags_applies_the_session_choice() -> None:
    sess = _session(music_tag_fields=["title", "cover"])
    assert session_music_tags(_FULL, sess) == MusicTags(title="Airbag")


# --- migration 0053: the global setting ---


def test_0053_adds_the_config_column_with_every_tag_on() -> None:
    sql = _render_sql("0052_config_min_title_length", "0053_config_music_tag_fields")
    assert f"ALTER TABLE config ADD COLUMN music_tag_fields VARCHAR[] DEFAULT {_ALL_TAGS_SQL} NOT NULL" in sql


def test_0053_downgrade_drops_the_config_column() -> None:
    sql = _render_sql("0053_config_music_tag_fields", "0052_config_min_title_length", downgrade=True)
    assert "ALTER TABLE config DROP COLUMN music_tag_fields" in sql


# --- migration 0054: the setting moves to sessions ---


def test_0054_moves_the_column_to_sessions_and_keeps_own_music_sessions_choice() -> None:
    sql = _render_sql("0053_config_music_tag_fields", "0054_session_music_tag_fields")
    add = f"ALTER TABLE sessions ADD COLUMN music_tag_fields VARCHAR[] DEFAULT {_ALL_TAGS_SQL} NOT NULL"
    copy = (
        "UPDATE sessions SET music_tag_fields = config.music_tag_fields "
        "FROM config WHERE config.id = 1 AND sessions.media_type = 'music' AND NOT sessions.is_builtin"
    )
    drop = "ALTER TABLE config DROP COLUMN music_tag_fields"
    assert add in sql and copy in sql and drop in sql
    # The copy reads the config column, so it has to run before the drop.
    assert sql.index(add) < sql.index(copy) < sql.index(drop)


def test_0054_default_is_every_tag_before_genre() -> None:
    assert _ALL_TAGS_SQL == "'{" + ",".join(c for c in MUSIC_TAG_CHOICES if c != "genre") + "}'::text[]"


def test_0054_downgrade_puts_the_column_back_on_config() -> None:
    sql = _render_sql("0054_session_music_tag_fields", "0053_config_music_tag_fields", downgrade=True)
    assert f"ALTER TABLE config ADD COLUMN music_tag_fields VARCHAR[] DEFAULT {_ALL_TAGS_SQL} NOT NULL" in sql
    assert "ALTER TABLE sessions DROP COLUMN music_tag_fields" in sql


# --- cover_max_bytes ---


@pytest.mark.parametrize(
    ("setting", "max_bytes"),
    [
        (MusicCoverMaxSize.KB_500, 500 * 1024),
        (MusicCoverMaxSize.MB_1, 1024 * 1024),
        (MusicCoverMaxSize.MB_2, 2 * 1024 * 1024),
        (MusicCoverMaxSize.MB_5, 5 * 1024 * 1024),
        (MusicCoverMaxSize.MB_10, 10 * 1024 * 1024),
        (MusicCoverMaxSize.UNLIMITED, None),
    ],
)
def test_cover_max_bytes_per_setting(setting: MusicCoverMaxSize, max_bytes: int | None) -> None:
    assert cover_max_bytes(_session(music_cover_max_size=setting)) == max_bytes


def test_cover_max_bytes_reads_a_plain_stored_value() -> None:
    assert cover_max_bytes(_session(music_cover_max_size="unlimited")) is None


def test_cover_max_bytes_is_2mb_for_a_new_session() -> None:
    assert cover_max_bytes(_session()) == 2 * 1024 * 1024


# --- the genre count ---


@pytest.mark.parametrize(
    ("setting", "limit"),
    [*((MusicGenreLimit(str(n)), n) for n in range(1, 11)), (MusicGenreLimit.UNLIMITED, None)],
)
def test_genre_limit_reads_the_session_setting(setting: MusicGenreLimit, limit: int | None) -> None:
    assert genre_limit(_session(music_genre_limit=setting)) == limit


def test_genre_limit_reads_a_plain_string_value() -> None:
    # A row read back from the database holds the bare VARCHAR.
    assert genre_limit(_session(music_genre_limit="3")) == 3


def test_a_session_keeps_five_genres_by_default() -> None:
    assert genre_limit(_session()) == 5


def test_limited_genres_keeps_the_most_voted() -> None:
    assert limited_genres(_FULL, 2).genre == ["Alternative Rock", "Art Rock"]
    assert _FULL.genre == ["Alternative Rock", "Art Rock", "Electronic"]  # the input is left alone


def test_limited_genres_without_a_limit_keeps_every_genre() -> None:
    assert limited_genres(_FULL, None) is _FULL


def test_limited_genres_leaves_tags_without_genres_alone() -> None:
    tags = MusicTags(title="Airbag")
    assert limited_genres(tags, 1) is tags


def test_session_music_tags_applies_the_genre_count() -> None:
    sess = _session(music_tag_fields=["title", "genre"], music_genre_limit=MusicGenreLimit.G_1)
    assert session_music_tags(_FULL, sess) == MusicTags(title="Airbag", genre=["Alternative Rock"])


def test_session_music_tags_with_unlimited_genres_writes_them_all() -> None:
    sess = _session(music_tag_fields=["genre"], music_genre_limit=MusicGenreLimit.UNLIMITED)
    assert session_music_tags(_FULL, sess) == MusicTags(genre=["Alternative Rock", "Art Rock", "Electronic"])
