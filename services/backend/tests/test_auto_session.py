"""Direct tests for `apply_session_internal` covering both source values."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any


import pytest
from sqlalchemy import Select

from arm_backend.auto_session import (
    ApplySessionOutcome,
    EncodeRefusal,
    SessionNotFoundError,
    apply_session_internal,
    encode_gate_refusal,
    load_rip_preset,
    media_mismatch_detail,
)
from arm_backend.session_drain import fan_out_waiting_identify_applications
from arm_common import (
    Config,
    ContainerFormat,
    DiscType,
    Gpu,
    GpuVendor,
    Job,
    JobStatus,
    MediaType,
    OutputMode,
    ParkedReason,
    RipPreset,
    Session,
    SessionApplication,
    SessionApplicationStatus,
    Track,
    TrackKind,
    TrackSelection,
    TrackStatus,
    TranscodePreset,
    TranscodeTask,
    TranscodeTaskStatus,
    TranscodeTool,
)
from arm_common.enums import TenBitBehaviour

from tests._fakes import FakeSession
from tests._logs import LineCapture


class CapturingHub:
    """Records emit calls without touching websockets or the events table."""

    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    async def emit(
        self,
        topic: str,
        event_type: str,
        payload: dict[str, Any],
        *,
        persist: bool = True,
        job_id: str | None = None,
        track_id: str | None = None,
        session: Any = None,
    ) -> None:
        self.events.append(
            {
                "topic": topic,
                "event_type": event_type,
                "payload": payload,
                "job_id": job_id,
                "track_id": track_id,
            }
        )


def _seed(db: FakeSession, *, job_status: JobStatus = JobStatus.RIPPED) -> Job:
    job = Job(
        id="job_01JZXR7K3M5Q8N4VWA00000001",
        drive_id="drv_x",
        disc_type=DiscType.DVD,
        title="Iron Man",
        year=2008,
        status=job_status,
        metadata_json={},
    )
    db.rows["jobs"] = [job]
    db.rows["rip_presets"] = [
        RipPreset(
            id="rpr_x",
            name="Movie main",
            media_type=MediaType.MOVIE,
            is_builtin=True,
            track_selection=TrackSelection.MAIN_FEATURE,
            output_mode=OutputMode.TRACKS,
        )
    ]
    db.rows["transcode_presets"] = [
        TranscodePreset(
            id="tpr_x",
            name="Plex 1080p H.265",
            media_type=MediaType.MOVIE,
            is_builtin=True,
            tool=TranscodeTool.HANDBRAKE,
            container=ContainerFormat.MKV,
            encoder="preset",
        )
    ]
    db.rows["sessions"] = [
        Session(
            id="ses_x",
            name="My Plex",
            media_type=MediaType.MOVIE,
            is_builtin=False,
            rip_preset_id="rpr_x",
            transcode_preset_id="tpr_x",
            output_path_template="{title} ({year})/{title} - {transcode_slug}.{ext}",
        )
    ]
    db.rows["tracks"] = [
        Track(
            id="trk_1",
            job_id="job_01JZXR7K3M5Q8N4VWA00000001",
            kind=TrackKind.VIDEO_TITLE,
            index=1,
            source_ref="1",
            expected_duration_seconds=8000,
            status=TrackStatus.DONE,
        )
    ]
    db.rows["transcode_tasks"] = []
    db.rows["session_applications"] = []
    return job


def _set_media_root(tmp_path: Path) -> None:
    from arm_backend import config as bcfg

    bcfg.settings.MEDIA_ROOT = str(tmp_path)


def _gpu(gpu_id: str = "gpu_1", vendor: GpuVendor = GpuVendor.QSV, **kw: object) -> Gpu:
    defaults: dict = {
        "id": gpu_id,
        "vendor": vendor,
        "device_path": "/dev/dri/renderD128",
        "encoder_kinds": ["h264", "h265"],
        "enabled": True,
        "probed_at": datetime(2026, 9, 26, 12, 0, tzinfo=UTC),
    }
    defaults.update(kw)
    return Gpu(**defaults)


def _add_vendor_pinned_session(
    db: FakeSession, *, encoder: str, handbrake_settings: dict[str, Any] | None = None
) -> None:
    db.rows["transcode_presets"].append(
        TranscodePreset(
            id="tpr_vendor",
            name="QSV H.265",
            media_type=MediaType.MOVIE,
            is_builtin=True,
            tool=TranscodeTool.HANDBRAKE,
            container=ContainerFormat.MKV,
            encoder=encoder,
            handbrake_settings=handbrake_settings,
        )
    )
    db.rows["sessions"].append(
        Session(
            id="ses_vendor",
            name="QSV H.265",
            media_type=MediaType.MOVIE,
            is_builtin=False,
            rip_preset_id="rpr_x",
            transcode_preset_id="tpr_vendor",
            output_path_template="{title} ({year})/{title} - {transcode_slug}.{ext}",
        )
    )


@pytest.mark.asyncio
async def test_load_rip_preset_returns_the_sessions_preset() -> None:
    db = FakeSession()
    _seed(db)

    preset = await load_rip_preset(db, db.rows["sessions"][0])

    assert preset is not None
    assert preset.id == "rpr_x"


@pytest.mark.asyncio
async def test_load_rip_preset_returns_none_for_a_dangling_id() -> None:
    db = FakeSession()
    _seed(db)
    db.rows["rip_presets"] = []

    assert await load_rip_preset(db, db.rows["sessions"][0]) is None


@pytest.mark.asyncio
async def test_direct_apply_selects_the_rip_preset_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The apply loads the rip preset once and hands it to the fan-out."""
    _set_media_root(tmp_path)
    db = FakeSession()
    job = _seed(db)
    rip_preset_selects: list[object] = []
    execute = db.execute

    async def counting_execute(stmt: Any) -> Any:
        if isinstance(stmt, Select) and stmt.get_final_froms()[0] is RipPreset.__table__:
            rip_preset_selects.append(stmt)
        return await execute(stmt)

    monkeypatch.setattr(db, "execute", counting_execute)

    outcome = await apply_session_internal(
        db,
        job=job,
        session_id="ses_x",
        overwrite=False,
        created_by_user_id=None,
        source="manual",
        hub=CapturingHub(),  # type: ignore[arg-type]
    )

    assert outcome.skipped_reason is None
    assert len(rip_preset_selects) == 1


