"""A disc waiting for Start follows the rip settings as they are now, unless the operator set the method for it; Start
records what it used."""

from __future__ import annotations

import logging
import secrets
from typing import Any

import pytest
from fastapi.testclient import TestClient

from arm_backend.rip_snapshot import RipTitle, freeze_rip_plan, plan_rip, rip_plan_view, ticked_percent
from arm_common import Config, Drive, Job, JobStatus, RipInvocation, RipMethod
from arm_common.enums import DriveKind
from arm_common.schemas.job_metadata import flag_is_set, with_flags
from tests._fakes import FakeSession
from tests.test_jobs_router import _auth, _make_app
from tests.test_rip_snapshot import _db, _job, _track


@pytest.fixture
def signing_key() -> bytes:
    return secrets.token_bytes(32)


def _world(
    method: RipMethod = RipMethod.AUTO,
    percent: int = 50,
    *,
    drive_method: RipMethod | None = None,
    drive_kind: DriveKind = DriveKind.OPTICAL,
) -> tuple[FakeSession, Job]:
    """A held disc scanned under Auto at 75%, with two thirds of it ticked, and the settings as they are now."""
    db = FakeSession()
    job = _job(RipMethod.AUTO, (0, 6000), (1, 3000))
    job.status = JobStatus.AWAITING_REVIEW
    job.rip_auto_full_disc_percent = 75
    db.rows["jobs"] = [job]
    db.rows["tracks"] = [_track("t_ticked", excluded=False, index=0), _track("t_unticked", index=1)]
    for track in db.rows["tracks"]:
        track.attempts = 0
    db.rows["config"] = [Config(id=1, rip_method=method, rip_auto_full_disc_percent=percent)]
    db.rows["drives"] = [
        Drive(id=job.drive_id, hostname="h", device_path="/dev/sr0", rip_method=drive_method, kind=drive_kind)
    ]
    return db, job


async def _invocation(db: FakeSession, job: Job) -> RipInvocation:
    plan = await plan_rip(db, job, db.rows["tracks"], None)  # type: ignore[arg-type]
    assert plan is not None
    return plan.invocation


@pytest.mark.parametrize(
    ("world", "expected"),
    [
        ({"percent": 75}, RipInvocation.PER_TITLE),
        ({"percent": 50}, RipInvocation.MKV_ALL),
        ({"method": RipMethod.PER_TITLE}, RipInvocation.PER_TITLE),
        ({"method": RipMethod.PER_TITLE, "drive_method": RipMethod.MKV_ALL}, RipInvocation.MKV_ALL),
        ({"method": RipMethod.MKV_ALL, "percent": 75, "drive_kind": DriveKind.VIRTUAL}, RipInvocation.PER_TITLE),
    ],
    ids=["threshold-kept", "threshold-lowered", "global-method", "drive-method", "image-reads-auto"],
)
@pytest.mark.asyncio
async def test_a_waiting_disc_follows_the_settings_as_they_are_now(
    world: dict[str, Any], expected: RipInvocation
) -> None:
    assert await _invocation(*_world(**world)) is expected


@pytest.mark.asyncio
async def test_a_method_set_for_the_disc_wins_over_the_settings_but_auto_still_takes_their_threshold() -> None:
    db, job = _world(RipMethod.MKV_ALL, 50)
    job.metadata_json = with_flags(job.metadata_json, rip_method_overridden=True)
    job.rip_method = RipMethod.PER_TITLE
    assert await _invocation(db, job) is RipInvocation.PER_TITLE
    job.rip_method = RipMethod.AUTO
    assert await _invocation(db, job) is RipInvocation.MKV_ALL
    db.rows["config"][0].rip_auto_full_disc_percent = 75
    assert await _invocation(db, job) is RipInvocation.PER_TITLE


@pytest.mark.asyncio
async def test_start_records_the_settings_it_used_and_later_changes_do_not_reach_the_job(
    caplog: pytest.LogCaptureFixture,
) -> None:
    db, job = _world(RipMethod.AUTO, 50)
    with caplog.at_level(logging.INFO, logger="arm_backend.rip_snapshot"):
        await freeze_rip_plan(db, job, None)  # type: ignore[arg-type]
    assert (job.rip_invocation, job.rip_auto_full_disc_percent) == (RipInvocation.MKV_ALL, 50)
    assert "rip plan: full disc (method auto, 66% ticked, full disc from 50%)" in caplog.text
    db.rows["config"][0].rip_method = RipMethod.PER_TITLE
    await freeze_rip_plan(db, job, None)  # type: ignore[arg-type]
    assert (job.rip_invocation, job.rip_method) == (RipInvocation.MKV_ALL, RipMethod.AUTO)


