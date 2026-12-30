"""`switch_to_whole_disc` outside its route: what it refuses, and the error each refusal is."""

from __future__ import annotations

from typing import Any

import pytest

from arm_backend.seeders import RIP_PRESETS, SESSIONS
from arm_backend.title_map_service import NotAStructureScan
from arm_backend.whole_disc_rip import WholeDiscSessionMissing, switch_to_whole_disc
from arm_common import DiscType, Job, JobStatus, RipPreset, Session
from tests._fakes import FakeSession


def _seeded(*, presets: bool = True) -> FakeSession:
    db = FakeSession()
    db.rows["sessions"] = [Session(**s) for s in SESSIONS]
    db.rows["rip_presets"] = [RipPreset(**p) for p in RIP_PRESETS] if presets else []
    return db


def _job(meta: dict[str, Any]) -> Job:
    return Job(
        id="job_1", drive_id="drv_1", disc_type=DiscType.BLURAY, status=JobStatus.AWAITING_REVIEW, metadata_json=meta
    )


async def test_a_session_without_its_rip_preset_is_not_seeded() -> None:
    with pytest.raises(WholeDiscSessionMissing, match="ses_builtin_data_copy"):
        await switch_to_whole_disc(_seeded(presets=False), _job({}), "data")


async def test_a_job_with_no_stored_scan_is_not_a_structure_scan() -> None:
    """Unreachable from the route (a failed title read takes a structure scan), and named for what it is."""
    with pytest.raises(NotAStructureScan):
        await switch_to_whole_disc(_seeded(), _job({}), "iso")
