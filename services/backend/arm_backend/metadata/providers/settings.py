"""The provider settings the config API serves and takes, and the environment variables they read, composed from
the registered providers.

`ProviderSettings` has one field per registered provider whose settings model has stored fields, typed as those
fields with every secret masked; `ProviderSettingsUpdate` has the same fields with only what a PATCH may change. The
env-overridable fields (API base URLs, folders) are deployment configuration: they appear in neither, only in the
environment report (`env_settings`).
A provider's settings are its own package's model (`arm_backend.metadata.providers.<id>.settings`), so a new
provider's settings reach the config API and its OpenAPI types with no change here.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from copy import copy
from typing import Any

from arm_common import Config
from arm_common.secrets import HIDDEN_SECRET
from pydantic import BaseModel, SecretStr, ValidationError, ValidatorFunctionWrapHandler, create_model, field_validator
from pydantic.fields import FieldInfo
from pydantic_core import PydanticCustomError

import arm_backend.metadata.providers  # noqa: F401 - registers every provider package before composing
from arm_backend.env_var import EnvVar
from arm_backend.metadata.providers.registry import ProviderSpec, spec, specs
from arm_backend.metadata.providers.settings_model import (
    env_group,
    env_name,
    env_value,
    is_read_only,
    is_secret,
    is_url,
    settings_for,
    stored_fields,
    write_settings,
)


def _with_settings() -> tuple[ProviderSpec, ...]:
    """The providers whose settings the config stores (a provider with only env-overridable fields has none)."""
    return tuple(s for s in specs() if s.settings_model is not None and stored_fields(s.settings_model))


def _plain(field: FieldInfo, default: Any) -> FieldInfo:
    """`field` with `default` and without the settings-field markers (they are no part of the wire type)."""
    out = copy(field)
    out.default = default
    out.json_schema_extra = None
    return out


def _view_field(field: FieldInfo) -> tuple[Any, FieldInfo]:
    annotation = str | None if is_secret(field) else field.annotation
    return annotation, _plain(field, ...)


def _update_field(field: FieldInfo) -> tuple[Any, FieldInfo]:
    annotation = str | None if is_secret(field) else field.annotation
    return annotation, _plain(field, None)


def view_model(model: type[BaseModel]) -> type[BaseModel]:
    """`model` as the config view states it: its stored fields, each secret a masked string."""
    fields = {name: _view_field(field) for name, field in stored_fields(model).items()}
    view: type[BaseModel] = create_model(model.__name__, **fields)  # type: ignore[call-overload]
    return view


def _named_errors(path: str) -> Callable[[Any, Any, ValidatorFunctionWrapHandler], Any]:
    """A wrap validator that names the setting (`<provider id>.<field>`) in the error a bad value raises."""

    def check(cls: Any, value: Any, handler: ValidatorFunctionWrapHandler) -> Any:
        try:
            return handler(value)
        except ValidationError as err:
            reason = err.errors()[0]["msg"]
            raise PydanticCustomError("provider_setting", "{path}: {reason}", {"path": path, "reason": reason}) from err

    return check


def update_model(model: type[BaseModel], provider_id: str) -> type[BaseModel]:
    """`model` as a config PATCH takes it: the stored fields that are not read-only, each optional; a bad value's
    error names the setting."""
    editable = {name: field for name, field in stored_fields(model).items() if not is_read_only(field)}
    validators = {
        f"_check_{name}": field_validator(name, mode="wrap")(_named_errors(f"{provider_id}.{name}"))
        for name in editable
    }
    fields = {name: _update_field(field) for name, field in editable.items()}
    update: type[BaseModel] = create_model(  # type: ignore[call-overload]
        f"{model.__name__}Update", __validators__=validators, **fields
    )
    return update


def _compose(
    name: str, field_type: Callable[[ProviderSpec], Any], default: Any, providers: tuple[ProviderSpec, ...]
) -> type[BaseModel]:
    fields = {s.id: (field_type(s), default) for s in providers}
    composed: type[BaseModel] = create_model(name, **fields)  # type: ignore[call-overload]
    return composed


def _editable(provider: ProviderSpec) -> bool:
    model = provider.settings_model
    return model is not None and any(not is_read_only(f) for f in stored_fields(model).values())


def _model(provider: ProviderSpec) -> type[BaseModel]:
    assert provider.settings_model is not None  # _with_settings keeps only providers with one
    return provider.settings_model


ProviderSettings = _compose("ProviderSettings", lambda s: view_model(_model(s)), ..., _with_settings())
# Only the providers that have a field a PATCH may change.
ProviderSettingsUpdate = _compose(
    "ProviderSettingsUpdate",
    lambda s: update_model(_model(s), s.id) | None,
    None,
    tuple(filter(_editable, _with_settings())),
)


def _masked(settings: BaseModel) -> dict[str, Any]:
    """The stored fields of `settings`, each set secret replaced by the mask; an unset one stays None."""
    out = settings.model_dump(include=set(stored_fields(type(settings))))
    for name, value in out.items():
        if isinstance(value, SecretStr):
            out[name] = HIDDEN_SECRET if value.get_secret_value() else None
    return out


def settings_view(cfg: Config) -> dict[str, Any]:
    """Every provider's settings in `cfg`, secrets masked, by provider id (the shape of `ProviderSettings`)."""
    return {s.id: _masked(settings_for(cfg, s.settings_model)) for s in _with_settings() if s.settings_model}


