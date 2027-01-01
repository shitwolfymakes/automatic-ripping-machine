"""ISO 639-2 language codes as HandBrake matches them.

HandBrake 1.11.1 (libhb/lang.c) matches a language list entry against the table's ISO 639-2/T code only (`fra`,
`deu`, `nld`); the /B form many tools write, and that HandBrake's own output files carry (`fre`, `ger`, `dut`),
selects nothing, without a warning. ARM stores the /T code wherever a language list is saved, and accepts the /B
alias on input. The UI's `handbrake/languages.ts` carries the same table.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

# ISO 639-2/B alias -> the /T code HandBrake stores, for the 22 languages whose codes differ.
ISO_639_2_B_TO_T: Mapping[str, str] = {
    "alb": "sqi",
    "arm": "hye",
    "baq": "eus",
    "bur": "mya",
    "chi": "zho",
    "scr": "hrv",
    "cze": "ces",
    "dut": "nld",
    "fre": "fra",
    "geo": "kat",
    "ger": "deu",
    "gre": "ell",
    "ice": "isl",
    "mac": "mkd",
    "mao": "mri",
    "may": "msa",
    "per": "fas",
    "rum": "ron",
    "scc": "srp",
    "slo": "slk",
    "tib": "bod",
    "wel": "cym",
}

# The keys of a HandBrake preset's `common` block that hold language lists.
LANGUAGE_LIST_KEYS: tuple[str, ...] = ("AudioLanguageList", "SubtitleLanguageList")


def normalise_language_code(code: str) -> str:
    """The code lower-cased, with a /B alias mapped to its /T code; any other value (`eng`, `any`) unchanged."""
    lowered = code.lower()
    return ISO_639_2_B_TO_T.get(lowered, lowered)


def normalise_language_list(codes: Iterable[str]) -> list[str]:
    """Each code normalised, duplicates dropped, order kept."""
    return list(dict.fromkeys(normalise_language_code(code) for code in codes))


def normalise_settings_languages(settings: dict[str, Any] | None) -> dict[str, Any] | None:
    """The settings with the language lists of their `common` block normalised; everything else as given."""
    if settings is None or not isinstance(settings.get("common"), dict):
        return settings
    common = settings["common"]
    lists = {
        key: normalise_language_list(common[key]) for key in LANGUAGE_LIST_KEYS if isinstance(common.get(key), list)
    }
    if not lists:
        return settings
    return {**settings, "common": {**common, **lists}}
