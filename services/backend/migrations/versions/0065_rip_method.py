"""Add the rip method setting (a global default, a per-drive override) and the job's record of how it ripped.

config.rip_method is NOT NULL and defaults to 'auto'. drives.rip_method is nullable; NULL follows the global.
jobs.rip_method is the method a video job took when it was created; jobs.rip_invocation is the invocation Start chose
from it and the ticks (written once, NULL before Start). All are VARCHAR (app-validated enums).

Backfill, once: a started DVD/Blu-ray job with a video title records the invocation it ran. Only a per-title rip
leaves a SKIPPED track or writes under a `title-NN` folder, so either marks per_title and every other started job is
mkv_all. A video job that has not started takes the default method, auto.

Downgrade drops the four columns.

Revision ID: 0065_rip_method
Revises: 0064_tv_session_extras_templates
Create Date: 2026-11-29
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0065_rip_method"
down_revision: Union[str, None] = "0064_tv_session_extras_templates"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("config", sa.Column("rip_method", sa.String(), nullable=False, server_default="auto"))
    op.add_column("drives", sa.Column("rip_method", sa.String(), nullable=True))
    op.add_column("jobs", sa.Column("rip_method", sa.String(), nullable=True))
    op.add_column("jobs", sa.Column("rip_invocation", sa.String(), nullable=True))
    op.execute(
        "UPDATE jobs SET rip_invocation = CASE WHEN EXISTS ("
        "SELECT 1 FROM tracks WHERE tracks.job_id = jobs.id "
        "AND (tracks.status = 'skipped' OR tracks.output_path LIKE '%/title-__/%')"
        ") THEN 'per_title' ELSE 'mkv_all' END "
        "WHERE jobs.started_at IS NOT NULL AND jobs.disc_type IN ('dvd', 'bluray') "
        "AND EXISTS (SELECT 1 FROM tracks WHERE tracks.job_id = jobs.id AND tracks.kind = 'video_title')"
    )
    op.execute(
        "UPDATE jobs SET rip_method = 'auto' "
        "WHERE disc_type IN ('dvd', 'bluray') "
        "AND status IN ('created', 'awaiting_user_id', 'identified', 'awaiting_review')"
    )


def downgrade() -> None:
    op.drop_column("jobs", "rip_invocation")
    op.drop_column("jobs", "rip_method")
    op.drop_column("drives", "rip_method")
    op.drop_column("config", "rip_method")
