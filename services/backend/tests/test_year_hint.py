"""`bracketed_year`: the first bracketed four-digit number in a disc's text that can be a release year."""

import pytest

from arm_backend.identity.sources.year_hint import bracketed_year


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # 1888 is the first year a film could carry; 1887 is not a release year.
        ("Roundhay Garden Scene (1888)", 1888),
        ("Roundhay Garden Scene (1887)", None),
        # The first bracketed year wins; a later one is a remaster or an edition note.
        ("Blade Runner (1982) [2007 Final Cut]", 1982),
        ("Blade Runner (1982) (2007)", 1982),
        # Past next year is not a year; a later bracketed year still counts.
        ("Blade Runner (2049) (2017)", 2017),
        ("No brackets 1999", None),
    ],
)
def test_bracketed_year_bounds_and_first_match(text: str, expected: int | None) -> None:
    assert bracketed_year(text, max_year=2027) == expected
