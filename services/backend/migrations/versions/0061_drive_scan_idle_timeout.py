"""Per-drive scan idle limit (D73).

`drives.scan_idle_timeout_seconds` is how long makemkvcon may print nothing
before the scan (and the background title read) gives up. NULL follows the
default of 180 s; the drive's existing `prescan_timeout` stays the hard ceiling
on the whole scan.

Revision ID: 0061_drive_scan_idle_timeout
Revises: 0060_config_min_title_length
Create Date: 2026-11-28
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0061_drive_scan_idle_timeout"
down_revision: Union[str, None] = "0060_config_min_title_length"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("drives", sa.Column("scan_idle_timeout_seconds", sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column("drives", "scan_idle_timeout_seconds")
