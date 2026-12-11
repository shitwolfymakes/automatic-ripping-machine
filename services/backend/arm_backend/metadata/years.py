"""Read a release year out of the values metadata providers return, and bound which numbers can be one."""

from datetime import date


def year_from(text: str) -> int | None:
    """The year a date-like string starts with ("1973-03-01" -> 1973), or None."""
    return int(text[:4]) if text[:4].isdigit() else None


def year_from_any(value: object) -> int | None:
    """A year given as an int, or as a string `year_from` can read; None for anything else."""
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        return year_from(value)
    return None


def release_year_pattern(last_year: int) -> str:
    """A regex group matching the years 1900 to `last_year` (2000-2099)."""
    tens, units = divmod(last_year - 2000, 10)
    parts = [r"19\d{2}"]
    if tens:
        parts.append(rf"20[0-{tens - 1}]\d")
    parts.append(rf"20{tens}[0-{units}]")
    return "(?:" + "|".join(parts) + ")"


# A plausible release year: up to next year, so a title ending in a later number (BLADE_RUNNER_2049) is never read
# as its year, and the bound moves with the calendar.
RELEASE_YEAR = release_year_pattern(date.today().year + 1)
