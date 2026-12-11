"""The identity fields a job claim can carry and where each lands on the Job."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Any

from pydantic import BaseModel

from arm_common import Job

# claim field -> Job target. A bare name is a Job column; a dotted path starts at a Job attribute and walks into
# its dict. The claim field name is also the key of `Job.identity_provenance`.
IDENTITY_JOB_FIELDS: Mapping[str, str] = MappingProxyType(
    {
        "title": "title",
        "year": "year",
        "end_year": "metadata_json.identity.facts.end_year",
        "media_type": "media_type",
        "external_ids": "metadata_json.identity.external_ids",
        "poster_url": "poster_url",
        "season": "season",
        "disc_number": "disc_number",
        "disc_total": "disc_total",
    }
)


def is_column(field: str) -> bool:
    """Whether `field` lands on a Job column rather than inside `metadata_json`."""
    return "." not in IDENTITY_JOB_FIELDS[field]


def current_value(job: Job, field: str) -> Any:
    """What the job holds today for the claim field `field` (None when absent)."""
    head, *path = IDENTITY_JOB_FIELDS[field].split(".")
    value: Any = getattr(job, head)
    for key in path:
        if not isinstance(value, dict):
            return None
        value = value.get(key)
    return value


def comparable(value: Any) -> Any:
    """`value` in a form that compares equal whether it is a model, a stored dict or a scalar; blank entries of
    an id set do not count."""
    if isinstance(value, BaseModel):
        value = value.model_dump(mode="json", exclude_none=True)
    if isinstance(value, dict):
        return {k: v for k, v in value.items() if v is not None}
    return value


def set_value(job: Job, field: str, value: Any) -> None:
    """Write `value` to the target of the claim field `field`. Inside `metadata_json` a model is stored as its
    JSON dict, None removes the key, and the dicts along the path are copied (never mutated in place)."""
    head, *path = IDENTITY_JOB_FIELDS[field].split(".")
    if not path:
        setattr(job, head, value)
        return
    setattr(job, head, _with_path(getattr(job, head), path, comparable(value)))


def _with_path(container: Any, path: list[str], value: Any) -> dict[str, Any]:
    out = dict(container) if isinstance(container, dict) else {}
    key, *rest = path
    if rest:
        out[key] = _with_path(out.get(key), rest, value)
    elif value is None:
        out.pop(key, None)
    else:
        out[key] = value
    return out
