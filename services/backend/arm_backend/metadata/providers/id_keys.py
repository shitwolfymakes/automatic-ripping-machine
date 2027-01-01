"""Which external-id keys exist and what each id looks like, from the registered provider specs.

The shared `ExternalIds` shape accepts any key of the right form; the backend checks ids against the registry where
they enter it: provider records (`well_formed`), and the operator's ids (`checked_ids`).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from arm_common.schemas.external_ids import CROSS_REFERENCE_ID
from arm_common.schemas import ImdbId, NumericId
from pydantic import TypeAdapter, ValidationError

from arm_backend.metadata.providers.registry import spec_for_key, specs

# Keys no provider package owns, with their id format: the cross-reference id, and AniDB's (reserved; no provider
# states it yet).
_SHARED_KEYS: Mapping[str, Any] = {CROSS_REFERENCE_ID: ImdbId, "anidb": NumericId}


class IdsInvalid(ValueError):
    """Ids with unknown keys or malformed values; `problems` maps each such key to what is wrong with it."""

    def __init__(self, problems: Mapping[str, str]) -> None:
        self.problems = dict(problems)
        super().__init__("; ".join(f"{key}: {why}" for key, why in self.problems.items()))


def id_keys() -> frozenset[str]:
    """Every id key ids may carry: each provider's own key and the keys it states beside it, plus the shared keys."""
    own = (key for s in specs() for key in (s.id_key, *s.aux_id_keys) if key)
    return frozenset((*_SHARED_KEYS, *own))


def _kind_values(key: str) -> frozenset[str] | None:
    """The kinds a kind tag key may name: its provider's kinds; None for a key that is no kind tag."""
    return next((s.kinds for s in specs() if s.id_kind_key == key), None)


def _id_format(key: str) -> Any:
    """The id format of `key` (an annotated str type); None for a key whose ids take any form."""
    owner = spec_for_key(key)
    if owner is not None and owner.id_format is not None:
        return owner.id_format
    return _SHARED_KEYS.get(key)


def _checked_value(key: str, value: str) -> str:
    """`value` as `key`'s format normalises it; ValueError naming the expected form when it has another."""
    kinds = _kind_values(key)
    if kinds is not None:
        if value not in kinds:
            raise ValueError(f"must be one of {', '.join(sorted(kinds))}")
        return value
    fmt = _id_format(key)
    if fmt is None:
        return value
    try:
        return str(TypeAdapter(fmt).validate_python(value))
    except ValidationError as e:
        raise ValueError(e.errors()[0]["msg"].removeprefix("Value error, ")) from e


def _problem(key: str, value: str | None) -> str | None:
    if key not in id_keys():
        return "unknown id key"
    if value is None:
        return None
    try:
        _checked_value(key, value)
    except ValueError as e:
        return str(e)
    return None


def checked_ids[V: (str, str | None)](ids: Mapping[str, V]) -> dict[str, V]:
    """`ids` with every value normalised to its key's format (None, a clear, stays None); `IdsInvalid` naming each
    unknown key and malformed id."""
    problems = {key: why for key, value in ids.items() if (why := _problem(key, value)) is not None}
    if problems:
        raise IdsInvalid(problems)
    return {key: _normalised(key, value) for key, value in ids.items()}


def _normalised[V: (str, str | None)](key: str, value: V) -> V:
    return value if value is None else _checked_value(key, value)


def well_formed(ids: Mapping[str, str]) -> tuple[dict[str, str], list[str]]:
    """`ids` without the unknown keys and malformed ids, and the keys left out. For ids a provider returned, which
    must not fail a request built from them over one odd value."""
    kept = {key: value for key, value in ids.items() if _problem(key, value) is None}
    return checked_ids(kept), sorted(set(ids) - set(kept))
