"""Per-device GPU concurrency and transcode pools (#650).

The GPU claim moves from the gpus row (status, claimed_by_task_id) onto the
transcode task (gpu_id), so a device can hold several tasks. Each spawned task
records its pool, each GPU gets a concurrency limit, and the config gets the
CPU and audio pool limits.

Live claims carry over: a queued or in-progress task that a gpus row pointed at
gets that row as its gpu_id and the 'gpu' pool, and every other in-progress
transcoder task gets the 'audio' or 'cpu' pool. A CPU or audio task spawned
but not yet claimed has no marker to carry. The downgrade derives gpus.status
and gpus.claimed_by_task_id back from live tasks (the lowest task id when a
device holds several).

Revision ID: 0059_task_side_gpu_claims
Revises: 0052_config_min_title_length
Create Date: 2026-11-30
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0059_task_side_gpu_claims"
down_revision: Union[str, None] = "0052_config_min_title_length"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_LIVE = "('queued', 'in_progress')"
# passthrough_executor.IN_PROCESS_CLAIMANT, frozen here as migrations never import app code.
_IN_PROCESS_CLAIMANT = "backend-inprocess"


def _add_task_columns() -> None:
    op.add_column(
        "transcode_tasks",
        sa.Column("gpu_id", sa.String(), sa.ForeignKey("gpus.id", ondelete="SET NULL"), nullable=True),
    )
    op.add_column("transcode_tasks", sa.Column("pool", sa.String(), nullable=True))
    op.create_index("ix_transcode_tasks_gpu_id", "transcode_tasks", ["gpu_id"])


def _carry_claims_to_tasks() -> None:
    op.execute(
        "UPDATE transcode_tasks t SET gpu_id = g.id, pool = 'gpu' "
        f"FROM gpus g WHERE g.claimed_by_task_id = t.id AND t.status IN {_LIVE}"
    )


def _carry_pools_to_running_tasks() -> None:
    # A running transcoder container outlives the redeploy, so its task keeps
    # counting in its pool: audio for an abcde preset, CPU otherwise (a task
    # whose preset no longer resolves included). Passthrough moves hold no pool.
    op.execute(
        "UPDATE transcode_tasks t SET pool = CASE WHEN EXISTS ("
        "SELECT 1 FROM session_applications a "
        "JOIN sessions s ON s.id = a.session_id "
        "JOIN transcode_presets p ON p.id = s.transcode_preset_id "
        "WHERE a.id = t.session_application_id AND p.tool = 'abcde'"
        ") THEN 'audio' ELSE 'cpu' END "
        "WHERE t.status = 'in_progress' AND t.pool IS NULL "
        f"AND t.claimed_by IS DISTINCT FROM '{_IN_PROCESS_CLAIMANT}'"
    )


def _add_gpu_limit() -> None:
    op.add_column(
        "gpus",
        sa.Column("max_concurrent_tasks", sa.Integer(), nullable=False, server_default="1"),
    )
    op.create_check_constraint("ck_gpus_max_concurrent_tasks_positive", "gpus", "max_concurrent_tasks >= 1")


def _drop_gpu_claim_columns() -> None:
    op.drop_column("gpus", "claimed_by_task_id")
    op.drop_column("gpus", "status")


def _add_pool_settings() -> None:
    op.add_column("config", sa.Column("max_parallel_cpu_transcodes", sa.Integer(), nullable=False, server_default="1"))
    op.add_column(
        "config", sa.Column("max_parallel_audio_transcodes", sa.Integer(), nullable=False, server_default="8")
    )


def upgrade() -> None:
    _add_task_columns()
    _carry_claims_to_tasks()
    _carry_pools_to_running_tasks()
    _add_gpu_limit()
    _drop_gpu_claim_columns()
    _add_pool_settings()


def _drop_pool_settings() -> None:
    op.drop_column("config", "max_parallel_audio_transcodes")
    op.drop_column("config", "max_parallel_cpu_transcodes")


def _restore_gpu_claim_columns() -> None:
    op.add_column("gpus", sa.Column("status", sa.String(), nullable=False, server_default="available"))
    op.add_column(
        "gpus",
        sa.Column(
            "claimed_by_task_id",
            sa.String(),
            sa.ForeignKey("transcode_tasks.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )


def _derive_claims_from_tasks() -> None:
    op.execute(
        "UPDATE gpus g SET status = 'busy', claimed_by_task_id = live.task_id "
        "FROM (SELECT t.gpu_id AS gpu_id, MIN(t.id) AS task_id FROM transcode_tasks t "
        f"WHERE t.gpu_id IS NOT NULL AND t.status IN {_LIVE} GROUP BY t.gpu_id) live "
        "WHERE live.gpu_id = g.id"
    )


def _drop_gpu_limit() -> None:
    op.drop_constraint("ck_gpus_max_concurrent_tasks_positive", "gpus", type_="check")
    op.drop_column("gpus", "max_concurrent_tasks")


def _drop_task_columns() -> None:
    op.drop_index("ix_transcode_tasks_gpu_id", table_name="transcode_tasks")
    op.drop_column("transcode_tasks", "pool")
    op.drop_column("transcode_tasks", "gpu_id")


def downgrade() -> None:
    _drop_pool_settings()
    _restore_gpu_claim_columns()
    _derive_claims_from_tasks()
    _drop_gpu_limit()
    _drop_task_columns()