@pytest.mark.asyncio
async def test_manual_source_emits_session_queued(tmp_path: Path) -> None:
    _set_media_root(tmp_path)
    db = FakeSession()
    job = _seed(db)
    hub = CapturingHub()

    outcome = await apply_session_internal(
        db,
        job=job,
        session_id="ses_x",
        overwrite=False,
        created_by_user_id=None,
        source="manual",
        hub=hub,  # type: ignore[arg-type]
    )

    assert outcome.application is not None
    assert outcome.application.status == SessionApplicationStatus.QUEUED
    assert len(outcome.tasks) == 1
    assert outcome.idempotent is False
    assert outcome.skipped_reason is None
    assert len(hub.events) == 1
    evt = hub.events[0]
    assert evt["topic"] == "session.events"
    assert evt["event_type"] == "session.queued"
    assert evt["payload"]["source"] == "manual"
    assert evt["payload"]["job_id"] == "job_01JZXR7K3M5Q8N4VWA00000001"
    assert evt["payload"]["task_count"] == 1


@pytest.mark.asyncio
async def test_auto_source_emits_with_auto_marker(tmp_path: Path) -> None:
    _set_media_root(tmp_path)
    db = FakeSession()
    job = _seed(db)
    hub = CapturingHub()

    outcome = await apply_session_internal(
        db,
        job=job,
        session_id="ses_x",
        overwrite=False,
        created_by_user_id=None,
        source="auto",
        hub=hub,  # type: ignore[arg-type]
    )

    assert outcome.application is not None
    assert hub.events[0]["payload"]["source"] == "auto"


@pytest.mark.asyncio
async def test_idempotent_reapply_does_not_re_emit(tmp_path: Path) -> None:
    _set_media_root(tmp_path)
    db = FakeSession()
    job = _seed(db)
    db.rows["session_applications"] = [
        SessionApplication(
            id="sap_existing",
            session_id="ses_x",
            job_id="job_01JZXR7K3M5Q8N4VWA00000001",
            status=SessionApplicationStatus.QUEUED,
            overwrite=False,
        )
    ]
    db.rows["transcode_tasks"] = [
        TranscodeTask(
            id="txt_existing",
            session_application_id="sap_existing",
            source_track_id="trk_1",
            status=TranscodeTaskStatus.QUEUED,
            output_path="Iron Man (2008)/Iron Man - plex-1080p-h-265.mkv",
        )
    ]
    hub = CapturingHub()

    outcome = await apply_session_internal(
        db,
        job=job,
        session_id="ses_x",
        overwrite=False,
        created_by_user_id=None,
        # Auto-source keeps the (session, job) idempotency contract — repeated
        # rip-complete events for the same disc shouldn't fan out duplicate
        # applications. Manual is intentionally non-idempotent (covered in
        # test_apply_session.py).
        source="auto",
        hub=hub,  # type: ignore[arg-type]
    )

    assert outcome.idempotent is True
    assert outcome.application is not None
    assert outcome.application.id == "sap_existing"
    assert hub.events == []


@pytest.mark.asyncio
async def test_collision_returns_skipped_reason_without_raising(tmp_path: Path) -> None:
    _set_media_root(tmp_path)
    db = FakeSession()
    job = _seed(db)
    db.rows["transcode_tasks"] = [
        TranscodeTask(
            id="txt_other",
            session_application_id="sap_other",
            source_track_id="trk_other",
            status=TranscodeTaskStatus.QUEUED,
            output_path="Iron Man (2008)/Iron Man - plex-1080p-h-265.mkv",
        )
    ]
    hub = CapturingHub()

    outcome = await apply_session_internal(
        db,
        job=job,
        session_id="ses_x",
        overwrite=False,
        created_by_user_id=None,
        source="auto",
        hub=hub,  # type: ignore[arg-type]
    )

    assert outcome.application is None
    assert outcome.skipped_reason == "collisions"
    assert len(outcome.collisions) == 1
    assert hub.events == []


@pytest.mark.asyncio
async def test_unknown_session_raises(tmp_path: Path) -> None:
    _set_media_root(tmp_path)
    db = FakeSession()
    job = _seed(db)

    with pytest.raises(SessionNotFoundError):
        await apply_session_internal(
            db,
            job=job,
            session_id="ses_does_not_exist",
            overwrite=False,
            created_by_user_id=None,
            source="auto",
            hub=None,
        )


@pytest.mark.asyncio
async def test_fan_out_skips_on_media_mismatch(tmp_path: Path) -> None:
    """A session routed/applied against a job whose identified
    media_type disagrees (e.g. a movie session on a music CD job) must not
    fan out any tasks — it's a first-class skip, not an empty-fan-out that
    later gets orphan-swept as a fake crash."""
    _set_media_root(tmp_path)
    db = FakeSession()
    job = _seed(db)
    job.media_type = MediaType.MUSIC
    db.rows["sessions"][0].media_type = MediaType.MOVIE
    hub = CapturingHub()

    outcome = await apply_session_internal(
        db,
        job=job,
        session_id="ses_x",
        overwrite=False,
        created_by_user_id=None,
        source="auto",
        hub=hub,  # type: ignore[arg-type]
    )

    assert outcome.skipped_reason == "media_mismatch"
    assert outcome.tasks == []
    assert hub.events == []
    # Hard-stop error (like collisions), not a park: no new
    # session_application row was created for this fresh apply.
    assert outcome.application is None
    assert db.rows["session_applications"] == []


@pytest.mark.asyncio
async def test_fan_out_proceeds_for_tv_session_on_movie_job(tmp_path: Path) -> None:
    """Movie and tv are the same track kind (VIDEO_TITLE) — compatible,
    not a mismatch."""
    _set_media_root(tmp_path)
    db = FakeSession()
    job = _seed(db)
    job.media_type = MediaType.MOVIE
    db.rows["sessions"][0].media_type = MediaType.TV
    hub = CapturingHub()

    outcome = await apply_session_internal(
        db,
        job=job,
        session_id="ses_x",
        overwrite=False,
        created_by_user_id=None,
        source="manual",
        hub=hub,  # type: ignore[arg-type]
    )

    assert outcome.skipped_reason is None
    assert len(outcome.tasks) == 1


