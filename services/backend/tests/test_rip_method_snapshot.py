"""A new DVD/Blu-ray job snapshots the rip method resolved for its drive when identify creates it: the review
shows it and Start uses it, whatever the settings say later. A disc that is not a DVD/Blu-ray records none."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from arm_common import RipMethod
from tests._fakes import FakeSession
from tests._identify_app import FakeWork
from tests.test_ripper_router import (
    _config,
    _drive,
    _make_app,
    _movie_preset,
    _SERVICE_AUTH,
    _scan_dict,
)


def _identify(disc_type: str, *, global_method: RipMethod, drive_method: RipMethod | None) -> FakeSession:
    db = FakeSession()
    db.rows["rip_presets"] = [_movie_preset()]
    drive = _drive()
    drive.rip_method = drive_method
    db.rows["drives"] = [drive]
    cfg = _config()
    cfg.rip_method = global_method
    cfg.rip_auto_full_disc_percent = 40
    db.rows["config"] = [cfg]
    with TestClient(_make_app(db, work=FakeWork())) as client:
        r = client.post(
            "/api/ripper/identify",
            json={"drive_id": "drv_x", "scan_result": _scan_dict(disc_type)},
            headers=_SERVICE_AUTH,
        )
    assert r.status_code == 200, r.text
    return db


@pytest.mark.parametrize("disc_type", ["dvd", "bluray"])
def test_a_new_video_job_follows_the_global_method_when_its_drive_has_none(disc_type: str) -> None:
    db = _identify(disc_type, global_method=RipMethod.PER_TITLE, drive_method=None)
    assert db.rows["jobs"][0].rip_method is RipMethod.PER_TITLE


def test_a_new_video_job_takes_its_drives_override() -> None:
    db = _identify("dvd", global_method=RipMethod.PER_TITLE, drive_method=RipMethod.MKV_ALL)
    assert db.rows["jobs"][0].rip_method is RipMethod.MKV_ALL


def test_a_cd_job_records_no_rip_method() -> None:
    db = _identify("cd", global_method=RipMethod.PER_TITLE, drive_method=RipMethod.MKV_ALL)
    assert db.rows["jobs"][0].rip_method is None


def test_a_new_video_job_records_the_auto_threshold_and_a_cd_none() -> None:
    dvd = _identify("dvd", global_method=RipMethod.AUTO, drive_method=None)
    assert dvd.rows["jobs"][0].rip_auto_full_disc_percent == 40
    cd = _identify("cd", global_method=RipMethod.AUTO, drive_method=None)
    assert cd.rows["jobs"][0].rip_auto_full_disc_percent is None
