"""Which of a music track's tags, how many genres, and whether and how large a cover, the transcoder writes into
the encoded file.

The choice belongs to the music session the track is transcoded with.
"""

from collections.abc import Collection

from arm_common import Session
from arm_common.enums import MusicCoverMaxSize, MusicGenreLimit
from arm_common.music_tags import MUSIC_TAG_CHOICES
from arm_common.schemas import MusicTags


def music_tag_fields_setting(sess: Session) -> tuple[str, ...]:
    """The session's switched-on choices in `MUSIC_TAG_CHOICES` order; every choice for a row with no value."""
    value = getattr(sess, "music_tag_fields", None)
    if value is None:
        return MUSIC_TAG_CHOICES
    return tuple(choice for choice in MUSIC_TAG_CHOICES if choice in value)


def enabled_music_tags(tags: MusicTags, enabled: Collection[str]) -> MusicTags:
    """`tags` with every field not in `enabled` cleared, so the transcoder leaves it out of the file."""
    return tags.model_copy(update={name: None for name in MusicTags.model_fields if name not in enabled})


def genre_limit(sess: Session) -> int | None:
    """How many genres the session's genre tag holds; None for every one."""
    setting = MusicGenreLimit(sess.music_genre_limit)
    return None if setting == MusicGenreLimit.UNLIMITED else int(setting.value)


def limited_genres(tags: MusicTags, limit: int | None) -> MusicTags:
    """`tags` keeping only the first `limit` genres (the most voted); every genre for None."""
    if tags.genre is None or limit is None:
        return tags
    return tags.model_copy(update={"genre": tags.genre[:limit]})


def session_music_tags(tags: MusicTags | None, sess: Session) -> MusicTags | None:
    """A track's tags as its session has them switched on, with as many genres as it keeps;
    None for a track with no tags (anything but an audio CD track)."""
    if tags is None:
        return None
    return limited_genres(enabled_music_tags(tags, music_tag_fields_setting(sess)), genre_limit(sess))


_MIB = 1024 * 1024
_COVER_MAX_BYTES: dict[MusicCoverMaxSize, int | None] = {
    MusicCoverMaxSize.KB_500: 500 * 1024,
    MusicCoverMaxSize.MB_1: _MIB,
    MusicCoverMaxSize.MB_2: 2 * _MIB,
    MusicCoverMaxSize.MB_5: 5 * _MIB,
    MusicCoverMaxSize.MB_10: 10 * _MIB,
    MusicCoverMaxSize.UNLIMITED: None,
}


def cover_max_bytes(sess: Session) -> int | None:
    """The largest cover file the session embeds, in bytes; None for no limit."""
    return _COVER_MAX_BYTES[MusicCoverMaxSize(sess.music_cover_max_size)]
