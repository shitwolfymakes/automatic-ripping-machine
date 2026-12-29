"""Why a parked session application is held (#864): the auto apply's
park-until-encodable and the rip-complete drain record `parked_reason` and
`parked_detail`; queueing clears them; the drain honours the application's
own `overwrite`."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from arm_backend.auto_session import apply_session_internal
from arm_backend.path_template import TemplateValidationError
from arm_backend.session_drain import fan_out_waiting_identify_applications
from arm_backend.transcode_apply import compute_outputs
from arm_common import (
    Config,
    GpuVendor,
    Job,
    JobStatus,
    MediaType,
    ParkedReason,
    SessionApplication,
    SessionApplicationStatus,
    Track,
    TrackKind,
    TrackStatus,
    TranscodeTask,
    TranscodeTaskStatus,
)
from arm_common.enums import TenBitBehaviour
from arm_common.schemas import ParkedDetail
from tests._fakes import FakeSession
from tests.test_auto_session import CapturingHub, _add_vendor_pinned_session, _gpu, _seed, _set_media_root

pytestmark = pytest.mark.asyncio


def _parked(job: Job, *, session_id: str = "ses_x", **kw: object) -> SessionApplication:
    return SessionApplication(
        id="sap_parked",
        session_id=session_id,
        job_id=job.id,
        status=SessionApplicationStatus.WAITING_IDENTIFY,
        overwrite=kw.pop("overwrite", False),
        **kw,
    )


def _output_path(db: FakeSession, job: Job) -> str:
    (resolved,) = compute_outputs(job, db.rows["tracks"], db.rows["sessions"][0], db.rows["transcode_presets"][0])
    return resolved.output_path


def _put_on_disk(tmp_path: Path, rel: str) -> None:
    target = tmp_path / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("x")


async def _auto_apply(db: FakeSession, job: Job, session_id: str) -> SessionApplication:
    outcome = await apply_session_internal(
        db,
        job=job,
        session_id=session_id,
        overwrite=False,
        created_by_user_id=None,
        source="auto",
        hub=CapturingHub(),  # type: ignore[arg-type]
    )
    assert outcome.application is not None
    return outcome.application


async def test_auto_park_while_transcoding_is_off_records_the_reason(tmp_path: Path) -> None:
    _set_media_root(tmp_path)
    db = FakeSession()
    job = _seed(db)
    db.rows["config"] = [Config(id=1, transcode_enabled=False)]

    application = await _auto_apply(db, job, "ses_x")

    assert application.parked_reason == ParkedReason.TRANSCODE_DISABLED
    assert application.parked_detail is None


async def test_auto_park_for_an_unavailable_encoder_records_the_encoder(tmp_path: Path) -> None:
    _set_media_root(tmp_path)
    db = FakeSession()
    job = _seed(db)
    _add_vendor_pinned_session(db, encoder="qsv_h265")

    application = await _auto_apply(db, job, "ses_vendor")

    assert application.parked_reason == ParkedReason.ENCODER_UNAVAILABLE
    assert _stored_detail(application) == ParkedDetail(encoder="qsv_h265")


_SCHEMA_SETTINGS = {"common": {}, "encoders": {"x265": {"VideoPreset": "slow"}}}
_TEN_BIT_SETTINGS = {"common": {}, "encoders": {"nvenc_h265": {"bit_depth": 10}}}


def _require_ten_bit_on_an_eight_bit_gpu(db: FakeSession) -> None:
    _add_vendor_pinned_session(db, encoder="nvenc_h265", handbrake_settings=_TEN_BIT_SETTINGS)
    db.rows["gpus"] = [_gpu("gpu_nv", GpuVendor.NVENC, device_path="nvidia://0", encoder_kinds=["h265"])]
    db.rows["config"] = [Config(id=1, transcode_ten_bit=TenBitBehaviour.REQUIRE_10BIT)]


@pytest.mark.usefixtures("no_hb_schema")
async def test_auto_park_while_the_handbrake_schema_is_pending_records_no_facts(tmp_path: Path) -> None:
    _set_media_root(tmp_path)
    db = FakeSession()
    job = _seed(db)
    _add_vendor_pinned_session(db, encoder="any_h265", handbrake_settings=_SCHEMA_SETTINGS)

    application = await _auto_apply(db, job, "ses_vendor")

    assert application.parked_reason == ParkedReason.SCHEMA_PENDING
    assert application.parked_detail is None


async def test_auto_park_under_require_ten_bit_records_the_encoder(tmp_path: Path) -> None:
    _set_media_root(tmp_path)
    db = FakeSession()
    job = _seed(db)
    _require_ten_bit_on_an_eight_bit_gpu(db)

    application = await _auto_apply(db, job, "ses_vendor")

    assert application.parked_reason == ParkedReason.TEN_BIT_UNAVAILABLE
    assert _stored_detail(application) == ParkedDetail(encoder="nvenc_h265")


@pytest.mark.usefixtures("no_hb_schema")
async def test_drain_records_the_pending_handbrake_schema(tmp_path: Path) -> None:
    _set_media_root(tmp_path)
    db = FakeSession()
    job = _seed(db)
    _add_vendor_pinned_session(db, encoder="any_h265", handbrake_settings=_SCHEMA_SETTINGS)
    db.rows["session_applications"] = [_parked(job, session_id="ses_vendor")]

    await fan_out_waiting_identify_applications(db, job=job, hub=None)

    (app,) = db.rows["session_applications"]
    assert app.parked_reason == ParkedReason.SCHEMA_PENDING
    assert app.parked_detail is None


async def test_drain_records_the_require_ten_bit_hold(tmp_path: Path) -> None:
    _set_media_root(tmp_path)
    db = FakeSession()
    job = _seed(db)
    _require_ten_bit_on_an_eight_bit_gpu(db)
    db.rows["session_applications"] = [_parked(job, session_id="ses_vendor")]

    await fan_out_waiting_identify_applications(db, job=job, hub=None)

    (app,) = db.rows["session_applications"]
    assert app.parked_reason == ParkedReason.TEN_BIT_UNAVAILABLE
    assert _stored_detail(app) == ParkedDetail(encoder="nvenc_h265")


async def test_drain_records_transcode_disabled(tmp_path: Path) -> None:
    _set_media_root(tmp_path)
    db = FakeSession()
    job = _seed(db)
    db.rows["config"] = [Config(id=1, transcode_enabled=False)]
    db.rows["session_applications"] = [_parked(job)]

    await fan_out_waiting_identify_applications(db, job=job, hub=None)

    (app,) = db.rows["session_applications"]
    assert app.parked_reason == ParkedReason.TRANSCODE_DISABLED
    assert app.parked_detail is None


async def test_drain_records_the_unavailable_encoder(tmp_path: Path) -> None:
    _set_media_root(tmp_path)
    db = FakeSession()
    job = _seed(db)
    _add_vendor_pinned_session(db, encoder="qsv_h265")
    db.rows["session_applications"] = [_parked(job, session_id="ses_vendor")]

    await fan_out_waiting_identify_applications(db, job=job, hub=None)

    (app,) = db.rows["session_applications"]
    assert app.parked_reason == ParkedReason.ENCODER_UNAVAILABLE
    assert _stored_detail(app) == ParkedDetail(encoder="qsv_h265")


async def test_drain_records_on_disk_collisions(tmp_path: Path) -> None:
    _set_media_root(tmp_path)
    db = FakeSession()
    job = _seed(db)
    path = _output_path(db, job)
    _put_on_disk(tmp_path, path)
    db.rows["session_applications"] = [_parked(job)]

    (outcome,) = await fan_out_waiting_identify_applications(db, job=job, hub=None)

    assert outcome.skipped_reason == "collisions"
    (app,) = db.rows["session_applications"]
    assert app.status == SessionApplicationStatus.WAITING_IDENTIFY
    assert app.parked_reason == ParkedReason.COLLISIONS
    assert app.parked_detail["encoder"] is None
    assert app.parked_detail["collisions"] == [
        {
            "output_path": path,
            "existing_task_id": None,
            "on_filesystem": True,
            "reason": "on_disk",
            "existing_job_id": None,
            "existing_job": None,
            "track_ids": ["trk_1"],
            "cause": None,
        }
    ]


async def test_drain_records_the_job_holding_a_colliding_path(tmp_path: Path) -> None:
    _set_media_root(tmp_path)
    db = FakeSession()
    job = _seed(db)
    path = _output_path(db, job)
    db.rows["session_applications"] = [
        _parked(job),
        SessionApplication(
            id="sap_other",
            session_id="ses_x",
            job_id="job_other",
            status=SessionApplicationStatus.QUEUED,
            overwrite=False,
        ),
    ]
    db.rows["transcode_tasks"] = [
        TranscodeTask(
            id="tt_other",
            session_application_id="sap_other",
            source_track_id="trk_other",
            status=TranscodeTaskStatus.QUEUED,
            output_path=path,
            attempts=0,
            progress_pct=0,
        )
    ]

    await fan_out_waiting_identify_applications(db, job=job, hub=None)

    app = db.rows["session_applications"][0]
    assert app.parked_reason == ParkedReason.COLLISIONS
    (collision,) = app.parked_detail["collisions"]
    assert collision["reason"] == "existing_task"
    assert collision["existing_job_id"] == "job_other"


async def test_drain_honours_the_parked_overwrite(tmp_path: Path) -> None:
    """An application parked with overwrite (the pre-rip "Apply and
    overwrite") fans out over an on-disk file instead of staying parked."""
    _set_media_root(tmp_path)
    db = FakeSession()
    job = _seed(db)
    _put_on_disk(tmp_path, _output_path(db, job))
    db.rows["session_applications"] = [_parked(job, overwrite=True)]

    (outcome,) = await fan_out_waiting_identify_applications(db, job=job, hub=None)

    assert outcome.skipped_reason is None
    assert outcome.application.status == SessionApplicationStatus.QUEUED
    assert len(outcome.tasks) == 1


async def test_queueing_clears_the_reason(tmp_path: Path) -> None:
    """The GPU became usable: the redrain queues the work and the reason goes."""
    _set_media_root(tmp_path)
    db = FakeSession()
    job = _seed(db)
    _add_vendor_pinned_session(db, encoder="qsv_h265")
    db.rows["gpus"] = [_gpu()]
    db.rows["session_applications"] = [
        _parked(
            job,
            session_id="ses_vendor",
            parked_reason=ParkedReason.ENCODER_UNAVAILABLE,
            parked_detail={"encoder": "qsv_h265"},
        )
    ]

    (outcome,) = await fan_out_waiting_identify_applications(db, job=job, hub=None)

    assert outcome.application.status == SessionApplicationStatus.QUEUED
    assert outcome.application.parked_reason is None
    assert outcome.application.parked_detail is None


async def test_a_drain_held_for_another_reason_clears_a_stale_reason(tmp_path: Path) -> None:
    """Before the rip a drain parks it as not ripped yet, which says enough on its own."""
    _set_media_root(tmp_path)
    db = FakeSession()
    job = _seed(db, job_status=JobStatus.IDENTIFIED)
    db.rows["session_applications"] = [
        _parked(job, parked_reason=ParkedReason.TRANSCODE_DISABLED),
    ]

    (outcome,) = await fan_out_waiting_identify_applications(db, job=job, hub=None)

    assert outcome.skipped_reason == "no_tracks"
    assert outcome.application.parked_reason is None
    assert outcome.application.parked_detail is None


async def _manual_apply(db: FakeSession, job: Job, *, overwrite: bool = False) -> Any:
    return await apply_session_internal(
        db,
        job=job,
        session_id="ses_x",
        overwrite=overwrite,
        created_by_user_id=None,
        source="manual",
        hub=CapturingHub(),  # type: ignore[arg-type]
    )


@pytest.mark.parametrize("job_status", [JobStatus.IDENTIFIED, JobStatus.AWAITING_USER_ID])
async def test_pre_rip_manual_apply_warns_of_collisions(tmp_path: Path, job_status: JobStatus) -> None:
    _set_media_root(tmp_path)
    db = FakeSession()
    job = _seed(db, job_status=job_status)
    path = _output_path(db, job)
    _put_on_disk(tmp_path, path)

    outcome = await _manual_apply(db, job)

    assert outcome.application.status == SessionApplicationStatus.WAITING_IDENTIFY
    assert [(c.output_path, c.reason) for c in outcome.collisions] == [(path, "on_disk")]
    assert outcome.application.parked_reason is None


async def test_pre_rip_manual_apply_without_a_resolvable_path_warns_of_nothing(tmp_path: Path) -> None:
    """Before identify the template may not resolve yet (no year): the apply
    still parks, with no warning to give."""
    _set_media_root(tmp_path)
    db = FakeSession()
    job = _seed(db, job_status=JobStatus.AWAITING_USER_ID)
    job.year = None

    outcome = await _manual_apply(db, job)

    assert outcome.application.status == SessionApplicationStatus.WAITING_IDENTIFY
    assert outcome.collisions == []


@pytest.mark.parametrize("job_status", [JobStatus.IDENTIFIED, JobStatus.AWAITING_USER_ID])
async def test_repeat_pre_rip_apply_with_overwrite_sets_it_on_the_parked_row(
    tmp_path: Path, job_status: JobStatus
) -> None:
    _set_media_root(tmp_path)
    db = FakeSession()
    job = _seed(db, job_status=job_status)

    first = await _manual_apply(db, job)
    second = await _manual_apply(db, job, overwrite=True)

    assert second.idempotent is True
    assert second.application.id == first.application.id
    assert second.application.overwrite is True
    assert len(db.rows["session_applications"]) == 1


async def test_post_rip_reapply_with_overwrite_queues_the_parked_application(tmp_path: Path) -> None:
    """The job page's overwrite action on a collisions park re-applies the
    session: the parked row itself queues, so no stale park stays behind."""
    _set_media_root(tmp_path)
    db = FakeSession()
    job = _seed(db)
    path = _output_path(db, job)
    _put_on_disk(tmp_path, path)
    db.rows["session_applications"] = [
        _parked(job, parked_reason=ParkedReason.COLLISIONS, parked_detail={"encoder": None, "collisions": []})
    ]

    outcome = await _manual_apply(db, job, overwrite=True)

    assert outcome.skipped_reason is None
    assert outcome.application.id == "sap_parked"
    assert outcome.application.status == SessionApplicationStatus.QUEUED
    assert outcome.application.overwrite is True
    assert outcome.application.parked_reason is None
    assert len(outcome.tasks) == 1
    assert len(db.rows["session_applications"]) == 1


async def test_post_rip_reapply_without_overwrite_reports_the_collisions_on_the_parked_row(tmp_path: Path) -> None:
    _set_media_root(tmp_path)
    db = FakeSession()
    job = _seed(db)
    _put_on_disk(tmp_path, _output_path(db, job))
    db.rows["session_applications"] = [_parked(job)]

    outcome = await _manual_apply(db, job)

    assert outcome.skipped_reason == "collisions"
    assert outcome.application.id == "sap_parked"
    assert outcome.application.status == SessionApplicationStatus.WAITING_IDENTIFY


def _second_track(db: FakeSession, **kw: object) -> None:
    """A second ripped title: with the seeded template (no `{track}`) it resolves to the first one's path."""
    db.rows["tracks"].append(
        Track(
            id="trk_2",
            job_id=db.rows["jobs"][0].id,
            kind=TrackKind.VIDEO_TITLE,
            index=2,
            source_ref="2",
            expected_duration_seconds=7000,
            status=TrackStatus.DONE,
            **kw,
        )
    )


async def test_pre_rip_manual_apply_explains_a_duplicate_path(tmp_path: Path) -> None:
    _set_media_root(tmp_path)
    db = FakeSession()
    job = _seed(db, job_status=JobStatus.IDENTIFIED)
    _second_track(db)

    outcome = await _manual_apply(db, job)

    (collision,) = outcome.collisions
    assert collision.reason == "duplicate_in_request"
    assert collision.track_ids == ["trk_1", "trk_2"]
    assert collision.cause is not None
    assert collision.cause.field == "template"
    assert collision.cause.template_has_track_token is False


async def test_drain_records_why_tracks_share_a_path(tmp_path: Path) -> None:
    _set_media_root(tmp_path)
    db = FakeSession()
    job = _seed(db)
    for track in db.rows["tracks"]:
        track.custom_filename = "Disc"
        track.identity_provenance = {"custom_filename": "manual"}
    _second_track(db, custom_filename="Disc", identity_provenance={"custom_filename": "manual"})
    db.rows["session_applications"] = [_parked(job)]

    (outcome,) = await fan_out_waiting_identify_applications(db, job=job, hub=None)

    assert outcome.skipped_reason == "collisions"
    (app,) = db.rows["session_applications"]
    (collision,) = app.parked_detail["collisions"]
    assert collision["track_ids"] == ["trk_1", "trk_2"]
    assert collision["cause"] == {
        "field": "custom_filename",
        "source": "manual",
        "value": "Disc",
        "template_has_track_token": False,
        "cleared_example": "Iron Man (2008)/Iron Man - plex-1080p-h-265.mkv",
    }


def _stored_detail(app: SessionApplication) -> ParkedDetail:
    assert app.parked_detail is not None
    return ParkedDetail.model_validate(app.parked_detail)


def _audio_track(db: FakeSession) -> None:
    """A ripped audio track, which a movie session does not route."""
    db.rows["tracks"].append(
        Track(
            id="trk_audio",
            job_id=db.rows["jobs"][0].id,
            kind=TrackKind.AUDIO_TRACK,
            index=2,
            source_ref="2",
            status=TrackStatus.DONE,
        )
    )


@pytest.mark.parametrize(
    ("exclude_title", "add_audio", "excluded", "unrouted"),
    [(True, False, 1, 0), (True, True, 1, 1)],
)
async def test_drain_records_no_outputs_with_the_track_counts(
    tmp_path: Path, exclude_title: bool, add_audio: bool, excluded: int, unrouted: int
) -> None:
    _set_media_root(tmp_path)
    db = FakeSession()
    job = _seed(db)
    db.rows["tracks"][0].excluded = exclude_title
    if add_audio:
        _audio_track(db)
    db.rows["session_applications"] = [_parked(job)]

    (outcome,) = await fan_out_waiting_identify_applications(db, job=job, hub=None)

    assert outcome.skipped_reason == "no_outputs"
    (app,) = db.rows["session_applications"]
    assert app.parked_reason == ParkedReason.NO_OUTPUTS
    detail = _stored_detail(app)
    assert (detail.excluded_count, detail.unrouted_count) == (excluded, unrouted)
    assert detail.session_media_type == MediaType.MOVIE


async def test_drain_counts_only_unrouted_tracks_when_none_is_excluded(tmp_path: Path) -> None:
    _set_media_root(tmp_path)
    db = FakeSession()
    job = _seed(db)
    db.rows["tracks"] = []
    _audio_track(db)
    db.rows["session_applications"] = [_parked(job)]

    await fan_out_waiting_identify_applications(db, job=job, hub=None)

    detail = _stored_detail(db.rows["session_applications"][0])
    assert (detail.excluded_count, detail.unrouted_count) == (0, 1)


async def test_manual_apply_that_parks_with_no_outputs_records_the_same_note(tmp_path: Path) -> None:
    _set_media_root(tmp_path)
    db = FakeSession()
    job = _seed(db)
    db.rows["tracks"][0].excluded = True
    _audio_track(db)

    outcome = await _manual_apply(db, job)

    assert outcome.skipped_reason == "no_outputs"
    assert outcome.application.status == SessionApplicationStatus.WAITING_IDENTIFY
    assert outcome.application.parked_reason == ParkedReason.NO_OUTPUTS
    detail = _stored_detail(outcome.application)
    assert (detail.excluded_count, detail.unrouted_count) == (1, 1)
    assert detail.session_media_type == MediaType.MOVIE


async def test_drain_records_a_template_that_cannot_be_filled(tmp_path: Path) -> None:
    _set_media_root(tmp_path)
    db = FakeSession()
    job = _seed(db)
    job.year = None
    db.rows["session_applications"] = [_parked(job)]

    (outcome,) = await fan_out_waiting_identify_applications(db, job=job, hub=None)

    assert outcome.skipped_reason == "template"
    (app,) = db.rows["session_applications"]
    assert app.status == SessionApplicationStatus.WAITING_IDENTIFY
    assert app.parked_reason == ParkedReason.TEMPLATE
    detail = _stored_detail(app)
    assert detail.template_error == outcome.error_detail
    assert "token {year}" in (detail.template_error or "")


async def test_manual_reapply_with_a_template_that_cannot_be_filled_records_it(tmp_path: Path) -> None:
    _set_media_root(tmp_path)
    db = FakeSession()
    job = _seed(db)
    job.year = None
    db.rows["session_applications"] = [_parked(job)]

    with pytest.raises(TemplateValidationError):
        await _manual_apply(db, job)

    (app,) = db.rows["session_applications"]
    assert app.status == SessionApplicationStatus.WAITING_IDENTIFY
    assert app.parked_reason == ParkedReason.TEMPLATE
    assert "token {year}" in (_stored_detail(app).template_error or "")


async def test_drain_records_a_media_mismatch_with_both_types(tmp_path: Path) -> None:
    _set_media_root(tmp_path)
    db = FakeSession()
    job = _seed(db)
    job.media_type = MediaType.MUSIC
    db.rows["session_applications"] = [_parked(job)]

    (outcome,) = await fan_out_waiting_identify_applications(db, job=job, hub=None)

    assert outcome.skipped_reason == "media_mismatch"
    (app,) = db.rows["session_applications"]
    assert app.parked_reason == ParkedReason.MEDIA_MISMATCH
    detail = _stored_detail(app)
    assert (detail.job_media_type, detail.session_media_type) == (MediaType.MUSIC, MediaType.MOVIE)


async def test_manual_reapply_on_a_mismatched_job_records_it_on_the_parked_row(tmp_path: Path) -> None:
    _set_media_root(tmp_path)
    db = FakeSession()
    job = _seed(db)
    job.media_type = MediaType.MUSIC
    db.rows["session_applications"] = [_parked(job)]

    outcome = await _manual_apply(db, job)

    assert outcome.skipped_reason == "media_mismatch"
    (app,) = db.rows["session_applications"]
    assert app.parked_reason == ParkedReason.MEDIA_MISMATCH
    detail = _stored_detail(app)
    assert (detail.job_media_type, detail.session_media_type) == (MediaType.MUSIC, MediaType.MOVIE)


async def test_manual_apply_on_a_mismatched_job_parks_nothing(tmp_path: Path) -> None:
    _set_media_root(tmp_path)
    db = FakeSession()
    job = _seed(db)
    job.media_type = MediaType.MUSIC

    outcome = await _manual_apply(db, job)

    assert outcome.skipped_reason == "media_mismatch"
    assert outcome.application is None
    assert db.rows["session_applications"] == []


@pytest.mark.parametrize("missing", ["session", "rip_preset", "transcode_preset"])
async def test_drain_records_what_was_deleted(tmp_path: Path, missing: str) -> None:
    _set_media_root(tmp_path)
    db = FakeSession()
    job = _seed(db)
    if missing == "session":
        db.rows["sessions"] = []
    elif missing == "rip_preset":
        db.rows["rip_presets"] = []
    else:
        db.rows["transcode_presets"] = []
    db.rows["session_applications"] = [_parked(job)]

    (outcome,) = await fan_out_waiting_identify_applications(db, job=job, hub=None)

    assert outcome.skipped_reason == "session_missing"
    (app,) = db.rows["session_applications"]
    assert app.parked_reason == ParkedReason.SESSION_MISSING
    assert _stored_detail(app).missing == missing


async def test_a_later_drain_that_queues_clears_a_no_outputs_note(tmp_path: Path) -> None:
    _set_media_root(tmp_path)
    db = FakeSession()
    job = _seed(db)
    db.rows["session_applications"] = [
        _parked(
            job,
            parked_reason=ParkedReason.NO_OUTPUTS,
            parked_detail={"excluded_count": 1, "unrouted_count": 0, "session_media_type": "movie"},
        )
    ]

    (outcome,) = await fan_out_waiting_identify_applications(db, job=job, hub=None)

    assert outcome.skipped_reason is None
    assert outcome.application.status == SessionApplicationStatus.QUEUED
    assert outcome.application.parked_reason is None
    assert outcome.application.parked_detail is None
