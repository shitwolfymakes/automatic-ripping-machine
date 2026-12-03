"""Drop rip_presets.identification_mode (#310).

The column was written by the rip-preset API and seeders but read by
nothing: identify behaviour is driven by `config.block_on_miss`. It is a
plain VARCHAR (enum_column), so there is no Postgres enum type to drop.

The downgrade restores the NOT NULL column. Existing rows are backfilled
with 'required' through a temporary server default, which is then removed
so the column matches 0001_initial (no default).

Revision ID: 0061_drop_rip_preset_identification_mode
Revises: 0060_config_max_parallel_stages
Create Date: 2026-12-03
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0061_drop_rip_preset_identification_mode"
down_revision: Union[str, None] = "0060_config_max_parallel_stages"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_column("rip_presets", "identification_mode")


def downgrade() -> None:
    op.add_column(
        "rip_presets",
        sa.Column("identification_mode", sa.String(), nullable=False, server_default="required"),
    )
    op.alter_column("rip_presets", "identification_mode", server_default=None)
