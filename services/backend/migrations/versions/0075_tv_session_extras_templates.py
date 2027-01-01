"""Extras templates for TV sessions: `sessions.extras_templates` on TV rows.

Movie sessions got the column in 0074. A TV session carries the same map, one
path template per extra role, with the folders under the show's folder
(`{show} ({year?})/Featurettes/...`). Every existing TV session, built-in or
user-made, gets the folder defaults: the seeder inserts missing built-in rows
and re-syncs a built-in's name and main template, not this map, so it cannot
reach the rows already in the database. Music, data and ISO sessions stay NULL.
The templates are written out here, not imported, so the migration keeps
meaning what it meant when it shipped.

Revision ID: 0075_tv_session_extras_templates
Revises: 0074_session_extras_templates
Create Date: 2026-11-29
"""

import json
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0075_tv_session_extras_templates"
down_revision: Union[str, None] = "0074_session_extras_templates"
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
    role: f"{{show}} ({{year?}})/{folder}/{{extra_title}} - {{transcode_slug}}.{{ext}}"
    for role, folder in _FOLDERS.items()
}
# A session with no transcode preset has no {transcode_slug} or {ext}; its ripped titles are MakeMKV's .mkv files.
_FOLDER_DEFAULTS_NO_PRESET = {
    role: f"{{show}} ({{year?}})/{folder}/{{extra_title}}.mkv" for role, folder in _FOLDERS.items()
}


def upgrade() -> None:
    for defaults, has_preset in ((_FOLDER_DEFAULTS, "IS NOT NULL"), (_FOLDER_DEFAULTS_NO_PRESET, "IS NULL")):
        op.execute(
            sa.text(
                "UPDATE sessions SET extras_templates = CAST(:defaults AS JSONB) "
                f"WHERE media_type = 'tv' AND transcode_preset_id {has_preset}"
            ).bindparams(defaults=json.dumps(defaults))
        )


def downgrade() -> None:
    op.execute(sa.text("UPDATE sessions SET extras_templates = NULL WHERE media_type = 'tv'"))
