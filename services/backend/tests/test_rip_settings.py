"""The rip settings resolvers: a drive's own value over the global, NULL on the drive follows the global."""

from __future__ import annotations

import pytest

from arm_backend.rip_settings import resolve_end_on_completion, resolve_rip_method
from arm_common import Config, Drive, RipMethod
from arm_common.enums import DriveKind, DriveSourceKind


def _drive(value: bool | None) -> Drive:
    return Drive(id="drv_x", hostname="h", device_path="/dev/sr0", rip_end_on_completion_message=value)


@pytest.mark.parametrize(
    ("global_value", "drive_value", "expected"),
    [
        (False, None, False),
        (True, None, True),
        (False, True, True),
        (True, False, False),
        (True, True, True),
        (False, False, False),
    ],
)
def test_a_drive_override_wins_and_null_follows_the_global(
    global_value: bool, drive_value: bool | None, expected: bool
) -> None:
    cfg = Config(id=1, rip_end_on_completion_message=global_value)
    assert resolve_end_on_completion(cfg, _drive(drive_value)) is expected


def test_a_job_without_a_drive_follows_the_global() -> None:
    assert resolve_end_on_completion(Config(id=1, rip_end_on_completion_message=True), None) is True
    assert resolve_end_on_completion(Config(id=1, rip_end_on_completion_message=False), None) is False


def test_no_config_row_reads_as_the_shipped_default_off() -> None:
    assert resolve_end_on_completion(None, None) is False
    assert resolve_end_on_completion(None, _drive(True)) is True


@pytest.mark.parametrize(
    ("global_value", "drive_value", "expected"),
    [
        (RipMethod.AUTO, None, RipMethod.AUTO),
        (RipMethod.MKV_ALL, None, RipMethod.MKV_ALL),
        (RipMethod.AUTO, RipMethod.PER_TITLE, RipMethod.PER_TITLE),
        (RipMethod.PER_TITLE, RipMethod.MKV_ALL, RipMethod.MKV_ALL),
    ],
)
def test_the_rip_method_follows_the_drive_override_else_the_global(
    global_value: RipMethod, drive_value: RipMethod | None, expected: RipMethod
) -> None:
    cfg = Config(id=1, rip_method=global_value)
    drive = Drive(id="drv_x", hostname="h", device_path="/dev/sr0", rip_method=drive_value)
    assert resolve_rip_method(cfg, drive) is expected


@pytest.mark.parametrize("source_kind", list(DriveSourceKind))
@pytest.mark.parametrize(
    ("global_value", "drive_value", "expected"),
    [
        (RipMethod.MKV_ALL, None, RipMethod.AUTO),
        (RipMethod.AUTO, None, RipMethod.AUTO),
        (RipMethod.PER_TITLE, None, RipMethod.PER_TITLE),
        (RipMethod.AUTO, RipMethod.MKV_ALL, RipMethod.MKV_ALL),
    ],
)
def test_a_disc_image_or_folder_reads_with_auto_where_a_drive_reads_the_full_disc(
    source_kind: DriveSourceKind, global_value: RipMethod, drive_value: RipMethod | None, expected: RipMethod
) -> None:
    drive = Drive(id="drv_x", hostname="h", device_path="", kind=DriveKind.VIRTUAL, source_kind=source_kind)
    drive.rip_method = drive_value
    assert resolve_rip_method(Config(id=1, rip_method=global_value), drive) is expected
    assert resolve_rip_method(None, drive) is (drive_value or RipMethod.AUTO)


def test_the_rip_method_without_a_drive_or_config_reads_as_the_shipped_default_mkv_all() -> None:
    assert resolve_rip_method(Config(id=1, rip_method=RipMethod.MKV_ALL), None) is RipMethod.MKV_ALL
    assert resolve_rip_method(None, None) is RipMethod.MKV_ALL
