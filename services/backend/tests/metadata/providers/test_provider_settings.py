"""Typed provider settings: each package's settings model, the typed accessor every reader uses, and the composed
models the config API serves and takes."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from arm_common import Config
from arm_common.secrets import HIDDEN_SECRET
from pydantic import BaseModel, Field, SecretStr

from arm_backend.env_var import EnvVar
from arm_backend.external_http import ServicePolicy
from arm_backend.metadata.providers import registry
from arm_backend.metadata.providers import settings as composed
from arm_backend.metadata.providers.registry import ProviderSpec
from arm_backend.metadata.providers.settings_model import (
    env_setting,
    field_type,
    is_read_only,
    is_secret,
    key_value,
    setting,
    settings_fields,
    settings_for,
    write_settings,
)
from arm_backend.metadata.providers.thediscdb.settings import TheDiscDbSettings, thediscdb_enabled
from arm_backend.metadata.providers.tmdb.settings import TmdbSettings


class _Probe(BaseModel):
    token: SecretStr | None = setting(None, label="Token", signup_url="https://probe.test/signup")
    on: bool = setting(True, label="On", disc_kinds=("dvd",))
    count: int = setting(2, label="Count", help="How many.", ge=1)
    seen_at: datetime | None = setting(None, label="Seen", read_only=True)
    name: str = Field("x")
    mirror: str = setting("", label="Mirror", url=True, doc_url="guide/probe#Mirror")
    home: str = env_setting("ARM_PROBE_URL", "https://probe.test", label="Home", secret=False)
    # An env field not declared public is masked.
    password: str = env_setting("ARM_PROBE_PASSWORD", "", label="Password", url=False)


@pytest.fixture
def probe() -> Iterator[ProviderSpec]:
    spec = registry.register(ProviderSpec(id="probe", label="Probe", settings_model=_Probe, requires_key="token"))
    yield spec
    registry.unregister("probe")


def test_a_settings_field_states_how_it_is_entered() -> None:
    fields = _Probe.model_fields
    types = ["secret", "bool", "int", "datetime", "string", "url", "url", "secret"]
    assert [field_type(f) for f in fields.values()] == types
    assert is_secret(fields["token"]) and not is_secret(fields["name"])
    assert is_secret(fields["password"]) and not is_secret(fields["home"])
    assert [is_read_only(f) for f in fields.values()] == [False, False, False, True, False, False, True, True]


def test_the_provider_list_states_every_stored_field() -> None:
    by_name = {f.name: f for f in settings_fields(_Probe)}
    # The env-overridable field is deployment configuration, not listed.
    assert list(by_name) == ["token", "on", "count", "seen_at", "name", "mirror"]
    assert by_name["token"].signup_url == "https://probe.test/signup" and by_name["token"].type == "secret"
    assert (by_name["on"].disc_kinds, by_name["count"].help) == (["dvd"], "How many.")
    # A field declared without `setting` takes its name as its label and states nothing else.
    assert (by_name["name"].label, by_name["name"].read_only, by_name["name"].help) == ("name", False, None)
    assert (by_name["mirror"].type, by_name["mirror"].doc_url) == ("url", "guide/probe#Mirror")
    assert settings_fields(None) == []


def test_settings_come_from_the_config_with_env_fields_from_the_environment(
    probe: ProviderSpec, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert settings_for(None, _Probe) == _Probe()
    assert settings_for(Config(id=1, provider_settings=None), _Probe).count == 2  # type: ignore[arg-type]
    cfg = Config(id=1, provider_settings={"probe": {"count": 5, "home": "http://stored.lan"}, "other": {"x": 1}})
    assert (settings_for(cfg, _Probe).count, settings_for(cfg, _Probe).home) == (5, "https://probe.test")
    monkeypatch.setenv("arm_probe_url", "http://lower.lan")
    assert settings_for(cfg, _Probe).home == "http://lower.lan"  # the name is matched without regard to case
    monkeypatch.setenv("ARM_PROBE_URL", "http://mirror.lan")
    assert settings_for(cfg, _Probe).home == "http://mirror.lan"  # an exact name wins


def test_a_model_no_provider_registered_is_refused() -> None:
    with pytest.raises(LookupError, match="_Probe is no registered provider's settings model"):
        settings_for(None, _Probe)


def test_written_settings_keep_the_secret_in_the_clear_and_leave_env_fields_out(probe: ProviderSpec) -> None:
    cfg = Config(id=1, provider_settings={"other": {"x": 1}, "probe": {"count": 3}})
    seen = datetime(2026, 12, 1, tzinfo=UTC)
    written = write_settings(cfg, _Probe, token="s3cret", seen_at=seen)
    assert written.count == 3 and written.token is not None and written.token.get_secret_value() == "s3cret"
    assert cfg.provider_settings == {
        "other": {"x": 1},
        "probe": {
            "token": "s3cret",
            "on": True,
            "count": 3,
            "seen_at": "2026-12-01T00:00:00Z",
            "name": "x",
            "mirror": "",
        },
    }
    write_settings(cfg, _Probe, token=None)
    assert "token" not in cfg.provider_settings["probe"]
    with pytest.raises(ValueError, match="count"):
        write_settings(cfg, _Probe, count=0)


def test_a_key_is_read_from_its_providers_settings(probe: ProviderSpec) -> None:
    cfg = Config(id=1, provider_settings={"probe": {"token": "  k  "}, "tmdb": {"api_key": "t"}})
    assert key_value(cfg, probe) == "k"
    assert key_value(Config(id=1), probe) == ""
    assert key_value(cfg, registry.spec("tvmaze")) == ""  # type: ignore[arg-type]


def test_the_thediscdb_switch_is_off_without_a_config() -> None:
    assert thediscdb_enabled(None) is False
    assert thediscdb_enabled(Config(id=1)) is True
    assert thediscdb_enabled(Config(id=1, provider_settings={"thediscdb": {"enabled": False}})) is False


def test_a_spec_names_its_service_with_its_policy_and_its_key_field() -> None:
    with pytest.raises(ValueError, match="service and http_policy"):
        ProviderSpec(id="x", label="X", service="x")
    with pytest.raises(ValueError, match="service and http_policy"):
        ProviderSpec(id="x", label="X", http_policy=ServicePolicy(min_interval_s=0.0))
    with pytest.raises(ValueError, match="requires_key must name a field"):
        ProviderSpec(id="x", label="X", requires_key="api_key")
    with pytest.raises(ValueError, match="requires_key must name a field"):
        ProviderSpec(id="x", label="X", settings_model=_Probe, requires_key="nope")


def test_a_provider_without_a_service_has_no_http_handler() -> None:
    with pytest.raises(ValueError, match="thediscdb calls no HTTP service"):
        registry.http_handler({}, registry.spec("thediscdb"))  # type: ignore[arg-type]


# --- the composed models -------------------------------------------------------------------------------------------


def test_the_view_has_every_provider_with_settings_and_masks_secrets() -> None:
    # TVmaze and MusicBrainz have only env-overridable settings, so no stored settings to show.
    assert list(composed.ProviderSettings.model_fields) == ["tmdb", "omdb", "tvdb", "arm_server", "thediscdb"]
    view = composed.view_model(_Probe)
    assert view.__name__ == "_Probe" and list(view.model_fields) == [
        "token",
        "on",
        "count",
        "seen_at",
        "name",
        "mirror",
    ]
    assert view.model_fields["token"].annotation == str | None
    assert all(f.is_required() for f in view.model_fields.values())
    assert view.model_fields["count"].title == "Count" and view.model_fields["count"].json_schema_extra is None


def test_the_update_takes_only_what_a_patch_may_change() -> None:
    update = composed.update_model(_Probe, "probe")
    assert update.__name__ == "_ProbeUpdate"
    assert list(update.model_fields) == ["token", "on", "count", "name", "mirror"]
    assert not any(f.is_required() for f in update.model_fields.values())
    # A bad value's error names the setting.
    with pytest.raises(ValueError, match="probe.count: Input should be greater than or equal to 1"):
        update(count=0)
    with pytest.raises(ValueError, match="probe.on: Input should be a valid boolean"):
        update(on=None)
    assert update(count=3, on=False).model_dump(exclude_unset=True) == {"count": 3, "on": False}
    # Providers whose every field is read-only take no update at all.
    assert list(composed.ProviderSettingsUpdate.model_fields) == ["tmdb", "omdb", "tvdb", "arm_server", "thediscdb"]


def test_the_view_masks_a_set_secret_and_keeps_an_unset_one() -> None:
    refreshed = datetime(2026, 12, 1, tzinfo=UTC)
    cfg = Config(
        id=1,
        provider_settings={"tmdb": {"api_key": "t"}, "thediscdb": {"refreshed_at": refreshed.isoformat()}},
    )
    view = composed.settings_view(cfg)
    assert view["tmdb"] == {"api_key": HIDDEN_SECRET}
    assert "tvmaze" not in view
    assert view["omdb"]["api_key"] is None
    assert view["thediscdb"]["refreshed_at"] == refreshed
    assert composed.ProviderSettings.model_validate(view).model_dump()["tmdb"]["api_key"] == HIDDEN_SECRET


def _update(**sent: object) -> BaseModel:
    return composed.ProviderSettingsUpdate.model_validate(sent)


def test_a_patch_stores_only_what_it_sent() -> None:
    cfg = Config(id=1, provider_settings={"tmdb": {"api_key": "old"}, "omdb": {"api_key": "o"}})
    composed.apply_settings_update(cfg, None)
    composed.apply_settings_update(cfg, _update(tmdb={"api_key": HIDDEN_SECRET}, thediscdb={"refresh_days": 2}))
    assert cfg.provider_settings["tmdb"] == {"api_key": "old"}
    assert cfg.provider_settings["thediscdb"] == {"enabled": True, "refresh_days": 2}
    composed.apply_settings_update(cfg, _update(tmdb={"api_key": ""}, omdb={"api_key": "new"}))
    assert cfg.provider_settings["tmdb"] == {} and cfg.provider_settings["omdb"] == {"api_key": "new"}
    assert settings_for(cfg, TmdbSettings).api_key is None
    assert settings_for(cfg, TheDiscDbSettings).refresh_days == 2


def test_the_pending_value_of_a_setting_is_the_one_sent_else_the_stored_one() -> None:
    cfg = Config(id=1, provider_settings={"omdb": {"api_key": "stored"}})
    path = "provider_settings.omdb.api_key"
    assert composed.pending_setting(cfg, None, path) == "stored"
    assert composed.pending_setting(cfg, {"omdb": {"api_key": HIDDEN_SECRET}}, path) == "stored"
    assert composed.pending_setting(cfg, {"omdb": {"api_key": ""}}, path) == ""
    assert composed.pending_setting(cfg, {"omdb": None}, path) == "stored"
    assert composed.pending_setting(cfg, None, "provider_settings.tmdb.api_key") is None
    assert composed.pending_setting(cfg, None, "provider_settings.thediscdb.refresh_days") == 7
    assert composed.pending_setting(cfg, None, "provider_settings.nope.api_key") is None


def test_env_settings_report_their_value_and_source(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ARM_OMDB_BASE_URL", "http://omdb.lan/")
    values = {name: (value, from_env) for name, value, from_env in composed.env_setting_values()}
    assert values["ARM_OMDB_BASE_URL"] == ("http://omdb.lan/", True)
    assert values["ARM_THEDISCDB_PATH"] == ("/data/cache/thediscdb", False)
    assert composed.env_settings()["ARM_THEDISCDB_PATH"] == EnvVar("Paths", secret=False, url=False)
