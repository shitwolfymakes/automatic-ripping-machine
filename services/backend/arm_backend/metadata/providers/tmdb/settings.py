"""TMDb's settings: the API key and the API base URL."""

from pydantic import BaseModel, SecretStr

from arm_backend.metadata.providers.settings_model import env_setting, setting, settings_for


class TmdbSettings(BaseModel):
    api_key: SecretStr | None = setting(
        None,
        label="TMDb API key",
        help="The Movie Database API key (free; recommended).",
        signup_url="https://www.themoviedb.org/settings/api",
        doc_url="https://developer.themoviedb.org/docs/getting-started",
    )
    base_url: str = env_setting(
        "ARM_TMDB_BASE_URL", "https://api.themoviedb.org/3", label="TMDb API base URL", secret=False
    )


def api_base_url() -> str:
    """The API's base URL (`ARM_TMDB_BASE_URL`)."""
    return settings_for(None, TmdbSettings).base_url
