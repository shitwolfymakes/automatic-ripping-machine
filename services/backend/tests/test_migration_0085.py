"""0085_identity_manual_claims: jobs that carry an identity get it as an operator-owned `manual` claim with its
provenance, so the next settle keeps it. The migration's upgrade() and downgrade() run for real against in-memory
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

from arm_common import JobStatus, MediaType

from tests._identify_world import world
from tests.test_migration_chain import _BACKEND_DIR, _render_sql

_PARENT = "0084_tv_auto_apply"
_REV = "0085_identity_manual_claims"
_PATH = Path(_BACKEND_DIR) / "migrations" / "versions" / f"{_REV}.py"

_COLUMNS = (
    "id TEXT, status TEXT, title TEXT, year INTEGER, media_type TEXT, poster_url TEXT, poster_url_manual TEXT, "
    "metadata_json TEXT, identity_provenance TEXT"
)


def _migration() -> Any:
    spec = importlib.util.spec_from_file_location("mig_0085", _PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def conn() -> Iterator[sa.Connection]:
    engine = sa.create_engine("sqlite://")
    with engine.begin() as connection:
        connection.execute(sa.text(f"CREATE TABLE jobs ({_COLUMNS})"))
        yield connection


def _insert(conn: sa.Connection, id: str, status: str, **fields: Any) -> None:
    row = {"id": id, "status": status, "title": None, "year": None, "media_type": None, "poster_url": None}
    row |= {"poster_url_manual": None, "metadata_json": {}, "identity_provenance": None} | fields
    for key in ("metadata_json", "identity_provenance"):
        row[key] = None if row[key] is None else json.dumps(row[key])
    conn.execute(
        sa.text(
            "INSERT INTO jobs VALUES (:id, :status, :title, :year, :media_type, :poster_url, :poster_url_manual, "
            ":metadata_json, :identity_provenance)"
        ),
        row,
    )


def _run(conn: sa.Connection, name: str) -> None:
    module = _migration()
    with Operations.context(MigrationContext.configure(conn)):
        getattr(module, name)()


# The later revisions that rewrite the claims this one writes, up to the shape the resolver reads.
_LATER = ("0086_identity_source_ids", "0087_external_ids_mapping", "0089_claims_null_job")


def _run_later(conn: sa.Connection) -> None:
    conn.execute(sa.text("CREATE TABLE tracks (id TEXT, identity_provenance TEXT, imdb_id TEXT)"))
    for rev in _LATER:
        spec = importlib.util.spec_from_file_location(f"mig_{rev}", _PATH.with_name(f"{rev}.py"))
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with Operations.context(MigrationContext.configure(conn)):
            module.upgrade()


def _job(conn: sa.Connection, id: str) -> dict[str, Any]:
    row = conn.execute(sa.text("SELECT * FROM jobs WHERE id = :id"), {"id": id}).mappings().one()
    return {
        **row,
        "metadata_json": json.loads(row["metadata_json"]),
        "identity_provenance": json.loads(row["identity_provenance"]) if row["identity_provenance"] else None,
    }


_EXTERNAL = {"tmdb": "603", "imdb": "tt0133093"}


_ROW = {"title": "The Matrix", "year": 1999, "media_type": "movie", "poster_url": "http://p/auto.jpg"}


def _full_job(conn: sa.Connection, id: str, status: str, **fields: Any) -> None:
    metadata = {"identity": {"external_ids": _EXTERNAL}, "keep": 1}
    _insert(conn, id, status, **{**_ROW, "metadata_json": metadata, **fields})


_SETTLED = ["ripped", "ripped_partial", "failed"]
_IN_FLIGHT = ["identified", "awaiting_review", "ripping", "ripped_awaiting_identify"]


@pytest.mark.parametrize("status", _SETTLED + _IN_FLIGHT)
def test_0085_job_past_identify_gets_manual_claims(conn: sa.Connection, status: str) -> None:
    _full_job(conn, "j", status, poster_url_manual="http://p/mine.jpg", identity_provenance={"season": "label"})
    _run(conn, "upgrade")
    job = _job(conn, "j")
    claim = job["metadata_json"]["identity_claims"]["sources"]["manual"]
    assert claim == {
        "status": "ok",
        "detail": "migration_0085",
        "job": {
            "title": "The Matrix",
            "year": 1999,
            "media_type": "movie",
            "external_ids": _EXTERNAL,
            "poster_url": "http://p/mine.jpg",
        },
    }
    assert job["metadata_json"]["keep"] == 1
    assert job["identity_provenance"] == {
        "season": "label",
        "title": "manual",
        "year": "manual",
        "media_type": "manual",
        "poster_url": "manual",
    }


def test_0085_claims_load_as_the_identity_claims_the_resolver_reads(conn: sa.Connection) -> None:
    """A claims section that fails validation reads as empty (every claim lost), so the written shape is pinned."""
    from arm_common.schemas.identity import IdentityClaims

    existing = {"sources": {"hint:volume_label": {"status": "ok", "job": {"season": 2}}}, "unsure": True}
    metadata = {"identity": {"external_ids": _EXTERNAL}, "identity_claims": existing}
    _insert(conn, "j", "ripped", title="The Matrix", year=1999, media_type="movie", metadata_json=metadata)
    _run(conn, "upgrade")
    claims = IdentityClaims.model_validate(_job(conn, "j")["metadata_json"]["identity_claims"])
    assert set(claims.sources) == {"hint:volume_label", "manual"} and claims.unsure is True
    manual = claims.sources["manual"]
    assert (manual.status, manual.job.title, manual.job.year, manual.job.media_type) == (
        "ok",
        "The Matrix",
        1999,
        "movie",
    )
    assert manual.job.external_ids is not None and manual.job.external_ids.get("tmdb") == "603"


def test_0085_claim_carries_only_the_values_the_job_has(conn: sa.Connection) -> None:
    _insert(conn, "j", "ripped", title="  Disc  ", metadata_json={"identity": "text"})
    _run(conn, "upgrade")
    job = _job(conn, "j")
    assert job["metadata_json"]["identity_claims"]["sources"]["manual"]["job"] == {"title": "Disc"}
    assert job["identity_provenance"] == {"title": "manual"}


@pytest.mark.parametrize(
    ("stored", "claimed"),
    [
        ({"imdb": None, "tmdb": None, "tmdb_kind": None}, None),
        ({"imdb": "tt1", "tmdb": None}, {"imdb": "tt1"}),
    ],
)
def test_0085_claim_carries_only_the_external_ids_that_are_set(
    conn: sa.Connection, stored: dict[str, Any], claimed: dict[str, Any] | None
) -> None:
    _insert(conn, "j", "ripped", title="T", metadata_json={"identity": {"external_ids": stored}})
    _run(conn, "upgrade")
    job_claim = _job(conn, "j")["metadata_json"]["identity_claims"]["sources"]["manual"]["job"]
    assert job_claim.get("external_ids") == claimed


@pytest.mark.parametrize("status", ["created", "awaiting_user_id", "abandoned"])
def test_0085_job_with_no_identity_to_keep_untouched(conn: sa.Connection, status: str) -> None:
    _full_job(conn, "j", status)
    before = _job(conn, "j")
    _run(conn, "upgrade")
    assert _job(conn, "j") == before


_FLAGGED = [
    pytest.param({"flags": {"unidentified": True}}, id="flags section"),
    pytest.param({"unidentified": True}, id="top-level key"),
]


@pytest.mark.parametrize("status", _IN_FLIGHT)
@pytest.mark.parametrize("flagged", _FLAGGED)
def test_0085_placeholder_title_before_the_rip_settles_untouched(
    conn: sa.Connection, status: str, flagged: dict[str, Any]
) -> None:
    """A `manual` title would release the held or parked miss as if the operator had named the disc."""
    _insert(conn, "j", status, title="MATRIX DISC", metadata_json=flagged)
    before = _job(conn, "j")
    _run(conn, "upgrade")
    assert _job(conn, "j") == before


def test_0085_flags_section_outranks_the_top_level_key(conn: sa.Connection) -> None:
    metadata = {"flags": {"unidentified": False}, "unidentified": True}
    _insert(conn, "j", "ripping", title="The Matrix", metadata_json=metadata)
    _run(conn, "upgrade")
    assert _job(conn, "j")["metadata_json"]["identity_claims"]["sources"]["manual"]["job"] == {"title": "The Matrix"}


@pytest.mark.parametrize("status", _SETTLED)
def test_0085_settled_job_flagged_unidentified_gets_manual_claims(conn: sa.Connection, status: str) -> None:
    _insert(conn, "j", status, title="MATRIX DISC", metadata_json={"flags": {"unidentified": True}})
    _run(conn, "upgrade")
    assert _job(conn, "j")["metadata_json"]["identity_claims"]["sources"]["manual"]["job"] == {"title": "MATRIX DISC"}


@pytest.mark.parametrize("title", [None, "", "   "])
def test_0085_settled_job_without_a_title_untouched(conn: sa.Connection, title: str | None) -> None:
    _insert(conn, "j", "ripped", title=title)
    before = _job(conn, "j")
    _run(conn, "upgrade")
    assert _job(conn, "j") == before


def test_0085_keeps_an_existing_manual_source(conn: sa.Connection) -> None:
    existing = {"identity_claims": {"sources": {"manual": {"status": "ok", "job": {"title": "Mine"}}}}}
    _insert(conn, "j", "ripped", title="Other", metadata_json=existing, identity_provenance={"title": "manual"})
    _run(conn, "upgrade")
    assert _job(conn, "j")["metadata_json"] == existing


_FULL_CLAIM = {
    "title": "The Matrix",
    "year": 1999,
    "media_type": "movie",
    "external_ids": _EXTERNAL,
    "poster_url": "http://p/auto.jpg",
}


def _operator_job(conn: sa.Connection, id: str, manual: Any, **fields: Any) -> None:
    """A full job whose `manual` source is the operator's own `manual`."""
    metadata = {"identity": {"external_ids": _EXTERNAL}, "identity_claims": {"sources": {"manual": manual}}}
    _insert(conn, id, "ripped", **{**_ROW, "metadata_json": metadata, **fields})


