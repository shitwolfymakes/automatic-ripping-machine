"""Turn the Auto threshold round: the ticked share of the disc that rips the whole disc.

`rip_auto_skip_percent` was the unticked share at which Auto rips title by title; `rip_auto_full_disc_percent` is the
ticked share at which it rips the whole disc in one pass. A value turns into 100 minus it, so each saved choice and
each job keeps its behaviour, except the config row still on the old default (25), which takes the new default (50).
A job's NULL (created before the setting) stays NULL and reads as 100.

Revision ID: 0095_rip_auto_full_disc_percent
Revises: 0094_rip_auto_skip_percent
Create Date: 2026-12-18
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0095_rip_auto_full_disc_percent"
down_revision: str | None = "0094_rip_auto_skip_percent"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    for table in ("config", "jobs"):
        op.alter_column(table, "rip_auto_skip_percent", new_column_name="rip_auto_full_disc_percent")
    op.execute(
        "UPDATE config SET rip_auto_full_disc_percent = CASE WHEN rip_auto_full_disc_percent = 25 THEN 50 "
        "ELSE 100 - rip_auto_full_disc_percent END"
    )
    op.alter_column("config", "rip_auto_full_disc_percent", server_default="50")
    op.execute(
        "UPDATE jobs SET rip_auto_full_disc_percent = 100 - rip_auto_full_disc_percent "
        "WHERE rip_auto_full_disc_percent IS NOT NULL"
    )


def downgrade() -> None:
    op.execute(
        "UPDATE jobs SET rip_auto_full_disc_percent = 100 - rip_auto_full_disc_percent "
        "WHERE rip_auto_full_disc_percent IS NOT NULL"
    )
    op.execute(
        "UPDATE config SET rip_auto_full_disc_percent = CASE WHEN rip_auto_full_disc_percent = 50 THEN 25 "
        "ELSE 100 - rip_auto_full_disc_percent END"
    )
    op.alter_column("config", "rip_auto_full_disc_percent", server_default="25")
    for table in ("config", "jobs"):
        op.alter_column(table, "rip_auto_full_disc_percent", new_column_name="rip_auto_skip_percent")
