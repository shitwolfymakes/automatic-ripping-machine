"""What each metadata provider is, declared once by the provider's own module.

A `ProviderSpec` names the provider and its label, its HTTP service and policy, the external-id keys its records
use, the kinds of work it serves, how to build its online source, episode-list provider and shared session, which
fingerprint algorithms it looks up, which `*_sources` setting lists may rank it, its typed settings, the API key it
needs and how it is checked, whether the operator's config enables it, the image hosts it serves posters from, its
background jobs, its disc map and its own routes. Every provider package registers its spec when imported; importing
`arm_backend.metadata.providers` imports them all.

This registry is the one owner of provider metadata. The HTTP handlers, identification, the settings defaults and
the settings choices (`arm_backend.provider_fields`), the job-page search and detail routes, the key checks, the
image proxy, the app wiring and the job log labels read these specs and never name a provider.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal

import httpx
from arm_common import Config
from arm_common.schemas import ExternalIds
from pydantic import BaseModel

from arm_backend.external_http import ExternalHttp, ServicePolicy

if TYPE_CHECKING:
    from arm_common.enums import MusicCoverSize
    from fastapi import APIRouter

    from arm_backend.identify.facts.model import DiscFacts
    from arm_backend.identify.place.model import JobPlacement, TrackPlacement
    from arm_backend.identity.episodes.source import EpisodeSource
    from arm_backend.metadata.base import ProviderRecord
    from arm_backend.metadata.sources import Kind, OnlineSource

# Service name -> its shared HTTP handler.
Services = Mapping[str, ExternalHttp]
# Provider id -> the session object its spec's `sessions_factory` built (one shared login per provider).
ProviderSessions = Mapping[str, Any]


# What a key check says of an API key: accepted, rejected, or no answer, with a detail for the operator.
KeyCheckOutcome = tuple[Literal["ok", "invalid", "error"], str | None]
KeyCheck = Callable[[httpx.AsyncClient, str], Awaitable[KeyCheckOutcome]]
KEY_CHECK_TIMEOUT_SECONDS = 10.0


def status_outcome(status_code: int, label: str) -> KeyCheckOutcome:
    """What a key check's HTTP status says of the key: 200 accepted, 401 rejected by `label`, else no answer."""
    if status_code == 200:
        return "ok", None
    if status_code == 401:
        return "invalid", f"{label} rejected the key"
    return "error", f"{label} status={status_code}"


@dataclass(frozen=True)
class ScheduledJob:
    """A provider's background job: app startup runs `run` over the shared HTTP client, then again every
    `interval_s` seconds. A failed run is logged and the next one still runs."""

    name: str
    run: Callable[[httpx.AsyncClient], Awaitable[None]]
    interval_s: float


@dataclass(frozen=True, kw_only=True)
class DiscMapSource:
    """A provider's map of a disc's titles, found by a fingerprint the scan carries. `lookup` answers the
    provider's own entry for the disc (None when it has none); the other callables read that entry."""

    fingerprint: Callable[[DiscFacts], str | None]
    lookup: Callable[[DiscFacts], Any]
    imdb_id: Callable[[Any], str | None]
    kind: Callable[[Any], Kind]
    # The work as the entry names it; None when the entry has no usable title.
    record: Callable[[Any], ProviderRecord | None]
    # The per-title placements, the job placement and the evidence the entry gives the scanned titles.
    placements: Callable[[Any, DiscFacts], tuple[dict[str, TrackPlacement], JobPlacement, dict[str, Any]]]


def _always(cfg: Config | None) -> bool:
    del cfg
    return True