@pytest.mark.asyncio
async def test_fan_out_proceeds_for_iso_session_on_movie_job(tmp_path: Path) -> None:
    """An iso/data session consumes a dump of any video disc — no
    identified job is ever `iso`, so this must not dead-end as a mismatch."""
    _set_media_root(tmp_path)
    db = FakeSession()
    job = _seed(db)
    job.media_type = MediaType.MOVIE
    db.rows["sessions"][0].media_type = MediaType.ISO
    hub = CapturingHub()

    outcome = await apply_session_internal(
        db,
        job=job,
        session_id="ses_x",
        overwrite=False,
        created_by_user_id=None,
        source="auto",
        hub=hub,  # type: ignore[arg-type]
    )

    assert outcome.skipped_reason is None
    assert len(outcome.tasks) == 1


@pytest.mark.asyncio
async def test_mismatch_skipped_when_job_media_type_unknown(tmp_path: Path) -> None:
    """The guard only fires when BOTH sides declare a media_type. A job
    that hasn't been identified yet (media_type=None) can't disagree with
    anything, so fan-out proceeds normally."""
    _set_media_root(tmp_path)
    db = FakeSession()
    job = _seed(db)
    job.media_type = None
    db.rows["sessions"][0].media_type = MediaType.MOVIE
    hub = CapturingHub()

    outcome = await apply_session_internal(
        db,
        job=job,
        session_id="ses_x",
        overwrite=False,
        created_by_user_id=None,
        source="manual",
        hub=hub,  # type: ignore[arg-type]
    )

    assert outcome.skipped_reason is None
    assert len(outcome.tasks) == 1


def _add_backup_session(db: FakeSession) -> None:
    """The built-in "Blu-ray: Decrypted backup" session: a FOLDER rip preset
    and the passthrough transcode preset, filing the title folder."""
    db.rows["rip_presets"].append(
        RipPreset(
            id="rpr_builtin_bd_backup",
            name="Blu-ray: Decrypted backup",
            media_type=MediaType.ISO,
            is_builtin=True,
            track_selection=TrackSelection.ALL_TRACKS,
            output_mode=OutputMode.FOLDER,
        )
    )
    db.rows["transcode_presets"].append(
        TranscodePreset(
            id="tpr_builtin_iso_passthrough",
            name="ISO passthrough",
            media_type=MediaType.ISO,
            is_builtin=True,
            tool=TranscodeTool.NONE,
            container=ContainerFormat.MKV,
        )
    )
    db.rows["sessions"].append(
        Session(
            id="ses_builtin_bd_backup",
            name="Blu-ray: Decrypted backup",
            media_type=MediaType.ISO,
            is_builtin=True,
            rip_preset_id="rpr_builtin_bd_backup",
            transcode_preset_id="tpr_builtin_iso_passthrough",
            output_path_template="{title} ({year?})",
        )
    )