@pytest.mark.parametrize(
    "own_job", [pytest.param({}, id="no job claim"), pytest.param({"job": None}, id="a null job claim")]
)
def test_0085_operator_claim_gains_the_identity_it_lacks(conn: sa.Connection, own_job: dict[str, Any]) -> None:
    """An operator's track edit wrote a `manual` source that names no title: the job still keeps its identity."""
    ticks = {"0": {"selected": True}}
    _operator_job(conn, "j", {"status": "ok", "tracks": ticks, **own_job}, identity_provenance={"season": "label"})
    _run(conn, "upgrade")
    job = _job(conn, "j")
    assert job["metadata_json"]["identity_claims"]["sources"]["manual"] == {
        "status": "ok",
        "tracks": ticks,
        "job": _FULL_CLAIM,
        "extra": {"migration_0085": ["external_ids", "media_type", "poster_url", "title", "year"]},
    }
    assert job["identity_provenance"] == {
        "season": "label",
        "title": "manual",
        "year": "manual",
        "media_type": "manual",
        "poster_url": "manual",
    }


def test_0085_operator_claim_keeps_the_values_it_names(conn: sa.Connection) -> None:
    own = {"job": {"title": "Mine", "season": 2, "year": None}, "extra": {"note": 1}}
    _operator_job(conn, "j", own, identity_provenance={"title": "manual"})
    _run(conn, "upgrade")
    job = _job(conn, "j")
    claim = job["metadata_json"]["identity_claims"]["sources"]["manual"]
    assert claim["job"] == {**_FULL_CLAIM, "title": "Mine", "season": 2}
    assert claim["extra"] == {"note": 1, "migration_0085": ["external_ids", "media_type", "poster_url", "year"]}
    assert job["identity_provenance"] == {
        "title": "manual",
        "year": "manual",
        "media_type": "manual",
        "poster_url": "manual",
    }


