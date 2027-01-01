"""`decide_session`: which rung routed the session and which rungs it passed over, and the
`JobDecisionView` built from it."""

from __future__ import annotations

import pytest

from arm_backend.job_views import _job_decision_view
from arm_backend.session_routing import decide_session
from arm_backend.track_selection import backup_needs_bluray
from arm_common import (
    Config,
    DiscType,
    Drive,
    DriveKind,
    DriveStatus,
    Job,
    JobStatus,
    MediaType,
    RipPreset,
    Session,
    SessionApplication,
    SessionApplicationStatus,
    SessionRoute,
    TranscodePreset,
)
from arm_common.enums import (
    AutoApplyHold,
    ContainerFormat,
    OutputMode,
    RipPresetReason,
    SessionNote,
    SessionReason,
    TrackSelection,
    TranscodePresetReason,
    TranscodeTool,
)
from tests._fakes import FakeSession


def _job(
    pending: str | None = None,
    *,
    media_type: MediaType | None = MediaType.MOVIE,
    disc_type: DiscType = DiscType.DVD,
) -> Job:
    return Job(
        id="job_01JZXR7K3M5Q8N4VWA00000001",
        drive_id="drv_x",
        disc_type=disc_type,
        media_type=media_type,
        status=JobStatus.AWAITING_REVIEW,
        metadata_json={},
        pending_session_id=pending,
    )


def _session(sid: str, media_type: MediaType = MediaType.MOVIE, rip_preset_id: str = "rpr_x") -> Session:
    return Session(
        id=sid,
        name=sid,
        media_type=media_type,
        rip_preset_id=rip_preset_id,
        is_builtin=False,
        output_path_template="{title}",
    )


def _preset(pid: str, output_mode: OutputMode = OutputMode.TRACKS) -> RipPreset:
    return RipPreset(
        id=pid,
        name=pid,
        media_type=MediaType.MOVIE,
        track_selection=TrackSelection.ARCHIVE,
        output_mode=output_mode,
    )


def _seed(
    db: FakeSession,
    *,
    default_session_id: str | None = None,
    kind: DriveKind = DriveKind.OPTICAL,
    routes: list[SessionRoute] | None = None,
    sessions: list[Session] | None = None,
    presets: list[RipPreset] | None = None,
) -> None:
    db.rows["drives"] = [
        Drive(
            id="drv_x",
            hostname="h",
            device_path="/dev/sr0",
            status=DriveStatus.ONLINE,
            kind=kind,
            default_session_id=default_session_id,
        )
    ]
    db.rows["config"] = [Config(id=1, auto_transcode_on_idle=True, auto_rip_on_insert=True, block_on_miss=True)]
    db.rows["session_routes"] = routes or []
    db.rows["sessions"] = sessions or []
    db.rows["rip_presets"] = presets or []


@pytest.mark.asyncio
async def test_pick_wins_with_no_notes() -> None:
    db = FakeSession()
    _seed(db, default_session_id="ses_default", sessions=[_session("ses_default")])
    d = await decide_session(db, _job("ses_pick"))  # type: ignore[arg-type]
    assert (d.session_id, d.reason, d.notes) == ("ses_pick", SessionReason.PICKED, ())


@pytest.mark.asyncio
async def test_ignore_pick_routes_as_if_unpicked() -> None:
    db = FakeSession()
    _seed(db, default_session_id="ses_default", sessions=[_session("ses_default")])
    d = await decide_session(db, _job("ses_pick"), ignore_pick=True)  # type: ignore[arg-type]
    assert (d.session_id, d.reason) == ("ses_default", SessionReason.DRIVE_DEFAULT)


@pytest.mark.asyncio
async def test_drive_default_used() -> None:
    db = FakeSession()
    _seed(db, default_session_id="ses_default", sessions=[_session("ses_default")])
    d = await decide_session(db, _job())  # type: ignore[arg-type]
    assert (d.session_id, d.reason, d.notes) == ("ses_default", SessionReason.DRIVE_DEFAULT, ())


