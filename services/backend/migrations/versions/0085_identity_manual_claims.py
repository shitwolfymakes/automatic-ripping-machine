"""Write operator-owned `manual` identity claims for jobs whose identity is settled.

A job whose rip finished or failed already carries the identity the operator accepted: its title, year, media type,
external ids and poster sit on the job row. The identification rebuild reads identity from per-source claims, so
each such job gets a `manual` source in metadata_json.identity_claims holding those values, and
identity_provenance records "manual" for the fields the claim carries. Jobs still before or during a rip are left
alone; they are identified again under the new flow.

Settled statuses: ripped, ripped_partial, failed. ripped_awaiting_identify (identity never landed) and abandoned
(the operator dropped the disc) are not settled. A job with no title, or one that already has a `manual` source, is
skipped.

Downgrade removes only the claims written here (detail "migration_0085") and the provenance entries they set.

Revision ID: 0085_identity_manual_claims
Revises: 0084_tv_auto_apply
Create Date: 2026-12-10
"""

from typing import Any, Mapping, Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0085_identity_manual_claims"
down_revision: Union[str, None] = "0084_tv_auto_apply"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_SETTLED_STATUSES = ("ripped", "ripped_partial", "failed")
_SOURCE = "manual"
_DETAIL = "migration_0085"
_PROVENANCE_FIELDS = ("title", "year", "media_type", "poster_url")

_jobs = sa.table(
    "jobs",
    sa.column("id"),
    sa.column("status", sa.String),
    sa.column("title", sa.String),
    sa.column("year", sa.Integer),
    sa.column("media_type", sa.String),
    sa.column("poster_url", sa.String),
    sa.column("poster_url_manual", sa.String),
    sa.column("metadata_json", postgresql.JSONB),
    sa.column("identity_provenance", sa.JSON),
)


def _set_ids(metadata: Mapping[str, Any]) -> dict[str, Any] | None:
    """The stored external ids that are set; None when there are none."""
    identity = metadata.get("identity")
    stored = identity.get("external_ids") if isinstance(identity, dict) else None
    ids = {key: value for key, value in stored.items() if value is not None} if isinstance(stored, dict) else {}
    return ids or None


def _job_claim(row: Mapping[str, Any]) -> dict[str, Any]:
    """The claim's `job` section: the job row's identity values that are set."""
    values = {
        "title": str(row["title"]).strip(),
        "year": row["year"],
        "media_type": row["media_type"],
        "external_ids": _set_ids(row["metadata_json"] or {}),
        "poster_url": row["poster_url_manual"] or row["poster_url"],
    }
    return {key: value for key, value in values.items() if value is not None}


def _claims_of(metadata: Mapping[str, Any]) -> dict[str, Any]:
    claims = metadata.get("identity_claims")
    return claims if isinstance(claims, dict) else {}


def _with_manual_claim(row: Mapping[str, Any]) -> dict[str, Any] | None:
    """The update that adds the job's `manual` claim, or None when the job is skipped."""
    metadata = row["metadata_json"] or {}
    claims = _claims_of(metadata)
    sources = claims.get("sources") or {}
    if not (row["title"] or "").strip() or _SOURCE in sources:
        return None
    job_claim = _job_claim(row)
    claim = {"status": "ok", "detail": _DETAIL, "job": job_claim}
    provenance = {**(row["identity_provenance"] or {}), **{f: _SOURCE for f in _PROVENANCE_FIELDS if f in job_claim}}
    return {
        "metadata_json": {**metadata, "identity_claims": {**claims, "sources": {**sources, _SOURCE: claim}}},
        "identity_provenance": provenance,
    }


def _without_manual_claim(row: Mapping[str, Any]) -> dict[str, Any] | None:
    """The update that removes a claim this migration wrote, or None when the job has none."""
    metadata = row["metadata_json"] or {}
    claims = _claims_of(metadata)
    sources = dict(claims.get("sources") or {})
    claim = sources.get(_SOURCE)
    if not isinstance(claim, dict) or claim.get("detail") != _DETAIL:
        return None
    del sources[_SOURCE]
    written = set(claim.get("job") or {})
    provenance = {
        field: owner
        for field, owner in (row["identity_provenance"] or {}).items()
        if not (field in _PROVENANCE_FIELDS and field in written and owner == _SOURCE)
    }
    return {
        "metadata_json": {**metadata, "identity_claims": {**claims, "sources": sources}},
        "identity_provenance": provenance or None,
    }


def _rewrite(select: sa.Select[Any], build: Any) -> None:
    """Apply `build(row)` to every selected job. Offline (SQL script) mode has no rows to read, so it does nothing."""
    if op.get_context().as_sql:
        return
    conn = op.get_bind()
    for row in conn.execute(select).mappings().all():
        values = build(row)
        if values is not None:
            conn.execute(sa.update(_jobs).where(_jobs.c.id == row["id"]).values(**values))


def upgrade() -> None:
    _rewrite(sa.select(_jobs).where(_jobs.c.status.in_(_SETTLED_STATUSES)), _with_manual_claim)


def downgrade() -> None:
    marked = sa.cast(_jobs.c.metadata_json, sa.Text).like(f"%{_DETAIL}%")
    _rewrite(sa.select(_jobs).where(marked), _without_manual_claim)