@pytest.mark.parametrize(
    ("sizes", "percent"), [(((True, 2), (False, 1)), 66), (((True, 1),), 100), (((False, 1),), 0), ((), 100)]
)
def test_the_ticked_percent_is_rounded_down_so_it_compares_as_the_rule_does(
    sizes: tuple[tuple[bool, int], ...], percent: int
) -> None:
    assert ticked_percent([RipTitle(ticked=t, size_bytes=s, seconds=None) for t, s in sizes]) == percent


def _patch(signing_key: bytes, db: FakeSession, job: Job, body: dict[str, Any]) -> Any:
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        return client.patch(f"/api/jobs/{job.id}", json=body, headers=_auth(token))


def test_the_operator_sets_the_method_for_one_disc_and_gives_it_back_to_the_settings(signing_key: bytes) -> None:
    db, job = _world(RipMethod.AUTO, 50)
    r = _patch(signing_key, db, job, {"rip_method": "per_title"})
    assert r.status_code == 200, r.text
    assert job.rip_method is RipMethod.PER_TITLE
    assert flag_is_set(job.metadata_json, "rip_method_overridden")
    r = _patch(signing_key, db, job, {"rip_method": None})
    assert r.status_code == 200, r.text
    assert not flag_is_set(job.metadata_json, "rip_method_overridden")


def test_another_edit_leaves_the_method_following_the_settings(signing_key: bytes) -> None:
    db, job = _world()
    assert _patch(signing_key, db, job, {"disc_number": 2}).status_code == 200
    assert job.rip_method is RipMethod.AUTO
    assert not flag_is_set(job.metadata_json, "rip_method_overridden")


@pytest.mark.parametrize("change", [{"status": JobStatus.RIPPING}, {"rip_method": None}], ids=["started", "a-cd"])
def test_a_disc_that_started_or_has_no_method_refuses_one(signing_key: bytes, change: dict[str, Any]) -> None:
    db, job = _world()
    for key, value in change.items():
        setattr(job, key, value)
    r = _patch(signing_key, db, job, {"rip_method": "per_title"})
    assert r.status_code == 409
    assert job.rip_method is change.get("rip_method", RipMethod.AUTO)


def test_the_detail_says_which_method_and_threshold_the_plan_used(signing_key: bytes) -> None:
    db, job = _world(RipMethod.AUTO, 50)
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        plan = client.get(f"/api/jobs/{job.id}", headers=_auth(token)).json()["job"]["rip_plan"]
    assert (plan["method"], plan["full_disc_percent"], plan["ticked_percent"]) == ("auto", 50, 66)
    assert plan["disc_titles"] == 2


@pytest.mark.parametrize(
    ("method", "percent", "untracked", "forced"),
    [
        (RipMethod.MKV_ALL, 75, True, True),
        (RipMethod.AUTO, 70, True, True),
        (RipMethod.AUTO, 71, True, False),
        (RipMethod.PER_TITLE, 75, True, False),
        (RipMethod.MKV_ALL, 75, False, False),
    ],
    ids=["full-disc", "auto-over-threshold", "auto-under-threshold", "single-titles", "every-title-tracked"],
)
@pytest.mark.asyncio
async def test_the_plan_says_when_a_title_no_track_names_made_it_single_titles(
    method: RipMethod, percent: int, untracked: bool, forced: bool
) -> None:
    """The film is 70% of the disc by running time; the other title has no track, or an unticked one."""
    tracks = [_track("film", excluded=False, index=0)] + ([] if untracked else [_track("extra", index=1)])
    job = _job(method, (0, 7000), (1, 3000))
    job.rip_auto_full_disc_percent = percent
    plan = await plan_rip(_db(*tracks), job, tracks, None)  # type: ignore[arg-type]
    assert plan is not None
    view = rip_plan_view(plan)
    assert view.forced_per_title is forced
    assert (view.invocation is RipInvocation.PER_TITLE) is (forced or method is not RipMethod.MKV_ALL)
    assert (view.titles, view.disc_titles) == (1 if view.invocation is RipInvocation.PER_TITLE else 2, 2)


@pytest.mark.asyncio
async def test_start_logs_a_forced_single_title_rip_and_reads_no_threshold_as_100(
    caplog: pytest.LogCaptureFixture,
) -> None:
    film = _track("film", excluded=False, index=0)
    job = _job(RipMethod.MKV_ALL, (0, 7000), (1, 3000))
    with caplog.at_level(logging.INFO, logger="arm_backend.rip_snapshot"):
        await freeze_rip_plan(_db(film), job, None)  # type: ignore[arg-type]
    assert job.rip_invocation is RipInvocation.PER_TITLE
    expected = "single titles (method mkv_all, 70% ticked, full disc from 100%, forced by a title no track names)"
    assert f"rip plan: {expected} job_id={job.id}" in caplog.text
