"""Scan facts and the Blu-ray title verdict on tracks (#705, D13).

Four nullable columns, no backfill: jobs scanned before this are dead, and a
stored scan re-read later classifies as all-PRIMARY. `title_class` is VARCHAR
validated by the app (`enum_column`), never a native enum type.

Revision ID: 0070_track_title_class
Revises: 0052_config_min_title_length
Create Date: 2026-12-06
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0070_track_title_class"
down_revision: Union[str, None] = "0052_config_min_title_length"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_COLUMNS = ("source_file", "playlist_name", "title_class", "title_class_ref")


def upgrade() -> None:
    for name in _COLUMNS:
        op.add_column("tracks", sa.Column(name, sa.String(), nullable=True))


def downgrade() -> None:
    for name in reversed(_COLUMNS):
        op.drop_column("tracks", name)
