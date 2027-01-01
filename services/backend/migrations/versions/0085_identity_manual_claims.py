"""Write operator-owned `manual` identity claims for jobs that carry an identity.

A job past identify carries its identity on the job row: its title, year, media type, external ids and poster. The
identification rebuild reads identity from per-source claims and resets every field no claim owns, so each such job
gets those values as a `manual` source in metadata_json.identity_claims, and identity_provenance records "manual"
for the fields the claim carries.

Settled statuses (ripped, ripped_partial, failed) always get the claim. The statuses between identify and the end of
the rip (identified, awaiting_review, ripping, ripped_awaiting_identify) get it unless the job is flagged
`unidentified`: its title is a placeholder, and a `manual` title would release it as if the operator had named it.
created and awaiting_user_id (no identity yet) and abandoned (the operator dropped the disc) are left alone. A job
with no title is skipped.

A job that already has a `manual` source (the operator ticked, renamed or placed something) keeps it, and gets the
identity values that source lacks; those are listed in the claim's extra under "migration_0085".

Downgrade removes only what was written here: a claim with detail "migration_0085", the listed values of an
operator's claim, and the provenance entries they set.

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
_IN_FLIGHT_STATUSES = ("identified", "awaiting_review", "ripping", "ripped_awaiting_identify")
_FLAG = "unidentified"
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


def _flagged_unidentified(metadata: Mapping[str, Any]) -> bool:
    """The job's `unidentified` flag: the `flags` section, else the top-level key of rows from before 0032."""
    flags = metadata.get("flags")
    if isinstance(flags, dict) and _FLAG in flags:
        return bool(flags[_FLAG])
    return bool(metadata.get(_FLAG))


def _has_identity(row: Mapping[str, Any]) -> bool:
    """The row carries an identity to keep: a title that, before the rip has settled, is not a placeholder."""
    if not (row["title"] or "").strip():
        return False
    return row["status"] in _SETTLED_STATUSES or not _flagged_unidentified(row["metadata_json"] or {})


def _manual_claim(existing: Any, values: Mapping[str, Any]) -> dict[str, Any] | None:
    """The job's `manual` claim carrying `values`: a new one, or the operator's own with the values it lacks added
    and listed in its extra. None when the operator's claim lacks none of them."""
    if not isinstance(existing, dict):
        return {"status": "ok", "detail": _DETAIL, "job": dict(values)}
    own = existing.get("job") or {}
    added = {name: value for name, value in values.items() if own.get(name) is None}
    if not added:
        return None
    return {**existing, "job": {**own, **added}, "extra": {**(existing.get("extra") or {}), _DETAIL: sorted(added)}}


def _written(claim: Any) -> set[str]:
    """The job fields this migration wrote into `claim`: every field of a claim it created, the listed ones of an
    operator's claim, none of any other."""
    if not isinstance(claim, dict):
        return set()
    if claim.get("detail") == _DETAIL:
        return set(claim.get("job") or {})
    listed = (claim.get("extra") or {}).get(_DETAIL)
    return set(listed) if isinstance(listed, list) else set()


def _with_manual_claim(row: Mapping[str, Any]) -> dict[str, Any] | None:
    """The update that gives the job's `manual` claim its identity, or None when the job is skipped."""
    if not _has_identity(row):
        return None
    metadata = row["metadata_json"] or {}
    claims = _claims_of(metadata)
    sources = claims.get("sources") or {}
    claim = _manual_claim(sources.get(_SOURCE), _job_claim(row))
    if claim is None:
        return None
    written = _written(claim)
    provenance = {**(row["identity_provenance"] or {}), **{f: _SOURCE for f in _PROVENANCE_FIELDS if f in written}}
    return {
        "metadata_json": {**metadata, "identity_claims": {**claims, "sources": {**sources, _SOURCE: claim}}},
        "identity_provenance": provenance,
    }


def _without_written(claim: Mapping[str, Any], written: set[str]) -> dict[str, Any]:
    """An operator's claim without the values this migration added to it."""
    restored = {key: value for key, value in claim.items() if key != "extra"}
    restored["job"] = {name: value for name, value in (claim.get("job") or {}).items() if name not in written}
    extra = {key: value for key, value in (claim.get("extra") or {}).items() if key != _DETAIL}
    return {**restored, "extra": extra} if extra else restored


def _without_manual_claim(row: Mapping[str, Any]) -> dict[str, Any] | None:
    """The update that removes what this migration wrote into the job's `manual` claim, or None when it wrote
    nothing there."""
    metadata = row["metadata_json"] or {}
    claims = _claims_of(metadata)
    sources = dict(claims.get("sources") or {})
    claim = sources.get(_SOURCE)
    written = _written(claim)
    if not written:
        return None
    if claim.get("detail") == _DETAIL:
        del sources[_SOURCE]
    else:
        sources[_SOURCE] = _without_written(claim, written)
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
    identified = _jobs.c.status.in_(_SETTLED_STATUSES + _IN_FLIGHT_STATUSES)
    _rewrite(sa.select(_jobs).where(identified), _with_manual_claim)


def downgrade() -> None:
    marked = sa.cast(_jobs.c.metadata_json, sa.Text).like(f"%{_DETAIL}%")
    _rewrite(sa.select(_jobs).where(marked), _without_manual_claim)
