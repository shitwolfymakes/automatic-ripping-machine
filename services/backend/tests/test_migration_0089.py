"""0089_claims_null_job: a claim source stored with `job: null` gets an empty job claim, so the claims validate
again. upgrade() and downgrade() run for real against in-memory SQLite."""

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

from arm_common.schemas.identity import IdentityClaims
from tests.test_migration_chain import _BACKEND_DIR, _render_sql

_PARENT = "0088_provider_settings"
_REV = "0089_claims_null_job"
_PATH = Path(_BACKEND_DIR) / "migrations" / "versions" / f"{_REV}.py"


def _migration() -> Any:
    spec = importlib.util.spec_from_file_location("mig_0089", _PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def conn() -> Iterator[sa.Connection]:
    engine = sa.create_engine("sqlite://")
    with engine.begin() as connection:
        connection.execute(sa.text("CREATE TABLE jobs (id TEXT, metadata_json TEXT)"))
        yield connection


def _insert_job(conn: sa.Connection, id: str, metadata: Any) -> None:
    conn.execute(sa.text("INSERT INTO jobs VALUES (:id, :md)"), {"id": id, "md": json.dumps(metadata)})


def _job(conn: sa.Connection, id: str) -> Any:
    raw = conn.execute(sa.text("SELECT metadata_json FROM jobs WHERE id = :id"), {"id": id}).scalar_one()
    return json.loads(raw)


def _run(conn: sa.Connection, name: str) -> None:
    module = _migration()
    with Operations.context(MigrationContext.configure(conn)):
        getattr(module, name)()


def _claims(preset_job: Any, manual_job: Any) -> dict[str, Any]:
    return {
        "unsure": True,
        "sources": {
            "preset": {"job": preset_job, "run_at": "2026-12-05T10:35:16Z", "tracks": {"0": {"selected": True}}},
            "manual": {"job": manual_job, "tracks": {"1": {"selected": False}}},
            "hint:volume_label": {"job": {"title": "kolchak", "disc_number": 1}, "status": "ok"},
        },
    }


def test_0089_gives_a_null_job_claim_an_empty_one(conn: sa.Connection) -> None:
    _insert_job(conn, "j", {"identity_claims": _claims(None, None), "flags": {"unidentified": False}})
    _run(conn, "upgrade")
    stored = _job(conn, "j")
    assert stored == {"identity_claims": _claims({}, {}), "flags": {"unidentified": False}}
    IdentityClaims.model_validate(stored["identity_claims"])


def test_0089_leaves_clean_and_odd_rows_as_they_are(conn: sa.Connection) -> None:
    rows = {
        "clean": {"identity_claims": _claims({}, {"title": "T"})},
        "no_job": {"identity_claims": {"sources": {"preset": {"tracks": {}}}}},
        "odd_sources": {"identity_claims": {"sources": ["x"]}},
        "odd_source": {"identity_claims": {"sources": {"preset": "corrupt"}}},
        "odd_claims": {"identity_claims": "corrupt"},
        "no_claims": {"flags": {}},
        "not_a_map": ["x"],
    }
    for id, metadata in rows.items():
        _insert_job(conn, id, metadata)
    _run(conn, "upgrade")
    assert {id: _job(conn, id) for id in rows} == rows


def test_0089_downgrade_changes_nothing(conn: sa.Connection) -> None:
    _insert_job(conn, "j", {"identity_claims": _claims(None, {})})
    _run(conn, "upgrade")
    _run(conn, "downgrade")
    assert _job(conn, "j") == {"identity_claims": _claims({}, {})}


def test_0089_offline_script_has_no_data_statements() -> None:
    for sql in (_render_sql(_PARENT, _REV), _render_sql(_REV, _PARENT, downgrade=True)):
        assert "UPDATE jobs" not in sql