@pytest.mark.parametrize(
    ("own", "provenance", "restored"),
    [
        pytest.param(
            {"status": "ok", "tracks": {"0": {"selected": True}}},
            {"season": "label"},
            {"status": "ok", "tracks": {"0": {"selected": True}}, "job": {}},
            id="track edits only",
        ),
        pytest.param(
            {"job": {"title": "Mine"}, "extra": {"note": 1}},
            {"title": "manual", "season": "label"},
            {"job": {"title": "Mine"}, "extra": {"note": 1}},
            id="a title and an extra of its own",
        ),
    ],
)
def test_0085_downgrade_takes_back_only_what_an_operator_claim_gained(
    conn: sa.Connection, own: dict[str, Any], provenance: dict[str, str], restored: dict[str, Any]
) -> None:
    _operator_job(conn, "j", own, identity_provenance=provenance)
    _run(conn, "upgrade")
    _run(conn, "downgrade")
    job = _job(conn, "j")
    assert job["metadata_json"]["identity_claims"]["sources"]["manual"] == restored
    assert job["identity_provenance"] == provenance


@pytest.mark.parametrize(
    "manual",
    [
        pytest.param("not a claim", id="not a claim"),
        pytest.param({"job": {"title": "Mine"}, "extra": {"migration_0085": "not a list"}}, id="a marker with no list"),
    ],
)
def test_0085_downgrade_leaves_a_manual_source_it_did_not_write(conn: sa.Connection, manual: Any) -> None:
    metadata = {"identity_claims": {"sources": {"manual": manual}}, "note": "migration_0085"}
    _insert(conn, "j", "ripped", title="T", metadata_json=metadata)
    _run(conn, "downgrade")
    assert _job(conn, "j")["metadata_json"] == metadata


