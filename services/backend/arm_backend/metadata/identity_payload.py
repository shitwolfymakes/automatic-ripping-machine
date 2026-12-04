"""The ids and identity a provider hit contributes to a job's metadata."""

from datetime import datetime
from typing import Any

from arm_backend.metadata.base import MetadataResult, first_str
from arm_common.schemas import JobIdentity, MusicMeta


def metadata_with_identity(
    metadata_json: dict[str, Any] | None,
    result: MetadataResult,
    *,
    identified_at: datetime,
) -> dict[str, Any]:
    """Fold a provider hit into the job's metadata bag.

    The raw payload is
    filed under `provider_raw[<provider>]`, the conclusions land in the
    typed `identity` section, and a music hit fills `music`. Nothing from a
    provider reaches the top level, so re-identifying with a different
    provider can no longer leave contradictory keys behind.
    """
    payload = result.payload or {}
    provider = result.provider or "unknown"
    identity = JobIdentity(
        provider=provider,
        external_ids=result.external_ids,
        overview=first_str(payload.get("overview"), payload.get("Plot")),
        identified_at=identified_at,
    )
    md = dict(metadata_json or {})
    md["identity"] = identity.model_dump(mode="json", exclude_none=True)
    md["provider_raw"] = {**(md.get("provider_raw") or {}), provider: payload}
    if result.kind == "music":
        music = MusicMeta(
            artist=first_str(payload.get("artist")),
            album=first_str(payload.get("album")),
            tracks=payload.get("tracks") or [],
        )
        md["music"] = music.model_dump(mode="json", exclude_none=True)
    return md
