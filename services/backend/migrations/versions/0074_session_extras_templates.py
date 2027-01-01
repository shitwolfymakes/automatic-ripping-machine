"""Per-session extras templates (D82): `sessions.extras_templates`.

One path template per extra role (trailer, featurette, deleted_scene,
behind_the_scenes, interview, short, extra), as a JSONB map keyed by role.
Movie sessions carry the full map; every other media type stays NULL. Every
existing movie session, built-in or user-made, gets the folder defaults (D90):
the seeder inserts missing built-in rows and re-syncs a built-in's name and main
template, not this map, so it cannot reach the rows already in the database.
The templates are written out here, not imported, so the migration keeps
meaning what it meant when it shipped.

Revision ID: 0074_session_extras_templates
Revises: 0073_track_roles_widened
Create Date: 2026-11-28
"""

import json
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0074_session_extras_templates"
down_revision: Union[str, None] = "0073_track_roles_widened"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_FOLDERS = {
    "trailer": "Trailers",
    "featurette": "Featurettes",
    "deleted_scene": "Deleted Scenes",
    "behind_the_scenes": "Behind The Scenes",
    "interview": "Interviews",
    "short": "Shorts",
    "extra": "Other",
}
_FOLDER_DEFAULTS = {
    role: f"{{title}} ({{year?}})/{folder}/{{extra_title}} - {{transcode_slug}}.{{ext}}"
    for role, folder in _FOLDERS.items()
}
# A session with no transcode preset has no {transcode_slug} or {ext}; its ripped titles are MakeMKV's .mkv files.
_FOLDER_DEFAULTS_NO_PRESET = {
    role: f"{{title}} ({{year?}})/{folder}/{{extra_title}}.mkv" for role, folder in _FOLDERS.items()
}


def upgrade() -> None:
    op.add_column("sessions", sa.Column("extras_templates", JSONB(), nullable=True))
    for defaults, has_preset in ((_FOLDER_DEFAULTS, "IS NOT NULL"), (_FOLDER_DEFAULTS_NO_PRESET, "IS NULL")):
        op.execute(
            sa.text(
                "UPDATE sessions SET extras_templates = CAST(:defaults AS JSONB) "
                f"WHERE media_type = 'movie' AND transcode_preset_id {has_preset}"
            ).bindparams(defaults=json.dumps(defaults))
        )


def downgrade() -> None:
    op.drop_column("sessions", "extras_templates")
