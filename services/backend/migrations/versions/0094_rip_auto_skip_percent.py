"""Add the share of a disc that must be unticked for the Auto rip method to skip it.

config.rip_auto_skip_percent is NOT NULL and defaults to 25. jobs.rip_auto_skip_percent is the value a video job took
when it was created. Existing jobs keep NULL: Auto reads them per title as soon as a title is unticked, as it did when
they were created.

Revision ID: 0094_rip_auto_skip_percent
Revises: 0093_languages_ten_bit
Create Date: 2026-12-17
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0094_rip_auto_skip_percent"
down_revision: Union[str, None] = "0093_languages_ten_bit"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("config", sa.Column("rip_auto_skip_percent", sa.Integer(), nullable=False, server_default="25"))
    op.add_column("jobs", sa.Column("rip_auto_skip_percent", sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column("jobs", "rip_auto_skip_percent")
    op.drop_column("config", "rip_auto_skip_percent")
