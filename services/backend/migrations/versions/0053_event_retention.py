"""Event retention (#392).

`config.event_retention_days` is how long the message dispatcher keeps a
settled event (notified, or of a type no notification selects) before it
prunes it; 0 keeps every event. NOT NULL with a server default of 30, so
existing rows take the default.

Inbox and dispatch-log rows reference events ON DELETE SET NULL. Postgres
runs that action as one UPDATE per deleted event, so their `event_id`
columns are indexed to keep a prune batch from scanning both tables for
every event it deletes.

Revision ID: 0053_event_retention
Revises: 0052_config_min_title_length
Create Date: 2026-12-03
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0053_event_retention"
down_revision: Union[str, None] = "0052_config_min_title_length"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("config", sa.Column("event_retention_days", sa.Integer(), nullable=False, server_default="30"))
    op.create_index("ix_notification_inbox_event_id", "notification_inbox", ["event_id"])
    op.create_index("ix_notification_dispatch_log_event_id", "notification_dispatch_log", ["event_id"])


def downgrade() -> None:
    op.drop_index("ix_notification_dispatch_log_event_id", table_name="notification_dispatch_log")
    op.drop_index("ix_notification_inbox_event_id", table_name="notification_inbox")
    op.drop_column("config", "event_retention_days")
