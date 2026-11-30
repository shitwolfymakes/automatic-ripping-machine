"""Move the "one version of the film" default from the global setting to the session (D97).

`sessions.tick_one_version` (NOT NULL, default true) is the default for a video disc ripped under the session.
Every existing session takes the value `config.tick_one_version` has now, so an install keeps its behaviour;
the global column is then dropped. A job still snapshots the value at identify (`jobs.tick_one_version`).

Downgrade restores `config.tick_one_version` from the built-in movie session's value (true when there is none)
and drops the session column.

Revision ID: 0067_session_tick_one_version
Revises: 0066_auto_pick_best
Create Date: 2026-11-29
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0067_session_tick_one_version"
down_revision: Union[str, None] = "0066_auto_pick_best"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("sessions", sa.Column("tick_one_version", sa.Boolean(), nullable=False, server_default="true"))
    op.execute("UPDATE sessions SET tick_one_version = (SELECT tick_one_version FROM config LIMIT 1)")
    op.drop_column("config", "tick_one_version")


def downgrade() -> None:
    op.add_column("config", sa.Column("tick_one_version", sa.Boolean(), nullable=False, server_default="true"))
    op.execute(
        "UPDATE config SET tick_one_version = COALESCE("
        "(SELECT tick_one_version FROM sessions WHERE is_builtin AND media_type = 'movie' LIMIT 1), true)"
    )
    op.drop_column("sessions", "tick_one_version")