@dataclass(frozen=True, kw_only=True)
class ProviderSpec:
    id: str
    label: str
    # The HTTP service its clients call, and that service's rate limit, timeout and cache policy; both None for a
    # provider whose clients call no rate-limited service.
    service: str | None = None
    http_policy: ServicePolicy | None = None
    # The external-id key this provider's own refs use; None for a provider with no refs of its own, which id work
    # (show ids, the id fill, detail routes) skips.
    id_key: str | None = None
    # What the ids under `id_key` are called, when not the provider's label (OMDb states IMDb ids).
    id_label: str | None = None
    # Further id keys its records state (such as the kind its numeric ids name).
    aux_id_keys: tuple[str, ...] = ()
    # The aux key telling which kind of work `id_key` names, when the provider numbers kinds separately.
    id_kind_key: str | None = None
    kinds: frozenset[str] = frozenset()
    # The id key `details` is asked by; None when the provider answers no runtime-filling detail call.
    detail_key: str | None = None
    # The format of its own ids (an annotated str type such as `NumericId`); None accepts any id.
    id_format: Any = None
    # The `MusicTags` field its own id is written to in a music file's tags; None when no tag carries it.
    music_tag: str | None = None
    # Its web page for one of its works: `{id}` is the work's id and `{kind}` the kind of work ("movie", "tv").
    detail_url_template: str | None = None
    # Its id is worth filling on a matched work: episode sources and lookups find the work by it.
    fillable: bool = False
    # The `*_sources` setting lists that may rank this provider.
    settings_lists: frozenset[str] = frozenset()
    fingerprint_algos: frozenset[str] = frozenset()
    # Kinds whose title search takes a `year=` filter.
    year_search_kinds: frozenset[str] = frozenset()
    # Its records state a film's full runtime where others may round; their runtimes are read first.
    states_full_runtime: bool = False
    # It states the other providers' ids for a work (by its own id, or by IMDb id); a matched work's missing ids
    # are asked of it.
    fills_ids: bool = False
    # Its settings: a Pydantic model the package defines (`<package>/settings.py`), stored in
    # `Config.provider_settings[<id>]` and read through `settings_model.settings_for`; None for a provider with none.
    settings_model: type[BaseModel] | None = None
    # The field of `settings_model` holding the API key its clients need; None for a keyless provider.
    requires_key: str | None = None
    online_source: Callable[[Services, ProviderSessions], OnlineSource] | None = None
    episode_provider: Callable[[Services, Config, ProviderSessions], EpisodeSource] | None = None
    sessions_factory: Callable[[Services], Any] | None = None
    # The operator's own switch for the provider, read from its settings; always on for a provider with none.
    # `configured` combines it with the key.
    enabled: Callable[[Config | None], bool] = field(default=_always)
    # Answers whether the provider accepts an API key (for the settings page's key check).
    key_check: KeyCheck | None = None
    # Hosts the image proxy may fetch its images from, exactly, and hosts whose subdomains it may also fetch from
    # (redirect targets that differ per request).
    image_hosts: frozenset[str] = frozenset()
    image_host_suffixes: frozenset[str] = frozenset()
    # An image URL in `size` and each smaller size, largest first; None for a URL that is not one of its images.
    image_sizes: Callable[[str, MusicCoverSize], tuple[str, ...] | None] | None = None
    # The image to show instead of an image URL that has none, from the URL and the fallback key it carries; None
    # for a URL that is not one of its images.
    image_fallback: Callable[[str, str], str | None] | None = None
    scheduled: tuple[ScheduledJob, ...] = ()
    disc_map: DiscMapSource | None = None
    # Routes of its own the app mounts.
    router: APIRouter | None = None

    def __post_init__(self) -> None:
        if self.id_kind_key is not None and (self.id_key is None or self.id_kind_key not in self.aux_id_keys):
            raise ValueError(f"{self.id}: id_kind_key needs an id_key and must be one of aux_id_keys")
        if (self.service is None) != (self.http_policy is None):
            raise ValueError(f"{self.id}: service and http_policy are set together")
        if self.requires_key is not None and self.requires_key not in _settings_fields(self.settings_model):
            raise ValueError(f"{self.id}: requires_key must name a field of settings_model")

    def unusable_reason(self, cfg: Config | None) -> str | None:
        """Why `cfg` leaves the provider unusable (switched off, or the key it needs unset); None when usable."""
        # Imported here: the settings module imports this one.
        from arm_backend.metadata.providers.settings_model import key_value

        if not self.enabled(cfg):
            return f"{self.id} is switched off"
        if self.requires_key is not None and not key_value(cfg, self):
            return f"no {self.id} key configured"
        return None

    def configured(self, cfg: Config | None) -> bool:
        """Whether the provider is usable under `cfg`: switched on, with the key it needs. Every path that asks a
        provider (identify, the job-page search and details, episode placement and browse) checks this."""
        return self.unusable_reason(cfg) is None


