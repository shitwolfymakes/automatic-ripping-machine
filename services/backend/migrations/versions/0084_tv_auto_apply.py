"""Split the TV auto-apply switch from the episode one and rename the TV pick-best switch.

config.tv_auto_apply is NOT NULL and starts with the value config.episode_auto_apply holds, so a deployment keeps
the behaviour it has. config.episode_auto_pick_best becomes config.tv_auto_pick_best, values kept.

Downgrade drops tv_auto_apply and renames the pick-best column back.

Revision ID: 0084_tv_auto_apply
Revises: 0082_session_tick_one_version
Create Date: 2026-12-10
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0084_tv_auto_apply"
down_revision: Union[str, None] = "0082_session_tick_one_version"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("config", sa.Column("tv_auto_apply", sa.Boolean(), nullable=False, server_default=sa.text("true")))
    op.execute(sa.text("UPDATE config SET tv_auto_apply = episode_auto_apply"))
    op.alter_column("config", "episode_auto_pick_best", new_column_name="tv_auto_pick_best")


def downgrade() -> None:
    op.alter_column("config", "tv_auto_pick_best", new_column_name="episode_auto_pick_best")
    op.drop_column("config", "tv_auto_apply")
