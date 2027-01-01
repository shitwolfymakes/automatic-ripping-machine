"""Scan facts and the Blu-ray title verdict on tracks (#705).

Four nullable columns, no backfill: existing tracks keep NULLs (a track row
is not rewritten once it exists), and a scan stored before the ripper recorded
segment maps classifies as all-PRIMARY when re-read. `title_class` is VARCHAR
validated by the app (`enum_column`), never a native enum type.

A ripper image from before this change still posts `comment`, which the
backend drops, so `playlist_name` stays NULL until the per-drive ripper
containers are recreated; `armctl.sh upgrade` removes and respawns them.

Revision ID: 0070_track_title_class
Revises: 0063_session_music_tags
Create Date: 2026-12-06
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0070_track_title_class"
down_revision: Union[str, None] = "0063_session_music_tags"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_COLUMNS = ("source_file", "playlist_name", "title_class", "title_class_ref")


def upgrade() -> None:
    for name in _COLUMNS:
        op.add_column("tracks", sa.Column(name, sa.String(), nullable=True))


def downgrade() -> None:
    for name in reversed(_COLUMNS):
        op.drop_column("tracks", name)