def _settings_fields(model: type[BaseModel] | None) -> frozenset[str]:
    return frozenset(model.model_fields) if model is not None else frozenset()


_SPECS: dict[str, ProviderSpec] = {}


def register(provider: ProviderSpec) -> ProviderSpec:
    """Add `provider`; a second spec under the same id is an error."""
    if provider.id in _SPECS:
        raise ValueError(f"provider {provider.id} is already registered")
    _SPECS[provider.id] = provider
    return provider


def unregister(provider_id: str) -> None:
    """Remove a provider (tests that register a provider of their own)."""
    _SPECS.pop(provider_id, None)


def specs() -> tuple[ProviderSpec, ...]:
    """Every registered provider, in registration order."""
    return tuple(_SPECS.values())


def spec(provider_id: str) -> ProviderSpec | None:
    return _SPECS.get(provider_id)


def usable(provider_id: str, cfg: Config | None) -> bool:
    """Whether `provider_id` is a registered provider `cfg` leaves usable (`ProviderSpec.configured`)."""
    found = _SPECS.get(provider_id)
    return found is not None and found.configured(cfg)


def spec_for_key(id_key: str) -> ProviderSpec | None:
    """The provider whose own refs use `id_key`."""
    return next((s for s in _SPECS.values() if s.id_key == id_key), None)


def with_capability(name: str) -> tuple[ProviderSpec, ...]:
    """Providers whose spec field `name` is set (a factory, a non-empty set, a key)."""
    return tuple(s for s in _SPECS.values() if getattr(s, name))


def for_algo(algo: str) -> tuple[ProviderSpec, ...]:
    """Providers that look up fingerprints of algorithm `algo`."""
    return tuple(s for s in _SPECS.values() if algo in s.fingerprint_algos)


# The kinds of work a title search looks for.
TITLE_KINDS = frozenset({"movie", "tv"})


def title_provider(provider_id: str) -> ProviderSpec | None:
    """The registered provider `provider_id` when it searches movies or TV; None otherwise."""
    found = _SPECS.get(provider_id)
    return found if found is not None and found.online_source is not None and found.kinds & TITLE_KINDS else None


def episode_source(provider_id: str) -> ProviderSpec | None:
    """The registered provider `provider_id` when it lists episodes; None otherwise."""
    found = _SPECS.get(provider_id)
    return found if found is not None and found.episode_provider is not None else None


def for_kind(kind: str) -> tuple[ProviderSpec, ...]:
    return tuple(s for s in _SPECS.values() if kind in s.kinds)


def in_settings_list(name: str) -> tuple[str, ...]:
    """Ids of the providers setting list `name` may rank, in registration order."""
    return tuple(s.id for s in _SPECS.values() if name in s.settings_lists)


def image_hosts() -> frozenset[str]:
    """Every host a provider serves images from."""
    return frozenset().union(*(s.image_hosts for s in _SPECS.values()))


def image_host_suffixes() -> frozenset[str]:
    """Every host whose subdomains a provider serves images from."""
    return frozenset().union(*(s.image_host_suffixes for s in _SPECS.values()))


def scheduled_jobs() -> tuple[ScheduledJob, ...]:
    """Every provider's background jobs, in registration order."""
    return tuple(job for s in _SPECS.values() for job in s.scheduled)


def label(provider_id: str) -> str:
    """The provider's display name; the id itself for an unknown provider."""
    found = _SPECS.get(provider_id)
    return found.label if found is not None else provider_id


def kind_scoped_keys() -> tuple[tuple[str, str], ...]:
    """(id key, kind tag key) of every provider that numbers kinds of work separately."""
    return tuple((s.id_key, s.id_kind_key) for s in _SPECS.values() if s.id_key and s.id_kind_key)


