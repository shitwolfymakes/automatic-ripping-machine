"""The readable form of a disc text's title, as a job is named when nothing identified it."""

from __future__ import annotations

import re
import unicodedata

from arm_backend.identify.facts.model import DiscText

# Words a title-cased title keeps lower case, unless they open it.
_SMALL_WORDS = frozenset({"of", "the", "and", "a", "an", "in", "on"})
# A word of the original text: letters and digits, with inner apostrophes.
_WORD_RE = re.compile(r"[^\W_]+(?:['’][^\W_]+)*")


def _title_case(words: list[str]) -> list[str]:
    return [w if i and w in _SMALL_WORDS else w[:1].upper() + w[1:] for i, w in enumerate(words)]


def _key(word: str) -> str:
    """How a cleaned title word is written: lower case, apostrophes dropped."""
    return word.replace("'", "").replace("’", "").lower()


def _original_case(words: list[str], original: str) -> list[str]:
    """Each cleaned word as the original text writes it, matched in reading order (so a repeated word keeps each
    occurrence's casing); a word the original does not hold stays as it is."""
    originals = [w.replace("’", "'") for w in _WORD_RE.findall(original)]
    shown: list[str] = []
    at = 0
    for word in words:
        found = next((i for i in range(at, len(originals)) if _key(originals[i]) == _key(word)), None)
        if found is None:
            shown.append(word)
            continue
        shown.append(originals[found])
        at = found + 1
    return shown


def display_title(text: DiscText) -> str:
    """The text's cleaned title (noise and markers left out) for display: a mixed-case original keeps its words'
    casing; an all-caps or all-lower original is title-cased, small words lower unless first. Empty when the text
    has no title."""
    words = text.title.split()
    original = unicodedata.normalize("NFKC", text.original)
    letters = [c for c in original if c.isalpha()]
    mixed = any(c.isupper() for c in letters) and any(c.islower() for c in letters)
    return " ".join(_original_case(words, original) if mixed else _title_case(words))
