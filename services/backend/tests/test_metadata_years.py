import re
from datetime import date

import pytest

from arm_backend.metadata.years import RELEASE_YEAR, release_year_pattern, year_from, year_from_any


@pytest.mark.parametrize(
    ("text", "expected"),
    [("1973-03-01", 1973), ("2010–2015", 2010), ("1973", 1973), ("N/A", None), ("197", 197), ("", None)],
)
def test_year_from(text: str, expected: int | None) -> None:
    assert year_from(text) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [(1999, 1999), ("1999-01-01", 1999), ("abc", None), (None, None), (19.5, None)],
)
def test_year_from_any(value: object, expected: int | None) -> None:
    assert year_from_any(value) == expected


@pytest.mark.parametrize(
    ("last_year", "inside", "outside"),
    [
        (2027, ["1900", "1999", "2000", "2019", "2020", "2027"], ["1899", "2028", "2049", "2100"]),
        (2030, ["2029", "2030"], ["2031", "2039"]),
        (2005, ["1999", "2000", "2005"], ["2006", "2010"]),
    ],
)
def test_release_year_pattern_spans_1900_to_the_last_year(
    last_year: int, inside: list[str], outside: list[str]
) -> None:
    pattern = re.compile(rf"^{release_year_pattern(last_year)}$")
    assert all(pattern.match(y) for y in inside)
    assert not any(pattern.match(y) for y in outside)


def test_the_release_year_bound_is_next_year() -> None:
    nxt = date.today().year + 1
    pattern = re.compile(rf"^{RELEASE_YEAR}$")
    assert pattern.match(str(nxt))
    assert not pattern.match(str(nxt + 1))
