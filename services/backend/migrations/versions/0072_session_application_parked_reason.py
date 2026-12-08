"""Why a parked session application is held (#864).

`parked_reason` names what holds a WAITING_IDENTIFY application
(transcode_disabled, encoder_unavailable or collisions; VARCHAR, validated in
the app layer) and `parked_detail` carries the detail behind it: the encoder
no device can run, or the colliding output paths. Both stay NULL on rows
parked for any other reason and are cleared when the application queues.

Revision ID: 0072_session_application_parked_reason
Revises: 0059_task_side_gpu_claims
Create Date: 2026-12-08
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0072_session_application_parked_reason"
down_revision: Union[str, None] = "0059_task_side_gpu_claims"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("session_applications", sa.Column("parked_reason", sa.String(), nullable=True))
    op.add_column("session_applications", sa.Column("parked_detail", JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column("session_applications", "parked_detail")
    op.drop_column("session_applications", "parked_reason")
