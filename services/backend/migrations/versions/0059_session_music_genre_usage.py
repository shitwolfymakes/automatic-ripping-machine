"""The share of the top genre's votes a genre needs to be written.

Adds `sessions.music_genre_min_usage`: a percent, 0 to 100 (validated
app-side), Picard's "Minimal genre usage". Every session starts at 90, Picard's
default, so a track's genre tag holds only genres about as popular as its top
one.

Revision ID: 0059_session_music_genre_usage
Revises: 0058_session_music_genre_limit
Create Date: 2026-12-02
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0059_session_music_genre_usage"
down_revision: Union[str, None] = "0058_session_music_genre_limit"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("sessions", sa.Column("music_genre_min_usage", sa.Integer(), nullable=False, server_default="90"))


def downgrade() -> None:
    op.drop_column("sessions", "music_genre_min_usage")
