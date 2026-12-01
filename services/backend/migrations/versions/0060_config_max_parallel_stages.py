"""config.max_parallel_stages: how many stage copies run at once

Revision ID: 0060_config_max_parallel_stages
Revises: 0059_task_side_gpu_claims
"""

from typing import Union

import sqlalchemy as sa
from alembic import op

revision: str = "0060_config_max_parallel_stages"
down_revision: Union[str, None] = "0059_task_side_gpu_claims"
branch_labels: Union[str, None] = None
depends_on: Union[str, None] = None


def upgrade() -> None:
    op.add_column("config", sa.Column("max_parallel_stages", sa.Integer(), nullable=False, server_default="1"))


def downgrade() -> None:
    op.drop_column("config", "max_parallel_stages")
