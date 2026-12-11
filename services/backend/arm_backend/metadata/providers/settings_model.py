"""Typed provider settings: how a provider package declares its settings, and how every reader gets them.

A provider package defines a Pydantic model of its settings in `<package>/settings.py`, built from `setting()` and
`env_setting()` fields (an API key is a `SecretStr | None` field), and names it as its spec's `settings_model`. The
values live in `Config.provider_settings` under the provider's id. `settings_for` answers them as that model, with
each env-overridable field read from its environment variable; `write_settings` stores new values. Nothing reads or
writes the stored JSON any other way.
"""

from __future__ import annotations

import os
from datetime import datetime
from typing import Any, TypeVar, get_args

from arm_common import Config
from arm_common.schemas import ProviderSettingField, ProviderSettingType
from pydantic import BaseModel, Field, SecretStr
from pydantic.fields import FieldInfo
from pydantic.json_schema import JsonDict

from arm_backend.metadata.providers.registry import ProviderSpec, specs

SettingsT = TypeVar("SettingsT", bound=BaseModel)


def setting(
    default: Any,
    *,
    label: str,
    help: str | None = None,
    signup_url: str | None = None,
    doc_url: str | None = None,
    read_only: bool = False,
    url: bool = False,
    disc_kinds: tuple[str, ...] | None = None,
    **constraints: Any,
) -> Any:
    """A settings field the operator's config stores. `doc_url` is its documentation: an https URL, or a page of
    the ARM docs site with an optional `#section`. `read_only` marks state the provider writes itself (a config
    PATCH ignores it); `url` a value entered as a URL; `disc_kinds` the switch that turns a disc database on, with
    the disc kinds it reads."""
    extra: JsonDict = {
        "read_only": read_only,
        "signup_url": signup_url,
        "doc_url": doc_url,
        "url": url,
        "disc_kinds": list(disc_kinds) if disc_kinds else None,
    }
    return Field(default, title=label, description=help, json_schema_extra=extra, **constraints)


def env_setting(
    env: str, default: str, *, label: str, secret: bool = True, url: bool = True, env_group: str = "Providers"
) -> Any:
    """A field whose value is the environment variable `env` (its name matched without regard to case), else
    `default`. It is deployment configuration, not an operator setting: never stored, never in the config view or
    the provider list; the environment report lists it under `env_group`, its value masked unless `secret=False`
    says it holds nothing secret."""
    extra: JsonDict = {"read_only": True, "env": env, "env_group": env_group, "url": url, "secret": secret}
    return Field(default, title=label, json_schema_extra=extra)


def _extra(field: FieldInfo) -> dict[str, Any]:
    return field.json_schema_extra if isinstance(field.json_schema_extra, dict) else {}


def is_secret(field: FieldInfo) -> bool:
    """A `SecretStr` field, or an env field not declared `secret=False`."""
    secret_type = field.annotation is SecretStr or SecretStr in get_args(field.annotation)
    return secret_type or bool(_extra(field).get("secret"))


def is_read_only(field: FieldInfo) -> bool:
    return bool(_extra(field).get("read_only"))


def env_group(field: FieldInfo) -> str:
    return str(_extra(field).get("env_group"))


def is_url(field: FieldInfo) -> bool:
    return bool(_extra(field).get("url"))


def env_name(field: FieldInfo) -> str | None:
    name = _extra(field).get("env")
    return name if isinstance(name, str) else None


def _env_field_names(model: type[BaseModel]) -> frozenset[str]:
    return frozenset(name for name, field in model.model_fields.items() if env_name(field))


def stored_fields(model: type[BaseModel]) -> dict[str, FieldInfo]:
    """The fields of `model` the config stores: every one but the env-overridable ones."""
    return {name: field for name, field in model.model_fields.items() if env_name(field) is None}


def env_value(env: str) -> str | None:
    """The environment variable `env`, its name matched without regard to case (as pydantic-settings reads the
    backend's own settings); None when it is not set."""
    if env in os.environ:
        return os.environ[env]
    wanted = env.upper()
    return next((value for key, value in os.environ.items() if key.upper() == wanted), None)


def _spec_of(model: type[BaseModel]) -> ProviderSpec:
    found = next((s for s in specs() if s.settings_model is model), None)
    if found is None:
        raise LookupError(f"{model.__name__} is no registered provider's settings model")
    return found


def _stored(cfg: Config | None) -> dict[str, Any]:
    return dict(cfg.provider_settings or {}) if cfg is not None else {}


def _stored_values(cfg: Config | None, provider_id: str, model: type[BaseModel]) -> dict[str, Any]:
    env_fields = _env_field_names(model)
    return {k: v for k, v in (_stored(cfg).get(provider_id) or {}).items() if k not in env_fields}


def _env_values(model: type[BaseModel]) -> dict[str, str]:
    return {
        name: value
        for name, field in model.model_fields.items()
        if (env := env_name(field)) is not None and (value := env_value(env)) is not None
    }


def settings_for(cfg: Config | None, model: type[SettingsT]) -> SettingsT:
    """The settings `cfg` holds for the provider whose settings model is `model` (its defaults for no config),
    with each env-overridable field from its environment variable."""
    stored = _stored_values(cfg, _spec_of(model).id, model)
    return model.model_validate({**stored, **_env_values(model)})


def _storable(settings: BaseModel) -> dict[str, Any]:
    """`settings` as stored: secrets in the clear, no env-overridable field, no unset value."""
    model = type(settings)
    dumped = settings.model_dump(mode="json", exclude=set(_env_field_names(model)), exclude_none=True)
    for name in dumped:
        value = getattr(settings, name)
        if isinstance(value, SecretStr):
            dumped[name] = value.get_secret_value()
    return dumped


def write_settings(cfg: Config, model: type[SettingsT], **values: Any) -> SettingsT:
    """Store `values` over the settings `cfg` holds for `model`'s provider, checked against `model`, and answer
    the stored settings."""
    provider_id = _spec_of(model).id
    updated = model.model_validate({**_stored_values(cfg, provider_id, model), **values})
    cfg.provider_settings = {**_stored(cfg), provider_id: _storable(updated)}
    return updated


def key_value(cfg: Config | None, provider: ProviderSpec) -> str:
    """The API key `cfg` holds for `provider`; "" for a keyless provider or an unset key."""
    if provider.requires_key is None or provider.settings_model is None:
        return ""
    secret = getattr(settings_for(cfg, provider.settings_model), provider.requires_key)
    return secret.get_secret_value().strip() if isinstance(secret, SecretStr) else ""


_PLAIN_TYPES: tuple[tuple[type, ProviderSettingType], ...] = ((bool, "bool"), (int, "int"), (datetime, "datetime"))


def field_type(field: FieldInfo) -> ProviderSettingType:
    """How a settings field is entered and shown."""
    if is_secret(field):
        return "secret"
    if is_url(field):
        return "url"
    types = (field.annotation, *get_args(field.annotation))
    return next((name for kind, name in _PLAIN_TYPES if kind in types), "string")


def settings_fields(model: type[BaseModel] | None) -> list[ProviderSettingField]:
    """The stored fields of a provider's settings model, in declaration order, as the provider list states them."""
    if model is None:
        return []
    return [
        ProviderSettingField(
            name=name,
            type=field_type(field),
            label=field.title or name,
            read_only=is_read_only(field),
            help=field.description,
            signup_url=_extra(field).get("signup_url"),
            doc_url=_extra(field).get("doc_url"),
            disc_kinds=_extra(field).get("disc_kinds"),
        )
        for name, field in stored_fields(model).items()
    ]
