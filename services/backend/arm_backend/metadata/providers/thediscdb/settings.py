"""TheDiscDB's settings: the operator's switch, the snapshot's refresh interval, when it was last refreshed, and
where it is kept."""

from datetime import datetime
from pathlib import Path

from arm_common import Config
from pydantic import BaseModel

from arm_backend.metadata.providers.settings_model import env_setting, setting, settings_for


class TheDiscDbSettings(BaseModel):
    enabled: bool = setting(
        True,
        label="TheDiscDB disc map",
        help=(
            "Matches the disc itself and names its titles before any online lookup. When it matches, it wins over "
            "the disc's labels, and ARM confirms the title with the first online source below. Its episode "
            "placements beat the TV show sources while it stays first in the TV shows list. Unticking it here "
            "switches TheDiscDB off entirely."
        ),
        doc_url="guide/configuring-arm#Identification",
        disc_kinds=("bluray", "uhd", "dvd"),
    )
    refresh_days: int = setting(
        7,
        label="TheDiscDB refresh interval (days)",
        help="How often the backend refreshes the local TheDiscDB snapshot ARM matches discs against, from GitHub.",
        doc_url="guide/configuring-arm#Keys",
        ge=1,
    )
    # Written by the refresh, never by a config PATCH.
    refreshed_at: datetime | None = setting(None, label="Snapshot last refreshed", read_only=True)
    path: str = env_setting(
        "ARM_THEDISCDB_PATH",
        "/data/cache/thediscdb",
        label="Snapshot folder",
        secret=False,
        url=False,
        env_group="Paths",
    )


def thediscdb_enabled(cfg: Config | None) -> bool:
    """The operator's switch for the snapshot: its refresh, the disc-map placement and the release strategy. Off
    without a config."""
    return cfg is not None and settings_for(cfg, TheDiscDbSettings).enabled


def snapshot_path() -> Path:
    """Where the snapshot is kept (`ARM_THEDISCDB_PATH`)."""
    return Path(settings_for(None, TheDiscDbSettings).path)