@pytest.mark.asyncio
async def test_drive_default_incompatible_is_noted_and_routes_decide() -> None:
    db = FakeSession()
    _seed(
        db,
        default_session_id="ses_movie",
        sessions=[_session("ses_movie")],
        routes=[SessionRoute(id="srt_a", media_type=MediaType.MUSIC, disc_type=DiscType.CD, session_id="ses_music")],
    )
    job = _job(media_type=MediaType.MUSIC, disc_type=DiscType.CD)
    d = await decide_session(db, job)  # type: ignore[arg-type]
    assert (d.session_id, d.reason, d.notes) == (
        "ses_music",
        SessionReason.ROUTE,
        (SessionNote.DRIVE_DEFAULT_INCOMPATIBLE,),
    )


@pytest.mark.asyncio
async def test_drive_default_missing_is_noted() -> None:
    db = FakeSession()
    _seed(db, default_session_id="ses_gone")
    d = await decide_session(db, _job())  # type: ignore[arg-type]
    assert (d.session_id, d.reason, d.notes) == (
        None,
        SessionReason.NONE,
        (SessionNote.DRIVE_DEFAULT_MISSING, SessionNote.NO_ROUTE),
    )


@pytest.mark.asyncio
async def test_no_drive_default_is_noted() -> None:
    db = FakeSession()
    _seed(db)
    d = await decide_session(db, _job())  # type: ignore[arg-type]
    assert d.notes == (SessionNote.NO_DRIVE_DEFAULT, SessionNote.NO_ROUTE)


@pytest.mark.asyncio
async def test_virtual_drive_is_noted_instead_of_no_default() -> None:
    db = FakeSession()
    _seed(db, kind=DriveKind.VIRTUAL)
    d = await decide_session(db, _job())  # type: ignore[arg-type]
    assert d.notes == (SessionNote.VIRTUAL_DRIVE, SessionNote.NO_ROUTE)


@pytest.mark.asyncio
async def test_exact_route() -> None:
    db = FakeSession()
    _seed(
        db,
        routes=[SessionRoute(id="srt_a", media_type=MediaType.MOVIE, disc_type=DiscType.DVD, session_id="ses_dvd")],
    )
    d = await decide_session(db, _job())  # type: ignore[arg-type]
    assert (d.session_id, d.reason, d.notes) == ("ses_dvd", SessionReason.ROUTE, (SessionNote.NO_DRIVE_DEFAULT,))


@pytest.mark.asyncio
async def test_wildcard_route() -> None:
    db = FakeSession()
    _seed(db, routes=[SessionRoute(id="srt_w", media_type=MediaType.MOVIE, disc_type=None, session_id="ses_any")])
    d = await decide_session(db, _job())  # type: ignore[arg-type]
    assert (d.session_id, d.reason) == ("ses_any", SessionReason.ROUTE_ANY_DISC)


@pytest.mark.asyncio
async def test_media_type_unknown_skips_routes() -> None:
    db = FakeSession()
    _seed(db, routes=[SessionRoute(id="srt_w", media_type=MediaType.MOVIE, disc_type=None, session_id="ses_any")])
    d = await decide_session(db, _job(media_type=None))  # type: ignore[arg-type]
    assert (d.session_id, d.reason, d.notes) == (
        None,
        SessionReason.NONE,
        (SessionNote.NO_DRIVE_DEFAULT, SessionNote.MEDIA_TYPE_UNKNOWN),
    )


@pytest.mark.asyncio
async def test_nothing_routes() -> None:
    db = FakeSession()
    _seed(db)
    d = await decide_session(db, _job())  # type: ignore[arg-type]
    assert (d.session_id, d.reason) == (None, SessionReason.NONE)
    assert SessionNote.NO_ROUTE in d.notes


def test_backup_needs_bluray() -> None:
    folder = _preset("rpr_folder", OutputMode.FOLDER)
    assert backup_needs_bluray(folder, DiscType.DVD)
    assert not backup_needs_bluray(folder, DiscType.BLURAY)
    assert not backup_needs_bluray(_preset("rpr_tracks"), DiscType.DVD)


