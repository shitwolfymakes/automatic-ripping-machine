"""Wire schemas for drive mutations.

Read views still return the `Drive` SQLModel directly (the UI hand-types its
projection); this module only houses the update request body so the manual
PATCH endpoint and any future helpers can share validation rules.
"""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from arm_common.enums import (
    DriveIdentityKind,
    DriveKind,
    DriveLifecycle,
    DriveMediaStatus,
    DriveMode,
    DriveSourceKind,
    DriveStatus,
    JobStatus,
    RipMethod,
)


class DriveCurrentJobView(BaseModel):
    id: str
    title: str | None
    status: JobStatus


class DriveView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    hostname: str
    device_path: str
    display_name: str | None
    status: DriveStatus
    last_seen_at: datetime | None
    media_status: DriveMediaStatus | None
    media_status_at: datetime | None
    scanning: bool
    default_session_id: str | None
    rip_speed: int | None
    drive_mode: DriveMode | None
    rip_method: RipMethod | None
    uhd_capable: bool | None
    rip_end_on_completion_message: bool | None
    prescan_timeout: int | None
    scan_idle_timeout_seconds: int | None
    created_at: datetime | None
    updated_at: datetime | None
    # Lifecycle. `lifecycle` is the operator's decision; `present`
    # is whether the hardware is here right now — orthogonal.
    lifecycle: DriveLifecycle
    present: bool
    identity_kind: DriveIdentityKind | None
    serial: str | None
    by_id_name: str | None
    vendor: str | None
    model: str | None
    last_error: str | None
    # Informational note about the last disc (not an error); see Drive.notice.
    notice: str | None = None
    current_job: DriveCurrentJobView | None = None
    # Bus the drive hangs off, derived from by_id_name's prefix; not stored.
    # "usb" | "sata" | "other" | None.
    connection: Literal["usb", "sata", "other"] | None = None
    kind: DriveKind = DriveKind.OPTICAL
    source_kind: DriveSourceKind | None = None
    source_path: str | None = None


# The MakeMKV scan (`makemkvcon info`) ceiling a drive uses unless it sets its
# own: the scan never runs longer than this, and stops sooner once makemkvcon
# has printed nothing for the drive's idle limit. Large UHD discs (40+
# titles) can need longer; a timeout leaves the disc unscanned.
DEFAULT_SCAN_TIMEOUT_SECONDS = 1200
# How long makemkvcon may stay silent (progress lines count) before the scan or
# the background title read gives up, unless the drive sets its own.
DEFAULT_SCAN_IDLE_TIMEOUT_SECONDS = 180
# The whole disc probe (D92): the pre-job scan with its rescans and the 7-Zip and fingerprint reads, or the
# background title read, each bounded by this one limit on top of the per-attempt ceiling and idle limit above.
# One host-wide value (ARM_RIPPER_PROBE_TIMEOUT_SECONDS), not a per-drive setting.
DEFAULT_PROBE_TIMEOUT_SECONDS = 1500
SCAN_IDLE_TIMEOUT_MIN_SECONDS = 30
SCAN_TIMEOUT_MIN_SECONDS = 30
SCAN_TIMEOUT_MAX_SECONDS = 3600


class DriveUpdateRequest(BaseModel):
    """PATCH /api/drives/{id} body. Both fields optional + nullable.

    `default_session_id=None` (explicit null) clears the field; omitting it
    leaves it untouched. `extra="forbid"` keeps the API honest — UI typos
    surface as 422 instead of being silently dropped.
    """

    model_config = ConfigDict(extra="forbid")

    display_name: str | None = None
    default_session_id: str | None = None
    rip_speed: int | None = None
    drive_mode: DriveMode | None = None
    rip_method: RipMethod | None = None
    uhd_capable: bool | None = None
    rip_end_on_completion_message: bool | None = None
    # The drive's MakeMKV scan ceiling in seconds; null follows DEFAULT_SCAN_TIMEOUT_SECONDS.
    prescan_timeout: int | None = Field(default=None, ge=SCAN_TIMEOUT_MIN_SECONDS, le=SCAN_TIMEOUT_MAX_SECONDS)
    # Seconds of makemkvcon silence before the scan gives up; null follows DEFAULT_SCAN_IDLE_TIMEOUT_SECONDS.
    # The router also holds it to the drive's effective ceiling.
    scan_idle_timeout_seconds: int | None = Field(
        default=None, ge=SCAN_IDLE_TIMEOUT_MIN_SECONDS, le=SCAN_TIMEOUT_MAX_SECONDS
    )


class DriveDiagnosticItem(BaseModel):
    """One row of GET /api/drives/diagnostic's "Look for issues" panel: the
    lifecycle model's own verdict on a drive, not just heartbeat staleness."""

    id: str
    lifecycle: DriveLifecycle
    present: bool
    identity_kind: DriveIdentityKind | None
    device_path: str
    status: DriveStatus
    # DriveMediaStatus is a StrEnum, so this serializes to its string value
    # (e.g. "loaded") in the JSON response.
    media_status: DriveMediaStatus | None
    media_status_at: datetime | None
    # Enrolled only: "running" | "exited" | "missing" | "stale-image" |
    # "unknown"; None for detected/ignored rows (no ripper container).
    container: str | None
    last_error: str | None
    healthy: bool
    notes: list[str]


class DriveDiagnosticResponse(BaseModel):
    drives: list[DriveDiagnosticItem]
    # Scanner / manager / host-disk level notes — not tied to any one drive.
    system: list[str] = Field(default_factory=list)


class DriveRescanResponse(BaseModel):
    online: int
    stale: int
    detected: int = 0
    ignored: int = 0
    enrolled: int = 0
    absent: int = 0
    pruned: int = 0


class DriveDevicePathUpdateRequest(BaseModel):
    """Ripper → backend: the drive now occupies this node (replug under a
    new srN). Keeps the UI's node current without a re-register."""

    device_path: str
