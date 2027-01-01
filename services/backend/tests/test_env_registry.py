from arm_backend.config import Settings
from arm_backend.env_registry import CONTAINER_PUBLIC_ENV, ENV_GROUP_ORDER, ENV_REGISTRY
from arm_backend.metadata.providers.settings import env_settings

# Every environment variable the backend reads: its own settings and each provider's env-overridable settings.
_READ = set(Settings.model_fields) | set(env_settings())


def test_every_settings_field_is_classified():
    assert _READ - set(ENV_REGISTRY) == set()


def test_registry_names_only_real_fields():
    assert set(ENV_REGISTRY) - _READ == set()


def test_provider_env_settings_keep_their_names_and_groups():
    metas = {name: ENV_REGISTRY[name] for name in env_settings()}
    assert {name: (m.group, m.url, m.secret) for name, m in metas.items()} == {
        "ARM_TMDB_BASE_URL": ("Providers", True, False),
        "ARM_OMDB_BASE_URL": ("Providers", True, False),
        "ARM_TVMAZE_BASE_URL": ("Providers", True, False),
        "ARM_TVDB_BASE_URL": ("Providers", True, False),
        "ARM_MUSICBRAINZ_BASE_URL": ("Providers", True, False),
        "ARM_ARMSERVER_BASE_URL": ("Providers", True, False),
        "ARM_THEDISCDB_PATH": ("Paths", False, False),
    }


def test_groups_are_known():
    assert {m.group for m in ENV_REGISTRY.values()} <= set(ENV_GROUP_ORDER)


def test_pinned_secrets():
    for key in ("DATABASE_URL", "ARM_SERVICE_TOKEN", "TLS_CERT_PATH", "TLS_KEY_PATH"):
        assert ENV_REGISTRY[key].secret


def test_seed_only_vars():
    assert ENV_REGISTRY["MAX_PARALLEL_TRANSCODES"].seed_of == "max_parallel_transcodes"
    assert ENV_REGISTRY["ARM_RIPPER_MIN_LENGTH_SECONDS"].seed_of is None
    assert ENV_REGISTRY["ARM_GPUS"].seed_of == "gpus"


def test_service_token_never_public_in_containers():
    assert "ARM_SERVICE_TOKEN" not in CONTAINER_PUBLIC_ENV
