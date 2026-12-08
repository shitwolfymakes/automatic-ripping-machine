"""0072_session_application_parked_reason: two nullable columns saying why a
parked session application is held (transcoding off, no device for its
encoder, or output path collisions) and the detail behind it."""

from __future__ import annotations

from arm_common import SessionApplication
from tests.test_migration_chain import _render_sql

_PARENT = "0059_task_side_gpu_claims"
_REV = "0072_session_application_parked_reason"


def test_0072_adds_both_nullable_columns() -> None:
    sql = _render_sql(_PARENT, _REV)
    reason = sql.index("ALTER TABLE session_applications ADD COLUMN parked_reason VARCHAR")
    detail = sql.index("ALTER TABLE session_applications ADD COLUMN parked_detail JSONB")
    assert "NOT NULL" not in sql[reason : detail + 80]


def test_0072_matches_the_model() -> None:
    columns = SessionApplication.__table__.columns  # type: ignore[attr-defined]
    assert columns["parked_reason"].nullable
    assert columns["parked_detail"].nullable


def test_0072_downgrade_drops_both_columns() -> None:
    sql = _render_sql(_REV, _PARENT, downgrade=True)
    assert "ALTER TABLE session_applications DROP COLUMN parked_detail" in sql
    assert "ALTER TABLE session_applications DROP COLUMN parked_reason" in sql
