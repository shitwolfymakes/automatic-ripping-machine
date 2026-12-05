"""The ids and identity a provider hit contributes to a job's metadata."""

from datetime import datetime
from typing import Any

from arm_backend.metadata.base import MetadataResult
from arm_common.schemas import JobIdentity


def metadata_with_identity(
    metadata_json: dict[str, Any] | None,
    result: MetadataResult,
    *,
    identified_at: datetime,
) -> dict[str, Any]:
    """Fold a provider hit into the job's metadata bag.

    The raw payload is filed under `provider_raw[<provider>]`, the
    conclusions land in the typed `identity` section, and a music hit's
    typed `music` section is copied across. Nothing from a provider
    reaches the top level, so re-identifying with a different provider can
    no longer leave contradictory keys behind.
    """
    payload = result.payload or {}
    provider = result.provider or "unknown"
    identity = JobIdentity(
        provider=provider,
        external_ids=result.external_ids,
        overview=result.overview,
        identified_at=identified_at,
    )
    md = dict(metadata_json or {})
    md["identity"] = identity.model_dump(mode="json", exclude_none=True)
    md["provider_raw"] = {**(md.get("provider_raw") or {}), provider: payload}
    if result.music is not None:
        md["music"] = result.music.model_dump(mode="json", exclude_none=True)
    return md
