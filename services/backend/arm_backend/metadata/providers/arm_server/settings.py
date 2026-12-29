"""The ARM community database's settings: the operator's switch and the API base URL."""

from pydantic import BaseModel

from arm_backend.metadata.providers.settings_model import env_setting, setting, settings_for


class ArmServerSettings(BaseModel):
    enabled: bool = setting(
        True,
        label="ARM community database (CRC64)",
        help=(
            "Send a DVD's CRC64 fingerprint to the ARM project's community database and take its title when it has "
            "one. DVDs only; no key needed."
        ),
        doc_url="guide/configuring-arm#Identification",
        disc_kinds=("dvd",),
    )
    base_url: str = env_setting(
        "ARM_ARMSERVER_BASE_URL",
        "https://1337server.pythonanywhere.com/api/v1/",
        label="ARM community database API base URL",
        secret=False,
    )


def api_base_url() -> str:
    """The API's base URL (`ARM_ARMSERVER_BASE_URL`)."""
    return settings_for(None, ArmServerSettings).base_url
