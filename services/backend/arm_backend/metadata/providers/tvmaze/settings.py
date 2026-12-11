"""TVmaze's settings: the API base URL."""

from pydantic import BaseModel

from arm_backend.metadata.providers.settings_model import env_setting, settings_for


class TvmazeSettings(BaseModel):
    base_url: str = env_setting(
        "ARM_TVMAZE_BASE_URL", "https://api.tvmaze.com", label="TVmaze API base URL", secret=False
    )


def api_base_url() -> str:
    """The API's base URL (`ARM_TVMAZE_BASE_URL`)."""
    return settings_for(None, TvmazeSettings).base_url
