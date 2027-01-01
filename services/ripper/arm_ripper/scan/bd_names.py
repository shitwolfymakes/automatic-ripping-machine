"""Names of the files under BDMV: `NNNNN.mpls`, `NNNNN.clpi`, `NNNNN.m2ts`.

A UDF listing may carry a `;1` version suffix and either case; the bare
lower-cased name is the key everything else uses.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path
from typing import TypeVar

MPLS_RE = re.compile(r"^(\d{5}\.mpls)(?:;\d+)?$", re.IGNORECASE)
CLPI_RE = re.compile(r"^(\d{5}\.clpi)(?:;\d+)?$", re.IGNORECASE)
M2TS_RE = re.compile(r"^(\d{5}\.m2ts)(?:;\d+)?$", re.IGNORECASE)

T = TypeVar("T")


def clip_number(text: str) -> int:
    """`00202` -> 202. Raises ValueError for a clip name that is not five digits."""
    if len(text) != 5 or not text.isdecimal():
        raise ValueError(f"clip name {text!r} is not numeric")
    return int(text)


def files_matching(directory: Path, pattern: re.Pattern[str], read: Callable[[Path], T]) -> dict[str, T]:
    """{bare lower-cased name: read(file)} of the files under `directory` whose name matches `pattern`; {} when it is missing."""
    if not directory.is_dir():
        return {}
    files: dict[str, T] = {}
    for path in directory.rglob("*"):
        match = pattern.match(path.name)
        if match and path.is_file():
            files[match.group(1).lower()] = read(path)
    return files