@pytest.mark.asyncio
async def test_view_disc_type_default_with_no_session() -> None:
    db = FakeSession()
    _seed(db, presets=[_preset("rpr_builtin_movie_archive")])
    view = await _job_decision_view(db, _job())  # type: ignore[arg-type]
    assert view.session is None
    assert view.rip_preset is not None
    assert (view.rip_preset.id, view.rip_preset.reason) == (
        "rpr_builtin_movie_archive",
        RipPresetReason.DISC_TYPE_DEFAULT,
    )
    assert [w.code for w in view.warnings] == ["no_session"]
    assert view.transcode_preset is None
    assert (view.after_rip.auto, view.after_rip.held_back) == (False, AutoApplyHold.NO_SESSION)


@pytest.mark.asyncio
async def test_view_session_preset_and_needs_bluray() -> None:
    db = FakeSession()
    _seed(
        db,
        default_session_id="ses_backup",
        sessions=[_session("ses_backup", rip_preset_id="rpr_folder")],
        presets=[_preset("rpr_folder", OutputMode.FOLDER)],
    )
    view = await _job_decision_view(db, _job(disc_type=DiscType.DVD))  # type: ignore[arg-type]
    assert view.session is not None and view.session.reason == SessionReason.DRIVE_DEFAULT
    assert view.rip_preset is not None and view.rip_preset.reason == RipPresetReason.SESSION
    assert [w.code for w in view.warnings] == ["needs_bluray"]
    assert view.automatic.id == "ses_backup"


@pytest.mark.asyncio
async def test_view_automatic_ignores_the_pick() -> None:
    db = FakeSession()
    _seed(
        db,
        default_session_id="ses_default",
        sessions=[_session("ses_default"), _session("ses_pick")],
        presets=[_preset("rpr_x")],
    )
    view = await _job_decision_view(db, _job("ses_pick"))  # type: ignore[arg-type]
    assert view.session is not None and view.session.id == "ses_pick"
    assert view.session.reason == SessionReason.PICKED
    assert (view.automatic.id, view.automatic.reason) == ("ses_default", SessionReason.DRIVE_DEFAULT)


@pytest.mark.asyncio
async def test_view_transcode_preset_passthrough_and_min_length_override() -> None:
    db = FakeSession()
    sess = _session("ses_copy")
    sess.transcode_preset_id = "tpr_copy"
    sess.overrides_json = {"min_length_seconds": 600}
    _seed(db, default_session_id="ses_copy", sessions=[sess], presets=[_preset("rpr_x")])
    db.rows["transcode_presets"] = [
        TranscodePreset(
            id="tpr_copy",
            name="Copy",
            media_type=MediaType.MOVIE,
            tool=TranscodeTool.NONE,
            container=ContainerFormat.MKV,
        )
    ]
    view = await _job_decision_view(db, _job())  # type: ignore[arg-type]
    assert view.transcode_preset is not None
    assert (view.transcode_preset.id, view.transcode_preset.tool, view.transcode_preset.passthrough) == (
        "tpr_copy",
        TranscodeTool.NONE,
        True,
    )
    assert view.rip_preset is not None and view.rip_preset.min_length_seconds == 600


def _transcode_preset(pid: str, tool: TranscodeTool = TranscodeTool.HANDBRAKE) -> TranscodePreset:
    return TranscodePreset(id=pid, name=pid, media_type=MediaType.MOVIE, tool=tool, container=ContainerFormat.MKV)


def _park(db: FakeSession, job: Job, sess: Session) -> None:
    """A session applied before the rip: the waiting_identify application rip-complete fans out."""
    db.rows["sessions"].append(sess)
    db.rows.setdefault("session_applications", []).append(
        SessionApplication(
            id="sap_p", session_id=sess.id, job_id=job.id, status=SessionApplicationStatus.WAITING_IDENTIFY
        )
    )


