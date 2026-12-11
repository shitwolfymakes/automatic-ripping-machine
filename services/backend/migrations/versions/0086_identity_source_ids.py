"""Rename stored identity source ids to the identification rebuild's ids, and drop the old identify sections.

Source ids appear in three places: the keys of metadata_json.identity_claims.sources and the values of
metadata_json.identity_claims.pin on jobs, and the values of identity_provenance on jobs and tracks. Each old id is
renamed:

- thediscdb -> placement:disc_map
- episodes_<provider> -> placement:episode_runtime:<provider>
- bd_title -> hint:bd_title, iso_name -> hint:iso_name, label -> hint:volume_label

When a job already has a source under the new id, that source is kept and the old one is dropped. Other ids (manual,
preset, work:*, and the new ids) are left as they are. The metadata_json sections identify_match, identify_attempts
and identity_suggestion, which nothing reads any more, are removed.

Downgrade renames the new ids back to the old ones (including sources the new code wrote under them). The removed
sections cannot be restored.

Revision ID: 0086_identity_source_ids
Revises: 0085_identity_manual_claims
Create Date: 2026-12-10
"""

from collections.abc import Callable
from typing import Any, Mapping, Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0086_identity_source_ids"
down_revision: Union[str, None] = "0085_identity_manual_claims"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_RENAMED: dict[str, str] = {
    "thediscdb": "placement:disc_map",
    "bd_title": "hint:bd_title",
    "iso_name": "hint:iso_name",
    "label": "hint:volume_label",
}
_RESTORED: dict[str, str] = {new: old for old, new in _RENAMED.items()}
_OLD_EPISODE_PREFIX = "episodes_"
_NEW_EPISODE_PREFIX = "placement:episode_runtime:"
_DROPPED_SECTIONS = ("identify_match", "identify_attempts", "identity_suggestion")

Rename = Callable[[str], str]

_jobs = sa.table(
    "jobs",
    sa.column("id"),
    sa.column("metadata_json", postgresql.JSONB),
    sa.column("identity_provenance", sa.JSON),
)
_tracks = sa.table("tracks", sa.column("id"), sa.column("identity_provenance", sa.JSON))


def _swap_prefix(source_id: str, old: str, new: str) -> str | None:
    return new + source_id[len(old) :] if source_id.startswith(old) else None


def new_id(source_id: str) -> str:
    """The rebuild's id for an old source id; any other id unchanged."""
    swapped = _swap_prefix(source_id, _OLD_EPISODE_PREFIX, _NEW_EPISODE_PREFIX)
    return swapped if swapped is not None else _RENAMED.get(source_id, source_id)


def old_id(source_id: str) -> str:
    """The old id for a rebuild source id; any other id unchanged."""
    swapped = _swap_prefix(source_id, _NEW_EPISODE_PREFIX, _OLD_EPISODE_PREFIX)
    return swapped if swapped is not None else _RESTORED.get(source_id, source_id)


def _renamed_values(mapping: Any, rename: Rename) -> Any:
    """A {name: source id} map with every string id renamed; anything that is not a dict as it is."""
    if not isinstance(mapping, dict):
        return mapping
    return {key: rename(value) if isinstance(value, str) else value for key, value in mapping.items()}


def _renamed_sources(sources: Any, rename: Rename) -> Any:
    """The sources keyed by renamed id. A source already stored under its target id wins over a renamed one."""
    if not isinstance(sources, dict):
        return sources
    out = {sid: claim for sid, claim in sources.items() if rename(sid) == sid}
    for sid, claim in sources.items():
        out.setdefault(rename(sid), claim)
    return out


def _renamed_claims(claims: dict[str, Any], rename: Rename) -> dict[str, Any]:
    """identity_claims with its source keys and pins renamed."""
    out = dict(claims)
    if "sources" in claims:
        out["sources"] = _renamed_sources(claims["sources"], rename)
    if "pin" in claims:
        out["pin"] = _renamed_values(claims["pin"], rename)
    return out


def _metadata(metadata: Any, rename: Rename, drop: Sequence[str]) -> Any:
    """metadata_json with its claims' source ids renamed and the `drop` sections removed."""
    if not isinstance(metadata, dict):
        return metadata
    out = {key: value for key, value in metadata.items() if key not in drop}
    claims = out.get("identity_claims")
    if isinstance(claims, dict):
        out["identity_claims"] = _renamed_claims(claims, rename)
    return out


def _changed(row: Mapping[str, Any], values: dict[str, Any]) -> dict[str, Any] | None:
    """Only the columns whose value changed; None when nothing did."""
    changed = {column: value for column, value in values.items() if value != row[column]}
    return changed or None


def _job_update(rename: Rename, drop: Sequence[str]) -> Callable[[Mapping[str, Any]], dict[str, Any] | None]:
    def build(row: Mapping[str, Any]) -> dict[str, Any] | None:
        return _changed(
            row,
            {
                "metadata_json": _metadata(row["metadata_json"], rename, drop),
                "identity_provenance": _renamed_values(row["identity_provenance"], rename),
            },
        )

    return build


def _track_update(rename: Rename) -> Callable[[Mapping[str, Any]], dict[str, Any] | None]:
    def build(row: Mapping[str, Any]) -> dict[str, Any] | None:
        return _changed(row, {"identity_provenance": _renamed_values(row["identity_provenance"], rename)})

    return build


def _rewrite(table: sa.TableClause, select: sa.Select[Any], build: Callable[..., dict[str, Any] | None]) -> None:
    """Apply `build(row)` to every selected row. Offline (SQL script) mode has no rows to read, so it does nothing."""
    if op.get_context().as_sql:
        return
    conn = op.get_bind()
    for row in conn.execute(select).mappings().all():
        values = build(row)
        if values is not None:
            conn.execute(sa.update(table).where(table.c.id == row["id"]).values(**values))


def _run(rename: Rename, drop: Sequence[str]) -> None:
    has_job_data = sa.or_(_jobs.c.metadata_json.is_not(None), _jobs.c.identity_provenance.is_not(None))
    _rewrite(_jobs, sa.select(_jobs).where(has_job_data), _job_update(rename, drop))
    _rewrite(_tracks, sa.select(_tracks).where(_tracks.c.identity_provenance.is_not(None)), _track_update(rename))


def upgrade() -> None:
    _run(new_id, _DROPPED_SECTIONS)


def downgrade() -> None:
    _run(old_id, ())
