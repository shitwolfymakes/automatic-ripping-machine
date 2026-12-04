"""Turn a disc's raw volume label into a search title and a release year."""

import re
import unicodedata

# A plausible release year. Capped at 2029 so a title ending in a later
# number (BLADE_RUNNER_2049) is never read as its year.
RELEASE_YEAR = r"(?:19\d{2}|20[0-2]\d)"
# The release year is only taken from the end of the label, as its own
# token (`THE_MATRIX_1999`, `THE MATRIX (1999)`): a number anywhere else is
# part of the title (`2001_A_SPACE_ODYSSEY`) or ambiguous, and a missing
# year is recoverable in search where a shortened title isn't.
_YEAR_SUFFIX_RE = re.compile(rf"(?:[\s\-]+\(?|\s*\()({RELEASE_YEAR})\)?$")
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
    year: int | None = None
    # A label that is only a year-like number is the title (`1917`).
    if (m := _YEAR_SUFFIX_RE.search(cleaned)) and (title := cleaned[: m.start()].strip()):
        cleaned, year = title, int(m.group(1))
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned, year
