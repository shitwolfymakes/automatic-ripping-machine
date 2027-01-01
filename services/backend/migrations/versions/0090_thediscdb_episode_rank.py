"""Put TheDiscDB first in every saved TV shows list.

TheDiscDB's episode placements now rank in `config.episode_sources`, and only when the list holds `thediscdb`. A
list the operator saved before holds only the online providers, so without it their exact disc matches would stop
being used. Each non-NULL list that lacks `thediscdb` gets it prepended, which keeps the disc map winning as
before; a NULL list already reads as the default order, TheDiscDB first.

Downgrade removes `thediscdb` from every saved list.

Revision ID: 0090_thediscdb_episode_rank
Revises: 0089_claims_null_job
Create Date: 2026-12-12
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0090_thediscdb_episode_rank"
down_revision: Union[str, None] = "0089_claims_null_job"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        "UPDATE config SET episode_sources = array_prepend('thediscdb'::varchar, episode_sources) "
        "WHERE episode_sources IS NOT NULL AND NOT ('thediscdb' = ANY (episode_sources))"
    )


def downgrade() -> None:
    op.execute(
        "UPDATE config SET episode_sources = array_remove(episode_sources, 'thediscdb'::varchar) "
        "WHERE episode_sources IS NOT NULL"
    )
