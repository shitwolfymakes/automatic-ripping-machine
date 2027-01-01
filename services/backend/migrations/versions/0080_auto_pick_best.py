"""Add the per-media-type "pick the best" switches for a close shortlist.

config.movie_auto_pick_best and config.episode_auto_pick_best are NOT NULL and default to false: identify applies the
top row of a close shortlist only when the switch is on (and the type's auto-apply switch is on too).

Downgrade drops both columns.

Revision ID: 0080_auto_pick_best
Revises: 0082_session_tick_one_version
Create Date: 2026-11-29
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0080_auto_pick_best"
down_revision: Union[str, None] = "0082_session_tick_one_version"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "config", sa.Column("movie_auto_pick_best", sa.Boolean(), nullable=False, server_default=sa.text("false"))
    )
    op.add_column(
        "config", sa.Column("episode_auto_pick_best", sa.Boolean(), nullable=False, server_default=sa.text("false"))
    )


def downgrade() -> None:
    op.drop_column("config", "episode_auto_pick_best")
    op.drop_column("config", "movie_auto_pick_best")
