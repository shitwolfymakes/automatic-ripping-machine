"""Track roles widened (D80): `other` is folded into `extra`.

`TrackRole` gains trailer / featurette / deleted_scene / behind_the_scenes /
interview / short and loses `other`. `tracks.role` is a VARCHAR, so only stored
values move: every `other` becomes `extra`, on the track rows and inside the
job's stored identity claims. Existing `extra` rows keep `extra`; a
re-identify picks up the sub-kinds.

Revision ID: 0062_track_roles_widened
Revises: 0061_drive_scan_idle_timeout
Create Date: 2026-11-28
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0062_track_roles_widened"
down_revision: Union[str, None] = "0061_drive_scan_idle_timeout"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("UPDATE tracks SET role = 'extra' WHERE role = 'other';")
    # metadata_json.identity_claims.sources.<source>.tracks.<ref>.role
    op.execute("""
        UPDATE jobs SET metadata_json = jsonb_set(
            metadata_json::jsonb,
            '{identity_claims,sources}',
            (
                SELECT COALESCE(jsonb_object_agg(s.key,
                    CASE WHEN jsonb_typeof(s.value -> 'tracks') = 'object' THEN
                        jsonb_set(s.value, '{tracks}', COALESCE((
                            SELECT jsonb_object_agg(t.key,
                                CASE WHEN t.value ->> 'role' = 'other'
                                    THEN jsonb_set(t.value, '{role}', '"extra"'::jsonb)
                                    ELSE t.value
                                END)
                            FROM jsonb_each(s.value -> 'tracks') AS t
                        ), '{}'::jsonb))
                    ELSE s.value END
                ), '{}'::jsonb)
                FROM jsonb_each(metadata_json::jsonb #> '{identity_claims,sources}') AS s
            )
        )::json
        WHERE jsonb_typeof(metadata_json::jsonb #> '{identity_claims,sources}') = 'object'
          AND metadata_json::jsonb::text LIKE '%"role": "other"%';
    """)


def downgrade() -> None:
    # `other` was folded into `extra`; the two cannot be told apart again, and
    # the new roles are not in the older enum, so fold them back into `extra`.
    new_roles = "('featurette', 'deleted_scene', 'behind_the_scenes', 'interview', 'short')"
    op.execute(f"UPDATE tracks SET role = 'extra' WHERE role IN {new_roles};")
