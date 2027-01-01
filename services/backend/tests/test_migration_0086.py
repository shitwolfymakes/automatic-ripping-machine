"""0086_identity_source_ids: stored old source ids become the rebuild's ids on jobs and tracks, and the old identify
sections go. The migration's upgrade() and downgrade() run for real against in-memory SQLite."""

from __future__ import annotations

import importlib.util
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

from tests.test_migration_chain import _BACKEND_DIR, _render_sql

_PARENT = "0085_identity_manual_claims"
_REV = "0086_identity_source_ids"
_PATH = Path(_BACKEND_DIR) / "migrations" / "versions" / f"{_REV}.py"

_CLAIM = {"status": "ok", "job": {"title": "X"}}


def _migration() -> Any:
    spec = importlib.util.spec_from_file_location("mig_0086", _PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def conn() -> Iterator[sa.Connection]:
    engine = sa.create_engine("sqlite://")
    with engine.begin() as connection:
        connection.execute(sa.text("CREATE TABLE jobs (id TEXT, metadata_json TEXT, identity_provenance TEXT)"))
        connection.execute(sa.text("CREATE TABLE tracks (id TEXT, identity_provenance TEXT)"))
        yield connection


def _dumps(value: Any) -> str | None:
    return None if value is None else json.dumps(value)


def _loads(value: str | None) -> Any:
    return None if value is None else json.loads(value)


def _insert_job(conn: sa.Connection, id: str, metadata: Any = None, provenance: Any = None) -> None:
    conn.execute(
        sa.text("INSERT INTO jobs VALUES (:id, :md, :prov)"),
        {"id": id, "md": _dumps(metadata), "prov": _dumps(provenance)},
    )


def _insert_track(conn: sa.Connection, id: str, provenance: Any) -> None:
    conn.execute(sa.text("INSERT INTO tracks VALUES (:id, :prov)"), {"id": id, "prov": _dumps(provenance)})


def _job(conn: sa.Connection, id: str) -> tuple[Any, Any]:
    row = conn.execute(sa.text("SELECT * FROM jobs WHERE id = :id"), {"id": id}).mappings().one()
    return _loads(row["metadata_json"]), _loads(row["identity_provenance"])


def _track(conn: sa.Connection, id: str) -> Any:
    row = conn.execute(sa.text("SELECT * FROM tracks WHERE id = :id"), {"id": id}).mappings().one()
    return _loads(row["identity_provenance"])


def _run(conn: sa.Connection, name: str) -> None:
    module = _migration()
    with Operations.context(MigrationContext.configure(conn)):
        getattr(module, name)()


OLD_SOURCES = {
    "thediscdb": _CLAIM,
    "episodes_tmdb": _CLAIM,
    "episodes_tvdb": _CLAIM,
    "bd_title": _CLAIM,
    "iso_name": _CLAIM,
    "label": _CLAIM,
    "manual": _CLAIM,
    "preset": _CLAIM,
}
NEW_SOURCES = {
    "placement:disc_map": _CLAIM,
    "placement:episode_runtime:tmdb": _CLAIM,
    "placement:episode_runtime:tvdb": _CLAIM,
    "hint:bd_title": _CLAIM,
    "hint:iso_name": _CLAIM,
    "hint:volume_label": _CLAIM,
    "manual": _CLAIM,
    "preset": _CLAIM,
}
OLD_PROVENANCE = {"title": "label", "season": "episodes_tvmaze", "media_type": "manual", "year": "iso_name"}
NEW_PROVENANCE = {
    "title": "hint:volume_label",
    "season": "placement:episode_runtime:tvmaze",
    "media_type": "manual",
    "year": "hint:iso_name",
}


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("thediscdb", "placement:disc_map"),
        ("episodes_tmdb", "placement:episode_runtime:tmdb"),
        ("episodes_tvmaze", "placement:episode_runtime:tvmaze"),
        ("bd_title", "hint:bd_title"),
        ("iso_name", "hint:iso_name"),
        ("label", "hint:volume_label"),
    ],
)
def test_0086_id_maps_round_trip(old: str, new: str) -> None:
    module = _migration()
    assert module.new_id(old) == new
    assert module.old_id(new) == old


