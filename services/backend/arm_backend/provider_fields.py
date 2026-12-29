"""The settings fields that list metadata providers, with their choices filled from the provider registry.

arm_common's `CONFIG_FIELD_META` declares these fields without values (`PROVIDER_CHOICES`); the registry owns the
provider ids, labels and API keys. Everything that validates a setting or serves the settings schema reads the
fields through `config_field_meta()`, so a registered provider is offered and accepted with no other change.
"""

from __future__ import annotations

from arm_common.config_metadata import CONFIG_FIELD_META, ConfigFieldMeta

from arm_backend.identify.settings import provider_choices
from arm_backend.metadata.providers.registry import label, spec


def _requires(choices: tuple[str, ...]) -> dict[str, str] | None:
    """Each keyed choice's API key setting, as the path `provider_settings.<provider id>.<field>`."""
    keys = {
        c: f"provider_settings.{c}.{found.requires_key}"
        for c in choices
        if (found := spec(c)) is not None and found.requires_key
    }
    return keys or None


def with_provider_choices(meta: ConfigFieldMeta) -> ConfigFieldMeta:
    """`meta` with its provider choices, their labels and the API keys they need; any other field unchanged."""
    choices = provider_choices(meta.key)
    if choices is None:
        return meta
    return meta.model_copy(
        update={
            "enum_values": list(choices),
            "enum_labels": {c: label(c) for c in choices},
            "enum_requires": _requires(choices),
        }
    )


def config_field_meta() -> tuple[ConfigFieldMeta, ...]:
    """Every settings field, the provider-listing ones with the registered providers as their choices."""
    return tuple(with_provider_choices(meta) for meta in CONFIG_FIELD_META)
