"""Residual auto_session coverage: missing-preset 500s, the auto-source
failed-task retry/reset, and maybe_auto_apply_session's pending-session
path + its exception swallows.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any


import pytest
from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError

from arm_backend import auto_session as asx
from arm_backend import session_drain as sdx
from arm_backend.auto_session import apply_session_internal, maybe_auto_apply_session
from arm_backend.path_template import TemplateValidationError
from arm_backend.session_eviction import evict_colliding_tasks
from arm_backend.session_routing import auto_apply_held_back
from arm_common import (
    Config,
    Drive,
    DriveStatus,
    Job,
    SessionApplication,
    SessionApplicationStatus,
    Track,
    TrackKind,
    TrackStatus,
    TranscodeTask,
    TranscodeTaskStatus,
)
from arm_common.enums import DiscType

from tests._fakes import FakeSession
from tests.test_auto_session import CapturingHub, _seed


def _media_root(tmp: Path) -> None:
    from arm_backend import config as bcfg

    bcfg.settings.MEDIA_ROOT = str(tmp)


async def test_missing_rip_preset_500(tmp_path: Path) -> None:
    _media_root(tmp_path)
    db = FakeSession()
    _seed(db)
    db.rows["rip_presets"] = []
    with pytest.raises(HTTPException) as ei:
        await apply_session_internal(
            db, job=db.rows["jobs"][0], session_id="ses_x", created_by_user_id=None, source="manual"
        )
    assert ei.value.status_code == 500
    assert "missing rip_preset_id" in ei.value.detail


async def test_missing_transcode_preset_500(tmp_path: Path) -> None:
    _media_root(tmp_path)
    db = FakeSession()
    _seed(db)
    db.rows["transcode_presets"] = []
    with pytest.raises(HTTPException) as ei:
        await apply_session_internal(
            db, job=db.rows["jobs"][0], session_id="ses_x", created_by_user_id=None, source="manual"
        )
    assert ei.value.status_code == 500
    assert "missing transcode_preset_id" in ei.value.detail


async def test_session_without_transcode_preset_proceeds(tmp_path: Path) -> None:
    _media_root(tmp_path)
    db = FakeSession()
    _seed(db)
    db.rows["sessions"][0].transcode_preset_id = None
    db.rows["sessions"][0].output_path_template = "{title}.mkv"
    out = await apply_session_internal(
        db, job=db.rows["jobs"][0], session_id="ses_x", created_by_user_id=None, source="manual"
    )
    assert out.application is not None


async def test_auto_source_resets_failed_tasks_on_existing_app(tmp_path: Path) -> None:
    _media_root(tmp_path)
    db = FakeSession()
    job = _seed(db)
    db.rows["session_applications"] = [
        SessionApplication(
            id="sap_old",
            session_id="ses_x",
            job_id=job.id,
            status=SessionApplicationStatus.FAILED,
            overwrite=False,
        )
    ]
    db.rows["transcode_tasks"] = [
        TranscodeTask(
            id="txt_failed",
            session_application_id="sap_old",
            source_track_id="trk_1",
            status=TranscodeTaskStatus.FAILED,
            output_path="x.mkv",
            progress_pct=50,
            attempts=1,
            last_error="boom",
        )
    ]
    out = await apply_session_internal(
        db, job=job, session_id="ses_x", created_by_user_id=None, source="auto", hub=CapturingHub()
    )
    assert out.application is db.rows["session_applications"][0]
    assert out.idempotent is False  # a failed task was retried
    task = db.rows["transcode_tasks"][0]
    assert task.status == TranscodeTaskStatus.QUEUED
    assert task.last_error is None
    assert db.rows["session_applications"][0].status == SessionApplicationStatus.RUNNING


async def test_maybe_auto_apply_uses_pending_session_id(tmp_path: Path) -> None:
    _media_root(tmp_path)
    db = FakeSession()
    job = _seed(db)
    job.pending_session_id = "ses_x"
    db.rows["jobs"] = [job]
    hub = CapturingHub()
    await maybe_auto_apply_session(db, job, hub)
    assert any(e["event_type"] == "session.queued" for e in hub.events)


def _drive_default(db: FakeSession) -> None:
    db.rows["drives"] = [
        Drive(
            id="drv_x",
            hostname="h",
            device_path="/dev/sr0",
            status=DriveStatus.ONLINE,
            default_session_id="ses_x",
        )
    ]
    db.rows["config"] = [
        Config(
            id=1,
            auto_transcode_on_idle=True,
            auto_rip_on_insert=True,
            block_on_miss=True,
            default_retention_policy=__import__(
                "arm_common", fromlist=["RetentionPolicy"]
            ).RetentionPolicy.PRUNE_AFTER_SESSION,
        )
    ]


@pytest.mark.parametrize(
    "exc",
    [
        TemplateValidationError("bad template"),
        IntegrityError("stmt", {}, Exception("dup")),
        RuntimeError("kaboom"),
    ],
)
async def test_maybe_auto_apply_swallows_exceptions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, exc: Exception
) -> None:
    _media_root(tmp_path)
    db = FakeSession()
    job = _seed(db)
    _drive_default(db)

    async def _raise(*_a: Any, **_k: Any) -> None:
        raise exc

    monkeypatch.setattr(asx, "apply_session_internal", _raise)
    # Must not raise — the hook swallows everything and logs.
    await maybe_auto_apply_session(db, job, CapturingHub())


async def test_auto_retry_nonterminal_status_skips_reset(tmp_path: Path) -> None:
    """retried>0 but the existing app is still RUNNING (not terminal) → the
    status-reset block is skipped (141->148)."""
    _media_root(tmp_path)
    db = FakeSession()
    job = _seed(db)
    db.rows["session_applications"] = [
        SessionApplication(
            id="sap_run",
            session_id="ses_x",
            job_id=job.id,
            status=SessionApplicationStatus.RUNNING,
            overwrite=False,
        )
    ]
    db.rows["transcode_tasks"] = [
        TranscodeTask(
            id="txt_f",
            session_application_id="sap_run",
            source_track_id="trk_1",
            status=TranscodeTaskStatus.FAILED,
            output_path="x.mkv",
            progress_pct=0,
            attempts=1,
        )
    ]
    out = await apply_session_internal(
        db, job=job, session_id="ses_x", created_by_user_id=None, source="auto", hub=CapturingHub()
    )
    assert out.idempotent is False
    assert db.rows["session_applications"][0].status == SessionApplicationStatus.RUNNING


_COLLIDE_PATH = "Iron Man (2008)/Iron Man - plex-1080p-h-265.mkv"


async def test_overwrite_fs_only_collision_no_db_row(tmp_path: Path) -> None:
    """overwrite=True, output path exists on disk but the applying job has no
    session_applications at all yet → evict_colliding_tasks returns early
    on the `own_application_ids` guard (no prior application to scope to)."""
    _media_root(tmp_path)
    db = FakeSession()
    job = _seed(db)
    target = tmp_path / _COLLIDE_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("stale")
    out = await apply_session_internal(
        db, job=job, session_id="ses_x", overwrite=True, created_by_user_id=None, source="manual"
    )
    assert out.application is not None
    assert out.skipped_reason is None


async def test_overwrite_fs_only_collision_with_own_prior_application(tmp_path: Path) -> None:
    """overwrite=True, output path exists on disk (no DB task), but the
    applying job DOES have a prior session_application (for an unrelated
    path) → own_application_ids is non-empty, so the deeper `if not rows`
    early-return inside evict_colliding_tasks is the one that fires."""
    _media_root(tmp_path)
    db = FakeSession()
    job = _seed(db)
    db.rows["session_applications"] = [
        SessionApplication(
            id="sap_mine_prior",
            session_id="ses_x",
            job_id=job.id,
            status=SessionApplicationStatus.DONE,
            overwrite=False,
        )
    ]
    db.rows["transcode_tasks"] = [
        TranscodeTask(
            id="txt_unrelated",
            session_application_id="sap_mine_prior",
            source_track_id="trk_other",
            status=TranscodeTaskStatus.DONE,
            output_path="Other/unrelated.mkv",
            progress_pct=100,
            attempts=1,
        ),
    ]
    target = tmp_path / _COLLIDE_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("stale")
    out = await apply_session_internal(
        db, job=job, session_id="ses_x", overwrite=True, created_by_user_id=None, source="manual"
    )
    assert out.application is not None
    assert out.skipped_reason is None
    # The unrelated prior task is untouched.
    assert any(t.id == "txt_unrelated" for t in db.rows["transcode_tasks"])


async def test_overwrite_evicts_but_app_keeps_remaining_task(tmp_path: Path) -> None:
    """A same-job colliding DONE task is evicted; the app still has another
    task (a different output_path), so the app is not deleted (`remaining is
    not None` → continue)."""
    _media_root(tmp_path)
    db = FakeSession()
    job = _seed(db)
    db.rows["session_applications"] = [
        SessionApplication(
            id="sap_other",
            session_id="ses_other",
            job_id=job.id,
            status=SessionApplicationStatus.RUNNING,
            overwrite=False,
        )
    ]
    db.rows["transcode_tasks"] = [
        TranscodeTask(
            id="txt_collide",
            session_application_id="sap_other",
            source_track_id="trk_o1",
            status=TranscodeTaskStatus.DONE,
            output_path=_COLLIDE_PATH,
            progress_pct=100,
            attempts=1,
        ),
        TranscodeTask(
            id="txt_keep",
            session_application_id="sap_other",
            source_track_id="trk_o2",
            status=TranscodeTaskStatus.QUEUED,
            output_path="Other/keep.mkv",
            progress_pct=0,
            attempts=0,
        ),
    ]
    out = await apply_session_internal(
        db, job=job, session_id="ses_x", overwrite=True, created_by_user_id=None, source="manual"
    )
    assert out.application is not None
    # The other app survived because it still has txt_keep.
    assert any(a.id == "sap_other" for a in db.rows["session_applications"])
    assert not any(t.id == "txt_collide" for t in db.rows["transcode_tasks"])


async def test_evict_skips_application_deleted_before_cleanup() -> None:
    """The application was deleted between the task eviction and the cleanup
    (a concurrent delete), so the cleanup re-select finds nothing and there is
    nothing left to drop."""
    db = FakeSession()
    job = _seed(db)
    task = TranscodeTask(
        id="txt_collide",
        session_application_id="sap_gone",
        source_track_id="trk_o1",
        status=TranscodeTaskStatus.DONE,
        output_path=_COLLIDE_PATH,
        progress_pct=100,
        attempts=1,
    )
    db.rows["session_applications"] = [
        SessionApplication(
            id="sap_gone",
            session_id="ses_other",
            job_id=job.id,
            status=SessionApplicationStatus.RUNNING,
            overwrite=False,
        )
    ]
    db.rows["transcode_tasks"] = [task]

    async def flush_with_concurrent_delete() -> None:
        db.rows["session_applications"] = []

    db.flush = flush_with_concurrent_delete  # type: ignore[method-assign]

    await evict_colliding_tasks(db, [_COLLIDE_PATH], job_id=job.id)

    assert db.rows["transcode_tasks"] == []
    assert db.deleted == [task]


async def test_overwrite_evicts_only_same_job_tasks(tmp_path: Path) -> None:
    """Two jobs' applications collide on the same output_path. Applying job
    A with overwrite=True must not touch job B's task: the apply is skipped
    as a cross-job collision, and the collision row names job B."""
    _media_root(tmp_path)
    db = FakeSession()
    job_a = _seed(db)
    job_b_id = "job_01JZXR7K3M5Q8N4VWA0000000J"
    db.rows["session_applications"] = [
        SessionApplication(
            id="sap_b",
            session_id="ses_other",
            job_id=job_b_id,
            status=SessionApplicationStatus.DONE,
            overwrite=False,
        )
    ]
    db.rows["transcode_tasks"] = [
        TranscodeTask(
            id="txt_b",
            session_application_id="sap_b",
            source_track_id="trk_b1",
            status=TranscodeTaskStatus.DONE,
            output_path=_COLLIDE_PATH,
            progress_pct=100,
            attempts=1,
        ),
    ]
    out = await apply_session_internal(
        db, job=job_a, session_id="ses_x", overwrite=True, created_by_user_id=None, source="manual"
    )
    assert out.skipped_reason == "collisions"
    # Job B's task must survive untouched.
    assert any(t.id == "txt_b" for t in db.rows["transcode_tasks"])
    assert len(out.collisions) == 1
    assert out.collisions[0].existing_job_id == job_b_id


async def test_overwrite_unowned_collision_is_cross_job_not_evicted(tmp_path: Path) -> None:
    """A colliding task whose owning session_application is
    missing (existing_job_id=None — Postgres-unreachable via CASCADE in
    real life, but modeled reachable by the fake tier / find_collisions,
    e.g. a dangling session_application_id) must classify as CROSS-JOB, not
    same-job. Same-job eviction can neither refuse nor evict an unowned row
    safely, and letting it through would trip the output_path unique index
    on fan-out."""
    _media_root(tmp_path)
    db = FakeSession()
    job = _seed(db)
    db.rows["transcode_tasks"] = [
        TranscodeTask(
            id="txt_unowned",
            session_application_id="sap_missing",  # no matching session_applications row
            source_track_id="trk_o1",
            status=TranscodeTaskStatus.DONE,
            output_path=_COLLIDE_PATH,
            progress_pct=100,
            attempts=1,
        ),
    ]
    out = await apply_session_internal(
        db, job=job, session_id="ses_x", overwrite=True, created_by_user_id=None, source="manual"
    )
    assert out.skipped_reason == "collisions"
    # The unowned task must survive untouched — it was never evicted.
    assert any(t.id == "txt_unowned" for t in db.rows["transcode_tasks"])
    assert len(out.collisions) == 1
    assert out.collisions[0].existing_job_id is None


async def test_overwrite_mixed_collision_409_reports_full_collision_list(tmp_path: Path) -> None:
    """`overwrite=True` with BOTH a same-job and a cross-job
    collision must report the FULL collision list in the skip outcome, not
    only the cross-job subset — the cross-job subset is what blocks, but
    the body should still tell the whole truth about every colliding path.
    Two tracks (template includes {track} so each resolves a distinct
    path) each collide against a different owning job."""
    _media_root(tmp_path)
    db = FakeSession()
    job = _seed(db)
    db.rows["sessions"][0].output_path_template = "{title} ({year})/{title} - {track} - {transcode_slug}.{ext}"
    db.rows["tracks"].append(
        Track(
            id="trk_2",
            job_id=job.id,
            kind=TrackKind.VIDEO_TITLE,
            index=2,
            source_ref="2",
            expected_duration_seconds=8000,
            status=TrackStatus.DONE,
        )
    )
    path_1 = "Iron Man (2008)/Iron Man - 02 - plex-1080p-h-265.mkv"
    path_2 = "Iron Man (2008)/Iron Man - 03 - plex-1080p-h-265.mkv"
    other_job_id = "job_01JZXR7K3M5Q8N4VWA0000000J"
    db.rows["session_applications"] = [
        SessionApplication(
            id="sap_mine",
            session_id="ses_x",
            job_id=job.id,
            status=SessionApplicationStatus.DONE,
            overwrite=False,
        ),
        SessionApplication(
            id="sap_other_job",
            session_id="ses_other",
            job_id=other_job_id,
            status=SessionApplicationStatus.DONE,
            overwrite=False,
        ),
    ]
    db.rows["transcode_tasks"] = [
        TranscodeTask(
            id="txt_mine",
            session_application_id="sap_mine",
            source_track_id="trk_1",
            status=TranscodeTaskStatus.DONE,
            output_path=path_1,
            progress_pct=100,
            attempts=1,
        ),
        TranscodeTask(
            id="txt_other",
            session_application_id="sap_other_job",
            source_track_id="trk_2",
            status=TranscodeTaskStatus.DONE,
            output_path=path_2,
            progress_pct=100,
            attempts=1,
        ),
    ]

    out = await apply_session_internal(
        db, job=job, session_id="ses_x", overwrite=True, created_by_user_id=None, source="manual"
    )
    assert out.skipped_reason == "collisions"
    # Both rows must appear — not just the cross-job one.
    assert {c.existing_task_id for c in out.collisions} == {"txt_mine", "txt_other"}


async def test_same_job_overwrite_still_works(tmp_path: Path) -> None:
    """A single job re-applying with overwrite=True on its own colliding
    output_path still evicts and fans out — no skip."""
    _media_root(tmp_path)
    db = FakeSession()
    job = _seed(db)
    db.rows["session_applications"] = [
        SessionApplication(
            id="sap_mine",
            session_id="ses_x",
            job_id=job.id,
            status=SessionApplicationStatus.DONE,
            overwrite=False,
        )
    ]
    db.rows["transcode_tasks"] = [
        TranscodeTask(
            id="txt_mine",
            session_application_id="sap_mine",
            source_track_id="trk_1",
            status=TranscodeTaskStatus.DONE,
            output_path=_COLLIDE_PATH,
            progress_pct=100,
            attempts=1,
        ),
    ]
    out = await apply_session_internal(
        db, job=job, session_id="ses_x", overwrite=True, created_by_user_id=None, source="manual"
    )
    assert out.skipped_reason is None
    assert out.application is not None
    assert not any(t.id == "txt_mine" for t in db.rows["transcode_tasks"])
    assert len(out.tasks) == 1


async def test_drain_survives_a_failed_job_reload_after_rollback(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A drain failure rolls back and reloads the job; when that reload fails
    too, the hook still logs and returns [] instead of raising into rip-complete."""
    db = FakeSession()
    job = _seed(db)

    async def _raising_fan_out(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("boom: drain failed")

    async def _raising_refresh(_obj: object) -> None:
        raise RuntimeError("boom: reload failed")

    monkeypatch.setattr(sdx, "fan_out_waiting_identify_applications", _raising_fan_out)
    monkeypatch.setattr(db, "refresh", _raising_refresh)

    assert await sdx.drain_parked_applications_after_rip(db, job, CapturingHub()) == []  # type: ignore[arg-type]
    assert "after a failed drain failed" in caplog.text


async def test_auto_apply_off_logs_the_routed_session_it_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """With auto-apply off, a job left at ripped says in its log which default it did not apply."""
    _media_root(tmp_path)
    db = FakeSession()
    job = _seed(db)
    _drive_default(db)
    db.rows["config"][0].auto_transcode_on_idle = False
    applied: list[Any] = []

    async def _apply(*a: Any, **k: Any) -> None:
        applied.append(k)

    monkeypatch.setattr(asx, "apply_session_internal", _apply)
    caplog.set_level("INFO", logger="arm_backend.auto_session")

    await maybe_auto_apply_session(db, job, CapturingHub())

    records = [r for r in caplog.records if r.name == "arm_backend.auto_session" and r.levelname == "INFO"]
    assert len(records) == 1
    assert "auto-apply is off" in records[0].getMessage()
    assert "ses_x" in records[0].getMessage()
    assert records[0].job_id == job.id
    assert applied == []


def _live_application(db: FakeSession, job: Job) -> None:
    db.rows["session_applications"] = [
        SessionApplication(
            id="sap_live", session_id="ses_x", job_id=job.id, status=SessionApplicationStatus.RUNNING, overwrite=False
        )
    ]


def _unidentified(db: FakeSession, job: Job) -> None:
    job.metadata_json = {**(job.metadata_json or {}), "flags": {"unidentified": True}}


def _auto_apply_off(db: FakeSession, job: Job) -> None:
    db.rows["config"][0].auto_transcode_on_idle = False


@pytest.mark.parametrize(
    ("hold", "reason"),
    [
        (_live_application, "a session is already applied"),
        (_unidentified, "waiting for the disc to be identified"),
        (_auto_apply_off, "auto-apply is off"),
    ],
)
async def test_skipped_route_log_names_the_reason(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, hold: Any, reason: str
) -> None:
    """The one skipped-route line says why auto-apply held back, whichever reason it was."""
    _media_root(tmp_path)
    db = FakeSession()
    job = _seed(db)
    _drive_default(db)
    db.rows["config"][0].auto_transcode_on_idle = True
    hold(db, job)
    monkeypatch.setattr(asx, "apply_session_internal", _never_applied)
    caplog.set_level("INFO", logger="arm_backend.auto_session")

    await maybe_auto_apply_session(db, job, CapturingHub())

    records = [r for r in caplog.records if r.name == "arm_backend.auto_session" and r.levelname == "INFO"]
    assert [r.getMessage() for r in records] == [f"{reason}: routed session ses_x not applied"]


@pytest.mark.parametrize(
    ("disc_type", "reason"), [(DiscType.DVD, "waiting for the disc to be identified"), (DiscType.CD, None)]
)
async def test_only_a_video_disc_waits_for_identity_before_auto_apply(disc_type: DiscType, reason: str | None) -> None:
    """An unidentified DVD holds its auto-apply back for a match. An
    unidentified CD does not: its files are named with what is known."""
    db = FakeSession()
    job = _seed(db)
    job.disc_type = disc_type
    _unidentified(db, job)
    db.rows["config"] = [Config(id=1, auto_transcode_on_idle=True)]
    assert await auto_apply_held_back(db, job) == reason  # type: ignore[arg-type]


async def _never_applied(*_a: Any, **_k: Any) -> None:
    raise AssertionError("auto-apply applied a session it should have held back")


async def test_auto_apply_off_without_a_route_logs_nothing(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """An unrouted disc with auto-apply off adds no line."""
    _media_root(tmp_path)
    db = FakeSession()
    job = _seed(db)
    _drive_default(db)
    db.rows["config"][0].auto_transcode_on_idle = False
    db.rows["drives"][0].default_session_id = None
    caplog.set_level("INFO", logger="arm_backend.auto_session")

    await maybe_auto_apply_session(db, job, CapturingHub())

    assert [r for r in caplog.records if r.name == "arm_backend.auto_session"] == []
