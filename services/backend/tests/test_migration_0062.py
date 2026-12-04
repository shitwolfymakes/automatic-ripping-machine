"""0053_event_retention: the retention column, and the event_id indexes the
prune's ON DELETE SET NULL needs."""

from __future__ import annotations

from arm_common import Config
from arm_common.models.config import DEFAULT_EVENT_RETENTION_DAYS
from tests.test_migration_chain import _render_sql

_PARENT = "0052_config_min_title_length"
_REV = "0053_event_retention"


def test_0053_adds_the_column_and_indexes() -> None:
    sql = _render_sql(_PARENT, _REV)
    assert "ALTER TABLE config ADD COLUMN event_retention_days INTEGER DEFAULT '30' NOT NULL" in sql
    assert "CREATE INDEX ix_notification_inbox_event_id ON notification_inbox (event_id)" in sql
    assert "CREATE INDEX ix_notification_dispatch_log_event_id ON notification_dispatch_log (event_id)" in sql


def test_0053_matches_the_model() -> None:
    column = Config.__table__.columns["event_retention_days"]  # type: ignore[attr-defined]
    assert not column.nullable
    assert column.server_default.arg == str(DEFAULT_EVENT_RETENTION_DAYS) == "30"


def test_0053_downgrade_drops_them() -> None:
    sql = _render_sql(_REV, _PARENT, downgrade=True)
    assert "DROP INDEX ix_notification_dispatch_log_event_id" in sql
    assert "DROP INDEX ix_notification_inbox_event_id" in sql
    assert "ALTER TABLE config DROP COLUMN event_retention_days" in sql
