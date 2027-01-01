"""Move the "one version of the film" default from the global setting to the session.

`sessions.tick_one_version` (NOT NULL, default true) is the default for a video disc ripped under the session.
Every existing session takes the value `config.tick_one_version` has now, so an install keeps its behaviour;
the global column is then dropped. A job still takes the value at identify (`jobs.tick_one_version`).

Downgrade restores `config.tick_one_version` from the first built-in movie session's value (true when there is
none) and drops the session column.

Revision ID: 0082_session_tick_one_version
Revises: 0079_iso_name_hint_source
Create Date: 2026-12-08
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0082_session_tick_one_version"
down_revision: Union[str, None] = "0079_iso_name_hint_source"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("sessions", sa.Column("tick_one_version", sa.Boolean(), nullable=False, server_default="true"))
    # No config row yet (a fresh install seeds it after the migrations): the column default stands.
    op.execute("UPDATE sessions SET tick_one_version = COALESCE((SELECT tick_one_version FROM config LIMIT 1), true)")
    op.drop_column("config", "tick_one_version")


def downgrade() -> None:
    op.add_column("config", sa.Column("tick_one_version", sa.Boolean(), nullable=False, server_default="true"))
    op.execute(
        "UPDATE config SET tick_one_version = COALESCE("
        "(SELECT tick_one_version FROM sessions WHERE is_builtin AND media_type = 'movie' ORDER BY id LIMIT 1), true)"
    )
    op.drop_column("sessions", "tick_one_version")
