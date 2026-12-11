"""MusicBrainz's settings: the API base URL."""

from pydantic import BaseModel

from arm_backend.metadata.providers.settings_model import env_setting, settings_for


class MusicBrainzSettings(BaseModel):
    base_url: str = env_setting(
        "ARM_MUSICBRAINZ_BASE_URL", "https://musicbrainz.org/ws/2", label="MusicBrainz API base URL", secret=False
    )


def api_base_url() -> str:
    """The API's base URL (`ARM_MUSICBRAINZ_BASE_URL`)."""
    return settings_for(None, MusicBrainzSettings).base_url
