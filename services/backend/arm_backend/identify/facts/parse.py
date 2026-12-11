"""The single disc-text parser.

`parse_disc_text` reads one disc text (BDMT title, ISO file name or volume label) once and returns a `DiscText`.
The text is normalised, cut into segments at title separators, and every token is classified wherever it sits:

* season / disc markers (`S1D2`, `SEASON 2`, `DISC 3 OF 4`, `D2`) are read out and removed from the title;
* `(YYYY)` and `YYYY - YYYY` are read out as years; a bare year stays in the title and is also recorded as a year,
  and a bare year that is the whole title (`1917`) is classed as the title's number;
* noise words (`BD50`, `NTSC`, `Untouched`, ...) never reach the title;
* edition words (`Extended`, `Director's Cut`) are set aside when they trail a segment and are plain content
  anywhere else (`The Final Countdown`);
* a trailing region word (`US`, `UK`, `AU`) after the title becomes the region.

Pure; no I/O.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field, replace

from arm_common.countries import REGION_ALIASES

from arm_backend.identify.facts.model import (
    TITLE_CLASSES,
    DiscText,
    TextSource,
    TextToken,
    TextTokenKind,
)

NOISE_WORDS = frozenset(
    {
        "3d",
        "2d",
        "bluray",
        "tm",
        "bd",
        "bd25",
        "bd50",
        "bd66",
        "bd100",
        "bdmv",
        "uhd",
        "4k",
        "hd",
        "hdr",
        "720p",
        "1080p",
        "2160p",
        "dvd",
        "dvd5",
        "dvd9",
        "dvdr",
        "video",
        "ntsc",
        "pal",
        "secam",
        "16x9",
        "4x3",
        "ws",
        "widescreen",
        "fs",
        "fullscreen",
        "untouched",
        "remux",
        "bonus",
    }
)
_SKU_RE = re.compile(r"sku\d*")
EDITION_WORDS = frozenset(
    {
        "extended",
        "directors",
        "director",
        "cut",
        "theatrical",
        "unrated",
        "uncut",
        "special",
        "se",
        "edition",
        "collectors",
        "remastered",
        "anniversary",
        "ultimate",
        "imax",
        "final",
        "limited",
    }
)
STOPWORDS = frozenset({"the", "a", "an", "and", "of"})
# A region word after one of these is part of the title (`This Is Us`, `All of Us`, `Love Us`).
_REGION_BLOCKERS = frozenset(
    {
        "is",
        "are",
        "was",
        "be",
        "am",
        "of",
        "for",
        "with",
        "about",
        "love",
        "to",
        "in",
        "on",
        "at",
        "and",
        "from",
        "by",
        "like",
        "between",
        "among",
        "against",
        "than",
        "let",
        "tell",
        "join",
        "save",
        "kill",
        "meet",
        "give",
        "help",
        "see",
        "all",
        "us",
    }
)
# `fold_tokens` parses a candidate title as text; any year is plausible in one.
_ANY_YEAR = 9999

# UDF / ISO 9660 volume ids top out at 32 characters; a label this long was probably cut.
TRUNCATED_LABEL_LENGTH = 31

_MIN_YEAR = 1900
_YEAR_DIGITS = 4
# How far a year can be trusted, by the source and the way it was written.
_PAREN_RELIABILITY = {"iso_name": 0.9, "bd_title": 0.8}
_BARE_RELIABILITY = {"iso_name": 0.5}
_DEFAULT_RELIABILITY = 0.3

_WORD_NUMBERS = {
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
}

_OPTIONAL_CLASSES = frozenset({TextTokenKind.NOISE, TextTokenKind.EDITION})

_WORD_RE = re.compile(r"[^\W_]+")
_ISO_SUFFIX_RE = re.compile(r"\.iso$", re.IGNORECASE)
_BRACKET_GROUP_RE = re.compile(r"\[([^\]]*)\]")
_BRACKET_CHARS_RE = re.compile(r"[()\[\]]")
_SUPERSCRIPT_RE = re.compile(r"[⁰¹²³⁴⁵⁶⁷⁸⁹₀₁₂₃₄₅₆₇₈₉]")
_BLURAY_RE = re.compile(r"(?<![^\W_])blu[\s._-]*ray(?:\s*tm(?![^\W_]))?(?![^\W_])", re.IGNORECASE)
_APOSTROPHES = str.maketrans("", "", "'’ʼ`")
_SEPARATOR_RE = re.compile(r"\s-\s|[–—|]|:(?=\s|$)")
_RANGE_RE = re.compile(r"\(?\s*(?<!\d)(\d{4})\s*[-–—]\s*(\d{4})(?!\d)\s*\)?")
_PAREN_YEAR_RE = re.compile(r"\(\s*(\d{4})\s*\)")

# Season / disc markers, tried in this order. Each yields (season, disc, disc_total).
_MarkerValues = tuple[int | None, int | None, int | None]
_COMBINED_RE = re.compile(r"\bs(\d{1,3})[\s-]?(?:d|disc)[\s-]?(\d{1,3})\b")
_DISC_WORD_RE = re.compile(r"\bdisc[\s-]+(" + "|".join(_WORD_NUMBERS) + r")\b")
_DISC_RE = re.compile(r"\b(?:d|disc)[\s-]?(\d{1,3})(?:\s+of\s+(\d{1,3}))?\b")
_SEASON_KEYWORD_RE = re.compile(r"\bseason[\s-]?(\d{1,3})\b")
_SEASON_RE = re.compile(r"\bs(\d{1,3})\b")


def _combined(m: re.Match[str]) -> _MarkerValues:
    return int(m[1]), int(m[2]), None


def _disc_word(m: re.Match[str]) -> _MarkerValues:
    return None, _WORD_NUMBERS[m[1]], None


def _disc(m: re.Match[str]) -> _MarkerValues:
    disc = int(m[1])
    total = int(m[2]) if m[2] else None
    return None, disc, total if total is not None and total >= disc else None


def _season(m: re.Match[str]) -> _MarkerValues:
    return int(m[1]), None, None


_MARKER_RULES: tuple[tuple[re.Pattern[str], Callable[[re.Match[str]], _MarkerValues]], ...] = (
    (_COMBINED_RE, _combined),
    (_DISC_WORD_RE, _disc_word),
    (_DISC_RE, _disc),
    (_SEASON_KEYWORD_RE, _season),
    (_SEASON_RE, _season),
)


def _first(old: int | None, new: int | None) -> int | None:
    """A value already read wins over a later one."""
    return old if old is not None else new


@dataclass
class _Markers:
    season: int | None = None
    disc: int | None = None
    disc_total: int | None = None
    # (segment, offset, text) of each marker removed from the text.
    found: list[tuple[int, int, str]] = field(default_factory=list)

    def take(self, m: re.Match[str], segment: int, values: _MarkerValues) -> str:
        """Record a marker match and return blanks of the same length to put in its place."""
        season, disc, total = values
        self.season = _first(self.season, season)
        self.disc = _first(self.disc, disc)
        self.disc_total = _first(self.disc_total, total)
        self.found.append((segment, m.start(), m.group().strip()))
        return " " * len(m.group())

    def tokens(self) -> list[TextToken]:
        return [TextToken(text, TextTokenKind.MARKER, segment) for segment, _, text in sorted(self.found)]


@dataclass
class _ParenYears:
    now_year: int
    # Years written in parentheses, and those of a range written without them.
    years: list[int] = field(default_factory=list)
    bare_years: list[int] = field(default_factory=list)
    year_range: tuple[int, int] | None = None

    def plausible(self, year: int) -> bool:
        return _MIN_YEAR <= year <= self.now_year + 1

    def replace_range(self, m: re.Match[str]) -> str:
        low, high = int(m[1]), int(m[2])
        if not (self.plausible(low) and self.plausible(high) and low <= high):
            return m.group()
        if self.year_range is None:
            self.year_range = (low, high)
        (self.years if m.group().lstrip().startswith("(") else self.bare_years).extend((low, high))
        return " | "

    def replace_year(self, m: re.Match[str]) -> str:
        year = int(m[1])
        if not self.plausible(year):
            return m.group()
        self.years.append(year)
        return " | "


def _drop_bracket_groups(text: str) -> str:
    """Remove `[..]` groups, keeping a `(YYYY)` found inside one so it is still read as a year."""
    return _BRACKET_GROUP_RE.sub(lambda m: " " + " ".join(f"({y})" for y in _PAREN_YEAR_RE.findall(m[1])) + " ", text)


def _prepare(text: str, source: TextSource) -> str:
    """Lower-case text with compatibility glyphs folded, branding unified and `_` / `.` as spaces."""
    text = text.replace("™", " tm ")
    text = _SUPERSCRIPT_RE.sub(lambda m: " " + unicodedata.normalize("NFKC", m.group()) + " ", text)
    text = unicodedata.normalize("NFKC", text).replace("&", " and ")
    if source == "iso_name":
        text = _drop_bracket_groups(_ISO_SUFFIX_RE.sub("", text.strip()))
    text = _BLURAY_RE.sub(" bluray ", text).translate(_APOSTROPHES)
    return text.replace("_", " ").replace(".", " ").lower()


def _extract_years(text: str, now_year: int) -> tuple[str, _ParenYears]:
    """Read `(YYYY)` and year ranges out of the text; any other bracket becomes a separator."""
    found = _ParenYears(now_year)
    text = _RANGE_RE.sub(found.replace_range, text)
    text = _PAREN_YEAR_RE.sub(found.replace_year, text)
    return _BRACKET_CHARS_RE.sub(" | ", text), found


def _marker_replacer(
    found: _Markers, index: int, extract: Callable[[re.Match[str]], _MarkerValues]
) -> Callable[[re.Match[str]], str]:
    def replace_marker(m: re.Match[str]) -> str:
        return found.take(m, index, extract(m))

    return replace_marker


def _read_markers(segment: str, index: int, found: _Markers) -> str:
    """The segment's text with every season / disc marker blanked out and recorded."""
    for pattern, extract in _MARKER_RULES:
        segment = pattern.sub(_marker_replacer(found, index, extract), segment)
    return " ".join(segment.split())


