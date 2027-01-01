"""0087_external_ids_mapping: stored external ids become a plain mapping of id key to string id, in the identity
section, the claims, the identify report and the track ids. upgrade() and downgrade() run for real against in-memory
SQLite."""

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

_PARENT = "0086_identity_source_ids"
_REV = "0087_external_ids_mapping"
_PATH = Path(_BACKEND_DIR) / "migrations" / "versions" / f"{_REV}.py"

_RAW = {
    "imdb": "tt0071003",
    "tmdb": 5084,
    "tvdb": None,
    "tvmaze": " ",
    "anidb": "",
    "tmdb_kind": "tv",
    "odd": [1],
    "Bad-Key": "1",
}
_CLEAN = {"imdb": "tt0071003", "tmdb": "5084", "tmdb_kind": "tv"}


def _migration() -> Any:
    spec = importlib.util.spec_from_file_location("mig_0087", _PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def conn() -> Iterator[sa.Connection]:
    engine = sa.create_engine("sqlite://")
    with engine.begin() as connection:
        connection.execute(sa.text("CREATE TABLE jobs (id TEXT, metadata_json TEXT)"))
        connection.execute(sa.text("CREATE TABLE tracks (id TEXT, imdb_id TEXT)"))
        yield connection


def _insert_job(conn: sa.Connection, id: str, metadata: Any) -> None:
    conn.execute(sa.text("INSERT INTO jobs VALUES (:id, :md)"), {"id": id, "md": json.dumps(metadata)})


def _job(conn: sa.Connection, id: str) -> Any:
    raw = conn.execute(sa.text("SELECT metadata_json FROM jobs WHERE id = :id"), {"id": id}).scalar_one()
    return json.loads(raw)


def _track(conn: sa.Connection, id: str) -> Any:
    return conn.execute(sa.text("SELECT imdb_id FROM tracks WHERE id = :id"), {"id": id}).scalar_one()


def _run(conn: sa.Connection, name: str) -> None:
    module = _migration()
    with Operations.context(MigrationContext.configure(conn)):
        getattr(module, name)()


def _metadata(ids: Any) -> dict[str, Any]:
    return {
        "identity": {"provider": "tmdb", "external_ids": ids, "overview": "x"},
        "identity_claims": {
            "sources": {
                "manual": {"status": "ok", "job": {"title": "T", "external_ids": ids}},
                "work:weighted_search": {"status": "ok", "job": {"title": "T"}},
                "odd": "corrupt",
            },
            "pin": {"episode": "manual"},
        },
        "identify_report": {
            "decision": "accept",
            "candidates": [{"title": "T", "ids": ids}, {"title": "U"}],
            "runner_up": {"title": "R", "ids": ids},
            "held": {"title": "H", "ids": ids},
        },
        "flags": {"unidentified": False},
    }


def test_0087_normalises_ids_in_identity_claims_and_report(conn: sa.Connection) -> None:
    _insert_job(conn, "j", _metadata(_RAW))
    _run(conn, "upgrade")
    assert _job(conn, "j") == _metadata(_CLEAN)


def test_0087_leaves_a_claim_source_without_a_job_claim_without_one(conn: sa.Connection) -> None:
    claims = {"sources": {"preset": {"run_at": "2026-12-05T10:35:16Z", "tracks": {"0": {"selected": True}}}}}
    _insert_job(conn, "j", {"identity_claims": claims})
    _run(conn, "upgrade")
    assert _job(conn, "j") == {"identity_claims": claims}


def test_0087_normalised_ids_drop_blanks_and_stringify() -> None:
    module = _migration()
    assert module.normalised_ids(_RAW) == _CLEAN
    assert module.normalised_ids({"tmdb": 1.5, "flag": True}) == {"tmdb": "1.5"}
    assert module.normalised_ids("not a map") == "not a map"


def test_0087_leaves_odd_and_clean_rows_as_they_are(conn: sa.Connection) -> None:
    odd = {
        "identity": "garbage",
        "identity_claims": {"sources": ["x"]},
        "identify_report": {"candidates": "none", "runner_up": None, "held": "x"},
    }
    _insert_job(conn, "clean", _metadata(_CLEAN))
    _insert_job(conn, "odd", odd)
    _insert_job(conn, "not_a_map", ["x"])
    _insert_job(conn, "no_ids", {"identity": {"provider": "tmdb"}, "identity_claims": "corrupt", "identify_report": 1})
    before = {id: _job(conn, id) for id in ("clean", "odd", "not_a_map", "no_ids")}
    _run(conn, "upgrade")
    assert {id: _job(conn, id) for id in before} == before


def test_0087_blank_track_imdb_id_becomes_null(conn: sa.Connection) -> None:
    for id, imdb in (("blank", "  "), ("padded", " tt0071003 "), ("set", "tt0071003")):
        conn.execute(sa.text("INSERT INTO tracks VALUES (:id, :imdb)"), {"id": id, "imdb": imdb})
    conn.execute(sa.text("INSERT INTO tracks VALUES ('none', NULL)"))
    _run(conn, "upgrade")
    assert [_track(conn, id) for id in ("blank", "padded", "set", "none")] == [None, "tt0071003", "tt0071003", None]


def test_0087_downgrade_changes_nothing(conn: sa.Connection) -> None:
    _insert_job(conn, "j", _metadata(_RAW))
    _run(conn, "upgrade")
    _run(conn, "downgrade")
    assert _job(conn, "j") == _metadata(_CLEAN)


def test_0087_offline_script_has_no_data_statements() -> None:
    for sql in (_render_sql(_PARENT, _REV), _render_sql(_REV, _PARENT, downgrade=True)):
        assert "UPDATE jobs" not in sql and "UPDATE tracks" not in sql