async def _apply_backup(db: FakeSession, job: Job, hub: CapturingHub) -> Any:
    return await apply_session_internal(
        db,
        job=job,
        session_id="ses_builtin_bd_backup",
        overwrite=False,
        created_by_user_id=None,
        source="manual",
        hub=hub,  # type: ignore[arg-type]
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("excluded_backup", [False, True])
async def test_backup_session_on_a_job_ripped_as_titles_is_a_media_mismatch(
    tmp_path: Path, excluded_backup: bool
) -> None:
    """The backup session files a disc backup folder. On a job ripped as
    titles it would file the .mkv as an extension-less "Title (Year)" file,
    so it is skipped as a media mismatch and fans out nothing. An excluded
    backup track counts as none."""
    _set_media_root(tmp_path)
    db = FakeSession()
    job = _seed(db)
    job.disc_type = DiscType.BLURAY
    job.media_type = MediaType.MOVIE
    _add_backup_session(db)
    if excluded_backup:
        db.rows["tracks"].append(
            Track(
                id="trk_b",
                job_id=job.id,
                kind=TrackKind.DISC_BACKUP,
                index=2,
                source_ref="backup",
                status=TrackStatus.DONE,
                excluded=True,
            )
        )
    hub = CapturingHub()

    outcome = await _apply_backup(db, job, hub)

    assert outcome.skipped_reason == "media_mismatch"
    assert outcome.error_detail is not None
    assert "no backup track" in outcome.error_detail
    assert outcome.tasks == []
    assert outcome.application is None
    assert db.rows["session_applications"] == []
    assert db.rows["transcode_tasks"] == []
    assert hub.events == []


@pytest.mark.asyncio
async def test_backup_session_on_a_backed_up_job_fans_out_one_task(tmp_path: Path) -> None:
    _set_media_root(tmp_path)
    db = FakeSession()
    job = _seed(db)
    job.disc_type = DiscType.BLURAY
    job.media_type = MediaType.MOVIE
    _add_backup_session(db)
    db.rows["tracks"] = [
        Track(
            id="trk_b",
            job_id=job.id,
            kind=TrackKind.DISC_BACKUP,
            index=1,
            source_ref="backup",
            status=TrackStatus.DONE,
        )
    ]
    hub = CapturingHub()

    outcome = await _apply_backup(db, job, hub)

    assert outcome.skipped_reason is None
    assert [t.output_path for t in outcome.tasks] == ["Iron Man (2008)"]


@pytest.mark.asyncio
async def test_backup_session_applied_before_the_rip_still_parks(tmp_path: Path) -> None:
    """Before the rip there is no backup track to look for yet: the apply
    parks for the rip-complete fan-out, as any session does."""
    _set_media_root(tmp_path)
    db = FakeSession()
    job = _seed(db, job_status=JobStatus.IDENTIFIED)
    job.disc_type = DiscType.BLURAY
    _add_backup_session(db)
    db.rows["tracks"] = []
    hub = CapturingHub()

    outcome = await _apply_backup(db, job, hub)

    assert outcome.skipped_reason == "no_tracks"
    assert outcome.tasks == []


@pytest.mark.asyncio
async def test_parked_backup_session_on_a_job_ripped_as_titles_is_a_media_mismatch_at_drain(
    tmp_path: Path,
) -> None:
    """Applied before the rip, the backup session parks; the rip then runs as
    titles. The drain (resolve fan-out, rip-complete, redrain) must refuse it
    like the post-rip apply does, not file title_t01.mkv as an extension-less
    "Iron Man (2008)" file."""
    _set_media_root(tmp_path)
    db = FakeSession()
    job = _seed(db)  # ripped, one VIDEO_TITLE track
    _add_backup_session(db)
    parked = SessionApplication(
        id="sap_backup",
        session_id="ses_builtin_bd_backup",
        job_id=job.id,
        status=SessionApplicationStatus.WAITING_IDENTIFY,
        overwrite=False,
    )
    db.rows["session_applications"] = [parked]
    hub = CapturingHub()

    outcomes = await fan_out_waiting_identify_applications(db, job=job, hub=hub)  # type: ignore[arg-type]

    assert [(o.skipped_reason, o.tasks) for o in outcomes] == [("media_mismatch", [])]
    assert outcomes[0].error_detail is not None and "no backup track" in outcomes[0].error_detail
    assert parked.status == SessionApplicationStatus.WAITING_IDENTIFY
    assert parked.parked_reason == ParkedReason.NO_BACKUP_TRACK
    assert parked.parked_detail is None
    assert db.rows["transcode_tasks"] == []


def test_media_mismatch_detail_survives_raw_string_media_type() -> None:
    """A forward-compat row can load `media_type` as a raw `str` instead
    of a `MediaType` member. `media_mismatch_detail` must render it via
    `enum_value_str`, not `.value`, or a stray string yields an
    AttributeError 500 instead of the intended 422."""
    job = Job(
        id="job_x",
        drive_id="drv_x",
        disc_type=DiscType.DVD,
        status=JobStatus.RIPPED,
        metadata_json={},
        media_type="movie",  # type: ignore[arg-type] — simulating a raw-string load
    )
    sess = Session(
        id="ses_x",
        name="S",
        media_type="future_type",  # type: ignore[arg-type]
        rip_preset_id="rpr_x",
        output_path_template="{title}",
    )
    detail = media_mismatch_detail(job, sess)
    assert "movie" in detail
    assert "future_type" in detail
    assert "not compatible with" in detail


@pytest.mark.asyncio
async def test_awaiting_user_id_parks_as_waiting_identify(tmp_path: Path) -> None:
    _set_media_root(tmp_path)
    db = FakeSession()
    job = _seed(db, job_status=JobStatus.AWAITING_USER_ID)
    hub = CapturingHub()

    outcome = await apply_session_internal(
        db,
        job=job,
        session_id="ses_x",
        overwrite=False,
        created_by_user_id=None,
        source="manual",
        hub=hub,  # type: ignore[arg-type]
    )

    assert outcome.application is not None
    assert outcome.application.status == SessionApplicationStatus.WAITING_IDENTIFY
    assert outcome.tasks == []
    # No transcode tasks fanned out → no session.queued emit (the dropdown
    # value sits idle until the user resolves identity).
    assert hub.events == []


async def _manual_apply(db: FakeSession, job: Job) -> Any:
    return await apply_session_internal(
        db,
        job=job,
        session_id="ses_x",
        overwrite=False,
        created_by_user_id=None,
        source="manual",
        hub=CapturingHub(),  # type: ignore[arg-type]
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("job_status", "skipped_reason"),
    [(JobStatus.IDENTIFIED, "no_tracks"), (JobStatus.AWAITING_USER_ID, None)],
)
async def test_repeat_manual_park_returns_the_parked_row(
    tmp_path: Path, job_status: JobStatus, skipped_reason: str | None
) -> None:
    """A second manual apply of the same session before the rip (or
    before identify) returns the already-parked row instead of parking a
    duplicate that the drain would later leave stuck on `collisions`."""
    _set_media_root(tmp_path)
    db = FakeSession()
    job = _seed(db, job_status=job_status)

    first = await _manual_apply(db, job)
    second = await _manual_apply(db, job)

    assert first.idempotent is False
    assert second.idempotent is True
    assert second.skipped_reason == skipped_reason
    assert second.application is not None and first.application is not None
    assert second.application.id == first.application.id
    assert len(db.rows["session_applications"]) == 1


@pytest.mark.asyncio
async def test_repeat_post_rip_apply_with_no_outputs_returns_the_parked_row(tmp_path: Path) -> None:
    """Two post-rip applies whose tracks resolve no outputs leave one parked
    row, and both calls return it: a twin would stay waiting forever."""
    _set_media_root(tmp_path)
    db = FakeSession()
    job = _seed(db)
    db.rows["tracks"][0].excluded = True

    first = await _manual_apply(db, job)
    second = await _manual_apply(db, job)

    assert first.skipped_reason == second.skipped_reason == "no_outputs"
    assert first.idempotent is False
    assert second.idempotent is True
    assert first.application is not None and second.application is not None
    assert second.application.id == first.application.id
    assert len(db.rows["session_applications"]) == 1


@pytest.mark.asyncio
async def test_auto_lookup_tolerates_duplicate_rows(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Duplicate parked rows must not make the auto
    idempotency lookup raise MultipleResultsFound; it takes the first."""
    from sqlalchemy.exc import MultipleResultsFound

    from tests import _fakes

    def _strict_one_or_none(self: Any) -> Any | None:
        # The fake returns rows[0]; make it raise like the real Result does.
        if len(self.rows) > 1:
            raise MultipleResultsFound()
        return self.rows[0] if self.rows else None

    monkeypatch.setattr(_fakes._Result, "scalar_one_or_none", _strict_one_or_none)
    _set_media_root(tmp_path)
    db = FakeSession()
    job = _seed(db)
    db.rows["session_applications"] = [
        SessionApplication(
            id=f"sap_{n}",
            session_id="ses_x",
            job_id=job.id,
            status=SessionApplicationStatus.WAITING_IDENTIFY,
            overwrite=False,
        )
        for n in (1, 2)
    ]

    outcome = await apply_session_internal(
        db,
        job=job,
        session_id="ses_x",
        overwrite=False,
        created_by_user_id=None,
        source="auto",
        hub=CapturingHub(),  # type: ignore[arg-type]
    )

    assert outcome.application is not None
    assert outcome.application.id == "sap_1"


@pytest.mark.asyncio
async def test_auto_apply_of_encode_session_parks_while_transcoding_is_off(tmp_path: Path) -> None:
    """#607: rip-complete's auto apply of an encode session with transcoding
    switched off parks a WAITING_IDENTIFY application (no tasks, no WS event),
    so switching transcoding back on promotes it. It used to skip and persist
    nothing, which left the rip in /raw with nothing to pick it up."""
    _set_media_root(tmp_path)
    db = FakeSession()
    job = _seed(db)
    db.rows["config"] = [Config(id=1, transcode_enabled=False)]
    hub = CapturingHub()

    outcome = await apply_session_internal(
        db,
        job=job,
        session_id="ses_x",
        overwrite=False,
        created_by_user_id=None,
        source="auto",
        hub=hub,  # type: ignore[arg-type]
    )

    assert outcome.skipped_reason is None
    assert outcome.application is not None
    assert outcome.application.status == SessionApplicationStatus.WAITING_IDENTIFY
    assert [a.session_id for a in db.rows["session_applications"]] == ["ses_x"]
    assert outcome.tasks == []
    assert db.rows["transcode_tasks"] == []
    assert hub.events == []


@pytest.mark.asyncio
async def test_auto_apply_of_encode_session_on_a_ripper_only_box_skips_and_creates_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A deployment that cannot transcode never will without a re-install, so
    parking there would show a job as waiting forever: the skip stays."""
    from arm_backend import config as bcfg

    _set_media_root(tmp_path)
    monkeypatch.setattr(bcfg.settings, "ARM_TRANSCODE_CAPABLE", False)
    monkeypatch.setattr(bcfg.settings, "ARM_TRANSCODE_DOCKER_HOST", "")
    db = FakeSession()
    job = _seed(db)
    db.rows["config"] = [Config(id=1, transcode_enabled=True)]

    outcome = await apply_session_internal(
        db,
        job=job,
        session_id="ses_x",
        overwrite=False,
        created_by_user_id=None,
        source="auto",
        hub=CapturingHub(),  # type: ignore[arg-type]
    )

    assert outcome.skipped_reason == "transcode_disabled"
    assert outcome.application is None
    assert db.rows["session_applications"] == []


@pytest.mark.asyncio
async def test_manual_apply_of_encode_session_is_still_refused_while_transcoding_is_off(tmp_path: Path) -> None:
    """Only the unattended rip-complete apply parks; a click on Apply keeps its 422."""
    _set_media_root(tmp_path)
    db = FakeSession()
    job = _seed(db)
    db.rows["config"] = [Config(id=1, transcode_enabled=False)]

    outcome = await apply_session_internal(
        db,
        job=job,
        session_id="ses_x",
        overwrite=False,
        created_by_user_id=None,
        source="manual",
        hub=CapturingHub(),  # type: ignore[arg-type]
    )

    assert outcome.skipped_reason == "transcode_disabled"
    assert db.rows["session_applications"] == []


@pytest.mark.asyncio
async def test_fan_out_parks_encode_application_but_promotes_passthrough_when_disabled(tmp_path: Path) -> None:
    """`fan_out_waiting_identify_applications` (resolve's promotion pass):
    with the toggle off, a parked encode-preset application stays in
    WAITING_IDENTIFY with `skipped_reason="transcode_disabled"`, while a
    parked passthrough application on the same job promotes to QUEUED."""
    _set_media_root(tmp_path)
    db = FakeSession()
    job = _seed(db)
    db.rows["transcode_presets"].append(
        TranscodePreset(
            id="tpr_pass",
            name="Passthrough",
            media_type=MediaType.MOVIE,
            is_builtin=True,
            tool=TranscodeTool.NONE,
            container=ContainerFormat.MKV,
            encoder="preset",
        )
    )
    db.rows["sessions"].append(
        Session(
            id="ses_pass",
            name="Passthrough",
            media_type=MediaType.MOVIE,
            is_builtin=False,
            rip_preset_id="rpr_x",
            transcode_preset_id="tpr_pass",
            output_path_template="{title} ({year})/{title} - {transcode_slug}.{ext}",
        )
    )
    db.rows["session_applications"] = [
        SessionApplication(
            id="sap_encode",
            session_id="ses_x",
            job_id=job.id,
            status=SessionApplicationStatus.WAITING_IDENTIFY,
            overwrite=False,
        ),
        SessionApplication(
            id="sap_pass",
            session_id="ses_pass",
            job_id=job.id,
            status=SessionApplicationStatus.WAITING_IDENTIFY,
            overwrite=False,
        ),
    ]
    db.rows["config"] = [Config(id=1, transcode_enabled=False)]
    hub = CapturingHub()

    outcomes = await fan_out_waiting_identify_applications(db, job=job, hub=hub)  # type: ignore[arg-type]

    by_id = {o.application.id: o for o in outcomes}
    assert by_id["sap_encode"].skipped_reason == "transcode_disabled"
    assert by_id["sap_encode"].application.status == SessionApplicationStatus.WAITING_IDENTIFY
    assert by_id["sap_encode"].tasks == []

    assert by_id["sap_pass"].skipped_reason is None
    assert by_id["sap_pass"].application.status == SessionApplicationStatus.QUEUED
    assert len(by_id["sap_pass"].tasks) == 1


@pytest.mark.asyncio
async def test_auto_apply_parks_when_encoder_unavailable(tmp_path: Path) -> None:
    """#673: the unattended apply of a vendor-pinned preset (qsv_h265) with no
    enabled, verified QSV device parks a WAITING_IDENTIFY application with no
    tasks, so a GPU becoming usable redrains it instead of leaving the rip in
    /raw."""
    _set_media_root(tmp_path)
    db = FakeSession()
    job = _seed(db)
    _add_vendor_pinned_session(db, encoder="qsv_h265")
    hub = CapturingHub()

    outcome = await apply_session_internal(
        db,
        job=job,
        session_id="ses_vendor",
        overwrite=False,
        created_by_user_id=None,
        source="auto",
        hub=hub,  # type: ignore[arg-type]
    )

    assert outcome.skipped_reason is None
    assert outcome.application is not None
    assert outcome.application.status == SessionApplicationStatus.WAITING_IDENTIFY
    assert [a.session_id for a in db.rows["session_applications"]] == ["ses_vendor"]
    assert outcome.tasks == []
    assert db.rows["transcode_tasks"] == []
    assert hub.events == []


@pytest.mark.asyncio
async def test_manual_apply_refused_when_encoder_unavailable(tmp_path: Path) -> None:
    """A click on Apply with no device for the pinned encoder keeps its 422
    (`skipped_reason="encoder_unavailable"`) and persists nothing."""
    _set_media_root(tmp_path)
    db = FakeSession()
    job = _seed(db)
    _add_vendor_pinned_session(db, encoder="qsv_h265")
    hub = CapturingHub()

    outcome = await apply_session_internal(
        db,
        job=job,
        session_id="ses_vendor",
        overwrite=False,
        created_by_user_id=None,
        source="manual",
        hub=hub,  # type: ignore[arg-type]
    )

    assert outcome.skipped_reason == "encoder_unavailable"
    assert (
        outcome.error_detail
        == "no enabled device has verified qsv_h265; re-probe or enable it in Settings > Transcoding > Transcode GPUs"
    )
    assert outcome.application is None
    assert outcome.tasks == []
    assert db.rows["session_applications"] == []
    assert db.rows["transcode_tasks"] == []
    assert hub.events == []


@pytest.mark.asyncio
async def test_auto_apply_succeeds_when_encoder_becomes_available(tmp_path: Path) -> None:
    """The same vendor-pinned preset applies once an enabled, probed QSV
    device verifies h265."""
    _set_media_root(tmp_path)
    db = FakeSession()
    job = _seed(db)
    _add_vendor_pinned_session(db, encoder="qsv_h265")
    db.rows["gpus"] = [_gpu()]
    hub = CapturingHub()

    outcome = await apply_session_internal(
        db,
        job=job,
        session_id="ses_vendor",
        overwrite=False,
        created_by_user_id=None,
        source="auto",
        hub=hub,  # type: ignore[arg-type]
    )

    assert outcome.skipped_reason is None
    assert outcome.application is not None
    assert outcome.application.status == SessionApplicationStatus.QUEUED
    assert len(outcome.tasks) == 1


@pytest.mark.asyncio
async def test_fan_out_parks_encoder_unavailable_application_but_promotes_passthrough(tmp_path: Path) -> None:
    """`fan_out_waiting_identify_applications`: a parked vendor-pinned
    application with no eligible device stays in WAITING_IDENTIFY with
    `skipped_reason="encoder_unavailable"`, while a parked passthrough
    application on the same job promotes to QUEUED."""
    _set_media_root(tmp_path)
    db = FakeSession()
    job = _seed(db)
    _add_vendor_pinned_session(db, encoder="qsv_h265")
    db.rows["transcode_presets"].append(
        TranscodePreset(
            id="tpr_pass",
            name="Passthrough",
            media_type=MediaType.MOVIE,
            is_builtin=True,
            tool=TranscodeTool.NONE,
            container=ContainerFormat.MKV,
            encoder="preset",
        )
    )
    db.rows["sessions"].append(
        Session(
            id="ses_pass",
            name="Passthrough",
            media_type=MediaType.MOVIE,
            is_builtin=False,
            rip_preset_id="rpr_x",
            transcode_preset_id="tpr_pass",
            output_path_template="{title} ({year})/{title} - {transcode_slug}.{ext}",
        )
    )
    db.rows["session_applications"] = [
        SessionApplication(
            id="sap_vendor",
            session_id="ses_vendor",
            job_id=job.id,
            status=SessionApplicationStatus.WAITING_IDENTIFY,
            overwrite=False,
        ),
        SessionApplication(
            id="sap_pass",
            session_id="ses_pass",
            job_id=job.id,
            status=SessionApplicationStatus.WAITING_IDENTIFY,
            overwrite=False,
        ),
    ]
    hub = CapturingHub()

    outcomes = await fan_out_waiting_identify_applications(db, job=job, hub=hub)  # type: ignore[arg-type]

    by_id = {o.application.id: o for o in outcomes}
    assert by_id["sap_vendor"].skipped_reason == "encoder_unavailable"
    assert by_id["sap_vendor"].application.status == SessionApplicationStatus.WAITING_IDENTIFY
    assert by_id["sap_vendor"].tasks == []
    assert (
        by_id["sap_vendor"].error_detail
        == "no enabled device has verified qsv_h265; re-probe or enable it in Settings > Transcoding > Transcode GPUs"
    )

    assert by_id["sap_pass"].skipped_reason is None
    assert by_id["sap_pass"].application.status == SessionApplicationStatus.QUEUED
    assert len(by_id["sap_pass"].tasks) == 1


@pytest.mark.asyncio
async def test_apply_transcode_disabled_wins_over_encoder_unavailable(tmp_path: Path) -> None:
    """When both gates would fire (transcoding off AND no eligible device),
    the transcode_disabled gate reports first (the manual route's 422)."""
    _set_media_root(tmp_path)
    db = FakeSession()
    job = _seed(db)
    _add_vendor_pinned_session(db, encoder="qsv_h265")
    db.rows["config"] = [Config(id=1, transcode_enabled=False)]
    hub = CapturingHub()

    outcome = await apply_session_internal(
        db,
        job=job,
        session_id="ses_vendor",
        overwrite=False,
        created_by_user_id=None,
        source="manual",
        hub=hub,  # type: ignore[arg-type]
    )

    assert outcome.skipped_reason == "transcode_disabled"


@pytest.mark.asyncio
async def test_fan_out_transcode_disabled_wins_over_encoder_unavailable(tmp_path: Path) -> None:
    """`fan_out_waiting_identify_applications`: when both gates would fire
    (transcoding off AND no eligible device), the parked application stays
    parked with `skipped_reason="transcode_disabled"`, not
    `"encoder_unavailable"`: the disabled gate runs first."""
    _set_media_root(tmp_path)
    db = FakeSession()
    job = _seed(db)
    _add_vendor_pinned_session(db, encoder="qsv_h265")
    db.rows["session_applications"] = [
        SessionApplication(
            id="sap_vendor",
            session_id="ses_vendor",
            job_id=job.id,
            status=SessionApplicationStatus.WAITING_IDENTIFY,
            overwrite=False,
        ),
    ]
    db.rows["config"] = [Config(id=1, transcode_enabled=False)]
    hub = CapturingHub()

    outcomes = await fan_out_waiting_identify_applications(db, job=job, hub=hub)  # type: ignore[arg-type]

    assert len(outcomes) == 1
    assert outcomes[0].skipped_reason == "transcode_disabled"
    assert outcomes[0].application.status == SessionApplicationStatus.WAITING_IDENTIFY


async def test_apply_logs_session_applied(tmp_path: Path, job_log: LineCapture) -> None:
    _set_media_root(tmp_path)
    db = FakeSession()
    job = _seed(db)

    outcome = await apply_session_internal(
        db,
        job=job,
        session_id="ses_x",
        overwrite=False,
        created_by_user_id=None,
        source="manual",
        hub=CapturingHub(),  # type: ignore[arg-type]
    )

    assert outcome.application is not None
    (line,) = job_log.lines(event="session.applied")
    assert line["msg"] == "My Plex applied (manual): 1 transcode queued"
    assert line["fields"] == {"session": "My Plex", "source": "manual", "task_count": 1}
    assert line["job_id"] == job.id and line["session_application_id"] == outcome.application.id
    assert not [entry for entry in job_log.lines() if "apply session_id=" in entry["msg"]]


async def test_draining_a_parked_application_logs_session_applied_once(tmp_path: Path, job_log: LineCapture) -> None:
    from arm_backend.session_drain import drain_parked_applications_after_rip

    _set_media_root(tmp_path)
    db = FakeSession()
    job = _seed(db)
    db.rows["session_applications"] = [
        SessionApplication(
            id="sap_parked",
            session_id="ses_x",
            job_id=job.id,
            status=SessionApplicationStatus.WAITING_IDENTIFY,
            overwrite=False,
        )
    ]

    outcomes = await drain_parked_applications_after_rip(db, job, CapturingHub())  # type: ignore[arg-type]

    assert [o.skipped_reason for o in outcomes] == [None]
    (line,) = job_log.lines(event="session.applied")
    assert line["msg"] == "My Plex applied (manual): 1 transcode queued"
    assert line["session_application_id"] == "sap_parked" and line["job_id"] == job.id
    assert not [entry for entry in job_log.lines() if "fanned out parked" in entry["msg"]]


async def test_a_drained_application_that_stays_parked_logs_no_session_applied(
    tmp_path: Path, job_log: LineCapture
) -> None:
    from arm_backend.session_drain import drain_parked_applications_after_rip

    _set_media_root(tmp_path)
    db = FakeSession()
    job = _seed(db)
    db.rows["session_applications"] = [
        SessionApplication(
            id="sap_parked",
            session_id="ses_gone",
            job_id=job.id,
            status=SessionApplicationStatus.WAITING_IDENTIFY,
            overwrite=False,
        )
    ]

    outcomes = await drain_parked_applications_after_rip(db, job, CapturingHub())  # type: ignore[arg-type]

    assert [o.skipped_reason for o in outcomes] == ["session_missing"]
    assert job_log.lines(event="session.applied") == []
    assert job_log.lines(level="warning")[0]["msg"].startswith("after-rip: parked session_application=sap_parked")


async def test_draining_survives_a_failing_session_applied_log(
    tmp_path: Path, job_log: LineCapture, monkeypatch: pytest.MonkeyPatch
) -> None:
    from arm_backend import job_events
    from arm_backend.session_drain import drain_parked_applications_after_rip

    def _boom(*_a: Any, **_k: Any) -> None:
        raise RuntimeError("log bug")

    monkeypatch.setattr(job_events, "log_session_applied", _boom)
    _set_media_root(tmp_path)
    db = FakeSession()
    job = _seed(db)
    db.rows["session_applications"] = [
        SessionApplication(
            id="sap_parked",
            session_id="ses_x",
            job_id=job.id,
            status=SessionApplicationStatus.WAITING_IDENTIFY,
            overwrite=False,
        )
    ]

    outcomes = await drain_parked_applications_after_rip(db, job, CapturingHub())  # type: ignore[arg-type]

    assert [o.skipped_reason for o in outcomes] == [None]
    assert job_log.lines(level="error")[-1]["msg"] == "could not log the session.applied milestone"


# --- encode gate: HandBrake schema wait ----------------------------------------------


def _gate_preset(
    encoder: str = "any_h265",
    settings: dict[str, Any] | None = None,
    *,
    preset_ref: str | None = "H.265 MKV 1080p30",
) -> TranscodePreset:
    return TranscodePreset(
        id="tpr_gate",
        name="Gate",
        media_type=MediaType.MOVIE,
        is_builtin=False,
        tool=TranscodeTool.HANDBRAKE,
        preset_ref=preset_ref,
        container=ContainerFormat.MKV,
        encoder=encoder,
        handbrake_settings=settings,
    )


@pytest.mark.asyncio
@pytest.mark.usefixtures("no_hb_schema")
async def test_gate_waits_for_the_schema() -> None:
    db = FakeSession()
    preset = _gate_preset(settings={"common": {}, "encoders": {"x265": {"VideoPreset": "slow"}}})

    assert await encode_gate_refusal(db, preset) == EncodeRefusal(
        "schema_pending", "waiting for the HandBrake schema", "any_h265"
    )


@pytest.mark.asyncio
@pytest.mark.usefixtures("no_hb_schema")
async def test_gate_without_settings_ignores_a_missing_schema() -> None:
    db = FakeSession()

    assert await encode_gate_refusal(db, _gate_preset()) is None


@pytest.mark.asyncio
async def test_gate_lets_a_settings_profile_through_once_the_schema_is_loaded() -> None:
    db = FakeSession()
    preset = _gate_preset(settings={"common": {}, "encoders": {"x265": {"VideoPreset": "slow"}}})

    assert await encode_gate_refusal(db, preset) is None


# --- encode gate: Require 10-bit -----------------------------------------------------

_TEN_BIT_SETTINGS = {"common": {}, "encoders": {"nvenc_h265": {"bit_depth": 10}}}


def _require_db(*gpus: Gpu, ten_bit: TenBitBehaviour = TenBitBehaviour.REQUIRE_10BIT) -> FakeSession:
    db = FakeSession()
    db.rows["gpus"] = list(gpus)
    db.rows["config"] = [Config(id=1, transcode_ten_bit=ten_bit)]
    return db


def _nvenc(*kinds: str, **kw: object) -> Gpu:
    return _gpu("gpu_nv", GpuVendor.NVENC, device_path="nvidia://0", encoder_kinds=list(kinds), **kw)


@pytest.mark.asyncio
async def test_gate_parks_pinned_require_without_ten_bit() -> None:
    db = _require_db(_nvenc("h265"))
    refusal = await encode_gate_refusal(db, _gate_preset("nvenc_h265", _TEN_BIT_SETTINGS, preset_ref=None))

    assert refusal == EncodeRefusal(
        "ten_bit_unavailable",
        "Require 10-bit: no enabled device has verified 10-bit h265 for nvenc_h265; re-probe or enable one in "
        "Settings > GPUs, or allow 8-bit",
        "nvenc_h265",
    )


@pytest.mark.asyncio
async def test_gate_parks_any_on_eight_bit_only_gpus_under_require() -> None:
    db = _require_db(_nvenc("h265"))
    refusal = await encode_gate_refusal(db, _gate_preset("any_h265", _TEN_BIT_SETTINGS, preset_ref=None))

    assert refusal is not None
    assert refusal[0] == "ten_bit_unavailable"
    assert refusal[1].startswith("Require 10-bit: no enabled device has verified 10-bit h265 for any_h265")


@pytest.mark.asyncio
async def test_gate_lets_any_through_with_no_gpu_for_the_codec() -> None:
    db = _require_db(_nvenc("h264"))

    assert await encode_gate_refusal(db, _gate_preset("any_h265", _TEN_BIT_SETTINGS, preset_ref=None)) is None


@pytest.mark.asyncio
async def test_gate_lets_require_through_with_a_ten_bit_device() -> None:
    db = _require_db(_nvenc("h265"), _gpu("gpu_qsv", GpuVendor.QSV, encoder_kinds=["h265", "h265_10"]))

    assert await encode_gate_refusal(db, _gate_preset("any_h265", _TEN_BIT_SETTINGS, preset_ref=None)) is None


@pytest.mark.asyncio
async def test_gate_lets_allow_through_on_eight_bit_only_gpus() -> None:
    db = _require_db(_nvenc("h265"), ten_bit=TenBitBehaviour.ALLOW_8BIT)

    assert await encode_gate_refusal(db, _gate_preset("nvenc_h265", _TEN_BIT_SETTINGS, preset_ref=None)) is None


@pytest.mark.asyncio
async def test_gate_lets_require_through_while_a_device_awaits_its_probe(monkeypatch: pytest.MonkeyPatch) -> None:
    from arm_backend import transcode_dispatcher

    unprobed = _gpu("gpu_qsv", GpuVendor.QSV, encoder_kinds=[], probed_at=None)
    db = _require_db(_nvenc("h265"), unprobed)
    monkeypatch.setattr(transcode_dispatcher, "gpu_awaiting_probe", lambda gpu: gpu is unprobed)

    assert await encode_gate_refusal(db, _gate_preset("any_h265", _TEN_BIT_SETTINGS, preset_ref=None)) is None


@pytest.mark.asyncio
@pytest.mark.usefixtures("no_hb_schema")
async def test_gate_without_a_schema_skips_the_rule_for_a_plain_profile() -> None:
    db = _require_db(_gpu("gpu_qsv", GpuVendor.QSV, encoder_kinds=["av1"]))
    preset = _gate_preset("any_av1")
    preset.preset_ref = "AV1 QSV 2160p 4K"

    assert await encode_gate_refusal(db, preset) is None


@pytest.mark.asyncio
async def test_gate_and_claim_rule_out_the_same_devices_under_require() -> None:
    """An AMD device cannot apply the profile's settings, so it does not count as a way past Require 10-bit."""
    db = _require_db(_nvenc("h265"), _gpu("gpu_amd", GpuVendor.VAAPI, encoder_kinds=["h265"]))

    refusal = await encode_gate_refusal(db, _gate_preset("any_h265", _TEN_BIT_SETTINGS, preset_ref=None))

    assert refusal is not None
    assert refusal[0] == "ten_bit_unavailable"


@pytest.mark.asyncio
async def test_gate_does_not_wait_for_a_family_the_profile_has_no_base_for() -> None:
    """The base encodes on the CPU only, so the claim never uses the NVENC device and 10-bit on it is moot."""
    db = _require_db(_nvenc("h265"))

    assert await encode_gate_refusal(db, _gate_preset("any_h265", _TEN_BIT_SETTINGS)) is None


@pytest.mark.asyncio
async def test_gate_leaves_an_unknown_base_preset_to_the_claim() -> None:
    db = _require_db(_nvenc("h265"))
    preset = _gate_preset("any_h265", _TEN_BIT_SETTINGS, preset_ref="No Such Preset")

    assert await encode_gate_refusal(db, preset) is None


async def _auto_apply(db: FakeSession, job: Job) -> ApplySessionOutcome:
    return await apply_session_internal(
        db,
        job=job,
        session_id="ses_x",
        overwrite=False,
        created_by_user_id=None,
        source="auto",
        hub=CapturingHub(),  # type: ignore[arg-type]
    )


@pytest.mark.asyncio
@pytest.mark.usefixtures("no_hb_schema")
async def test_auto_apply_parks_while_the_schema_is_pending() -> None:
    db = FakeSession()
    job = _seed(db)
    db.rows["transcode_presets"][0].handbrake_settings = _TEN_BIT_SETTINGS

    outcome = await _auto_apply(db, job)

    assert outcome.application is not None
    assert outcome.application.status == SessionApplicationStatus.WAITING_IDENTIFY
    assert db.rows["session_applications"] == [outcome.application]


@pytest.mark.asyncio
async def test_auto_apply_parks_under_require_without_a_ten_bit_gpu() -> None:
    db = _require_db(_nvenc("h265"))
    job = _seed(db)
    preset = db.rows["transcode_presets"][0]
    preset.encoder, preset.preset_ref, preset.handbrake_settings = "nvenc_h265", None, _TEN_BIT_SETTINGS

    outcome = await _auto_apply(db, job)

    assert outcome.application is not None
    assert outcome.application.status == SessionApplicationStatus.WAITING_IDENTIFY
