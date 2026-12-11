"""OMDb's settings: the API key and the API base URL."""

from pydantic import BaseModel, SecretStr

from arm_backend.metadata.providers.settings_model import env_setting, setting, settings_for


class OmdbSettings(BaseModel):
    api_key: SecretStr | None = setting(
        None,
        label="OMDb API key",
        help="Open Movie Database API key (1000 req/day free tier).",
        signup_url="https://www.omdbapi.com/apikey.aspx",
        doc_url="https://www.omdbapi.com/",
    )
    base_url: str = env_setting(
        "ARM_OMDB_BASE_URL", "https://www.omdbapi.com/", label="OMDb API base URL", secret=False
    )


def api_base_url() -> str:
    """The API's base URL (`ARM_OMDB_BASE_URL`)."""
    return settings_for(None, OmdbSettings).base_url
