"""Path-template validation for the routers: a template that fails validation answers HTTP 422."""

from collections.abc import Iterator
from contextlib import contextmanager

from fastapi import HTTPException, status

from arm_backend.path_template import TemplateValidationError, validate_template
from arm_common.enums import MediaType
from arm_common.schemas.naming import TemplateScope


@contextmanager
def template_errors_as_422() -> Iterator[None]:
    """Turn a `TemplateValidationError` raised inside into FastAPI's HTTPException(422), its message as the detail.

    Every router site that validates or expands a template answers the same way; this is the one place that says
    how.
    """
    try:
        yield
    except TemplateValidationError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc


def validate_template_or_http(
    template: str, media_type: MediaType, has_transcode_preset: bool, scope: TemplateScope = "main"
) -> str:
    """Validate a template; raise FastAPI HTTPException(422) on failure. Returns the synthetic expansion."""
    with template_errors_as_422():
        return validate_template(template, media_type, has_transcode_preset, scope)