def test_0085_keeps_other_sources(conn: sa.Connection) -> None:
    other = {"status": "ok", "job": {"title": "X"}}
    _insert(
        conn,
        "j",
        "ripped",
        title="Y",
        metadata_json={"identity_claims": {"pin": {"episode": "tvdb"}, "sources": {"tmdb": other}}},
    )
    _run(conn, "upgrade")
    claims = _job(conn, "j")["metadata_json"]["identity_claims"]
    assert claims["pin"] == {"episode": "tvdb"}
    assert claims["sources"]["tmdb"] == other
    assert claims["sources"]["manual"]["job"] == {"title": "Y"}


def test_0085_downgrade(conn: sa.Connection) -> None:
    _full_job(conn, "settled", "ripped", identity_provenance={"season": "label"})
    _insert(conn, "no_title", "ripped")
    own = {"identity_claims": {"sources": {"manual": {"status": "ok", "detail": None, "job": {"title": "Mine"}}}}}
    _insert(conn, "operator", "ripped", title="Mine", metadata_json=own, identity_provenance={"title": "manual"})
    _run(conn, "upgrade")
    _run(conn, "downgrade")
    settled = _job(conn, "settled")
    assert settled["metadata_json"]["identity_claims"]["sources"] == {}
    assert settled["metadata_json"]["keep"] == 1
    assert settled["identity_provenance"] == {"season": "label"}
    assert _job(conn, "no_title")["metadata_json"] == {}
    assert _job(conn, "operator")["metadata_json"] == own
    assert _job(conn, "operator")["identity_provenance"] == {"title": "manual"}


def test_0085_downgrade_clears_provenance_it_alone_set(conn: sa.Connection) -> None:
    _insert(conn, "j", "failed", title="T")
    _run(conn, "upgrade")
    _run(conn, "downgrade")
    assert _job(conn, "j")["identity_provenance"] is None


def test_0085_offline_script_has_no_data_statements() -> None:
    for sql in (_render_sql(_PARENT, _REV), _render_sql(_REV, _PARENT, downgrade=True)):
        assert "jobs" not in sql


def test_0085_downgrade_ignores_a_marker_outside_the_manual_source(conn: sa.Connection) -> None:
    other = {"identity_claims": {"sources": {"tmdb": {"status": "ok", "detail": "migration_0085"}}}}
    _insert(conn, "j", "ripped", title="T", metadata_json=other)
    _run(conn, "downgrade")
    assert _job(conn, "j")["metadata_json"] == other


@pytest.mark.parametrize("kind", [MediaType.MOVIE, MediaType.MUSIC])
@pytest.mark.parametrize(
    "operator_edit", [pytest.param({}, id="untouched"), pytest.param({"manual": {"tracks": {}}}, id="operator edit")]
)
@pytest.mark.parametrize("status", [JobStatus(status) for status in _SETTLED + _IN_FLIGHT])
async def test_0085_identity_survives_the_next_settle(
    conn: sa.Connection, status: JobStatus, operator_edit: dict[str, Any], kind: MediaType
) -> None:
    """The resolver resets every field no claim owns, so a job as the old flow left it (its identity on the row, a
    label hint and at most the operator's track edits in its claims) must come out of the upgrade owning it."""
    sources = {"label": {"status": "ok", "job": {"title": "MATRIX DISC"}}, **operator_edit}
    metadata = {"identity": {"provider": "tmdb", "external_ids": _EXTERNAL}, "identity_claims": {"sources": sources}}
    _insert(conn, "job_1", status.value, **{**_ROW, "media_type": kind.value, "metadata_json": metadata})
    _run(conn, "upgrade")
    _run_later(conn)
    upgraded = _job(conn, "job_1")
    w = world(status=status)
    job = w.job
    job.title, job.year, job.media_type, job.poster_url = "The Matrix", 1999, kind, "http://p/auto.jpg"
    job.metadata_json, job.identity_provenance = upgraded["metadata_json"], upgraded["identity_provenance"]

    await w.orchestrator.settle(w.db, job, "manual_edit")

    assert (job.title, job.year, job.media_type, job.poster_url) == ("The Matrix", 1999, kind, "http://p/auto.jpg")
