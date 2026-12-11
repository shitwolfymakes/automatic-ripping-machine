"""What is read from a disc, once, before anything is identified.

A disc names itself in up to three places (the studio's BDMT title, an ISO file name, the volume label). Each is
parsed once into classified tokens plus the season / disc / year / region facts read from it. `DiscFacts` gathers
those texts with the disc's set position, title structure and ids. Pure; no I/O.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Literal

from arm_common.enums import DiscType
from arm_common.title_classes import m2ts_clip_number

TextSource = Literal["bd_title", "iso_name", "volume_label"]

_COMBINING_LATIN_RE = re.compile("[\u0300-\u036f]")


class TextTokenKind(StrEnum):
    CONTENT = "content"
    NUMBER = "number"
    YEAR = "year"
    NOISE = "noise"
    EDITION = "edition"
    MARKER = "marker"


_ROMAN_NUMERALS = {
    "ii": "2",
    "iii": "3",
    "iv": "4",
    "v": "5",
    "vi": "6",
    "vii": "7",
    "viii": "8",
    "ix": "9",
    "x": "10",
}

# Classes that make up the title text.
TITLE_CLASSES = frozenset({TextTokenKind.CONTENT, TextTokenKind.NUMBER, TextTokenKind.YEAR})


def fold_text(text: str) -> str:
    """Accent-stripped form used for matching (`amélie` -> `amelie`). Kana and other scripts are left alone."""
    decomposed = unicodedata.normalize("NFKD", text)
    return unicodedata.normalize("NFC", _COMBINING_LATIN_RE.sub("", decomposed))


def fold_words(words: Sequence[str]) -> tuple[str, ...]:
    """Matching form of title words in order: accents folded, roman numerals ii..x as digits (not the first word,
    which is more likely a letter or a name: `V for Vendetta`)."""
    folded = [fold_text(w) for w in words]
    return tuple(w if i == 0 else _ROMAN_NUMERALS.get(w, w) for i, w in enumerate(folded))


@dataclass(frozen=True)
class TextToken:
    text: str
    cls: TextTokenKind
    # Index of the separator-delimited segment the token was read from.
    segment: int


@dataclass(frozen=True)
class DiscText:
    source: TextSource
    original: str
    # Lower-case content, number and bare-year tokens joined by spaces; accents kept for display.
    title: str
    # Segment tokens in reading order, then the markers that were read out; the class says how each is used.
    tokens: tuple[TextToken, ...]
    # Cleaned text of each separator-delimited segment (a marker-only segment is an empty string).
    segments: tuple[str, ...]
    season: int | None
    disc: int | None
    disc_total: int | None
    # Every year read from the text: parenthesised, range ends and bare years in the title.
    years: tuple[int, ...]
    year_range: tuple[int, int] | None
    # Reliability of the strongest year read from this text (0.0 when none).
    year_reliability: float
    region: str | None
    editions: tuple[str, ...]
    # The volume label is 31+ characters (the limit is 32), so its end may be cut.
    truncated: bool

    def _title_tokens(self) -> list[TextToken]:
        return [t for t in self.tokens if t.cls in TITLE_CLASSES]

    @property
    def folded_title(self) -> str:
        return " ".join(self.content_tokens)

    @property
    def content_tokens(self) -> tuple[str, ...]:
        """Matching form of the title tokens (content, numbers, bare years), in order."""
        return fold_words([t.text for t in self._title_tokens()])

    @property
    def first_segment_tokens(self) -> tuple[str, ...]:
        """Matching form of the title tokens of the first segment that has any."""
        title_tokens = self._title_tokens()
        if not title_tokens:
            return ()
        first = title_tokens[0].segment
        folded = fold_words([t.text for t in title_tokens])
        return tuple(w for t, w in zip(title_tokens, folded, strict=True) if t.segment == first)


@dataclass(frozen=True)
class StructureTitle:
    """One candidate title of the scan. `ref` is the title's track reference."""

    ref: str
    index: int
    seconds: int
    chapters: int | None
    source_file: str | None
    playlist: str | None
    angle: int | None
    segment_map: tuple[int, ...]
    # The Blu-ray classifier's verdict (`primary`, `edition`, ...); None when the scan has no playlist structure.
    title_class: str | None

    @property
    def first_clip(self) -> int | None:
        """The first clip the title plays: its segment map's first, else the number of a raw `.m2ts` stream."""
        if self.segment_map:
            return self.segment_map[0]
        return m2ts_clip_number(self.source_file)


@dataclass(frozen=True)
class DiscStructure:
    titles: tuple[StructureTitle, ...]
    episodic: bool
    # Median length of the episode-length titles of an episodic disc, else None.
    episode_seconds: int | None
    # Lengths of the titles that are versions of the feature (empty when no title is feature-length).
    feature_seconds: tuple[int, ...]
    # Titles that replay several other titles back to back.
    play_all_refs: tuple[str, ...]
    # The titles come from a Blu-ray playlist structure read.
    structured: bool

    @property
    def runtime_minutes(self) -> float | None:
        """The disc's own runtime: one episode's on an episodic disc, else the first feature version's; None when
        the disc has neither."""
        seconds = self.episode_seconds if self.episodic else next(iter(self.feature_seconds), None)
        return round(seconds / 60, 1) if seconds else None


@dataclass(frozen=True)
class DiscSetPosition:
    disc: int
    total: int | None
    # `bd_title` (the studio's set numbers or its title text), `iso_name` or `volume_label`.
    source: str


@dataclass(frozen=True)
class DiscIds:
    musicbrainz_disc_id: str | None
    cd_toc: str | None
    # Fingerprint value by algorithm name.
    fingerprints: Mapping[str, str]


@dataclass(frozen=True)
class RipFacts:
    """post-rip facts; filled by later placement rounds"""


TEXT_ORDER: tuple[TextSource, ...] = ("bd_title", "iso_name", "volume_label")


@dataclass(frozen=True)
class DiscFacts:
    disc_type: DiscType
    source_name: str | None
    scan_at: datetime
    texts: tuple[DiscText, ...]
    set_position: DiscSetPosition | None
    structure: DiscStructure
    ids: DiscIds
    p_tv: float

    def text(self, source: TextSource) -> DiscText | None:
        return next((t for t in self.texts if t.source == source), None)

    @property
    def best_title(self) -> str:
        """The first non-empty title in order bd_title, iso_name, volume_label; empty when every text is empty."""
        found = (self.text(source) for source in TEXT_ORDER)
        return next((t.title for t in found if t is not None and t.title), "")