def _changes(model: type[BaseModel], sent: BaseModel) -> dict[str, Any]:
    """The values a PATCH sent: a masked secret keeps the stored one, and an empty one clears it."""
    changes: dict[str, Any] = {}
    for name, value in sent.model_dump(exclude_unset=True).items():
        if is_secret(model.model_fields[name]) and value == HIDDEN_SECRET:
            continue
        changes[name] = None if value == "" and is_secret(model.model_fields[name]) else value
    return changes


def pending_setting(cfg: Config, sent: Mapping[str, Any] | None, path: str) -> Any:
    """The value of the setting at `path` (`provider_settings.<provider id>.<field>`) once a PATCH that sent
    `sent` as its `provider_settings` is stored: the value sent, unless it is the mask, else the stored one (a
    secret in the clear)."""
    _, provider_id, name = path.split(".")
    sent_values = (sent or {}).get(provider_id) or {}
    if name in sent_values and sent_values[name] != HIDDEN_SECRET:
        return sent_values[name]
    provider = spec(provider_id)
    model = provider.settings_model if provider is not None else None
    value = getattr(settings_for(cfg, model), name, None) if model is not None else None
    return value.get_secret_value() if isinstance(value, SecretStr) else value


def apply_settings_update(cfg: Config, update: BaseModel | None) -> None:
    """Store the provider settings a config PATCH sent; a provider it leaves out keeps its settings."""
    if update is None:
        return
    for provider in _with_settings():
        sent = getattr(update, provider.id, None)
        if sent is not None and provider.settings_model is not None:
            write_settings(cfg, provider.settings_model, **_changes(provider.settings_model, sent))


def _env_fields() -> tuple[tuple[str, FieldInfo], ...]:
    """Every provider's env-overridable settings field with the variable it reads, in registration and declaration
    order."""
    return tuple(
        (env, field)
        for s in specs()
        if s.settings_model is not None
        for field in s.settings_model.model_fields.values()
        if (env := env_name(field)) is not None
    )


def env_settings() -> dict[str, EnvVar]:
    """How the environment report lists each provider env setting, by variable name."""
    return {env: EnvVar(env_group(field), secret=is_secret(field), url=is_url(field)) for env, field in _env_fields()}


def _env_setting_value(env: str, field: FieldInfo) -> tuple[str, str, bool]:
    value = env_value(env)
    return env, str(field.default) if value is None else value, value is not None


def env_setting_values() -> list[tuple[str, str, bool]]:
    """Each provider env setting's variable name, its value (the field default when unset) and whether the
    environment sets it."""
    return [_env_setting_value(env, field) for env, field in _env_fields()]
