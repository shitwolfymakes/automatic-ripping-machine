"""The provider ids a job, a record or an identity claim carries: a mapping of id key to id.

An id key names whose id it is: a provider's own key (`tmdb`, `musicbrainz_release`), a key a provider states beside
it (`tmdb_kind`), or the cross-reference key every movie and TV provider can look a work up by (`imdb`). This shape
accepts any key of the form `^[a-z][a-z0-9_]*$`; which keys exist, and the format of each id, is the backend's
provider registry to say, checked where ids enter the backend.

Values are strings. Reading a mapping drops blank values (None, empty) and turns numbers into strings, so a
provider's numeric id and a stored string id compare equal.

`ExternalIdsInput` is the shape a request sends: a key present with null (or empty) clears that id, a key left out
keeps it.
"""

import re
from collections.abc import Mapping
from typing import Annotated

from pydantic import AfterValidator, BeforeValidator, Field

# The id every movie and TV provider can look a work up by, and so a show id whatever providers are registered. Its
# format is `ImdbId`.
CROSS_REFERENCE_ID = "imdb"
ID_KEY_PATTERN = "^[a-z][a-z0-9_]*$"
_ID_KEY = re.compile(ID_KEY_PATTERN)
_SCALARS = (str, int, float)


def _value(value: object) -> object:
    """An id value as a string with surrounding whitespace dropped; None for a blank one. Anything that is not a
    scalar is left for validation to reject."""
    if value is None or isinstance(value, bool) or not isinstance(value, _SCALARS):
        return value
    text = str(value).strip()
    return text or None


def _without_blanks(value: object) -> object:
    if not isinstance(value, Mapping):
        return value
    return {key: cleaned for key, raw in value.items() if (cleaned := _value(raw)) is not None}


def _with_clears(value: object) -> object:
    if not isinstance(value, Mapping):
        return value
    return {key: _value(raw) for key, raw in value.items()}


def _keys_checked[T: Mapping[str, object]](ids: T) -> T:
    bad = sorted(key for key in ids if _ID_KEY.fullmatch(key) is None)
    if bad:
        raise ValueError(f"id keys must match {ID_KEY_PATTERN}: {', '.join(bad)}")
    return ids


_KEYS_SCHEMA = {"propertyNames": {"pattern": ID_KEY_PATTERN}}

type ExternalIds = Annotated[
    dict[str, str],
    BeforeValidator(_without_blanks),
    AfterValidator(_keys_checked),
    Field(json_schema_extra=_KEYS_SCHEMA),
]

type ExternalIdsInput = Annotated[
    dict[str, str | None],
    BeforeValidator(_with_clears),
    AfterValidator(_keys_checked),
    Field(json_schema_extra=_KEYS_SCHEMA),
]


def present_ids(ids: Mapping[str, object]) -> dict[str, str]:
    """`ids` as `ExternalIds` reads them: blank values dropped, numbers as strings. For building ids from a
    provider's payload, where any id may be missing."""
    return {key: cleaned for key, raw in ids.items() if isinstance(cleaned := _value(raw), str)}
