import socket

from arm_common.schemas.drives import DEFAULT_PROBE_TIMEOUT_SECONDS
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=None, extra="ignore")

    # Required for an optical drive; unset (None) when ARM_SOURCE_PATH is set
    # instead — a virtual (ISO-source) ripper has no device node.
    ARM_DRIVE_DEV: str | None = None
    # Identity handed down by the backend when it spawns this ripper.
    # ARM_DRIVE_ID is the Drive row this container serves (registration and
    # heartbeats are keyed to it). Required — the backend
    # spawns every ripper for one Drive row; there is no
    # hostname-keyed registration. ARM_DRIVE_BY_ID is the exact udev
    # /dev/disk/by-id link name for the physical drive — one readlink
    # resolves it to the current /dev/srN, which is how the ripper follows its
    # drive across a renumbering replug. None => port-identity drive (no by-id
    # link on the host); ARM_DRIVE_DEV is then the hint and is refreshed from
    # the backend while the drive is absent.
    ARM_DRIVE_ID: str
    ARM_DRIVE_BY_ID: str | None = None
    # Where the host's /dev/disk is bind-mounted (read-only). Only the by-id
    # symlink directory is needed; the host's /dev is never mounted whole.
    ARM_HOST_DISK_ROOT: str = "/host-disk"
    ARM_BACKEND_URL: str
    ARM_SERVICE_TOKEN: str
    ARM_LOG_LEVEL: str = "info"
    HOSTNAME: str = socket.gethostname()
    POLL_INTERVAL_SECONDS: float = 2.0
    # Host minimum title length. The backend's Settings > Ripping value
    # (config.min_title_length_seconds, seeded from this env var through
    # the backend's ARM_RIPPER_MIN_LENGTH_SECONDS) is what the scan and the
    # rip use; this stands in only when the backend's config can't be read
    # or an older backend sends none.
    ARM_MIN_LENGTH_SECONDS: int = 120
    # Source mode. When ARM_SOURCE_PATH is set, the ripper skips its poll
    # loop, treats the path as the bound device everywhere (registering it
    # as such with the backend), and runs the scan → identify → rip
    # pipeline against the file exactly once, then exits (the backend's
    # virtual-drive watchdog does the cleanup). The
    # backend spawns one such container per ISO rip; it sets no
    # ARM_DRIVE_DEV for these. The ripper tells an ISO from a disc folder by
    # looking at ARM_SOURCE_PATH itself (`source.is_folder_source`).
    # ARM_SOURCE_SESSION_ID carries the operator's chosen session, when one was
    # picked explicitly.
    ARM_SOURCE_PATH: str | None = None
    ARM_SOURCE_SESSION_ID: str | None = None
    # How often the ripper re-probes makemkv key validity (daily default).
    MAKEMKV_KEYCHECK_INTERVAL_SECONDS: int = 86400
    # The most time reading a disc may take before it is given up (D92): the pre-job scan with its rescans and the
    # 7-Zip and fingerprint reads, or the background MakeMKV title read, each on its own clock. The backend's
    # ARM_RIPPER_PROBE_TIMEOUT_SECONDS sets it for every ripper it creates.
    ARM_PROBE_TIMEOUT_SECONDS: float = Field(default=float(DEFAULT_PROBE_TIMEOUT_SECONDS), gt=0)
    # Consecutive NOT_READY polls before re-arming insert detection.
    # Flaky USB-BD vs cheap optical need different swap-detection windows.
    ARM_NOT_READY_REARM_POLLS: int = 3


settings = Settings()  # type: ignore[call-arg]  # fields loaded from env by pydantic-settings
