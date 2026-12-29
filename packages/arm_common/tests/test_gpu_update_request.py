"""The GPU PATCH body: the enable switch and the per-device task limit, each optional, never both absent."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from arm_common.schemas import GpuUpdateRequest


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ({"enabled": False}, (False, None)),
        ({"max_concurrent_tasks": 3}, (None, 3)),
        ({"enabled": True, "max_concurrent_tasks": 1}, (True, 1)),
    ],
)
def test_accepts_either_field_or_both(body: dict[str, object], expected: tuple[bool | None, int | None]) -> None:
    req = GpuUpdateRequest.model_validate(body)
    assert (req.enabled, req.max_concurrent_tasks) == expected


@pytest.mark.parametrize("body", [{}, {"enabled": None}, {"enabled": None, "max_concurrent_tasks": None}])
def test_refuses_a_body_with_neither_field(body: dict[str, object]) -> None:
    with pytest.raises(ValidationError, match="enabled or max_concurrent_tasks"):
        GpuUpdateRequest.model_validate(body)


@pytest.mark.parametrize("limit", [0, -1])
def test_refuses_a_limit_below_one(limit: int) -> None:
    with pytest.raises(ValidationError):
        GpuUpdateRequest.model_validate({"max_concurrent_tasks": limit})


def test_refuses_unknown_fields() -> None:
    with pytest.raises(ValidationError):
        GpuUpdateRequest.model_validate({"enabled": True, "vendor": "nvenc"})
