"""`display_title`: a disc text's cleaned title in readable letter case."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from arm_backend.identify.facts.display import display_title
from arm_backend.identify.facts.parse import parse_disc_text


def _display(raw: str, source: str = "volume_label") -> str:
    return display_title(parse_disc_text(raw, source=source, now_year=datetime(2026, 1, 1, tzinfo=UTC).year))  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("raw", "source", "shown"),
    [
        # Mixed case keeps each word as written, noise and markers left out.
        ("The Office: Season One", "bd_title", "The Office Season One"),
        ("Blade_Runner_2049_(2017)_[3D]", "iso_name", "Blade Runner 2049"),
        ("Schindler’s List", "bd_title", "Schindler's List"),
        ("Amélie", "bd_title", "Amélie"),
        # A word the cleaning wrote itself (`&` read as `and`) stays as cleaned.
        ("Fast & Furious", "bd_title", "Fast and Furious"),
        # All caps or all lower is title-cased, small words lower unless first.
        ("THE_LORD_OF_THE_RINGS_DISC_1", "volume_label", "The Lord of the Rings"),
        ("a night in the life", "iso_name", "A Night in the Life"),
        ("1917", "volume_label", "1917"),
        # Nothing left after cleaning: no title.
        ("SEASON_1_DISC_2", "volume_label", ""),
    ],
)
def test_display_title(raw: str, source: str, shown: str) -> None:
    assert _display(raw, source) == shown
