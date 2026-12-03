"""How many genres a music session writes.

Adds `sessions.music_genre_limit`: "1" to "10", or "unlimited" for every
genre the release has. VARCHAR, validated app-side by MusicGenreLimit. Every
session starts at "5", the number the genre tag held before this setting existed.

Revision ID: 0058_session_music_genre_limit
Revises: 0057_session_music_genre_tag
Create Date: 2026-12-02
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0058_session_music_genre_limit"
down_revision: Union[str, None] = "0057_session_music_genre_tag"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("sessions", sa.Column("music_genre_limit", sa.String(), nullable=False, server_default="5"))


def downgrade() -> None:
    op.drop_column("sessions", "music_genre_limit")