@pytest.mark.asyncio
async def test_view_transcode_side_follows_the_parked_session() -> None:
    """A drive default that encodes, and a music session parked on the job: the rip is the default's, the
    transcode that follows is the parked session's, and the view says so."""
    db = FakeSession()
    routed = _session("ses_default")
    routed.transcode_preset_id = "tpr_encode"
    parked = _session("ses_music", MediaType.MUSIC, rip_preset_id="rpr_music")
    parked.transcode_preset_id = "tpr_flac"
    _seed(db, default_session_id="ses_default", sessions=[routed], presets=[_preset("rpr_x")])
    db.rows["transcode_presets"] = [_transcode_preset("tpr_encode"), _transcode_preset("tpr_flac")]
    job = _job()
    _park(db, job, parked)
    view = await _job_decision_view(db, job)  # type: ignore[arg-type]
    assert view.session is not None and view.session.id == "ses_default"
    assert view.rip_preset is not None and view.rip_preset.id == "rpr_x"
    assert view.transcode_preset is not None
    assert (view.transcode_preset.id, view.transcode_preset.reason) == ("tpr_flac", TranscodePresetReason.PARKED)
    assert view.warnings == []


@pytest.mark.asyncio
async def test_view_routed_transcode_preset_is_named_as_routed() -> None:
    db = FakeSession()
    sess = _session("ses_default")
    sess.transcode_preset_id = "tpr_encode"
    _seed(db, default_session_id="ses_default", sessions=[sess], presets=[_preset("rpr_x")])
    db.rows["transcode_presets"] = [_transcode_preset("tpr_encode")]
    view = await _job_decision_view(db, _job())  # type: ignore[arg-type]
    assert view.transcode_preset is not None
    assert (view.transcode_preset.reason, view.transcode_preset.passthrough) == (TranscodePresetReason.ROUTED, False)


@pytest.mark.asyncio
async def test_view_parked_session_silences_the_no_session_warning() -> None:
    """Nothing routes, but a session waits on the job: something will process the rip."""
    db = FakeSession()
    _seed(db, presets=[_preset("rpr_builtin_movie_archive")])
    job = _job()
    _park(db, job, _session("ses_parked"))
    view = await _job_decision_view(db, job)  # type: ignore[arg-type]
    assert view.session is None
    assert view.rip_preset is not None and view.rip_preset.reason == RipPresetReason.DISC_TYPE_DEFAULT
    assert view.transcode_preset is None
    assert view.warnings == []


@pytest.mark.asyncio
async def test_view_unknown_disc_without_session_has_no_rip_preset() -> None:
    db = FakeSession()
    _seed(db)
    view = await _job_decision_view(db, _job(media_type=None, disc_type=DiscType.UNKNOWN))  # type: ignore[arg-type]
    assert view.rip_preset is None
    assert view.routing_media_type is None
    assert view.disc_type == DiscType.UNKNOWN


@pytest.mark.asyncio
async def test_view_after_rip_held_back_names_why() -> None:
    db = FakeSession()
    _seed(db, routes=[SessionRoute(id="srt_w", media_type=MediaType.MOVIE, disc_type=None, session_id="ses_any")])
    db.rows["config"] = [Config(id=1, auto_transcode_on_idle=False, auto_rip_on_insert=True, block_on_miss=True)]
    view = await _job_decision_view(db, _job())  # type: ignore[arg-type]
    assert (view.after_rip.auto, view.after_rip.held_back) == (False, AutoApplyHold.AUTO_APPLY_OFF)


@pytest.mark.asyncio
async def test_view_after_rip_may_queue_a_routed_session_before_the_rip() -> None:
    db = FakeSession()
    _seed(db, default_session_id="ses_default", sessions=[_session("ses_default")], presets=[_preset("rpr_x")])
    view = await _job_decision_view(db, _job())  # type: ignore[arg-type]
    assert (view.after_rip.auto, view.after_rip.held_back) == (True, None)


def _ripped(status: JobStatus, *, unidentified: bool = False, disc_type: DiscType = DiscType.DVD) -> Job:
    job = _job(disc_type=disc_type)
    job.status = status
    job.metadata_json = {"unidentified": True} if unidentified else {}
    return job


