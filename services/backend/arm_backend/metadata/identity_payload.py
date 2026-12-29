"""The ids and identity a provider hit contributes to a job's metadata."""

from datetime import datetime
from typing import Any

from arm_backend.metadata.base import ProviderRecord, music_extension, video_extension
from arm_common.schemas import IdentityFacts, JobIdentity


def _facts_snapshot(result: ProviderRecord) -> IdentityFacts | None:
    """The facts of a film or show hit as the job stores them: with the record's overview; None without facts."""
    video = video_extension(result)
    if video is None or video.facts is None:
        return None
    return video.facts.model_copy(update={"overview": result.overview})


def metadata_with_identity(
    metadata_json: dict[str, Any] | None,
    result: ProviderRecord,
    *,
    identified_at: datetime,
) -> dict[str, Any]:
    """Fold a provider hit into the job's metadata bag.

    The raw payload is filed under `provider_raw[<provider>]`, the
    conclusions (ids, overview, a snapshot of the hit's facts) land in the
    typed `identity` section, and a music hit's typed `music` section is
    copied across. Nothing from a provider
    reaches the top level, so re-identifying with a different provider can
    no longer leave contradictory keys behind.
    """
    provider = result.ref.provider or "unknown"
    facts = _facts_snapshot(result)
    identity = JobIdentity(
        provider=provider,
        external_ids=result.ids,
        overview=result.overview,
        identified_at=identified_at,
        facts=facts,
        facts_fetched_at=identified_at if facts is not None else None,
    )
    md = dict(metadata_json or {})
    md["identity"] = identity.model_dump(mode="json", exclude_none=True)
    md["provider_raw"] = {**(md.get("provider_raw") or {}), provider: result.ref.raw}
    music = music_extension(result)
    if music is not None and music.music is not None:
        md["music"] = music.music.model_dump(mode="json", exclude_none=True)
    return md
