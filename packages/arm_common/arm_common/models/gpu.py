from datetime import datetime

from sqlalchemy import Boolean, CheckConstraint, Column, DateTime, Integer, String
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlmodel import Field, SQLModel

from arm_common.models._columns import created_at_column, enum_column, updated_at_column
from arm_common.enums import GpuVendor
from arm_common.ulid import new_id


def _gpu_id() -> str:
    return new_id("gpu")


class Gpu(SQLModel, table=True):
    __tablename__ = "gpus"
    __table_args__ = (CheckConstraint("max_concurrent_tasks >= 1", name="ck_gpus_max_concurrent_tasks_positive"),)

    id: str = Field(default_factory=_gpu_id, primary_key=True)
    vendor: GpuVendor = Field(sa_column=enum_column(GpuVendor, "gpu_vendor"))
    device_path: str = Field(sa_column=Column(String, nullable=False))
    encoder_kinds: list[str] = Field(
        default_factory=list,
        sa_column=Column(ARRAY(String), nullable=False, server_default="{}"),
    )
    # Operator switch (Settings > Transcoding > Transcode GPUs): a disabled device stays in the
    # inventory but the dispatcher never claims it. Rows are DB-authoritative;
    # ARM_GPUS only seeds an empty table.
    enabled: bool = Field(default=True, sa_column=Column(Boolean, nullable=False, server_default="true"))
    # How many transcode tasks may hold this device at once. A task's gpu_id
    # is the claim; the dispatcher admits a task while the live count is
    # below this limit.
    max_concurrent_tasks: int = Field(default=1, sa_column=Column(Integer, nullable=False, server_default="1"))
    last_seen_at: datetime | None = Field(sa_column=Column(DateTime(timezone=True), nullable=True))
    # Per-device encoder probe (encoder-first presets). NULL probed_at means the
    # row was never probed and can never take GPU work; encoder_kinds then holds
    # only what the last successful probe verified.
    probed_at: datetime | None = Field(default=None, sa_column=Column(DateTime(timezone=True), nullable=True))
    probe_error: str | None = Field(default=None, sa_column=Column(String, nullable=True))
    # Encoder kind to the reason its probe encode failed, from the last probe.
    probe_encoder_errors: dict[str, str] = Field(
        default_factory=dict, sa_column=Column(JSONB, nullable=False, server_default="{}")
    )
    created_at: datetime | None = Field(sa_column=created_at_column())
    updated_at: datetime | None = Field(sa_column=updated_at_column())
