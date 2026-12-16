"""Record the two settle hooks a session settle runs, in call order.

Every caller of `log_session_settled` also calls `remove_raw_when_session_settled`
beside it with the same application and outcome; tests pin that by swapping both
on the caller's module for recorders.
"""

from __future__ import annotations

from types import ModuleType
from typing import Any

import pytest


def record_settle_hooks(
    monkeypatch: pytest.MonkeyPatch, log_module: ModuleType, raw_module: ModuleType
) -> list[tuple[str, str, Any]]:
    """Swap both hooks for recorders; returns the (hook, application id, outcome) calls."""
    calls: list[tuple[str, str, Any]] = []

    async def _log(_db: object, application: Any, outcome: Any) -> None:
        calls.append(("log_session_settled", application.id, outcome))

    async def _remove_raw(_db: object, application: Any, outcome: Any) -> None:
        calls.append(("remove_raw_when_session_settled", application.id, outcome))

    monkeypatch.setattr(log_module, "log_session_settled", _log)
    monkeypatch.setattr(raw_module, "remove_raw_when_session_settled", _remove_raw)
    return calls


def assert_both_hooks_ran(calls: list[tuple[str, str, Any]], application_id: str) -> None:
    """The log hook, then the raw hook, each once, for the same application and outcome."""
    assert [(hook, app_id) for hook, app_id, _ in calls] == [
        ("log_session_settled", application_id),
        ("remove_raw_when_session_settled", application_id),
    ]
    assert calls[0][2] is calls[1][2]
