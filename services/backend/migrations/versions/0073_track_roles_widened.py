"""Track roles widened: `other` is folded into `extra`.

`TrackRole` gains featurette / deleted_scene / behind_the_scenes / interview /
short and loses `other`. `tracks.role` is a VARCHAR, so only stored values
move: every `other` on a track row becomes `extra`. An `other` inside a job's
stored identity claims is read as `extra` by `TrackClaim` itself, so the JSON
is left alone. Existing `extra` rows keep `extra`; a re-identify picks up the
sub-kinds.

Revision ID: 0073_track_roles_widened
Revises: 0076_drive_scanning
Create Date: 2026-11-28
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0073_track_roles_widened"
down_revision: Union[str, None] = "0076_drive_scanning"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("UPDATE tracks SET role = 'extra' WHERE role = 'other';")


def downgrade() -> None:
    # `other` was folded into `extra`; the two cannot be told apart again, and
    # the new roles are not in the older enum, so fold them back into `extra`.
    new_roles = "('featurette', 'deleted_scene', 'behind_the_scenes', 'interview', 'short')"
    op.execute(f"UPDATE tracks SET role = 'extra' WHERE role IN {new_roles};")
