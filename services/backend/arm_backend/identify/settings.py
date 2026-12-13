"""The operator's identification settings as identification and the config routes read them: each accessor returns
the stored value, or the default for a Config row that has none.

The provider lists (`*_sources`, `search_provider_*`) have no stored default: a row holds NULL until the operator
saves a list, and these accessors are the one place NULL becomes the registered providers in registration order. So
a newly registered provider joins the lists of every install that never saved one. A provider holding disc maps
leads its default list: an exact disc match outranks a runtime match until the operator reorders it. A saved list is the operator's
choice and is kept as saved: on an install that saved one, a new provider is opt-in (Settings offers it, unticked).
That is intended."""

from collections.abc import Mapping, Sequence
from types import MappingProxyType

from arm_common import Config

from arm_backend.metadata.providers.registry import for_kind, in_settings_list, spec

# Disc texts the hint readers may use, in their fixed rank order; the setting only switches each one on or off.
HINT_SOURCES: tuple[str, ...] = ("bd_title", "iso_name", "label")
# Episode-runtime matcher tolerance in seconds.
EPISODE_TOLERANCE_S = 300

# The ranked provider list each media type's automatic lookups read.
SOURCES_SETTING: Mapping[str, str] = MappingProxyType(
    {"movie": "movie_sources", "tv": "episode_sources", "music": "music_sources"}
)


# The job page's search provider setting for a media type is `search_provider_<type>`.
SEARCH_PROVIDER_PREFIX = "search_provider_"


def provider_choices(setting: str) -> tuple[str, ...] | None:
    """The provider ids setting `setting` may hold, in registration order; None for a setting that lists no
    providers."""
    if setting in SOURCES_SETTING.values():
        return _default_order(setting)
    if setting.startswith(SEARCH_PROVIDER_PREFIX):
        return online_source_values(setting.removeprefix(SEARCH_PROVIDER_PREFIX))
    return None


def online_source_values(media_type: str) -> tuple[str, ...]:
    """Provider ids a search-provider select for `media_type` may name, in registration order."""
    return tuple(s.id for s in for_kind(media_type))


def holds_disc_map(provider_id: str) -> bool:
    """Whether `provider_id` is a registered provider with a disc map."""
    found = spec(provider_id)
    return found is not None and found.disc_map is not None


def disc_map_rank(order: Sequence[str]) -> int | None:
    """The position of the first disc-map provider in the ranked list `order`; None when the list holds none."""
    return next((i for i, p in enumerate(order) if holds_disc_map(p)), None)


def _default_order(setting: str) -> tuple[str, ...]:
    """The providers list `setting` may name, disc-map providers first, otherwise in registration order."""
    return tuple(sorted(in_settings_list(setting), key=lambda p: not holds_disc_map(p)))


def _ranked(values: Sequence[str] | None, known: frozenset[str], default: tuple[str, ...]) -> tuple[str, ...]:
    """The operator's ranked list, keeping known values in order, deduplicated; the default when the row holds
    none."""
    if values is None:
        return default
    seen: list[str] = []
    for v in values:
        if v in known and v not in seen:
            seen.append(v)
    return tuple(seen)


def _flag(cfg: Config | None, name: str, default: bool) -> bool:
    """A boolean Config column, or `default` when the row has no value."""
    value = getattr(cfg, name, None)
    return default if value is None else bool(value)


def sources_setting(cfg: Config | None, setting: str) -> tuple[str, ...]:
    """The operator's ranked `*_sources` list `setting`, or its default (`_default_order`)."""
    default = _default_order(setting)
    return _ranked(getattr(cfg, setting, None), frozenset(default), default)


def episode_sources_setting(cfg: Config | None) -> tuple[str, ...]:
    return sources_setting(cfg, "episode_sources")


def movie_sources_setting(cfg: Config | None) -> tuple[str, ...]:
    return sources_setting(cfg, "movie_sources")


def music_sources_setting(cfg: Config | None) -> tuple[str, ...]:
    return sources_setting(cfg, "music_sources")


def hint_sources_setting(cfg: Config | None) -> tuple[str, ...]:
    """The enabled disc hints, always in `HINT_SOURCES` order: the setting is a set (membership = enabled), and the
    disc's own metadata beats its label whatever order the list was saved in."""
    values = getattr(cfg, "disc_hint_sources", None)
    if values is None:
        return HINT_SOURCES
    stored = set(values)
    return tuple(sid for sid in HINT_SOURCES if sid in stored)


def search_provider_setting(cfg: Config | None, media_type: str) -> str:
    """The job page's search provider for `media_type` ("" for an unknown type)."""
    values = online_source_values(media_type)
    default = values[0] if values else ""
    value = getattr(cfg, f"{SEARCH_PROVIDER_PREFIX}{media_type}", None)
    return str(value) if value else default


def episode_tolerance(cfg: Config | None) -> int:
    value = getattr(cfg, "episode_match_tolerance_seconds", None)
    return EPISODE_TOLERANCE_S if value is None else int(value)


# Each switch's default when the row has no value.
_SWITCH_DEFAULTS: Mapping[str, bool] = {
    "episode_auto_apply": True,
    "movie_auto_apply": True,
    "movie_auto_pick_best": False,
    "tv_auto_apply": True,
    "tv_auto_pick_best": False,
    "music_auto_apply": True,
}


def switch(cfg: Config | None, name: str) -> bool:
    """One of the identification switches in `_SWITCH_DEFAULTS`, or its default when the row has no value."""
    return _flag(cfg, name, _SWITCH_DEFAULTS[name])
