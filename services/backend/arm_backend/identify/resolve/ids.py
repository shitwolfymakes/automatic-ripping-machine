"""Show-id resolution across episode-list providers.

Reads the show ids already known for a job (`metadata_json.identity.external_ids`) and asks each episode-list
provider whose own id key is still empty to resolve it. Newly found ids are kept as an identity claim
(`merge_new_ids`), so a later run does not re-query providers that already succeeded.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from datetime import datetime

from pydantic import TypeAdapter, ValidationError

from arm_common import Config, Job
from arm_common.schemas import ExternalIds
from arm_common.schemas.identity import JobClaim, SourceClaims

from arm_backend.identify.resolve.claims import claims_of, put_source
from arm_backend.identify.resolve.precedence import ID_FILL_SOURCE
from arm_backend.identity.episodes.source import EpisodeSource
from arm_backend.metadata.providers.registry import (
    ProviderSpec,
    kind_scoped_keys,
    movie_scoped_keys,
    names_a_show,
    spec,
    usable,
)
from arm_backend.external_http import LookupError, LookupMiss

logger = logging.getLogger(__name__)

_IDS: TypeAdapter[ExternalIds] = TypeAdapter(ExternalIds)
# The identity field the ids are claimed and settled under.
_IDS_FIELD = "external_ids"


def same_work(settled: Mapping[str, str], ids: Mapping[str, str]) -> bool:
    """Whether `ids` name the work `settled` names: they share an id (a kind tag is no id), and every key they share
    is equal, kind tags included (a provider that numbers kinds separately can give a film and a show one number).
    Ids that share none, or contradict one, are another work's."""
    tags = {tag for _, tag in kind_scoped_keys()}
    shared = settled.keys() & ids.keys()
    return bool(shared - tags) and all(settled[key] == ids[key] for key in shared)


def current_ids(job: Job) -> ExternalIds:
    """The show ids already known for a job, from `metadata_json.identity.external_ids`. Empty when the identity
    section is absent, not a dict, or its `external_ids` fail to validate."""
    identity = (job.metadata_json or {}).get("identity")
    if not isinstance(identity, dict):
        return {}
    raw = identity.get("external_ids")
    if not isinstance(raw, dict):
        return {}
    try:
        return _IDS.validate_python(raw)
    except ValidationError as e:
        logger.warning("external_ids invalid job_id=%s; treating as empty: %s", job.id, e)
        return {}


def show_known(job: Job) -> bool:
    """A TV show is known for the job: its ids name one (`names_a_show`), or some placement source looked up a show
    id. False means the Match Episodes tab asks for the series first."""
    if names_a_show(current_ids(job)):
        return True
    return any(source.inputs.get("show_id") for source in claims_of(job).sources.values())


def scrub_movie_ids(stored: ExternalIds) -> ExternalIds:
    """The ids episode sources may look a show up by: `stored` without the kind-scoped ids that name a movie."""
    # A provider that numbers movies and shows separately: its movie id is not
    # a show id, so episode sources look the show up by the other ids instead.
    keys = movie_scoped_keys(stored)
    return {key: value for key, value in stored.items() if key not in keys}


async def _ask_provider(
    provider_id: str, lister: EpisodeSource, ids: ExternalIds, job: Job, *, raise_errors: bool
) -> str | None:
    """The provider's show id for `ids`, or None when it has none or fails;
    a `LookupError` other than a miss is re-raised when `raise_errors` is set."""
    try:
        return await lister.resolve_show_id(ids)
    except LookupError as e:
        if raise_errors and not isinstance(e, LookupMiss):
            raise
        logger.warning("resolve_show_id failed source=%s job_id=%s: %s", provider_id, job.id, e)
        return None


def _provider_update(provider: ProviderSpec, id_key: str, show_id: str) -> dict[str, str]:
    """The ids to record for a provider's resolved show id; a kind-scoped id is tagged as a TV id."""
    update: dict[str, str] = {id_key: show_id}
    if provider.id_kind_key is not None:
        update[provider.id_kind_key] = "tv"
    return update


