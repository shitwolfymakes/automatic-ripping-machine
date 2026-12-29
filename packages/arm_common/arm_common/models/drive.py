from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, Column, DateTime, ForeignKey, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from arm_common.models._columns import created_at_column, enum_column, updated_at_column
from arm_common.enums import (
    DriveIdentityKind,
    DriveKind,
    DriveLifecycle,
    DriveMediaStatus,
    DriveMode,
    DriveSourceKind,
    DriveStatus,
    RipMethod,
)
from arm_common.ulid import new_id


def _drive_id() -> str:
    return new_id("drv")


class Drive(SQLModel, table=True):
    __tablename__ = "drives"

    id: str = Field(default_factory=_drive_id, primary_key=True)
    hostname: str = Field(sa_column=Column(String, unique=True, nullable=False, index=True))
    device_path: str = Field(nullable=False)
    # Hardware serial (udev ID_SERIAL_SHORT), reported by the ripper at
    # register time. hostname is keyed to the srN slot the compose file was
    # generated against, which the kernel can silently reassign to a
    # different physical drive after a replug/reboot; comparing this field
    # against the previous value lets the register endpoint detect that swap
    # instead of quietly overwriting device_path. None when the drive
    # doesn't expose a serial.
    serial: str | None = Field(default=None, nullable=True)
    # --- lifecycle & identity -----------------------------------
    # The udev /dev/disk/by-id link name for this physical drive: unique and
    # stable across replug/renumbering. NULL for drives without a serial.
    # UNIQUE with NULLs-distinct is the partial unique index.
    by_id_name: str | None = Field(default=None, sa_column=Column(String, nullable=True, unique=True))
    # sysfs device path cut before the first `hostN` component — the port the
    # drive is plugged into. Fallback identity when there is no by-id link.
    sysfs_port: str | None = Field(default=None)
    identity_kind: DriveIdentityKind | None = Field(
        default=None, sa_column=enum_column(DriveIdentityKind, "drive_identity_kind", nullable=True)
    )
    # Operator decision. Python default ENROLLED so a row created without an
    # explicit lifecycle reads as a served drive.
    # The scanner sets DETECTED explicitly on rows it creates.
    lifecycle: DriveLifecycle = Field(
        default=DriveLifecycle.ENROLLED,
        sa_column=enum_column(DriveLifecycle, "drive_lifecycle", server_default=DriveLifecycle.ENROLLED.value),
    )
    # PR iso-source-rip: optical drives are hardware; virtual drives are one
    # ISO rip each (created enrolled, retired when the rip ends).
    kind: DriveKind = Field(
        default=DriveKind.OPTICAL,
        sa_column=enum_column(DriveKind, "drive_kind", server_default=DriveKind.OPTICAL.value),
    )
    source_kind: DriveSourceKind | None = Field(
        default=None, sa_column=enum_column(DriveSourceKind, "drive_source_kind", nullable=True)
    )
    # Relative to the ISO library; never an absolute or host path.
    source_path: str | None = Field(default=None, nullable=True)
    # Hardware here right now. Scanner-owned for detected/ignored rows;
    # heartbeat-owned (DETACHED → False) for enrolled rows.
    present: bool = Field(default=True, sa_column=Column(Boolean, nullable=False, server_default="true"))
    vendor: str | None = Field(default=None)
    model: str | None = Field(default=None)
    # Last operator-visible failure (e.g. a docker error on enroll).
    last_error: str | None = Field(default=None)
    # Informational note about the last disc (e.g. "ejected: already ripped").
    # Set by identify, cleared by the next identify on this drive or when the
    # tray reports empty.
    notice: str | None = Field(default=None)
    display_name: str | None = Field(default=None)
    status: DriveStatus = Field(
        sa_column=enum_column(DriveStatus, "drive_status", server_default=DriveStatus.ONLINE.value)
    )
    last_seen_at: datetime | None = Field(sa_column=Column(DateTime(timezone=True), nullable=True))
    # Reported by each ripper on a heartbeat. Lets the backend reject a
    # manual-rip request fast when the user clicks Start without loading
    # a disc, instead of letting identify land an empty scan_result.
    # Stale rows (older than HEARTBEAT_FRESHNESS_SECONDS in the manual-
    # trigger endpoint) are treated as UNKNOWN.
    media_status: DriveMediaStatus | None = Field(
        sa_column=enum_column(DriveMediaStatus, "drive_media_status", nullable=True)
    )
    media_status_at: datetime | None = Field(sa_column=Column(DateTime(timezone=True), nullable=True))
    # Reported on the same heartbeat: a pre-job scan is running on this drive.
    scanning: bool = Field(default=False, sa_column=Column(Boolean, nullable=False, server_default="false"))
    rip_params_json: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    rip_speed: int | None = Field(default=None)
    drive_mode: DriveMode | None = Field(sa_column=enum_column(DriveMode, "drive_mode", nullable=True))
    uhd_capable: bool | None = Field(default=None)
    # NULL follows Config.rip_method.
    rip_method: RipMethod | None = Field(default=None, sa_column=enum_column(RipMethod, "rip_method", nullable=True))
    # NULL follows Config.rip_end_on_completion_message.
    rip_end_on_completion_message: bool | None = Field(default=None)
    prescan_timeout: int | None = Field(default=None)
    # NULL follows DEFAULT_SCAN_IDLE_TIMEOUT_SECONDS.
    scan_idle_timeout_seconds: int | None = Field(default=None)
    # Never read by the ripper and no longer in the API (#325); the columns
    # stay until a migration drops them.
    prescan_cache_mb: int | None = Field(default=None)
    prescan_retries: int | None = Field(default=None)
    disc_enum_timeout: int | None = Field(default=None)
    default_session_id: str | None = Field(
        sa_column=Column(String, ForeignKey("sessions.id", ondelete="SET NULL"), nullable=True)
    )
    created_at: datetime | None = Field(sa_column=created_at_column())
    updated_at: datetime | None = Field(sa_column=updated_at_column())
