"""Language preferences and a 10-bit behaviour on config; GPUs are re-probed.

config gains transcode_ten_bit and transcode_language_lists (VARCHAR, validated
app-side) and the audio_languages / subtitle_languages preference lists.
Imported profiles start at language_lists "leave" so their own lists stay as
imported. gpus gains probe_encoder_errors, and every GPU's probe result is
cleared so the next probe records the 10-bit encoders.

Downgrade drops the columns and strips the new override keys from stored
profile behaviours; the language settings are LOST on downgrade. The 10-bit
encoder kinds are removed from each GPU.

Revision ID: 0093_languages_ten_bit
Revises: 0092_transcode_bases_behaviours
Create Date: 2026-12-14
"""

import json
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0093_languages_ten_bit"
down_revision: Union[str, None] = "0092_transcode_bases_behaviours"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _jsonb_literal(value: object) -> str:
    # text() reads ':name' as a bind parameter; '\:' keeps the JSON colons literal.
    return "CAST('" + json.dumps(value).replace("'", "''").replace(":", "\\:") + "' AS JSONB)"


def upgrade() -> None:
    op.add_column("config", sa.Column("transcode_ten_bit", sa.String(), nullable=False, server_default="allow_8bit"))
    op.add_column("config", sa.Column("transcode_language_lists", sa.String(), nullable=False, server_default="fill"))
    op.add_column(
        "config",
        sa.Column("audio_languages", postgresql.ARRAY(sa.String()), nullable=False, server_default="{}"),
    )
    op.add_column(
        "config",
        sa.Column("subtitle_languages", postgresql.ARRAY(sa.String()), nullable=False, server_default="{}"),
    )
    op.execute(
        sa.text(
            "UPDATE transcode_presets SET behaviours = "
            "CASE WHEN jsonb_typeof(behaviours) = 'object' THEN behaviours ELSE CAST('{}' AS JSONB) END || "
            f"{_jsonb_literal({'language_lists': 'leave'})} "
            "WHERE imported AND (behaviours IS NULL OR behaviours->'language_lists' IS NULL)"
        )
    )
    op.add_column(
        "gpus",
        sa.Column("probe_encoder_errors", postgresql.JSONB(), nullable=False, server_default="{}"),
    )
    op.execute(sa.text("UPDATE gpus SET probed_at = NULL, probe_error = NULL, probe_encoder_errors = '{}'"))


def downgrade() -> None:
    op.drop_column("gpus", "probe_encoder_errors")
    op.execute(
        sa.text("UPDATE gpus SET encoder_kinds = array_remove(array_remove(encoder_kinds, 'h265_10'), 'av1_10')")
    )
    op.execute(
        sa.text(
            "UPDATE transcode_presets SET behaviours = behaviours - 'language_lists' - 'ten_bit' "
            "WHERE jsonb_typeof(behaviours) = 'object'"
        )
    )
    op.drop_column("config", "subtitle_languages")
    op.drop_column("config", "audio_languages")
    op.drop_column("config", "transcode_language_lists")
    op.drop_column("config", "transcode_ten_bit")