def usable_listers(
    providers: Mapping[str, EpisodeSource], cfg: Config, *, only: str | None = None
) -> dict[str, EpisodeSource]:
    """The usable providers a show-id lookup asks, by provider id: `only` when one is named, else every one."""
    return {pid: p for pid, p in providers.items() if (only is None or pid == only) and usable(pid, cfg)}


async def resolve_show_ids(
    job: Job, providers: Mapping[str, EpisodeSource], *, raise_errors: bool = False
) -> ExternalIds:
    """The job's show ids with each provider's own show id resolved. Writes nothing; `merge_new_ids` keeps them.

    `providers` maps provider ids to their listers, tried in the given order. Each is asked at most once, and only
    when its spec's `id_key` is still empty in the ids known so far; ids resolved by an earlier provider are visible
    to later ones. A provider raising `LookupError` or `LookupMiss` is logged and its key stays empty (a
    `LookupError` other than a miss is re-raised under `raise_errors`); a provider returning `None` likewise leaves
    its key empty. A kind-scoped id naming a movie is no show id: providers never see it, and a resolved show id
    replaces it.
    """
    ids = scrub_movie_ids(current_ids(job))
    for provider_id, lister in providers.items():
        provider = spec(provider_id)
        if provider is None or provider.id_key is None or ids.get(provider.id_key):
            continue
        show_id = await _ask_provider(provider_id, lister, ids, job, raise_errors=raise_errors)
        if show_id is not None:
            ids = {**ids, **_provider_update(provider, provider.id_key, show_id)}
    return ids


def _movie_ids_replaced_by_show(existing: ExternalIds, found: ExternalIds) -> frozenset[str]:
    """The kind-scoped id keys (with their kind tags) where `existing` holds a movie's id and `found` a show's."""
    return frozenset(
        key
        for id_key, tag in kind_scoped_keys()
        if existing.get(tag) == "movie" and found.get(tag) == "tv" and id_key in found
        for key in (id_key, tag)
    )


def _unclaimed(job: Job, ids: ExternalIds) -> ExternalIds:
    """`ids` when no claim settles the job's ids (they are the filed record's); the first claim of the ids carries
    them, or settling it would drop them. Empty when a claim settles them."""
    return {} if _IDS_FIELD in (job.identity_provenance or {}) else ids


def _ids_of(source: SourceClaims | None) -> ExternalIds:
    return (source.job.external_ids or {}) if source is not None else {}


def merge_new_ids(target_job: Job, found: ExternalIds, *, now: datetime) -> bool:
    """Claim every id in `found` that `target_job` doesn't already have, as the id fill's claim (`ID_FILL_SOURCE`):
    the keys the lookup added and the settled ids it went by (its anchors), on top of those an earlier match claimed
    (and the job's ids while no claim settles them). Never overwrites an id the job already
    has, with one exception: a kind-scoped id tagged as a movie's (not a show id) is claimed again with a `found` one
    tagged TV. Returns whether anything new was claimed; the caller settles the job, which settles the ids per key.

    `found` is typically what `resolve_show_ids` returned for a detached compute-phase snapshot of the job (see the
    episode-match route). This folds just the new ids into the fresh, just-re-selected job the apply phase writes
    to, never over an id a concurrent edit may have set in the meantime."""
    existing = current_ids(target_job)
    replaced = _movie_ids_replaced_by_show(existing, found)
    new_values = {key: value for key, value in found.items() if key not in existing or key in replaced}
    if not new_values:
        return False
    earlier = claims_of(target_job).sources.get(ID_FILL_SOURCE)
    # The settled ids the lookup went by anchor the claim to the work they name (see the resolver's per-key settle).
    anchors = {key: value for key, value in found.items() if existing.get(key) == value}
    added = {**_unclaimed(target_job, existing), **_ids_of(earlier), **anchors, **new_values}
    put_source(target_job, ID_FILL_SOURCE, SourceClaims(run_at=now, status="ok", job=JobClaim(external_ids=added)))
    return True
