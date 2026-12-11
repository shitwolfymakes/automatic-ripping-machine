"""TheDiscDB disc-map entries read as placements."""

from __future__ import annotations

from arm_backend.metadata.providers.thediscdb.placement import parse_duration


def test_parse_duration() -> None:
    assert parse_duration("1:02:03") == 3723
    assert parse_duration("45:05") == 2705
    assert parse_duration("") is None
    assert parse_duration("12") is None
    assert parse_duration("a:b") is None
