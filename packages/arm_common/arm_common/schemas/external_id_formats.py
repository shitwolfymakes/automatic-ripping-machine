"""Format checks for the external ids an operator or the UI sends.

A malformed id must fail at the API boundary as a 422 that names the field and
the expected form, not reach a provider and come back as a lookup error.
Surrounding whitespace is dropped; IMDb and MusicBrainz ids are matched without
regard to case and lowercased, the form both providers use.

These types guard request input only. Ids a provider returns or a job row
already stores are read through the plain `ExternalIds` shape, so one odd value
from a provider never fails a search or an identify.
"""

import re
from collections.abc import Callable
from typing import Annotated

from pydantic import AfterValidator, BeforeValidator, Field

_IMDB = re.compile(r"tt\d{7,}")
_NUMERIC = re.compile(r"[1-9]\d{0,9}")
_MBID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")

IMDB_FORMAT = "'tt' followed by 7 or more digits, e.g. tt0111161"
NUMERIC_FORMAT = "a positive whole number, e.g. 1399"
MBID_FORMAT = "a MusicBrainz UUID, e.g. 9e6d5b4f-0b1c-4c2a-9a63-2d8e1f0c7b11"


def _strip(value: object) -> object:
    return value.strip() if isinstance(value, str) else value


def _lower(value: object) -> object:
    return value.strip().lower() if isinstance(value, str) else value


def _matching(pattern: re.Pattern[str], expected: str) -> Callable[[str], str]:
    def check(value: str) -> str:
        if pattern.fullmatch(value) is None:
            raise ValueError(f"must be {expected}")
        return value

    return check


ImdbId = Annotated[
    str,
    BeforeValidator(_lower),
    AfterValidator(_matching(_IMDB, IMDB_FORMAT)),
    Field(description=f"IMDb title id: {IMDB_FORMAT}", json_schema_extra={"pattern": "^tt\\d{7,}$"}),
]

# TMDb, TVDB, TVmaze and AniDB all number their titles with positive integers.
NumericId = Annotated[
    str,
    BeforeValidator(_strip),
    AfterValidator(_matching(_NUMERIC, NUMERIC_FORMAT)),
    Field(description=f"Provider id: {NUMERIC_FORMAT}", json_schema_extra={"pattern": "^[1-9]\\d{0,9}$"}),
]

MusicBrainzId = Annotated[
    str,
    BeforeValidator(_lower),
    AfterValidator(_matching(_MBID, MBID_FORMAT)),
    Field(
        description=f"MusicBrainz release id: {MBID_FORMAT}",
        json_schema_extra={"pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"},
    ),
]
