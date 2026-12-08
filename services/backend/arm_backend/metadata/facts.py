"""Shared parsers for the provider clients that build `IdentityFacts` from their
payloads. Pure; no I/O, never raises on odd shapes."""

from __future__ import annotations

import math
import re
from html import unescape
from typing import Any, Literal


RatingSource = Literal["imdb", "tmdb", "tvmaze"]

_TAG = re.compile(r"<[^<>]+>")
ENDED_STATUSES = {"ended", "canceled", "cancelled"}
CAST_LIMIT = 3


def text(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = " ".join(unescape(_TAG.sub(" ", value)).split())
    return cleaned if cleaned and cleaned != "N/A" else None


def number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        number = float(value)
    elif isinstance(value, str):
        try:
            number = float(value.replace(",", ""))
        except ValueError:
            return None
    else:
        return None
    return number if math.isfinite(number) else None


def minutes(value: Any) -> float | None:
    """A positive number of minutes, else None."""
    n = number(value)
    return n if n is not None and n > 0 else None


def count(value: Any) -> int | None:
    n = number(value)
    return int(n) if n is not None else None


def dicts(value: Any) -> list[dict[str, Any]]:
    return [v for v in value if isinstance(v, dict)] if isinstance(value, list) else []


def names(items: Any, key: str = "name") -> list[str]:
    out: list[str] = []
    for item in dicts(items):
        name = item.get(key)
        if isinstance(name, str) and name and name not in out:
            out.append(name)
    return out


def sort_key(item: dict[str, Any], key: str) -> int:
    value = item.get(key)
    return value if isinstance(value, int) else 999


def csv_list(value: Any) -> list[str]:
    joined = text(value)
    return [part.strip() for part in joined.split(",") if part.strip()] if joined else []


def as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def rating(value: Any, votes: int | None, source: RatingSource) -> tuple[float | None, RatingSource | None]:
    score = number(value)
    if score is None or score <= 0 or votes == 0:
        return None, None
    return score, source