def _seed_default(db: FakeSession) -> None:
    _seed(db, default_session_id="ses_default", sessions=[_session("ses_default")], presets=[_preset("rpr_x")])


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "job",
    [
        _ripped(JobStatus.RIPPED),
        _ripped(JobStatus.RIPPED_PARTIAL),
        _ripped(JobStatus.FAILED),
        _ripped(JobStatus.ABANDONED, unidentified=True),
        # An unidentified CD was applied at rip-complete: it is not waiting for a match.
        _ripped(JobStatus.RIPPED, unidentified=True, disc_type=DiscType.CD),
    ],
)
async def test_view_after_rip_is_over_once_the_after_rip_pass_has_run(job: Job) -> None:
    db = FakeSession()
    _seed_default(db)
    view = await _job_decision_view(db, job)  # type: ignore[arg-type]
    assert (view.after_rip.auto, view.after_rip.held_back) == (False, AutoApplyHold.RIP_FINISHED)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "job",
    [
        _ripped(JobStatus.RIPPED_AWAITING_IDENTIFY),
        _ripped(JobStatus.RIPPED, unidentified=True),
        _ripped(JobStatus.RIPPED_PARTIAL, unidentified=True),
    ],
)
async def test_view_after_rip_waits_for_identity_when_the_rip_finished_first(job: Job) -> None:
    """Identifying the disc runs the after-rip pass, so the pass is not behind the job."""
    db = FakeSession()
    _seed_default(db)
    view = await _job_decision_view(db, job)  # type: ignore[arg-type]
    assert (view.after_rip.auto, view.after_rip.held_back) == (False, AutoApplyHold.UNIDENTIFIED)


@pytest.mark.asyncio
async def test_view_after_rip_of_a_waiting_rip_with_a_pick_is_held_until_identified() -> None:
    """A pick skips the unidentified hold before the rip; after it, only the resolve queues the pick."""
    db = FakeSession()
    _seed_default(db)
    job = _ripped(JobStatus.RIPPED_AWAITING_IDENTIFY)
    job.pending_session_id = "ses_default"
    view = await _job_decision_view(db, job)  # type: ignore[arg-type]
    assert (view.after_rip.auto, view.after_rip.held_back) == (False, AutoApplyHold.UNIDENTIFIED)


@pytest.mark.asyncio
async def test_view_after_rip_of_a_waiting_rip_names_the_hold_that_outlasts_identity() -> None:
    db = FakeSession()
    _seed_default(db)
    db.rows["config"] = [Config(id=1, auto_transcode_on_idle=False, auto_rip_on_insert=True, block_on_miss=True)]
    view = await _job_decision_view(db, _ripped(JobStatus.RIPPED_AWAITING_IDENTIFY))  # type: ignore[arg-type]
    assert (view.after_rip.auto, view.after_rip.held_back) == (False, AutoApplyHold.AUTO_APPLY_OFF)


@pytest.mark.asyncio
async def test_view_after_rip_of_a_waiting_rip_names_its_parked_session() -> None:
    db = FakeSession()
    _seed(db, presets=[_preset("rpr_builtin_movie_archive")])
    job = _ripped(JobStatus.RIPPED, unidentified=True)
    _park(db, job, _session("ses_parked"))
    view = await _job_decision_view(db, job)  # type: ignore[arg-type]
    assert (view.after_rip.auto, view.after_rip.held_back) == (False, AutoApplyHold.SESSION_APPLIED)


@pytest.mark.asyncio
async def test_view_after_rip_names_the_parked_session_as_the_hold() -> None:
    """A parked session is a live application: auto-apply adds nothing beside it, and the view says so
    rather than reporting no session."""
    db = FakeSession()
    _seed(db, presets=[_preset("rpr_builtin_movie_archive")])
    job = _job()
    _park(db, job, _session("ses_parked"))
    view = await _job_decision_view(db, job)  # type: ignore[arg-type]
    assert (view.after_rip.auto, view.after_rip.held_back) == (False, AutoApplyHold.SESSION_APPLIED)


@pytest.mark.asyncio
async def test_drive_default_wins_when_media_type_unknown() -> None:
    db = FakeSession()
    _seed(db, default_session_id="ses_default")
    d = await decide_session(db, _job(media_type=None))  # type: ignore[arg-type]
    assert (d.session_id, d.reason, d.notes) == ("ses_default", SessionReason.DRIVE_DEFAULT, ())
