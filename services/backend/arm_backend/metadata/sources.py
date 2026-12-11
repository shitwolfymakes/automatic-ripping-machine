"""Online metadata sources: what an adapter over one HTTP client looks like.

Each provider module (`arm_backend.metadata.providers.*`) holds its adapter: it
knows which client method implements which capability and which settings field
holds the key it needs. It reads the key from `cfg` on every call, so a key saved after boot is
used on the next lookup (a provider whose login lives in a shared session builds
a cheap client per call like the others). Order and enablement are not decided
here: `metadata.source_selection.sources_for` does that."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING, Any, Literal, Protocol

from arm_common import Config

from arm_backend.external_http import ExternalHttp
from arm_backend.metadata.providers.registry import http_handler
from arm_backend.metadata.providers.settings_model import key_value

if TYPE_CHECKING:
    from arm_backend.metadata.providers.registry import ProviderSpec

Kind = Literal["movie", "tv"]


class OnlineSource(Protocol):
    """Whether a source may be asked is its provider's `ProviderSpec.configured`, never the source's own."""

    id: str
    media_types: frozenset[str]
    # Rows per search page, or None when the source cannot page (TVmaze).
    page_size: int | None

    # Capabilities are optional methods; `capability()` finds them. Each takes
    # `cfg` first. Names and signatures:
    #   search_candidates(cfg, kind, title, limit=10, *, enrich=True, page=1) -> list[ProviderRecord]
    #     A source that pages sets `page_size` and takes `page`; the search route asks for
    #     `limit=page_size` rows and reports `has_more` when a page comes back full.
    #     (TMDb also takes `year=`, a movie search filter the weighted search retries with)
    #     `enrich=False` skips any per-row detail call the search box wants (TMDb's); automatic
    #     identify scores the bare list and asks for details only for the rows that need them.
    #   lookup_imdb(cfg, imdb_id) -> ProviderRecord | None
    #   details(cfg, kind, provider_id) -> ProviderRecord
    #   external_ids(cfg, kind, provider_id) -> ExternalIds   (TMDb: the ids it knows for its own id)
    #   lookup_disc_id(cfg, disc_id, toc=None) -> ProviderRecord | None
    #   lookup_toc(cfg, toc) -> ProviderRecord | None
    #   lookup_fingerprint(cfg, algo, value) -> ProviderRecord | None
    #   search_releases(cfg, query, *, artist, track_count, release_type,
    #                   format, country, status, page=1) -> list[ProviderRecord]


def capability(source: object, name: str) -> Callable[..., Any] | None:
    """The capability method `name` of `source`, or None when it lacks it."""
    method = getattr(source, name, None)
    return method if callable(method) else None


class OnlineSourceBase:
    """Shared adapter plumbing over the provider's spec: its id, the kinds it serves, its service's shared
    `ExternalHttp` handler and the key it needs, read off the spec's `requires_key`. A subclass adds `page_size` and
    its capabilities."""

    page_size: int | None = None

    def __init__(self, spec: ProviderSpec, services: Mapping[str, ExternalHttp]) -> None:
        self.id = spec.id
        self.media_types = spec.kinds
        self._spec = spec
        self._service = http_handler(services, spec)

    def _key(self, cfg: Config | None) -> str:
        return key_value(cfg, self._spec)
