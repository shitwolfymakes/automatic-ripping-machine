"""TVDB's settings: the API key and the API base URL."""

from pydantic import BaseModel, SecretStr

from arm_backend.metadata.providers.settings_model import env_setting, setting, settings_for


class TvdbSettings(BaseModel):
    api_key: SecretStr | None = setting(
        None,
        label="TVDb API key",
        help="Needed for the TVDB episode source.",
        signup_url="https://thetvdb.com/api-information",
        doc_url="https://github.com/thetvdb/v4-api",
    )
    base_url: str = env_setting(
        "ARM_TVDB_BASE_URL", "https://api4.thetvdb.com/v4", label="TVDB API base URL", secret=False
    )


def api_base_url() -> str:
    """The API's base URL (`ARM_TVDB_BASE_URL`)."""
    return settings_for(None, TvdbSettings).base_url
