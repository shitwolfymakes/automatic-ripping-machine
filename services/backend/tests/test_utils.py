"""arm_backend.utils."""

from datetime import UTC, datetime, timedelta, timezone

from arm_backend.utils import as_utc


def test_as_utc_reads_a_naive_datetime_as_utc() -> None:
    assert as_utc(datetime(2026, 11, 27, 8, 0)) == datetime(2026, 11, 27, 8, 0, tzinfo=UTC)


def test_as_utc_returns_an_aware_datetime_unchanged() -> None:
    plus_two = timezone(timedelta(hours=2))
    moment = datetime(2026, 11, 27, 10, 0, tzinfo=plus_two)
    assert as_utc(moment) is moment
