"""Per-session raw cleanup on completion (#887).

`sessions.remove_raw_on_complete`: when an application of the session
settles DONE, the job's `/raw/<job_id>/` folder is removed once nothing else
on the job needs it. Defaults to true, so existing sessions are filled with
true.

Revision ID: 0069_session_remove_raw_on_complete
Revises: 0068_remove_raw_settings
Create Date: 2026-12-04
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0069_session_remove_raw_on_complete"
down_revision: Union[str, None] = "0068_remove_raw_settings"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "sessions",
        sa.Column("remove_raw_on_complete", sa.Boolean(), nullable=False, server_default=sa.text("true")),
    )


def downgrade() -> None:
    op.drop_column("sessions", "remove_raw_on_complete")
