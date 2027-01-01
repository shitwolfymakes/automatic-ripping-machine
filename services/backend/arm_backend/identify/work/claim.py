"""The `work:<strategy>` claim set a work verdict's top candidate is stored as."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from arm_common.enums import MediaType
from arm_common.schemas.identity import JobClaim, SourceClaims

from arm_backend.identify.resolve.precedence import WORK_PREFIX
from arm_backend.identify.work.model import WorkCandidate
from arm_backend.metadata.providers.id_keys import well_formed
from arm_backend.metadata.providers.registry import kind_scoped_keys


def work_source_id(strategy: str) -> str:
    return f"{WORK_PREFIX}{strategy}"


def _claimed(value: Any) -> bool:
    """A field the candidate has an opinion on: a value, or an id set with at least one id (a kind tag alone is
    no id)."""
    if isinstance(value, dict):
        return bool(value.keys() - {tag for _, tag in kind_scoped_keys()})
    return value is not None


def work_claims(candidate: WorkCandidate, *, suggestion: bool, now: datetime) -> SourceClaims:
    """The job fields `candidate` claims (title, year, end year, media type, ids, poster); a field it does not know
    is left out, so a lower source's value stands. `suggestion` marks a candidate held for the operator."""
    fields: dict[str, Any] = {
        "title": candidate.title,
        "year": candidate.year,
        "end_year": candidate.end_year,
        "media_type": MediaType(candidate.kind),
        "external_ids": well_formed(candidate.ids)[0],
        "poster_url": candidate.result.poster_url,
    }
    job = JobClaim.model_validate({name: value for name, value in fields.items() if _claimed(value)})
    return SourceClaims(run_at=now, status="ok", suggestion=suggestion, job=job)
