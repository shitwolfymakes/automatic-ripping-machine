"""Normalise stored external ids to a plain mapping of id key to string id.

External ids are a mapping keyed by id key with string values. Stored ids were already dicts, but they could hold
nulls (unset fields), empty strings, numbers and (from requests) keys of any form. Ids live in these places, each
normalised the same way (blank values dropped, numbers turned into strings, values that are no id dropped, keys that
are not of the id key form `^[a-z][a-z0-9_]*$` dropped):

- jobs.metadata_json.identity.external_ids
- the job claim of every source in jobs.metadata_json.identity_claims.sources (`job.external_ids`)
- the `ids` of every candidate, the runner-up and the held candidate in jobs.metadata_json.identify_report
- tracks.imdb_id: an empty value becomes NULL

Downgrade does nothing: the old shape read every normalised mapping as it is.

Revision ID: 0087_external_ids_mapping
Revises: 0086_identity_source_ids
Create Date: 2026-12-11
"""

import re
from collections.abc import Callable
from typing import Any, Mapping, Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0087_external_ids_mapping"
down_revision: Union[str, None] = "0086_identity_source_ids"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_ID_KEY = re.compile("^[a-z][a-z0-9_]*$")
# The identify report's single candidates (besides its `candidates` list).
_REPORT_CANDIDATES = ("runner_up", "held")

_jobs = sa.table("jobs", sa.column("id"), sa.column("metadata_json", postgresql.JSONB))
_tracks = sa.table("tracks", sa.column("id"), sa.column("imdb_id"))


def _id(value: Any) -> str | None:
    """A stored id value as a string id; None for a blank one or a value that is no id."""
    if isinstance(value, bool) or not isinstance(value, str | int | float):
        return None
    text = str(value).strip()
    return text or None


def normalised_ids(ids: Any) -> Any:
    """`ids` as a mapping of id key to string id; anything that is not a dict as it is."""
    if not isinstance(ids, dict):
        return ids
    return {
        key: value
        for key, raw in ids.items()
        if isinstance(key, str) and _ID_KEY.fullmatch(key) and (value := _id(raw)) is not None
    }


def _with_ids(section: Any, key: str) -> Any:
    """`section` with its `key` ids normalised; a section that is not a dict, or has no such key, as it is."""
    if not isinstance(section, dict) or key not in section:
        return section
    return {**section, key: normalised_ids(section[key])}


def _source(source: Any) -> Any:
    """A claim source with its job claim ids normalised; a source that is not a dict, or has no job claim, as it is."""
    if not isinstance(source, dict) or "job" not in source:
        return source
    return {**source, "job": _with_ids(source["job"], "external_ids")}


def _claims(claims: Any) -> Any:
    """identity_claims with each source's job claim ids normalised."""
    sources = claims.get("sources") if isinstance(claims, dict) else None
    if not isinstance(sources, dict):
        return claims
    fixed = {sid: _source(source) for sid, source in sources.items()}
    return {**claims, "sources": fixed}


def _report(report: Any) -> Any:
    """identify_report with the ids of each candidate, the runner-up and the held candidate normalised."""
    if not isinstance(report, dict):
        return report
    out = {**report, **{key: _with_ids(report[key], "ids") for key in _REPORT_CANDIDATES if key in report}}
    candidates = report.get("candidates")
    if isinstance(candidates, list):
        out["candidates"] = [_with_ids(c, "ids") for c in candidates]
    return out


def normalised_metadata(metadata: Any) -> Any:
    """metadata_json with the ids of its identity section, claims and identify report normalised."""
    if not isinstance(metadata, dict):
        return metadata
    out = dict(metadata)
    if "identity" in out:
        out["identity"] = _with_ids(out["identity"], "external_ids")
    if "identity_claims" in out:
        out["identity_claims"] = _claims(out["identity_claims"])
    if "identify_report" in out:
        out["identify_report"] = _report(out["identify_report"])
    return out


def _job_update(row: Mapping[str, Any]) -> dict[str, Any] | None:
    metadata = normalised_metadata(row["metadata_json"])
    return {"metadata_json": metadata} if metadata != row["metadata_json"] else None


def _track_update(row: Mapping[str, Any]) -> dict[str, Any] | None:
    imdb = _id(row["imdb_id"])
    return {"imdb_id": imdb} if imdb != row["imdb_id"] else None


def _rewrite(table: sa.TableClause, select: sa.Select[Any], build: Callable[..., dict[str, Any] | None]) -> None:
    """Apply `build(row)` to every selected row. Offline (SQL script) mode has no rows to read, so it does nothing."""
    if op.get_context().as_sql:
        return
    conn = op.get_bind()
    for row in conn.execute(select).mappings().all():
        values = build(row)
        if values is not None:
            conn.execute(sa.update(table).where(table.c.id == row["id"]).values(**values))


def upgrade() -> None:
    _rewrite(_jobs, sa.select(_jobs).where(_jobs.c.metadata_json.is_not(None)), _job_update)
    _rewrite(_tracks, sa.select(_tracks).where(_tracks.c.imdb_id.is_not(None)), _track_update)


def downgrade() -> None:
    pass
