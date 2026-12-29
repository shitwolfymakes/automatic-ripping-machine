"""0056_rip_method: `config.rip_method` (NOT NULL, default mkv_all), `drives.rip_method` and `jobs.rip_method` (nullable),
`jobs.rip_invocation` (nullable) with a one-off backfill of the invocation started jobs ran and the method of jobs not
yet started. Rendered offline like test_migration_chain."""

from __future__ import annotations

from arm_common import Config, Drive, Job
from tests.test_migration_chain import _render_sql

_PARENT = "0055_rip_end_on_completion"
_REV = "0056_rip_method"


def test_0056_adds_the_config_default_not_null_mkv_all() -> None:
    sql = _render_sql(_PARENT, _REV)
    assert "ALTER TABLE config ADD COLUMN rip_method VARCHAR DEFAULT 'mkv_all' NOT NULL" in sql


def test_0056_adds_nullable_drive_and_job_columns() -> None:
    sql = _render_sql(_PARENT, _REV)
    for column in (
        "drives ADD COLUMN rip_method VARCHAR",
        "jobs ADD COLUMN rip_method VARCHAR",
        "jobs ADD COLUMN rip_invocation VARCHAR",
    ):
        assert f"ALTER TABLE {column}" in sql
        assert f"ALTER TABLE {column} NOT NULL" not in sql


def test_0056_backfills_the_invocation_of_started_video_jobs_both_ways() -> None:
    sql = _render_sql(_PARENT, _REV)
    assert "UPDATE jobs SET rip_invocation = CASE WHEN EXISTS" in sql
    assert "tracks.status = 'skipped'" in sql
    assert "tracks.output_path LIKE '%/title-__/%'" in sql
    assert "THEN 'per_title' ELSE 'mkv_all' END" in sql
    assert "jobs.started_at IS NOT NULL" in sql
    assert "tracks.kind = 'video_title'" in sql
    for disc_type in ("dvd", "bluray"):
        assert f"'{disc_type}'" in sql


def test_0056_gives_video_jobs_before_start_the_default_method() -> None:
    sql = _render_sql(_PARENT, _REV)
    assert "UPDATE jobs SET rip_method = 'mkv_all'" in sql
    for status in ("created", "awaiting_user_id", "identified", "awaiting_review"):
        assert f"'{status}'" in sql


def test_0056_matches_the_models() -> None:
    assert not Config.__table__.columns["rip_method"].nullable  # type: ignore[attr-defined]
    assert Drive.__table__.columns["rip_method"].nullable  # type: ignore[attr-defined]
    assert Job.__table__.columns["rip_method"].nullable  # type: ignore[attr-defined]
    assert Job.__table__.columns["rip_invocation"].nullable  # type: ignore[attr-defined]


def test_0056_downgrade_drops_all_four() -> None:
    sql = _render_sql(_REV, _PARENT, downgrade=True)
    for column in (
        "config DROP COLUMN rip_method",
        "drives DROP COLUMN rip_method",
        "jobs DROP COLUMN rip_method",
        "jobs DROP COLUMN rip_invocation",
    ):
        assert f"ALTER TABLE {column}" in sql
