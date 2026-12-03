"""The genre music tag.

Adds "genre" to the tags a new music session writes (the
`sessions.music_tag_fields` default) and to the built-in music sessions,
which write every tag. The operator's own sessions keep exactly the tags
they chose; tick Genre on one to add it.

Revision ID: 0057_session_music_genre_tag
Revises: 0056_session_cover_max_size
Create Date: 2026-12-02
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0057_session_music_genre_tag"
down_revision: Union[str, None] = "0056_session_cover_max_size"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_ALL_TAGS = (
    "'{artist,album_artist,album,title,track_number,track_total,disc_number,year,genre,"
    "musicbrainz_release_id,cover}'::text[]"
)
_TAGS_BEFORE = (
    "'{artist,album_artist,album,title,track_number,track_total,disc_number,year,musicbrainz_release_id,cover}'::text[]"
)


def upgrade() -> None:
    op.alter_column("sessions", "music_tag_fields", server_default=sa.text(_ALL_TAGS))
    op.execute(
        "UPDATE sessions SET music_tag_fields = array_append(music_tag_fields, 'genre') "
        "WHERE is_builtin AND media_type = 'music' AND NOT ('genre' = ANY(music_tag_fields))"
    )


def downgrade() -> None:
    op.execute(
        "UPDATE sessions SET music_tag_fields = array_remove(music_tag_fields, 'genre') "
        "WHERE 'genre' = ANY(music_tag_fields)"
    )
    op.alter_column("sessions", "music_tag_fields", server_default=sa.text(_TAGS_BEFORE))
