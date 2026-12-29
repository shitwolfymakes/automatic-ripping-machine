"""Music tag settings per session.

Adds the music settings a session carries:

- `music_tag_fields`: the tags a music track is written with. A new session
  writes every tag. Existing sessions start with every tag but genre, and the
  built-in music sessions, which write every tag, get genre as well; the
  operator's own sessions keep that choice until they tick Genre.
- `music_cover_size`: the cover art size embedded, 500px to start.
- `music_cover_max_size`: the largest cover file embedded, 2 MB to start.
- `music_genre_limit`: how many genres are written, 5 to start.
- `music_genre_min_usage`: the share of the top genre's votes (a percent,
  0 to 100, validated app-side) a genre needs to be written: Picard's
  "Minimal genre usage", 90 to start.

Revision ID: 0063_session_music_tags
Revises: 0082_session_tick_one_version
Create Date: 2026-12-04
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0063_session_music_tags"
down_revision: Union[str, None] = "0082_session_tick_one_version"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_ALL_TAGS = (
    "'{artist,album_artist,album,title,track_number,track_total,disc_number,year,genre,"
    "musicbrainz_release_id,cover}'::text[]"
)
_ALL_TAGS_BUT_GENRE = (
    "'{artist,album_artist,album,title,track_number,track_total,disc_number,year,musicbrainz_release_id,cover}'::text[]"
)


def upgrade() -> None:
    op.add_column(
        "sessions",
        sa.Column(
            "music_tag_fields",
            postgresql.ARRAY(sa.String()),
            nullable=False,
            server_default=sa.text(_ALL_TAGS_BUT_GENRE),
        ),
    )
    op.alter_column("sessions", "music_tag_fields", server_default=sa.text(_ALL_TAGS))
    op.execute(
        "UPDATE sessions SET music_tag_fields = array_append(music_tag_fields, 'genre') "
        "WHERE is_builtin AND media_type = 'music'"
    )
    op.add_column("sessions", sa.Column("music_cover_size", sa.String(), nullable=False, server_default="500"))
    op.add_column("sessions", sa.Column("music_cover_max_size", sa.String(), nullable=False, server_default="2mb"))
    op.add_column("sessions", sa.Column("music_genre_limit", sa.String(), nullable=False, server_default="5"))
    op.add_column("sessions", sa.Column("music_genre_min_usage", sa.Integer(), nullable=False, server_default="90"))


def downgrade() -> None:
    op.drop_column("sessions", "music_genre_min_usage")
    op.drop_column("sessions", "music_genre_limit")
    op.drop_column("sessions", "music_cover_max_size")
    op.drop_column("sessions", "music_cover_size")
    op.drop_column("sessions", "music_tag_fields")
