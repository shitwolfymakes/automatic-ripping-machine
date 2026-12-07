"""Turn a disc's raw volume label into a search title and a release year."""

import re
import unicodedata
from datetime import date

from arm_backend.identity.sources.label_parser import strip_season_disc_markers


def release_year_pattern(last_year: int) -> str:
    """A regex group matching the years 1900 to `last_year` (2000-2099)."""
    tens, units = divmod(last_year - 2000, 10)
    parts = [r"19\d{2}"]
    if tens:
        parts.append(rf"20[0-{tens - 1}]\d")
    parts.append(rf"20{tens}[0-{units}]")
    return "(?:" + "|".join(parts) + ")"


# A plausible release year: up to next year, so a title ending in a later
# number (BLADE_RUNNER_2049) is never read as its year, and the bound moves
# with the calendar.
RELEASE_YEAR = release_year_pattern(date.today().year + 1)
# Edition markers DVDs put after the year (`HEAT_1995_WS`,
# `BATMAN_1989_REMASTERED`, `HEAT_1995_4K`). Only these tokens, and only
# after a year: they are dropped from the title with the year. `4K` and `UHD`
# are format branding like the Blu-ray tokens below, not something that tells
# discs apart. `16x9` and `SKU<n>` are removed before this, with the season /
# disc markers (`strip_season_disc_markers`).
_EDITION_MARKERS = r"(?:[\s\-]+(?:WS|FS|SE|4X3|4K|UHD|WIDESCREEN|FULLSCREEN|REMASTERED))*"
# The release year is only taken from the end of the label, as its own
# token (`THE_MATRIX_1999`, `THE MATRIX (1999)`), or before trailing edition
# markers: a number anywhere else is part of the title
# (`2001_A_SPACE_ODYSSEY`) or ambiguous, and a missing year is recoverable in
# search where a shortened title isn't.
_YEAR_SUFFIX_RE = re.compile(rf"(?:[\s\-]+\(?|\s*\()({RELEASE_YEAR})\)?{_EDITION_MARKERS}$", re.IGNORECASE)
# DVDs commonly bake the broadcast standard into the volume label
# (e.g. `THE_MATRIX_NTSC` or `MOVIE_NTSC_1999`). It's noise for title
# matching — strip it before the underscore-to-space pass so OMDB/TMDB
# searches don't see "MATRIX NTSC".
_NTSC_TOKEN_RE = re.compile(r"_NTSC(?=[_.\s\-]|$)", re.IGNORECASE)
# Blu-rays bake disc-format branding into the title/label the same way.
# Strip the fixed set of "Blu-rayTM" suffixes off the BDMV disc title
# generically, so a label like `MOVIE_BLU_RAY`, `Movie - Blu-rayTM`, or `BLURAY` loses the
# branding before lookup. The optional `tm|™` covers the trademark glyph
# in either pre- or post-ASCII-normalised form.
_BLURAY_BRANDING_RE = re.compile(r"[\s_\-]*blu[\s_\-]?ray(?:\s*(?:tm|™))?", re.IGNORECASE)
# `_BD` (Blu-ray Disc) token, mirroring the `_NTSC` treatment.
_BD_TOKEN_RE = re.compile(r"_BD(?=[_.\s\-]|$)", re.IGNORECASE)


def normalize_volume_label(label: str) -> tuple[str, int | None]:
    # Fold compatibility glyphs WITHOUT dropping non-ASCII: NFKC turns
    # "Blu-ray™" → "Blu-rayTM" and full-width forms → half-width, but keeps
    # accents and non-Latin scripts intact ("Amélie", "Война и мир", "君の名は"
    # all survive) so worldwide titles still reach the providers. This is
    # deliberately NOT the NFKD→ASCII strip `slugify` uses — that targets
    # ASCII filename tokens; here we must preserve the real searchable title.
    cleaned = unicodedata.normalize("NFKC", label)
    cleaned = _NTSC_TOKEN_RE.sub("", cleaned)
    cleaned = _BD_TOKEN_RE.sub("", cleaned)
    cleaned = _BLURAY_BRANDING_RE.sub("", cleaned)
    cleaned = cleaned.replace("_", " ").replace(".", " ").strip()
    cleaned, year = _split_release_year(cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned, year


def _split_release_year(label: str) -> tuple[str, int | None]:
    """The label's title and the release year at its end, or (label, None).

    The year may be followed by edition markers, then by the season / disc
    markers `parse_label` reads (`THE_THING_1982_DISC_1_OF_2`), with its
    aspect and SKU tokens ignored as it ignores them. Edition markers
    go with the year; with season / disc markers the label stays whole, so the
    discs of one set still tell apart (`THE OFFICE 2005 S1 D1`). A year with
    nothing before it is no suffix (`(1999)`, `-1999`), and a bare `1917` never
    matches: it has no separator.
    """
    head, had_markers = strip_season_disc_markers(label)
    if not (m := _YEAR_SUFFIX_RE.search(head)) or not (title := head[: m.start()].strip()):
        return label, None
    return (label if had_markers else title), int(m.group(1))
