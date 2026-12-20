"""Raw rip cleanup settings replace the retention policy (#887).

`config.remove_raw_on_abandon` and `config.remove_raw_on_delete` decide
whether abandoning or deleting a job also removes its `/raw/<job_id>/`
folder when the request does not say. Both default to true, so existing
rows are filled with true.

`config.default_retention_policy` (a VARCHAR holding the RetentionPolicy
enum) is dropped: nothing ever read it.

Revision ID: 0068_remove_raw_settings
Revises: 0052_config_min_title_length
Create Date: 2026-12-04
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0068_remove_raw_settings"
down_revision: Union[str, None] = "0052_config_min_title_length"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "config",
        sa.Column("remove_raw_on_abandon", sa.Boolean(), nullable=False, server_default=sa.text("true")),
    )
    op.add_column(
        "config",
        sa.Column("remove_raw_on_delete", sa.Boolean(), nullable=False, server_default=sa.text("true")),
    )
    op.drop_column("config", "default_retention_policy")


def downgrade() -> None:
    op.add_column(
        "config",
        sa.Column("default_retention_policy", sa.String(), nullable=False, server_default="prune_after_session"),
    )
    op.drop_column("config", "remove_raw_on_delete")
    op.drop_column("config", "remove_raw_on_abandon")