def _classify(word: str, now_year: int) -> TextTokenKind:
    if word.isascii() and word.isdigit():
        is_year = len(word) == _YEAR_DIGITS and _MIN_YEAR <= int(word) <= now_year + 1
        return TextTokenKind.YEAR if is_year else TextTokenKind.NUMBER
    if word in NOISE_WORDS or _SKU_RE.fullmatch(word):
        return TextTokenKind.NOISE
    if word in EDITION_WORDS:
        return TextTokenKind.EDITION
    return TextTokenKind.CONTENT


def _as_content(token: TextToken) -> TextToken:
    return replace(token, cls=TextTokenKind.CONTENT) if token.cls is TextTokenKind.EDITION else token


def _drop_dangling_stopwords(head: list[TextToken]) -> list[TextToken]:
    """Stopwords left at the end of the head once the edition words after them are set aside become noise."""
    end = len(head)
    while end > 0 and head[end - 1].cls is TextTokenKind.CONTENT and head[end - 1].text in STOPWORDS:
        end -= 1
    return [*head[:end], *(replace(t, cls=TextTokenKind.NOISE) for t in head[end:])]


def _demote_editions(tokens: list[TextToken], segment: int) -> list[TextToken]:
    """An edition word counts only inside the trailing run of noise / edition words of a segment, and only when
    the title does not depend on it: the run follows a real word, or sits in a later segment. Anywhere else it is
    a word of the title. A stopword left hanging before the run is dropped."""
    tail = len(tokens)
    while tail > 0 and tokens[tail - 1].cls in _OPTIONAL_CLASSES:
        tail -= 1
    head, run = [_as_content(t) for t in tokens[:tail]], tokens[tail:]
    has_word = any(t.cls in TITLE_CLASSES and t.text not in STOPWORDS for t in head)
    if any(t.cls is TextTokenKind.EDITION for t in run) and (has_word or segment > 0):
        return [*_drop_dangling_stopwords(head), *run]
    return [*head, *(_as_content(t) for t in run)]


