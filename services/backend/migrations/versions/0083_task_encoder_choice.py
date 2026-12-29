"""Record the encoder each transcode task runs on (#976).

Three nullable columns on transcode_tasks, written when the dispatcher spawns
the task: the resolved catalog encoder id, the device path it runs on (NULL on
the CPU), and why a GPU-capable profile fell back to the CPU. Existing rows
keep NULL: their claim outcome was never recorded.

Revision ID: 0083_task_encoder_choice
Revises: 0082_session_tick_one_version
Create Date: 2026-12-10
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0083_task_encoder_choice"
down_revision: Union[str, None] = "0082_session_tick_one_version"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_COLUMNS = ("encoder", "encoder_device", "cpu_fallback_reason")


def upgrade() -> None:
    for name in _COLUMNS:
        op.add_column("transcode_tasks", sa.Column(name, sa.String(), nullable=True))


def downgrade() -> None:
    for name in reversed(_COLUMNS):
        op.drop_column("transcode_tasks", name)