@pytest.mark.parametrize("unchanged", ["manual", "preset", "work:weighted_search", "placement:feature_classes"])
def test_0086_other_ids_are_unchanged(unchanged: str) -> None:
    module = _migration()
    assert module.new_id(unchanged) == unchanged
    assert module.old_id(unchanged) == unchanged


def test_0086_renames_sources_pins_and_provenance(conn: sa.Connection) -> None:
    claims = {"sources": OLD_SOURCES, "pin": {"episode": "episodes_tvdb"}, "unsure": True}
    _insert_job(conn, "j", {"identity_claims": claims, "keep": 1}, OLD_PROVENANCE)
    _insert_track(conn, "t", {"episode_number": "episodes_tmdb", "excluded": "preset", "role": "thediscdb"})
    _run(conn, "upgrade")
    metadata, provenance = _job(conn, "j")
    assert metadata == {
        "identity_claims": {
            "sources": NEW_SOURCES,
            "pin": {"episode": "placement:episode_runtime:tvdb"},
            "unsure": True,
        },
        "keep": 1,
    }
    assert provenance == NEW_PROVENANCE
    assert _track(conn, "t") == {
        "episode_number": "placement:episode_runtime:tmdb",
        "excluded": "preset",
        "role": "placement:disc_map",
    }


def test_0086_drops_the_old_identify_sections(conn: sa.Connection) -> None:
    old = {"identify_match": {"decision": "accept"}, "identify_attempts": [], "identity_suggestion": {"title": "T"}}
    _insert_job(conn, "j", {**old, "identify_report": {"decision": "accept"}, "flags": {"unidentified": True}})
    _run(conn, "upgrade")
    assert _job(conn, "j") == ({"identify_report": {"decision": "accept"}, "flags": {"unidentified": True}}, None)


def test_0086_a_source_already_under_its_new_id_wins(conn: sa.Connection) -> None:
    newer = {"status": "ok", "job": {"title": "New"}}
    _insert_job(conn, "j", {"identity_claims": {"sources": {"thediscdb": _CLAIM, "placement:disc_map": newer}}})
    _run(conn, "upgrade")
    assert _job(conn, "j")[0] == {"identity_claims": {"sources": {"placement:disc_map": newer}}}


def test_0086_leaves_rows_without_old_ids_untouched(conn: sa.Connection) -> None:
    _insert_job(conn, "new", {"identity_claims": {"sources": NEW_SOURCES}}, NEW_PROVENANCE)
    _insert_job(conn, "empty")
    _insert_job(conn, "odd", {"identity_claims": {"sources": "corrupt", "pin": ["x"]}}, ["not", "a", "map"])
    _insert_track(conn, "t", {"title": "manual", "season": None})
    before = {id: _job(conn, id) for id in ("new", "empty", "odd")}
    _run(conn, "upgrade")
    assert {id: _job(conn, id) for id in before} == before
    assert _track(conn, "t") == {"title": "manual", "season": None}


def test_0086_renames_a_pin_without_sources_and_provenance_beside_odd_metadata(conn: sa.Connection) -> None:
    _insert_job(conn, "pin_only", {"identity_claims": {"pin": {"episode": "thediscdb"}}})
    _insert_job(conn, "odd_metadata", ["not", "a", "map"], {"title": "bd_title"})
    _run(conn, "upgrade")
    assert _job(conn, "pin_only") == ({"identity_claims": {"pin": {"episode": "placement:disc_map"}}}, None)
    assert _job(conn, "odd_metadata") == (["not", "a", "map"], {"title": "hint:bd_title"})


def test_0086_downgrade_renames_back(conn: sa.Connection) -> None:
    claims = {"sources": OLD_SOURCES, "pin": {"episode": "episodes_tvdb"}}
    _insert_job(conn, "j", {"identity_claims": claims, "identify_attempts": []}, OLD_PROVENANCE)
    _insert_track(conn, "t", {"role": "thediscdb"})
    _run(conn, "upgrade")
    _run(conn, "downgrade")
    metadata, provenance = _job(conn, "j")
    # The removed sections cannot be restored.
    assert metadata == {"identity_claims": claims}
    assert provenance == OLD_PROVENANCE
    assert _track(conn, "t") == {"role": "thediscdb"}


def test_0086_offline_script_has_no_data_statements() -> None:
    for sql in (_render_sql(_PARENT, _REV), _render_sql(_REV, _PARENT, downgrade=True)):
        assert "jobs" not in sql
        assert "tracks" not in sql