def _tokenize_segments(segments: list[str], now_year: int) -> list[TextToken]:
    """Classified tokens of every segment."""
    tokens: list[TextToken] = []
    for index, text in enumerate(segments):
        words = _WORD_RE.findall(text)
        tokens.extend(_demote_editions([TextToken(w, _classify(w, now_year), index) for w in words], index))
    return tokens


def _split_region(tokens: list[TextToken]) -> tuple[list[TextToken], str | None]:
    """A region word that is the last content word and follows other title words is the region, not title.
    It leaves the token stream. After a function word (`This Is Us`) it is part of the title."""
    content = [i for i, t in enumerate(tokens) if t.cls is TextTokenKind.CONTENT]
    if not content or tokens[content[-1]].text not in REGION_ALIASES:
        return tokens, None
    last = content[-1]
    before = [t for t in tokens[:last] if t.cls in TITLE_CLASSES]
    if not before or before[-1].text in _REGION_BLOCKERS:
        return tokens, None
    return [*tokens[:last], *tokens[last + 1 :]], tokens[last].text


def _read_years(tokens: list[TextToken], paren: _ParenYears, source: TextSource) -> tuple[tuple[int, ...], float]:
    """Every year in the text (parenthesised first) and the reliability of the strongest."""
    bare = [*paren.bare_years, *(int(t.text) for t in tokens if t.cls is TextTokenKind.YEAR)]
    paren_score = _PAREN_RELIABILITY.get(source, _DEFAULT_RELIABILITY) if paren.years else 0.0
    bare_score = _BARE_RELIABILITY.get(source, _DEFAULT_RELIABILITY) if bare else 0.0
    return tuple(dict.fromkeys([*paren.years, *bare])), max(paren_score, bare_score)