def tagged_kind(ids: ExternalIds, kind: str) -> bool:
    """Whether a kind-scoped provider id in `ids` is tagged as naming a work of `kind`."""
    return any(ids.get(tag) == kind for _, tag in kind_scoped_keys())


def movie_scoped_keys(ids: ExternalIds) -> tuple[str, ...]:
    """The id keys (with their kind tags) of kind-scoped ids in `ids` that name a movie, so name no show."""
    return tuple(key for id_key, tag in kind_scoped_keys() if ids.get(tag) == "movie" for key in (id_key, tag))


def music_tag_ids(ids: Mapping[str, str]) -> dict[str, str]:
    """The music tags the provider ids in `ids` fill: `MusicTags` field -> id."""
    return {s.music_tag: ids[s.id_key] for s in _SPECS.values() if s.music_tag and s.id_key and s.id_key in ids}


def _names_a_show(provider: ProviderSpec, ids: Mapping[str, str]) -> bool:
    """Whether `provider`'s own id in `ids` names a show: a kind-scoped id tagged TV, or any id of a TV-only
    provider."""
    if provider.id_key is None or provider.id_key not in ids:
        return False
    if provider.id_kind_key is not None:
        return ids.get(provider.id_kind_key) == "tv"
    return provider.kinds == {"tv"}


def names_a_show(ids: Mapping[str, str]) -> bool:
    """Whether `ids` name a TV show: some provider's own id in them names one."""
    return any(_names_a_show(s, ids) for s in _SPECS.values())


# Spec field -> the capability name the provider list states when the field is set.
_CAPABILITIES: tuple[tuple[str, str], ...] = (
    ("online_source", "search"),
    ("episode_provider", "episodes"),
    ("fingerprint_algos", "fingerprints"),
    ("disc_map", "disc_map"),
    ("fills_ids", "fills_ids"),
    ("key_check", "key_check"),
)


def capabilities(provider: ProviderSpec) -> tuple[str, ...]:
    """What `provider` does, by name (`search`, `episodes`, `fingerprints`, `disc_map`, `fills_ids`,
    `key_check`)."""
    return tuple(name for attr, name in _CAPABILITIES if getattr(provider, attr))


def has_capability(provider_id: str, name: str) -> bool:
    """Whether the registered provider `provider_id` does `name` (a `capabilities` name); False for an unknown id."""
    found = spec(provider_id)
    return found is not None and name in capabilities(found)


def build_service_http(http: httpx.AsyncClient) -> dict[str, ExternalHttp]:
    """One handler per provider service, all sharing `http`. Built once at startup: the rate limit, cache and
    backoff state of a service must be one object."""
    return {
        s.service: ExternalHttp(http, s.service, s.http_policy)
        for s in _SPECS.values()
        if s.service is not None and s.http_policy is not None
    }


def http_handler(services: Services, provider: ProviderSpec) -> ExternalHttp:
    """The shared handler of the HTTP service `provider`'s clients call."""
    if provider.service is None:
        raise ValueError(f"provider {provider.id} calls no HTTP service")
    return services[provider.service]


def build_sessions(services: Services) -> dict[str, Any]:
    """One session object per provider that declares a `sessions_factory`, by provider id."""
    return {s.id: s.sessions_factory(services) for s in _SPECS.values() if s.sessions_factory is not None}


def build_online_sources(services: Services, sessions: ProviderSessions) -> dict[str, OnlineSource]:
    """Every provider's online source, by provider id, in registration order."""
    return {s.id: s.online_source(services, sessions) for s in _SPECS.values() if s.online_source is not None}


def build_episode_providers(services: Services, cfg: Config, sessions: ProviderSessions) -> dict[str, EpisodeSource]:
    """Every provider's episode-list provider over `services`, `cfg`'s keys and the shared sessions, by provider
    id in registration order."""
    return {
        s.id: s.episode_provider(services, cfg, sessions) for s in _SPECS.values() if s.episode_provider is not None
    }
