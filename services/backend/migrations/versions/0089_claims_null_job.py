"""Give every claim source stored with a null job claim an empty one.

`identity_claims.sources.<id>.job` is a job claim object; a source with no job fields stores `{}` or leaves the key
out. 0087 wrote `"job": null` into every source that had left it out, and the claims then fail validation and read
as empty. Each null `job` in jobs.metadata_json.identity_claims.sources becomes `{}`; nothing else changes.

Downgrade does nothing: `{}` is a valid job claim under every earlier revision.

Revision ID: 0089_claims_null_job
Revises: 0088_provider_settings
Create Date: 2026-12-11
"""

from collections.abc import Mapping
from typing import Any, Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0089_claims_null_job"
down_revision: Union[str, None] = "0088_provider_settings"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_jobs = sa.table("jobs", sa.column("id"), sa.column("metadata_json", postgresql.JSONB))


def _source(source: Any) -> Any:
    """A claim source with a null job claim made empty; any other source as it is."""
    if isinstance(source, dict) and "job" in source and source["job"] is None:
        return {**source, "job": {}}
    return source


def fixed_metadata(metadata: Any) -> Any:
    """metadata_json with every null job claim in identity_claims.sources made empty; odd shapes as they are."""
    claims = metadata.get("identity_claims") if isinstance(metadata, dict) else None
    sources = claims.get("sources") if isinstance(claims, dict) else None
    if not isinstance(sources, dict):
        return metadata
    fixed = {sid: _source(source) for sid, source in sources.items()}
    return {**metadata, "identity_claims": {**claims, "sources": fixed}}


def _job_update(row: Mapping[str, Any]) -> dict[str, Any] | None:
    metadata = fixed_metadata(row["metadata_json"])
    return {"metadata_json": metadata} if metadata != row["metadata_json"] else None


def upgrade() -> None:
    """Rewrite each job whose claims hold a null job claim. Offline (SQL script) mode has no rows to read."""
    if op.get_context().as_sql:
        return
    conn = op.get_bind()
    for row in conn.execute(sa.select(_jobs).where(_jobs.c.metadata_json.is_not(None))).mappings().all():
        values = _job_update(row)
        if values is not None:
            conn.execute(sa.update(_jobs).where(_jobs.c.id == row["id"]).values(**values))


def downgrade() -> None:
    pass
