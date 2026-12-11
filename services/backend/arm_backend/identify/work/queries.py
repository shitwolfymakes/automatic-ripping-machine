"""The provider searches a disc's texts are worth.

Each text (BDMT title, ISO name, volume label, in that order) offers up to four variants: its first segment (only
when the title has more than one), the full core title with its region word, the core without a trailing year and
the core without its region word. A query needs a real title word or a title number: noise, markers, years and
stopwords alone are never searched. Queries are deduplicated on their folded words, each text keeps its first
`per_source` new variants, and the result takes turns across texts so a list budget spent in order reaches every
text. Pure; no I/O.
"""

from __future__ import annotations

from collections.abc import Sequence
from itertools import chain, zip_longest

from arm_backend.identify.facts.model import (
    TEXT_ORDER,
    TITLE_CLASSES,
    DiscFacts,
    DiscText,
    TextToken,
    TextTokenKind,
    fold_words,
)
from arm_backend.identify.facts.parse import STOPWORDS
from arm_backend.identify.work.model import SearchQuery, QueryVariant

Words = tuple[TextToken, ...]


def _searchable(tokens: Words) -> bool:
    return any(
        t.cls is TextTokenKind.NUMBER or (t.cls is TextTokenKind.CONTENT and t.text not in STOPWORDS) for t in tokens
    )


def _with_region(tokens: Words, text: DiscText) -> Words:
    if text.region is None or not tokens:
        return tokens
    return (*tokens, TextToken(text.region, TextTokenKind.CONTENT, tokens[-1].segment))


def _first_segment(core: Words) -> Words:
    """The tokens of the first segment, when the title runs on past it."""
    if not core:
        return ()
    first = tuple(t for t in core if t.segment == core[0].segment)
    return first if len(first) < len(core) else ()


def _without_trailing_year(title: Words) -> Words:
    return title[:-1] if title and title[-1].cls is TextTokenKind.YEAR else ()


def _variants(text: DiscText) -> list[tuple[QueryVariant, Words]]:
    title = tuple(t for t in text.tokens if t.cls in TITLE_CLASSES)
    core = _with_region(title, text)
    return [
        ("first_segment", _first_segment(core)),
        ("core", core),
        ("core_no_year", _with_region(_without_trailing_year(title), text)),
        ("core_no_region", title if text.region else ()),
    ]


def _text_queries(text: DiscText, per_source: int, seen: set[tuple[str, ...]]) -> list[SearchQuery]:
    """The first `per_source` searchable variants of `text` not already in `seen` (which it extends)."""
    out: list[SearchQuery] = []
    for variant, tokens in _variants(text):
        key = fold_words([t.text for t in tokens])
        if len(out) == per_source or not _searchable(tokens) or key in seen:
            continue
        seen.add(key)
        out.append(SearchQuery(" ".join(t.text for t in tokens), text.source, variant))
    return out


def _take_turns(groups: Sequence[list[SearchQuery]]) -> tuple[SearchQuery, ...]:
    return tuple(q for q in chain.from_iterable(zip_longest(*groups)) if q is not None)


def build_queries(facts: DiscFacts, *, per_source: int = 2) -> tuple[SearchQuery, ...]:
    seen: set[tuple[str, ...]] = set()
    texts = (facts.text(source) for source in TEXT_ORDER)
    groups = [_text_queries(text, per_source, seen) for text in texts if text is not None]
    return _take_turns(groups)