def _year_as_number(tokens: list[TextToken]) -> list[TextToken]:
    """A bare year that is the whole title (`1917`) is the title's number, not just a year."""
    title = [t for t in tokens if t.cls in TITLE_CLASSES]
    if len(title) != 1 or title[0].cls is not TextTokenKind.YEAR:
        return tokens
    return [replace(t, cls=TextTokenKind.NUMBER) if t is title[0] else t for t in tokens]


def parse_disc_text(text: str, *, source: TextSource, now_year: int) -> DiscText:
    """Parse one disc text. `now_year` bounds the plausible range of a year."""
    prepared, paren = _extract_years(_prepare(text, source), now_year)
    markers = _Markers()
    raw_segments = [s.strip() for s in _SEPARATOR_RE.split(prepared) if s.strip()]
    segments = [_read_markers(s, i, markers) for i, s in enumerate(raw_segments)]
    tokens, region = _split_region(_tokenize_segments(segments, now_year))
    # Years are read before a lone year becomes the title number, so it still counts as year evidence.
    years, reliability = _read_years(tokens, paren, source)
    tokens = _year_as_number(tokens)
    editions = tuple(dict.fromkeys(t.text for t in tokens if t.cls is TextTokenKind.EDITION))
    return DiscText(
        source=source,
        original=text,
        title=" ".join(t.text for t in tokens if t.cls in TITLE_CLASSES),
        tokens=(*tokens, *markers.tokens()),
        segments=tuple(segments),
        season=markers.season,
        disc=markers.disc,
        disc_total=markers.disc_total,
        years=years,
        year_range=paren.year_range,
        year_reliability=reliability,
        region=region,
        editions=editions,
        truncated=source == "volume_label" and len(text) >= TRUNCATED_LABEL_LENGTH,
    )


def fold_tokens(text: str) -> tuple[str, ...]:
    """Matching form of any title text (a candidate title or alias), folded the way a disc's `content_tokens` are:
    noise, markers, parenthesised years and a trailing region word are dropped."""
    return parse_disc_text(text, source="bd_title", now_year=_ANY_YEAR).content_tokens


def region_suffix(text: str) -> str | None:
    """The region word that ends a title (`The Office (US)` -> `us`); None when there is none or the word belongs to
    the title (`This Is Us`, `Us`)."""
    words = _WORD_RE.findall(_prepare(text, "bd_title"))
    _, region = _split_region([TextToken(w, _classify(w, _ANY_YEAR), 0) for w in words])
    return region


def title_head(text: str) -> tuple[str, ...]:
    """Matching form of a title's main part, before its first separator (`Alien: Covenant` -> `alien`)."""
    return fold_tokens(_SEPARATOR_RE.split(text, maxsplit=1)[0])
