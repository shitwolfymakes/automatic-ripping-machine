"""Applying, holding and re-applying a confident identify hit.

`apply_identity_result` is the one place a `MetadataResult` becomes the
job's identity (title, year, kind, poster, the typed `identity` section,
the music disc number). Identify calls it when the kind's auto-apply switch
is on; `POST /jobs/{id}/identity/accept` calls it when the operator confirms
a hit identify held (`suggest_identity`).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from arm_backend.metadata.base import MetadataResult
from arm_backend.metadata.identity_payload import metadata_with_identity
from arm_common import Job
from arm_common.enums import MediaType
from arm_common.schemas.job_metadata import IdentifyMatch, IdentitySuggestion, SuggestionCandidate, with_flags


def apply_identity_result(job: Job, result: MetadataResult, *, now: datetime) -> None:
    """Make `result` the job's identity."""
    job.title = result.title
    job.year = result.year
    # Keep the identified kind — it is the routing input.
    # result.kind is a subset of MediaType's values by construction.
    job.media_type = MediaType(result.kind)
    job.poster_url = result.poster_url
    # Identity + provider_raw, never a top-level payload merge.
    job.metadata_json = metadata_with_identity(job.metadata_json, result, identified_at=now)
    # A MusicBrainz medium position is this disc's number; the {disc}
    # naming token reads the column.
    if result.kind == "music" and job.disc_number is None and result.disc_number is not None:
        job.disc_number = result.disc_number


def suggest_identity(
    metadata_json: dict[str, Any] | None,
    result: MetadataResult,
    *,
    now: datetime,
    reason: Literal["auto_apply_off", "ambiguous_toc"],
    score: float | None = None,
) -> dict[str, Any]:
    """Store `result` for the operator to confirm instead of applying it.

    The job stays unidentified (flag set) and nothing from the hit reaches the
    `identity` section. A rip started without confirming parks after the rip
    like any placeholder, except on an audio CD, which is applied at once (see
    `waits_for_identity_after_rip`). The caller may still take the hit's kind into
    `job.media_type` — that is the routing key, not an identity claim (see the
    identify route's auto-apply-off branch)."""
    suggestion = IdentitySuggestion(
        reason=reason,
        score=score,
        provider=result.provider or "unknown",
        title=result.title,
        year=result.year,
        kind=result.kind,
        poster_url=result.poster_url,
        external_ids=result.external_ids,
        overview=result.overview,
        music=result.music,
        disc_number=result.disc_number,
        payload=dict(result.raw),
        toc_candidates=result.toc_candidates,
        suggested_at=now,
    )
    md = with_flags(metadata_json, unidentified=True)
    md["identity_suggestion"] = suggestion.model_dump(mode="json", exclude_none=True)
    return md


def shortlist_rows(match: IdentifyMatch) -> list[SuggestionCandidate]:
    """The rows to offer: `match.candidates[:match.shortlist]`, none with a provider record."""
    return [
        SuggestionCandidate(
            title=c.title,
            year=c.year,
            kind=c.kind,
            runtime=c.runtime,
            providers=c.providers,
            provider=c.provider,
            ids=c.ids,
            score=c.score,
        )
        for c in match.candidates[: match.shortlist]
    ]


def suggest_shortlist(metadata_json: dict[str, Any] | None, match: IdentifyMatch, *, now: datetime) -> dict[str, Any]:
    """Store the shortlist's rows for the operator to pick from. The top-level fields repeat the first row; none of
    them carries a provider record, so an accept asks the provider again."""
    rows = shortlist_rows(match)
    top = rows[0]
    suggestion = IdentitySuggestion(
        reason="close",
        score=top.score,
        provider=top.provider or "unknown",
        title=top.title,
        year=top.year,
        kind=top.kind,
        alternatives=rows,
        suggested_at=now,
    )
    md = with_flags(metadata_json, unidentified=True)
    md["identity_suggestion"] = suggestion.model_dump(mode="json", exclude_none=True)
    return md


def suggestion_to_result(suggestion: IdentitySuggestion) -> MetadataResult:
    """The held hit as identify saw it, for `apply_identity_result`."""
    return MetadataResult(
        title=suggestion.title,
        year=suggestion.year,
        kind=suggestion.kind,
        raw=dict(suggestion.payload),
        provider=suggestion.provider,
        external_ids=suggestion.external_ids,
        poster_url=suggestion.poster_url,
        overview=suggestion.overview,
        music=suggestion.music,
        disc_number=suggestion.disc_number,
        toc_candidates=suggestion.toc_candidates,
    )
