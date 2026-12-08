"""Add drives.scanning: a ripper-reported pre-job scan is running.

Revision ID: 0076_drive_scanning
Revises: 0052_config_min_title_length
Create Date: 2026-12-08
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0076_drive_scanning"
down_revision: Union[str, None] = "0052_config_min_title_length"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("drives", sa.Column("scanning", sa.Boolean(), nullable=False, server_default="false"))


def downgrade() -> None:
    op.drop_column("drives", "scanning")
