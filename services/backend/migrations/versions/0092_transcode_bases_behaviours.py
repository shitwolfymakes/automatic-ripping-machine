"""Per-family base presets, behaviours and an import marker on transcode profiles.

transcode_presets gains family_bases (the base preset per encoder family),
behaviours (per-profile deinterlace / hardware-decode overrides) and imported.
config gains transcode_deinterlace and transcode_hw_decode (VARCHAR, validated
app-side). The four H.265 built-ins get the GPU family bases and the built-in
video policy; any other profile on a stock CPU base preset with no family bases
gets that base's GPU siblings. VARCHAR only; no enums.

Downgrade drops the columns: stored family bases, behaviours and the import
marker are LOST on downgrade.

Revision ID: 0092_transcode_bases_behaviours
Revises: 0052_config_min_title_length
Create Date: 2026-12-14
"""

import json
from typing import Any, Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0092_transcode_bases_behaviours"
down_revision: Union[str, None] = "0052_config_min_title_length"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_STOCK_GPU_BASES: dict[str, dict[str, str]] = {
    "H.265 MKV 1080p30": {"nvenc_h265": "H.265 NVENC 1080p", "qsv_h265": "H.265 QSV 1080p"},
    "H.265 MKV 2160p60 4K": {"nvenc_h265": "H.265 NVENC 2160p 4K", "qsv_h265": "H.265 QSV 2160p 4K"},
}

_BUILTIN_VIDEO_POLICY: dict[str, Any] = {
    "PictureCropMode": 0,
    "VideoFramerate": "auto",
    "VideoFramerateMode": "vfr",
    "PictureDeinterlaceFilter": "off",
    "PictureCombDetectPreset": "off",
}

_BUILTIN_PRESET_REFS: dict[str, str] = {
    "tpr_builtin_plex_1080p_h265": "H.265 MKV 1080p30",
    "tpr_builtin_plex_1080p_h265_gpu": "H.265 MKV 1080p30",
    "tpr_builtin_plex_2160p_hevc": "H.265 MKV 2160p60 4K",
    "tpr_builtin_tv_plex_1080p_h265": "H.265 MKV 1080p30",
}


def _jsonb_literal(value: object) -> str:
    # text() reads ':name' as a bind parameter; '\:' keeps the JSON colons literal.
    return "CAST('" + json.dumps(value).replace("'", "''").replace(":", "\\:") + "' AS JSONB)"


def upgrade() -> None:
    op.add_column("transcode_presets", sa.Column("family_bases", postgresql.JSONB(), nullable=True))
    op.add_column("transcode_presets", sa.Column("behaviours", postgresql.JSONB(), nullable=True))
    op.add_column(
        "transcode_presets", sa.Column("imported", sa.Boolean(), nullable=False, server_default=sa.text("false"))
    )
    op.add_column("config", sa.Column("transcode_deinterlace", sa.String(), nullable=False, server_default="auto"))
    op.add_column("config", sa.Column("transcode_hw_decode", sa.String(), nullable=False, server_default="auto"))

    settings = _jsonb_literal({"common": _BUILTIN_VIDEO_POLICY, "encoders": {}})
    for preset_id, preset_ref in _BUILTIN_PRESET_REFS.items():
        op.execute(
            sa.text(
                "UPDATE transcode_presets SET "
                f"family_bases = {_jsonb_literal(_STOCK_GPU_BASES[preset_ref])}, "
                f"handbrake_settings = {settings} "
                f"WHERE id = '{preset_id}'"
            )
        )
    for preset_ref, bases in _STOCK_GPU_BASES.items():
        op.execute(
            sa.text(
                f"UPDATE transcode_presets SET family_bases = {_jsonb_literal(bases)} "
                f"WHERE preset_ref = '{preset_ref}' AND tool = 'handbrake' AND family_bases IS NULL"
            )
        )


def downgrade() -> None:
    op.drop_column("config", "transcode_hw_decode")
    op.drop_column("config", "transcode_deinterlace")
    op.drop_column("transcode_presets", "imported")
    op.drop_column("transcode_presets", "behaviours")
    op.drop_column("transcode_presets", "family_bases")
