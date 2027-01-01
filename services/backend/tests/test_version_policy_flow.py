"""The version policy end to end: snapshotted at creation, recomputed through the resolver claims when the title
map arrives, when a session is applied and when the card's switch changes, with the operator's own ticks kept."""

from __future__ import annotations

import secrets
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient

from arm_backend.auto_session import refresh_version_ticks, apply_session_internal
from arm_backend.identify.resolve.claims import claims_of, drop_source, record_manual_track, record_preset
from arm_backend.identify.resolve.precedence import PRESET
from arm_backend.track_selection import select_tracks_for_review
from arm_backend.version_policy import operator_picks, prefers_stereo_3d, selection_policy, version_set_refs
from arm_common import (
    DiscType,
    Job,
    JobStatus,
    MediaType,
    Session,
    SessionApplication,
    SessionApplicationStatus,
    SessionRoute,
    TrackStatus,
    TranscodePreset,
)
from arm_common.enums import ContainerFormat, MissTitlesKept, TrackSelection, TranscodeTool
from arm_common.models import Track
from arm_common.schemas import ScanResult, ScanTitle, flag_is_set
from arm_common.title_classes import TitleClass
from tests._fakes import FakeSession
from tests.bd_structure_scans import EXTRA, OTHER_ANGLE, PICK, SUBSET, br3d_makemkv_titles, br3d_structure_scan
from tests.test_jobs_router import _auth, _Hub
from tests.test_jobs_router import _make_app as _jobs_app
from tests.test_playlist_first_identify import JOB_ID, _by_ref, _mkv_titles, _post_titles, _structure_job
from tests._identify_app import FakeWork, RecordingPlacement, orchestrator
from tests.test_ripper_router import (
    _config,
    _drive,
    _make_app,
    _movie_preset,
    _OWNER_HEADERS,
    _SERVICE_AUTH,
)
from arm_backend.metadata.base import ProviderRecord

_ALL = {EXTRA, PICK, OTHER_ANGLE, SUBSET}


def _operator_ticks(job: Job, track: Track, *, excluded: bool) -> None:
    """What the card's PATCH does: a manual claim, then the resolver applies it to the row."""
    record_manual_track(job, track, {"excluded": excluded})
    track.excluded = excluded


def _ticked(db: FakeSession) -> set[str]:
    return {t.source_ref for t in db.rows["tracks"] if not t.excluded}


def _preset(tool: TranscodeTool) -> TranscodePreset:
    return TranscodePreset(
        id=f"tpr_{tool.value}",
        name=tool.value,
        media_type=MediaType.MOVIE,
        is_builtin=False,
        tool=tool,
        container=ContainerFormat.MKV,
    )


def _session(preset: TranscodePreset | None) -> Session:
    return Session(
        id="ses_x",
        name="s",
        media_type=MediaType.MOVIE,
        rip_preset_id="rpr_builtin_movie_archive",
        transcode_preset_id=None if preset is None else preset.id,
        output_path_template="{title}",
    )


# --- snapshot at creation ---


def _default_session(db: FakeSession, drive: Any, tick_one_version: bool) -> None:
    """The session the drive routes to its jobs, with the versions default under test."""
    sess = _session(None)
    sess.tick_one_version = tick_one_version
    db.rows["sessions"] = [sess]
    drive.default_session_id = sess.id


_HIT = ProviderRecord(title="Feature", year=2017, kind="movie")


def _identify(
    db: FakeSession,
    scan: ScanResult,
    tick_one_version: bool | None = None,
    *,
    hit: ProviderRecord | None = _HIT,
    **config: Any,
) -> Any:
    drive = _drive()
    if tick_one_version is not None:
        _default_session(db, drive, tick_one_version)
    db.rows["drives"] = [drive]
    db.rows["config"] = [_config(hold_for_review=True, **config)]

    app = _make_app(db, work=FakeWork(hit))
    with TestClient(app) as client:
        r = client.post(
            "/api/ripper/identify",
            json={"drive_id": "drv_x", "scan_result": scan.model_dump(mode="json")},
            headers=_SERVICE_AUTH,
        )
    assert r.status_code == 200, r.text
    return r


def _with_rip_preset(db: FakeSession) -> None:
    db.rows["rip_presets"] = [_movie_preset()]


@pytest.mark.parametrize("default, expected_ticks", [(True, {EXTRA, PICK}), (False, _ALL)])
def test_a_new_blu_ray_job_takes_its_sessions_default_and_ticks_by_it(default: bool, expected_ticks: set[str]) -> None:
    db = FakeSession()
    _with_rip_preset(db)
    _identify(db, br3d_structure_scan(), tick_one_version=default)
    job = db.rows["jobs"][0]
    assert job.tick_one_version is default
    tracks = {t.source_ref: t for t in db.added if isinstance(t, Track)}
    assert {r for r, t in tracks.items() if not t.excluded} == expected_ticks


def test_a_dvd_job_takes_its_sessions_default_and_a_cd_job_has_none() -> None:
    from tests.test_ripper_router import _scan_dict

    for disc_type, expected in (("dvd", False), ("cd", None)):
        db = FakeSession()
        _with_rip_preset(db)
        drive = _drive()
        _default_session(db, drive, False)
        db.rows["drives"] = [drive]
        db.rows["config"] = [_config()]
        scan = _scan_dict(disc_type)
        with TestClient(_make_app(db, work=FakeWork())) as client:
            client.post("/api/ripper/identify", json={"drive_id": "drv_x", "scan_result": scan}, headers=_SERVICE_AUTH)
        assert db.rows["jobs"][0].tick_one_version is expected


def test_a_job_with_no_session_ticks_one_version() -> None:
    db = FakeSession()
    _with_rip_preset(db)
    _identify(db, br3d_structure_scan())
    assert db.rows["jobs"][0].tick_one_version is True


def _movie_route(db: FakeSession, tick_one_version: bool) -> None:
    """A movie session routed to Blu-ray movie jobs (no drive default), with the versions default under test."""
    sess = _session(None)
    sess.tick_one_version = tick_one_version
    db.rows["sessions"] = [sess]
    db.rows["session_routes"] = [
        SessionRoute(media_type=MediaType.MOVIE, disc_type=DiscType.BLURAY, session_id=sess.id)
    ]


@pytest.mark.parametrize(
    "hit, config",
    [
        pytest.param(_HIT, {}, id="applied hit"),
        pytest.param(_HIT, {"movie_auto_apply": False}, id="held hit"),
        pytest.param(None, {}, id="miss"),
    ],
)
def test_a_routed_session_sets_the_default_once_the_disc_has_a_kind(hit: ProviderRecord | None, config: dict) -> None:
    """A route is keyed on the media type, which identify sets before it keeps the titles: the session it routes
    to is the one whose default the job takes, on every path that persists review tracks."""
    db = FakeSession()
    _with_rip_preset(db)
    _movie_route(db, False)
    _identify(db, br3d_structure_scan(), hit=hit, **config)
    job = db.rows["jobs"][0]
    assert job.media_type == MediaType.MOVIE
    assert job.tick_one_version is False
    tracks = {t.source_ref: t for t in db.added if isinstance(t, Track)}
    assert {r for r, t in tracks.items() if not t.excluded} == _ALL


# --- the title map arrives ---


def test_the_title_map_moves_an_unrippable_pick_to_its_first_rippable_alternate() -> None:
    """MakeMKV lists neither angle of 00334.mpls, so the pick and its other angle are out and the copy
    without chapters stands in."""
    db = FakeSession()
    job = _structure_job(br3d_structure_scan(), db=db)
    job.tick_one_version = True
    with TestClient(_make_app(db)) as client:
        _post_titles(client, {"titles": _mkv_titles(drop="00334.mpls")})
    claims = claims_of(job).sources["preset"].tracks
    assert [claims[r].selected for r in (EXTRA, PICK, OTHER_ANGLE, SUBSET)] == [True, False, False, True]
    assert _ticked(db) == {EXTRA, SUBSET}


def test_the_title_map_keeps_an_operator_choice_on_a_rippable_ref() -> None:
    db = FakeSession()
    job = _structure_job(br3d_structure_scan(), db=db)
    job.tick_one_version = True
    other = _by_ref(db)[OTHER_ANGLE]
    _operator_ticks(job, other, excluded=False)
    with TestClient(_make_app(db)) as client:
        _post_titles(client, {"titles": _mkv_titles()})
    assert other.excluded is False
    assert _ticked(db) == {EXTRA, PICK, OTHER_ANGLE}


def test_the_title_map_recomputes_with_every_version_on() -> None:
    db = FakeSession()
    job = _structure_job(br3d_structure_scan(), db=db)
    job.tick_one_version = False
    with TestClient(_make_app(db)) as client:
        _post_titles(client, {"titles": _mkv_titles(drop="00342.mpls")})
    assert _ticked(db) == {EXTRA, PICK, OTHER_ANGLE}
    assert _by_ref(db)[SUBSET].excluded is True


# --- the card's switch ---


def _toggle_app(
    job_tick: bool = True, status: JobStatus = JobStatus.AWAITING_REVIEW
) -> tuple[FakeSession, Job, Any, str, _Hub]:
    db = FakeSession()
    job = _structure_job(br3d_structure_scan(), status=status, db=db)
    job.tick_one_version = job_tick
    if not job_tick:
        fresh = select_tracks_for_review(JOB_ID, br3d_structure_scan(), _movie_preset(), tick_one_version=False)
        for track, new in zip(db.rows["tracks"], fresh):
            track.excluded = new.excluded
        record_preset(job, db.rows["tracks"], now=datetime.now(UTC))
    hub = _Hub()
    app, token = _jobs_app(secrets.token_bytes(32), db, hub=hub)
    return db, job, app, token, hub


def _patch(app: Any, token: str, body: dict[str, Any]) -> Any:
    with TestClient(app) as client:
        return client.patch(f"/api/jobs/{JOB_ID}", json=body, headers=_auth(token))


def test_switching_to_every_version_ticks_every_member_of_the_set_and_nothing_else() -> None:
    db, job, app, token, hub = _toggle_app(True)
    assert _ticked(db) == {EXTRA, PICK}
    r = _patch(app, token, {"tick_one_version": False})
    assert r.status_code == 200, r.text
    assert r.json()["tick_one_version"] is False
    assert job.tick_one_version is False
    assert _ticked(db) == _ALL
    assert {e["payload"]["track_id"] for e in hub.events if e["event_type"] == "track.updated"} >= {"trk_2", "trk_3"}


def test_switching_back_to_one_version_drops_the_alternates() -> None:
    db, job, app, token, _ = _toggle_app(False)
    assert _ticked(db) == _ALL
    assert _patch(app, token, {"tick_one_version": False}).status_code == 200  # a restated value changes nothing
    assert _ticked(db) == _ALL
    r = _patch(app, token, {"tick_one_version": True})
    assert r.status_code == 200, r.text
    assert _ticked(db) == {EXTRA, PICK}


def test_the_toggle_reverts_manual_ticks_on_set_members_only() -> None:
    db, job, app, token, _ = _toggle_app(True)
    tracks = _by_ref(db)
    # The operator ticked the other angle and unticked the extra (not a member of any set).
    _operator_ticks(job, tracks[OTHER_ANGLE], excluded=False)
    _operator_ticks(job, tracks[EXTRA], excluded=True)
    r = _patch(app, token, {"tick_one_version": False})
    assert r.status_code == 200, r.text
    manual = claims_of(job).sources["manual"].tracks
    assert OTHER_ANGLE not in manual
    assert manual[EXTRA].selected is False
    assert tracks[EXTRA].excluded is True
    assert tracks[PICK].excluded is False


def test_a_track_edit_in_the_same_request_survives_the_toggle() -> None:
    db, job, app, token, _ = _toggle_app(False)
    extra = _by_ref(db)[EXTRA]
    r = _patch(app, token, {"tick_one_version": True, "tracks": [{"track_id": extra.id, "excluded": True}]})
    assert r.status_code == 200, r.text
    assert _ticked(db) == {PICK}


@pytest.mark.parametrize("status", [JobStatus.RIPPING, JobStatus.RIPPED, JobStatus.FAILED])
def test_the_toggle_is_refused_once_the_rip_has_started(status: JobStatus) -> None:
    db, job, app, token, _ = _toggle_app(True, status=status)
    r = _patch(app, token, {"tick_one_version": False})
    assert r.status_code == 409
    assert _ticked(db) == {EXTRA, PICK}


def test_the_toggle_is_refused_for_a_disc_that_is_not_video() -> None:
    db, job, app, token, _ = _toggle_app(True)
    job.disc_type = DiscType.CD
    assert _patch(app, token, {"tick_one_version": False}).status_code == 409


def test_the_switch_cannot_be_cleared() -> None:
    db, job, app, token, _ = _toggle_app(True)
    assert _patch(app, token, {"tick_one_version": None}).status_code == 422
    assert job.tick_one_version is True


def test_the_toggle_on_a_job_without_a_stored_scan_changes_the_flag_only() -> None:
    db, job, app, token, _ = _toggle_app(True)
    job.metadata_json = {}
    r = _patch(app, token, {"tick_one_version": False})
    assert r.status_code == 200, r.text
    assert job.tick_one_version is False


# --- the 2D/3D signal ---


@pytest.mark.anyio
async def test_a_transcode_session_prefers_2d_and_passthrough_or_none_prefers_3d() -> None:
    db = FakeSession()
    db.rows["transcode_presets"] = [_preset(TranscodeTool.HANDBRAKE), _preset(TranscodeTool.NONE)]
    assert await prefers_stereo_3d(db, _session(_preset(TranscodeTool.HANDBRAKE))) is False  # type: ignore[arg-type]
    assert await prefers_stereo_3d(db, _session(_preset(TranscodeTool.NONE))) is True  # type: ignore[arg-type]
    assert await prefers_stereo_3d(db, _session(None)) is True  # type: ignore[arg-type]
    assert await prefers_stereo_3d(db, None) is True  # type: ignore[arg-type]


@pytest.mark.anyio
async def test_selection_policy_reads_the_job_and_the_session_on_a_blu_ray_only() -> None:
    db = FakeSession()
    db.rows["transcode_presets"] = [_preset(TranscodeTool.HANDBRAKE)]
    job = Job(
        id=JOB_ID, drive_id="drv_x", disc_type=DiscType.BLURAY, status=JobStatus.AWAITING_REVIEW, tick_one_version=False
    )
    _park(db, job, _session(_preset(TranscodeTool.HANDBRAKE)))
    assert await selection_policy(db, job) == {"tick_one_version": False, "prefer_stereo_3d": False}  # type: ignore[arg-type]
    job.disc_type = DiscType.DVD
    job.tick_one_version = None
    assert await selection_policy(db, job) == {"tick_one_version": True, "prefer_stereo_3d": None}  # type: ignore[arg-type]


# --- session apply ---


def _park(db: FakeSession, job: Job, sess: Session) -> None:
    """A session applied before the rip: a waiting_identify application, the one the rip-complete drain fans out."""
    db.rows.setdefault("sessions", []).append(sess)
    db.rows.setdefault("session_applications", []).append(
        SessionApplication(
            id="sap_x", session_id=sess.id, job_id=job.id, status=SessionApplicationStatus.WAITING_IDENTIFY
        )
    )


def _twin_scan() -> ScanResult:
    from arm_common.schemas import BdClip, BdPlaylist

    def pl(name: str, mvc: list[int]) -> BdPlaylist:
        return BdPlaylist(
            name=name,
            clips=[10, 11],
            clip_seconds=[3600.0, 3600.0],
            duration_seconds=7200,
            chapter_count=20,
            mvc_clips=mvc,
        )

    return ScanResult(
        disc_type=DiscType.BLURAY,
        playlists=[pl("00100.mpls", []), pl("00101.mpls", [12])],
        clips=[
            BdClip(number=10, seconds=3600.0, size_bytes=1),
            BdClip(number=11, seconds=3600.0, size_bytes=1),
            BdClip(number=12, seconds=3600.0, size_bytes=1, mvc=True),
        ],
    )


@pytest.mark.anyio
async def test_applying_a_session_before_the_rip_recomputes_the_2d_3d_pick_and_the_classes() -> None:
    db = FakeSession()
    job = _structure_job(_twin_scan(), db=db)
    job.tick_one_version = True
    tracks = db.rows["tracks"]
    by_ref = {t.source_ref: t for t in tracks}
    assert {r for r, t in by_ref.items() if not t.excluded} == {"00100.mpls"}
    hub = _Hub()
    _park(db, job, _session(_preset(TranscodeTool.NONE)))
    db.rows["transcode_presets"] = [_preset(TranscodeTool.NONE)]
    await refresh_version_ticks(db, hub, job, tracks)  # type: ignore[arg-type]
    assert {t.source_ref for t in tracks if not t.excluded} == {"00101.mpls"}
    assert by_ref["00100.mpls"].title_class == TitleClass.VIEW
    assert any(e["event_type"] == "track.updated" for e in hub.events)


def _twin_makemkv_titles() -> list[dict[str, Any]]:
    titles = [
        ScanTitle(index=0, duration_seconds=7200, chapter_count=20, source_file="00100.mpls", segment_map=[10, 11]),
        ScanTitle(index=1, duration_seconds=7200, chapter_count=20, source_file="00101.mpls", segment_map=[10, 11]),
    ]
    return [t.model_dump(mode="json") for t in titles]


@pytest.mark.anyio
async def test_an_encode_applied_before_the_rip_still_picks_2d_when_the_title_map_arrives() -> None:
    """The applied session is parked as a WAITING_IDENTIFY application, not routed: the later recompute must
    read the signal from that application, or the ticks would revert to the routed (passthrough) answer."""
    from arm_backend.title_map_service import apply_titles_report
    from arm_common import SessionApplication
    from arm_common.enums import SessionApplicationStatus
    from arm_common.schemas import TitlesReport

    db = FakeSession()
    job = _structure_job(_twin_scan(), db=db)
    job.tick_one_version = True
    encode = _preset(TranscodeTool.HANDBRAKE)
    sess = _session(encode)
    db.rows["transcode_presets"] = [encode]
    db.rows["sessions"] = [sess]
    db.rows["session_applications"] = [
        SessionApplication(
            id="sa_1", session_id=sess.id, job_id=JOB_ID, status=SessionApplicationStatus.WAITING_IDENTIFY
        )
    ]
    await refresh_version_ticks(db, None, job, db.rows["tracks"])  # type: ignore[arg-type]
    assert _ticked(db) == {"00100.mpls"}  # the encode says 2D
    titles = [ScanTitle.model_validate(t) for t in _twin_makemkv_titles()]
    await apply_titles_report(db, orchestrator(_Hub(), RecordingPlacement()), job, TitlesReport(titles=titles))  # type: ignore[arg-type]
    assert _ticked(db) == {"00100.mpls"}  # the map's recompute reads the parked encode, not routing


def test_the_toggle_restated_on_a_ripping_job_is_not_refused() -> None:
    db, job, app, token, _ = _toggle_app(True, status=JobStatus.RIPPING)
    assert _patch(app, token, {"tick_one_version": True}).status_code == 200


@pytest.mark.anyio
async def test_applying_a_session_after_the_rip_leaves_the_ticks_alone() -> None:
    db = FakeSession()
    job = _structure_job(_twin_scan(), status=JobStatus.RIPPED, db=db)
    before = {t.source_ref: t.excluded for t in db.rows["tracks"]}
    await refresh_version_ticks(db, None, job, db.rows["tracks"])  # type: ignore[arg-type]
    assert {t.source_ref: t.excluded for t in db.rows["tracks"]} == before


# --- version sets from the track columns ---


def test_version_set_refs_are_the_picks_and_alternates_of_the_tracks() -> None:
    db = FakeSession()
    _structure_job(br3d_structure_scan(), db=db)
    assert version_set_refs(db.rows["tracks"]) == {PICK, OTHER_ANGLE, SUBSET}


def _classed_track(index: int, cls: TitleClass | None, ref: str | None = None) -> Track:
    return Track(
        id=f"t{index}",
        job_id="j",
        kind="video_title",
        index=index,
        source_ref=str(index),
        title_class=cls,
        title_class_ref=ref,
    )  # type: ignore[arg-type]


def test_version_set_refs_include_every_edition_once_one_has_an_alternate() -> None:
    tracks = [
        _classed_track(0, TitleClass.EDITION),
        _classed_track(1, TitleClass.EDITION),
        _classed_track(2, TitleClass.ANGLE, "1"),
        _classed_track(3, TitleClass.PRIMARY),
        _classed_track(4, None),  # a title the classifier never saw is in no set
    ]
    assert version_set_refs(tracks) == {"0", "1", "2"}


def test_editions_without_alternates_are_no_sets_members() -> None:
    # The policy ticks every edition whatever the switch says, so an operator's untick on one must stand.
    tracks = [
        _classed_track(0, TitleClass.EDITION),
        _classed_track(1, TitleClass.EDITION),
        _classed_track(2, TitleClass.PRIMARY),
    ]
    assert version_set_refs(tracks) == frozenset()


def test_a_status_that_started_the_rip_is_not_a_policy_status() -> None:
    from arm_backend.version_policy import policy_applies

    job = Job(id="j", drive_id="d", disc_type=DiscType.BLURAY, status=JobStatus.RIPPING)
    assert not policy_applies(job)
    job.status = JobStatus.IDENTIFIED
    assert policy_applies(job)
    assert TrackStatus.QUEUED  # keeps the import honest


# --- rip-start selects with the job's policy when no review tracks exist ---


@pytest.mark.parametrize("one, expected", [(True, {EXTRA, PICK}), (False, _ALL)])
def test_rip_start_without_review_tracks_selects_by_the_jobs_policy(
    monkeypatch: pytest.MonkeyPatch, one: bool, expected: set[str]
) -> None:
    from arm_backend.routers import ripper as ripper_router

    real_select = ripper_router.select_rip_tracks

    def _select(*args: Any, **kwargs: Any) -> list[Track]:
        tracks = real_select(*args, **kwargs)
        for n, track in enumerate(tracks):
            track.id, track.status, track.attempts = f"trk_{n}", TrackStatus.QUEUED, 0
        return tracks

    monkeypatch.setattr(ripper_router, "select_rip_tracks", _select)
    db = FakeSession()
    job = _structure_job(br3d_structure_scan(), status=JobStatus.IDENTIFIED, with_tracks=False, db=db)
    job.tick_one_version = one
    with TestClient(_make_app(db)) as client:
        _post_titles(client, {"titles": _mkv_titles()})
        r = client.post(f"/api/ripper/jobs/{JOB_ID}/rip-start", headers=_OWNER_HEADERS)
    assert r.status_code == 200, r.text
    assert {t["source_ref"] for t in r.json()["tracks"] if not t["excluded"]} == expected


# --- recompute does nothing it cannot decide ---


@pytest.mark.anyio
async def test_recompute_without_a_seeded_rip_preset_changes_nothing() -> None:
    from arm_backend.version_policy import recompute_ticks

    db = FakeSession()
    job = _structure_job(br3d_structure_scan(), db=db)
    db.rows["rip_presets"] = []
    before = claims_of(job).sources["preset"]
    assert await recompute_ticks(db, job, db.rows["tracks"], br3d_structure_scan(), rippable=None) == set()  # type: ignore[arg-type]
    assert claims_of(job).sources["preset"] == before


@pytest.mark.anyio
async def test_recompute_for_a_preset_that_takes_the_disc_whole_changes_nothing() -> None:
    from arm_backend.version_policy import recompute_ticks
    from arm_common import OutputMode

    db = FakeSession()
    job = _structure_job(br3d_structure_scan(), db=db)
    db.rows["rip_presets"][0].output_mode = OutputMode.ISO
    before = claims_of(job).sources["preset"]
    assert await recompute_ticks(db, job, db.rows["tracks"], br3d_structure_scan(), rippable=None) == set()  # type: ignore[arg-type]
    assert claims_of(job).sources["preset"] == before


@pytest.mark.anyio
async def test_applying_a_session_without_a_hub_still_recomputes() -> None:
    db = FakeSession()
    job = _structure_job(_twin_scan(), db=db)
    db.rows["transcode_presets"] = [_preset(TranscodeTool.NONE)]
    _park(db, job, _session(_preset(TranscodeTool.NONE)))
    await refresh_version_ticks(db, None, job, db.rows["tracks"])  # type: ignore[arg-type]
    assert {t.source_ref for t in db.rows["tracks"] if not t.excluded} == {"00101.mpls"}


@pytest.mark.anyio
@pytest.mark.parametrize("tool, picked", [(TranscodeTool.HANDBRAKE, "00100.mpls"), (TranscodeTool.NONE, "00101.mpls")])
async def test_a_parked_session_decides_the_2d_3d_pick(tool: TranscodeTool, picked: str) -> None:
    db = FakeSession()
    job = _structure_job(_twin_scan(), db=db)
    job.tick_one_version = True
    db.rows["transcode_presets"] = [_preset(tool)]
    _park(db, job, _session(_preset(tool)))
    await refresh_version_ticks(db, None, job, db.rows["tracks"])  # type: ignore[arg-type]
    assert {t.source_ref for t in db.rows["tracks"] if not t.excluded} == {picked}


@pytest.mark.anyio
async def test_no_session_keeps_the_3d_pick() -> None:
    db = FakeSession()
    job = _structure_job(_twin_scan(), db=db)
    job.tick_one_version = True
    db.rows["transcode_presets"] = []
    assert (await selection_policy(db, job))["prefer_stereo_3d"] is True  # type: ignore[arg-type]


@pytest.mark.anyio
async def test_effective_session_takes_a_routed_session_the_caller_already_loaded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Rip-start resolves the routed session once; passed in, it is not loaded again, and a parked one still wins."""
    from arm_backend.version_policy import effective_session

    db = FakeSession()
    job = Job(id=JOB_ID, drive_id="drv_x", disc_type=DiscType.BLURAY, status=JobStatus.AWAITING_REVIEW)
    routed = _session(_preset(TranscodeTool.NONE))
    loads: list[str] = []

    async def load_routed(_db: Any, _job: Job) -> Session:
        loads.append(_job.id)
        return routed

    monkeypatch.setattr("arm_backend.version_policy.load_routed_session", load_routed)
    assert await effective_session(db, job, routed=routed) is routed  # type: ignore[arg-type]
    assert await effective_session(db, job, routed=None) is None  # type: ignore[arg-type]
    assert loads == []
    assert await effective_session(db, job) is routed  # type: ignore[arg-type]
    assert loads == [JOB_ID]
    parked = _session(_preset(TranscodeTool.HANDBRAKE))
    parked.id = "ses_parked"
    _park(db, job, parked)
    assert await effective_session(db, job, routed=routed) is parked  # type: ignore[arg-type]


@pytest.mark.anyio
async def test_a_parked_session_wins_over_the_routed_one(monkeypatch: pytest.MonkeyPatch) -> None:
    db = FakeSession()
    job = Job(id=JOB_ID, drive_id="drv_x", disc_type=DiscType.BLURAY, status=JobStatus.AWAITING_REVIEW)
    db.rows["transcode_presets"] = [_preset(TranscodeTool.HANDBRAKE), _preset(TranscodeTool.NONE)]
    routed = _session(_preset(TranscodeTool.NONE))

    async def load_routed(_db: Any, _job: Job) -> Session:
        return routed

    monkeypatch.setattr("arm_backend.version_policy.load_routed_session", load_routed)
    assert (await selection_policy(db, job))["prefer_stereo_3d"] is True  # type: ignore[arg-type]
    _park(db, job, _session(_preset(TranscodeTool.HANDBRAKE)))
    assert (await selection_policy(db, job))["prefer_stereo_3d"] is False  # type: ignore[arg-type]


@pytest.mark.anyio
async def test_parking_a_passthrough_session_before_the_rip_moves_the_pick_to_3d(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db = FakeSession()
    job = _structure_job(_twin_scan(), db=db)
    job.tick_one_version = True
    sess = _session(_preset(TranscodeTool.NONE))
    db.rows["sessions"] = [sess]
    db.rows["transcode_presets"] = [_preset(TranscodeTool.NONE)]
    outcome = await apply_session_internal(
        db,
        job=job,
        session_id=sess.id,
        created_by_user_id=None,
        source="manual",  # type: ignore[arg-type]
    )
    assert outcome.application is not None
    assert outcome.application.status == SessionApplicationStatus.WAITING_IDENTIFY
    assert {t.source_ref for t in db.rows["tracks"] if not t.excluded} == {"00101.mpls"}


@pytest.mark.parametrize("route", ["transcode/sap_x/cancel", "cancel-transcodes"])
def test_cancelling_the_parked_session_before_the_rip_moves_the_pick_back(route: str) -> None:
    """An encode parked on a 3D disc picked the 2D twin; withdrawing it leaves no transcode signal, so the
    ticks return to the 3D title. Each route that withdraws a parked session re-runs the ticks itself."""
    db = FakeSession()
    job = _structure_job(_twin_scan(), db=db)
    job.tick_one_version = True
    encode = _preset(TranscodeTool.HANDBRAKE)
    db.rows["transcode_presets"] = [encode]
    _park(db, job, _session(encode))
    hub = _Hub()
    app, token = _jobs_app(secrets.token_bytes(32), db, hub=hub)
    with TestClient(app) as client:
        applied = client.post(f"/api/jobs/{JOB_ID}/transcode", json={"session_id": "ses_x"}, headers=_auth(token))
        assert applied.status_code == 200, applied.text
        assert _ticked(db) == {"00100.mpls"}  # the parked encode says 2D
        r = client.post(f"/api/jobs/{JOB_ID}/{route}", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert _ticked(db) == {"00101.mpls"}  # nothing transcodes any more: the 3D title is the pick


@pytest.mark.anyio
async def test_recompute_ticks_leaves_a_dvd_alone() -> None:
    from arm_backend.version_policy import recompute_ticks

    db = FakeSession()
    job = Job(id=JOB_ID, drive_id="drv_x", disc_type=DiscType.DVD, status=JobStatus.AWAITING_REVIEW)
    assert await recompute_ticks(db, job, [], ScanResult(disc_type=DiscType.DVD), rippable=None) == set()  # type: ignore[arg-type]


# --- the session's default follows the job until the operator sets it ---


@pytest.mark.anyio
async def test_a_job_re_derives_its_policy_when_another_session_is_parked() -> None:
    db = FakeSession()
    job = _structure_job(br3d_structure_scan(), db=db)
    job.tick_one_version = True
    every = _session(None)
    every.tick_one_version = False
    db.rows["sessions"] = [every]
    outcome = await apply_session_internal(
        db,  # type: ignore[arg-type]
        job=job,
        session_id=every.id,
        created_by_user_id=None,
        source="manual",  # type: ignore[arg-type]
    )
    assert outcome.application is not None
    assert job.tick_one_version is False
    assert _ticked(db) == _ALL


@pytest.mark.anyio
async def test_an_operators_choice_survives_a_change_of_session() -> None:
    db = FakeSession()
    job = _structure_job(br3d_structure_scan(), db=db)
    job.tick_one_version = True
    db.rows["sessions"] = [_session(None)]  # ticks one version, as the job does before the operator's change
    app, token = _jobs_app(secrets.token_bytes(32), db, hub=_Hub())
    with TestClient(app) as client:
        r = client.patch(f"/api/jobs/{JOB_ID}", json={"tick_one_version": False}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert job.metadata_json["flags"]["versions_overridden"] is True
    await apply_session_internal(
        db,  # type: ignore[arg-type]
        job=job,
        session_id="ses_x",
        created_by_user_id=None,
        source="manual",  # type: ignore[arg-type]
    )
    assert job.tick_one_version is False
    assert _ticked(db) == _ALL


def _tv_route(db: FakeSession, tick_one_version: bool) -> None:
    """A TV session routed to Blu-ray TV jobs, with the versions default under test."""
    tv = _session(None)
    tv.id, tv.media_type, tv.tick_one_version = "ses_tv", MediaType.TV, tick_one_version
    db.rows["sessions"] = [tv]
    db.rows["session_routes"] = [SessionRoute(media_type=MediaType.TV, disc_type=DiscType.BLURAY, session_id=tv.id)]


def test_a_media_type_change_takes_the_newly_routed_sessions_default_and_keeps_the_operators_ticks() -> None:
    db, job, app, token, _ = _toggle_app(True)
    _tv_route(db, False)
    _operator_ticks(job, _by_ref(db)[EXTRA], excluded=True)
    r = _patch(app, token, {"media_type": "tv"})
    assert r.status_code == 200, r.text
    assert job.tick_one_version is False
    assert _ticked(db) == {PICK, OTHER_ANGLE, SUBSET}


def test_a_media_type_change_leaves_a_policy_the_operator_set() -> None:
    db, job, app, token, _ = _toggle_app(True)
    _tv_route(db, True)
    assert _patch(app, token, {"tick_one_version": False}).status_code == 200
    r = _patch(app, token, {"media_type": "tv"})
    assert r.status_code == 200, r.text
    assert job.tick_one_version is False
    assert _ticked(db) == _ALL


def test_a_resolve_that_changes_the_kind_takes_the_newly_routed_sessions_default() -> None:
    db, job, app, token, _ = _toggle_app(True)
    _tv_route(db, False)
    with TestClient(app) as client:
        r = client.post(
            f"/api/jobs/{JOB_ID}/resolve",
            json={"title": "Feature", "year": 2017, "media_type": "tv"},
            headers=_auth(token),
        )
    assert r.status_code == 200, r.text
    assert job.tick_one_version is False
    assert _ticked(db) == _ALL


def test_picking_the_sessions_default_back_hands_the_choice_to_the_session() -> None:
    """The override holds while the operator's pick differs from the session's default (one per film with no
    session here); picking that default again lets a later session or kind decide."""
    db, job, app, token, _ = _toggle_app(True)
    assert _patch(app, token, {"tick_one_version": False}).status_code == 200
    assert job.metadata_json["flags"]["versions_overridden"] is True
    assert _patch(app, token, {"tick_one_version": True}).status_code == 200
    assert "versions_overridden" not in job.metadata_json.get("flags", {})
    _tv_route(db, False)
    assert _patch(app, token, {"media_type": "tv"}).status_code == 200
    assert job.tick_one_version is False


@pytest.mark.anyio
async def test_parking_a_session_on_a_job_awaiting_its_identity_re_ticks_by_its_default() -> None:
    db = FakeSession()
    job = _structure_job(br3d_structure_scan(), status=JobStatus.AWAITING_USER_ID, db=db)
    every = _session(None)
    every.tick_one_version = False
    db.rows["sessions"] = [every]
    outcome = await apply_session_internal(
        db,  # type: ignore[arg-type]
        job=job,
        session_id=every.id,
        created_by_user_id=None,
        source="manual",  # type: ignore[arg-type]
    )
    assert outcome.application is not None
    assert outcome.application.status is SessionApplicationStatus.WAITING_IDENTIFY
    assert job.tick_one_version is False
    assert _ticked(db) == _ALL


# --- "use as the film" ---


def _decoy_scan(extra_decoy: bool = False) -> ScanResult:
    def playlist(index: int, clips: list[int]) -> ScanTitle:
        return ScanTitle(
            index=index,
            duration_seconds=7200,
            chapter_count=10,
            source_file=f"{index:05d}.mpls",
            segment_count=len(clips),
            segment_map=clips,
        )

    clips = list(range(1, 21))
    return ScanResult(
        disc_type=DiscType.BLURAY,
        titles=[
            playlist(1, clips),
            playlist(2, clips[::-1]),
            *([playlist(3, clips[1:] + clips[:1])] if extra_decoy else []),
        ],
    )


def test_make_kept_moves_the_film() -> None:
    db = FakeSession()
    _structure_job(_decoy_scan(), db=db)
    hub = _Hub()
    app, token = _jobs_app(secrets.token_bytes(32), db, hub=hub)
    tracks = _by_ref(db)
    film, decoy = tracks["1"], tracks["2"]
    assert (film.title_class, decoy.title_class, decoy.title_class_ref) == (
        TitleClass.PRIMARY,
        TitleClass.DECOY,
        film.source_ref,
    )
    assert _ticked(db) == {film.source_ref}

    r = _patch(app, token, {"tracks": [{"track_id": decoy.id, "make_kept": True}]})
    assert r.status_code == 200, r.text

    assert (decoy.title_class, decoy.title_class_ref) == (TitleClass.PRIMARY, None)
    assert (decoy.identity_provenance or {}).get("title_class") == "manual"
    assert (film.title_class, film.title_class_ref) == (TitleClass.DECOY, decoy.source_ref)
    assert _ticked(db) == {decoy.source_ref}
    assert {e["payload"]["track_id"] for e in hub.events if e["event_type"] == "track.updated"} >= {film.id, decoy.id}


def test_make_kept_survives_the_next_recompute() -> None:
    db = FakeSession()
    _structure_job(_decoy_scan(), db=db)
    app, token = _jobs_app(secrets.token_bytes(32), db, hub=_Hub())
    decoy = _by_ref(db)["2"]
    assert _patch(app, token, {"tracks": [{"track_id": decoy.id, "make_kept": True}]}).status_code == 200
    assert _patch(app, token, {"tick_one_version": False}).status_code == 200
    assert _patch(app, token, {"tick_one_version": True}).status_code == 200
    assert (decoy.title_class, _ticked(db)) == (TitleClass.PRIMARY, {"2"})


def test_make_kept_refuses_a_kept_title() -> None:
    db = FakeSession()
    _structure_job(_decoy_scan(), db=db)
    app, token = _jobs_app(secrets.token_bytes(32), db, hub=_Hub())
    film = _by_ref(db)["1"]
    r = _patch(app, token, {"tracks": [{"track_id": film.id, "make_kept": True}]})
    assert r.status_code == 422
    assert r.json()["detail"] == "Only a decoy or a copy can be made the kept title."


def test_make_kept_refuses_an_unlisted_title(monkeypatch: pytest.MonkeyPatch) -> None:
    db = FakeSession()
    _structure_job(_decoy_scan(), db=db)
    app, token = _jobs_app(secrets.token_bytes(32), db, hub=_Hub())
    monkeypatch.setattr("arm_backend.identify.resolve.manual_edits.unrippable_refs", lambda scan: frozenset({"2"}))
    decoy = _by_ref(db)["2"]
    r = _patch(app, token, {"tracks": [{"track_id": decoy.id, "make_kept": True}]})
    assert r.status_code == 422
    assert r.json()["detail"] == "MakeMKV does not list this title, so it cannot be the kept title."
    assert decoy.title_class is TitleClass.DECOY


def test_make_kept_refuses_two_picks_for_one_group() -> None:
    db = FakeSession()
    _structure_job(_decoy_scan(extra_decoy=True), db=db)
    app, token = _jobs_app(secrets.token_bytes(32), db, hub=_Hub())
    tracks = _by_ref(db)
    body = {"tracks": [{"track_id": tracks[r].id, "make_kept": True} for r in ("2", "3")]}
    r = _patch(app, token, body)
    assert r.status_code == 422
    assert r.json()["detail"] == "Pick one kept title per group."


@pytest.mark.parametrize("status", [JobStatus.RIPPING, JobStatus.RIPPED])
def test_make_kept_is_refused_once_the_rip_has_started(status: JobStatus) -> None:
    db = FakeSession()
    _structure_job(_decoy_scan(), status=status, db=db)
    app, token = _jobs_app(secrets.token_bytes(32), db, hub=_Hub())
    decoy = _by_ref(db)["2"]
    r = _patch(app, token, {"tracks": [{"track_id": decoy.id, "make_kept": True}]})
    assert r.status_code == 409
    assert r.json()["detail"] == f"job {JOB_ID} is not a video disc that has yet to start; its kept title cannot change"
    assert decoy.title_class is TitleClass.DECOY


def _picked(ref: str) -> Track:
    return Track(id=f"trk_{ref}", job_id=JOB_ID, source_ref=ref, identity_provenance={"title_class": "manual"})


def test_operator_picks_are_the_manual_kept_titles_makemkv_lists() -> None:
    tracks = [_picked("1"), _picked("2"), Track(id="trk_3", job_id=JOB_ID, source_ref="3")]
    assert operator_picks(tracks, None) == {"1", "2"}
    assert operator_picks(tracks, frozenset({"2", "3"})) == {"2"}


def _decoy_structure_scan() -> ScanResult:
    from arm_common.schemas import BdPlaylist

    clips = list(range(1, 21))

    def pl(name: str, order: list[int]) -> BdPlaylist:
        return BdPlaylist(name=name, clips=order, clip_seconds=[360.0] * 20, duration_seconds=7200, chapter_count=10)

    return ScanResult(disc_type=DiscType.BLURAY, playlists=[pl("00001.mpls", clips), pl("00002.mpls", clips[::-1])])


def _makemkv_listing(*names: str) -> list[dict[str, Any]]:
    titles = [
        ScanTitle(index=n, duration_seconds=7200, chapter_count=10, source_file=name, segment_map=list(range(1, 21)))
        for n, name in enumerate(names)
    ]
    return [t.model_dump(mode="json") for t in titles]


def test_a_pick_makemkv_then_leaves_out_is_withdrawn_and_the_keeper_stands() -> None:
    db = FakeSession()
    _structure_job(_decoy_structure_scan(), db=db)
    app, token = _jobs_app(secrets.token_bytes(32), db, hub=_Hub())
    film, decoy = _by_ref(db)["00001.mpls"], _by_ref(db)["00002.mpls"]
    assert _patch(app, token, {"tracks": [{"track_id": decoy.id, "make_kept": True}]}).status_code == 200
    assert (decoy.title_class, _ticked(db)) == (TitleClass.PRIMARY, {"00002.mpls"})
    with TestClient(_make_app(db)) as client:
        _post_titles(client, {"titles": _makemkv_listing("00001.mpls")})
    assert (film.title_class, decoy.title_class, decoy.title_class_ref) == (
        TitleClass.PRIMARY,
        TitleClass.DECOY,
        "00001.mpls",
    )
    assert _ticked(db) == {"00001.mpls"}
    assert "title_class" not in (decoy.identity_provenance or {})


def test_a_pick_of_the_listed_decoy_of_an_unlisted_keeper_is_ticked() -> None:
    db = FakeSession()
    _structure_job(_decoy_structure_scan(), db=db)
    with TestClient(_make_app(db)) as client:
        _post_titles(client, {"titles": _makemkv_listing("00002.mpls")})
    assert _ticked(db) == set()  # the keeper is unrippable and a decoy is no stand-in
    app, token = _jobs_app(secrets.token_bytes(32), db, hub=_Hub())
    decoy = _by_ref(db)["00002.mpls"]
    assert _patch(app, token, {"tracks": [{"track_id": decoy.id, "make_kept": True}]}).status_code == 200
    assert (decoy.title_class, decoy.title_class_ref) == (TitleClass.PRIMARY, None)
    assert _ticked(db) == {"00002.mpls"}


def test_a_pick_of_the_listed_decoy_is_ticked_when_a_longer_listed_cut_plays_the_films_clips() -> None:
    from arm_common.schemas import BdPlaylist

    clips = list(range(1, 21))
    longer = BdPlaylist(
        name="00009.mpls",
        clips=[*clips, 21, 22, 23, 24, 25],
        clip_seconds=[360.0] * 20 + [200.0] * 5,
        duration_seconds=8200,
        chapter_count=10,
    )
    scan = _decoy_structure_scan()
    db = FakeSession()
    _structure_job(scan.model_copy(update={"playlists": [*scan.playlists, longer]}), db=db)
    listed = [
        ScanTitle(index=0, duration_seconds=7200, source_file="00002.mpls", segment_map=clips[::-1]),
        ScanTitle(index=1, duration_seconds=8200, source_file="00009.mpls", segment_map=[*clips, 21, 22, 23, 24, 25]),
    ]
    with TestClient(_make_app(db)) as client:
        assert _post_titles(client, {"titles": [t.model_dump(mode="json") for t in listed]}).status_code == 204
    film, decoy = _by_ref(db)["00001.mpls"], _by_ref(db)["00002.mpls"]
    assert (film.title_class, decoy.title_class, decoy.title_class_ref) == (
        TitleClass.EDITION,
        TitleClass.DECOY,
        "00001.mpls",
    )
    app, token = _jobs_app(secrets.token_bytes(32), db, hub=_Hub())
    assert _patch(app, token, {"tracks": [{"track_id": decoy.id, "make_kept": True}]}).status_code == 200
    assert (decoy.title_class, film.title_class, film.title_class_ref) == (
        TitleClass.EDITION,
        TitleClass.DECOY,
        "00002.mpls",
    )
    assert _ticked(db) == {"00002.mpls", "00009.mpls"}


def test_a_pick_unticks_the_old_film_a_metadata_source_had_ticked() -> None:
    from datetime import datetime, timezone

    from arm_backend.identify.resolve.claims import put_source
    from arm_backend.identify.resolve.precedence import DISC_MAP_PREFIX
    from arm_common.schemas.identity import SourceClaims, TrackClaim

    db = FakeSession()
    job = _structure_job(_decoy_scan(), db=db)
    main = SourceClaims(run_at=datetime.now(timezone.utc), tracks={"1": TrackClaim(role="main", selected=True)})
    put_source(job, DISC_MAP_PREFIX, main)
    app, token = _jobs_app(secrets.token_bytes(32), db, hub=_Hub())
    decoy = _by_ref(db)["2"]
    assert _patch(app, token, {"tracks": [{"track_id": decoy.id, "make_kept": True}]}).status_code == 200
    assert _ticked(db) == {"2"}
    kept = claims_of(job).sources[DISC_MAP_PREFIX].tracks["1"]
    assert (kept.role, kept.selected) == ("main", None)  # only the tick is withdrawn


def test_a_later_pick_in_the_group_replaces_the_earlier_one() -> None:
    db = FakeSession()
    _structure_job(_decoy_scan(extra_decoy=True), db=db)
    app, token = _jobs_app(secrets.token_bytes(32), db, hub=_Hub())
    tracks = _by_ref(db)
    assert _patch(app, token, {"tracks": [{"track_id": tracks["2"].id, "make_kept": True}]}).status_code == 200
    assert _patch(app, token, {"tracks": [{"track_id": tracks["3"].id, "make_kept": True}]}).status_code == 200
    assert (tracks["3"].identity_provenance or {}).get("title_class") == "manual"
    assert "title_class" not in (tracks["2"].identity_provenance or {})
    assert {r: t.title_class for r, t in tracks.items()} == {
        "1": TitleClass.DECOY,
        "2": TitleClass.DECOY,
        "3": TitleClass.PRIMARY,
    }
    assert _ticked(db) == {"3"}


def test_make_kept_without_a_stored_scan_still_swaps_the_group() -> None:
    db = FakeSession()
    job = _structure_job(_decoy_scan(), db=db)
    job.metadata_json = {}  # the scan is gone (a row from before scans were stored): nothing to recompute from
    app, token = _jobs_app(secrets.token_bytes(32), db, hub=_Hub())
    film, decoy = _by_ref(db)["1"], _by_ref(db)["2"]
    assert _patch(app, token, {"tracks": [{"track_id": decoy.id, "make_kept": True}]}).status_code == 200
    assert (decoy.title_class, film.title_class, film.title_class_ref) == (TitleClass.PRIMARY, TitleClass.DECOY, "2")


# --- a missed disc stored with every film kept ---


def _missed_job(
    titles_kept: MissTitlesKept = MissTitlesKept.ALL, rule: TrackSelection = TrackSelection.ALL_TRACKS
) -> tuple[FakeSession, Job]:
    """A Blu-ray that missed identification under the review gate, its tracks stored as the setting says; the
    routed rip preset keeps by `rule`."""
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config(hold_for_review=True)]
    db.rows["config"][0].miss_titles_kept = titles_kept
    _with_rip_preset(db)
    db.rows["rip_presets"][0].track_selection = rule
    with TestClient(_make_app(db, work=FakeWork())) as client:
        r = client.post(
            "/api/ripper/identify",
            json={"drive_id": "drv_x", "scan_result": br3d_structure_scan().model_dump(mode="json")},
            headers=_SERVICE_AUTH,
        )
    assert r.status_code == 200, r.text
    job = db.rows["jobs"][0]
    job.id, job.resumed_from_crash = JOB_ID, False  # the fake session sets no column defaults
    db.rows["tracks"] = [t for t in db.added if isinstance(t, Track)]
    for n, track in enumerate(db.rows["tracks"]):
        track.id, track.job_id, track.attempts = f"trk_{n}", JOB_ID, 0
    return db, job


def test_a_miss_that_keeps_every_film_keeps_them_when_the_title_map_arrives() -> None:
    """The main-feature preset would keep the film alone: the recompute ticks as the miss did."""
    db, job = _missed_job(rule=TrackSelection.MAIN_FEATURE)
    assert flag_is_set(job.metadata_json, "keeps_every_title")
    assert _ticked(db) == {EXTRA, PICK}
    with TestClient(_make_app(db)) as client:
        assert _post_titles(client, {"titles": _mkv_titles()}).status_code == 204
    assert _ticked(db) == {EXTRA, PICK}


def test_a_miss_that_keeps_every_film_takes_a_stand_in_for_what_makemkv_cannot_rip() -> None:
    db, _ = _missed_job(rule=TrackSelection.MAIN_FEATURE)
    with TestClient(_make_app(db)) as client:
        assert _post_titles(client, {"titles": _mkv_titles(drop="00334.mpls")}).status_code == 204
    assert _ticked(db) == {EXTRA, SUBSET}


def test_a_miss_that_keeps_the_presets_titles_is_recomputed_by_the_preset() -> None:
    db, job = _missed_job(MissTitlesKept.PRESET, TrackSelection.MAIN_FEATURE)
    assert not flag_is_set(job.metadata_json, "keeps_every_title")
    assert _ticked(db) == {PICK}
    with TestClient(_make_app(db)) as client:
        assert _post_titles(client, {"titles": _mkv_titles(drop="00334.mpls")}).status_code == 204
    assert _ticked(db) == {SUBSET}


@pytest.mark.anyio
async def test_a_session_applied_to_a_miss_that_keeps_every_film_leaves_the_ticks() -> None:
    db, job = _missed_job(rule=TrackSelection.MAIN_FEATURE)
    job.status = JobStatus.AWAITING_REVIEW
    db.rows["transcode_presets"] = [_preset(TranscodeTool.HANDBRAKE)]
    _park(db, job, _session(_preset(TranscodeTool.HANDBRAKE)))
    await refresh_version_ticks(db, None, job, db.rows["tracks"])  # type: ignore[arg-type]
    assert _ticked(db) == {EXTRA, PICK}


def test_the_switch_ticks_every_version_of_a_miss_that_keeps_every_film_and_back() -> None:
    db, job = _missed_job(rule=TrackSelection.MAIN_FEATURE)
    job.status = JobStatus.AWAITING_REVIEW
    app, token = _jobs_app(secrets.token_bytes(32), db, hub=_Hub())
    r = _patch(app, token, {"tick_one_version": False})
    assert r.status_code == 200, r.text
    assert flag_is_set(job.metadata_json, "keeps_every_title")
    assert _ticked(db) == _ALL
    assert _patch(app, token, {"tick_one_version": True}).status_code == 200
    assert _ticked(db) == {EXTRA, PICK}
    with TestClient(_make_app(db)) as client:
        assert _post_titles(client, {"titles": _mkv_titles()}).status_code == 204
    assert _ticked(db) == {EXTRA, PICK}


# --- tracks the recompute has no verdict on ---


def _numbered_job() -> tuple[FakeSession, Job]:
    """A held job from before playlists keyed the tracks: playlists and MakeMKV's titles stored, tracks
    keyed by title number."""
    db = FakeSession()
    scan = br3d_structure_scan().model_copy(update={"titles": br3d_makemkv_titles()})
    job = _structure_job(scan, db=db)
    number = {EXTRA: "0", PICK: "1", OTHER_ANGLE: "2", SUBSET: "3"}
    for track in db.rows["tracks"]:
        track.source_ref = number[track.source_ref]
        track.title_class_ref = number.get(track.title_class_ref or "")
    # The preset's ticks are claimed under the keys the tracks have.
    drop_source(job, PRESET)
    record_preset(job, db.rows["tracks"], now=datetime.now(UTC))
    return db, job


def test_the_switch_leaves_the_ticks_of_tracks_keyed_by_title_number() -> None:
    db, job = _numbered_job()
    job.tick_one_version = True
    before = _ticked(db)
    assert before == {"0", "1"}
    claimed = claims_of(job).sources[PRESET].tracks
    app, token = _jobs_app(secrets.token_bytes(32), db, hub=_Hub())
    assert _patch(app, token, {"tick_one_version": False}).status_code == 200
    assert _ticked(db) == before
    assert claims_of(job).sources[PRESET].tracks == claimed  # the recompute has no verdict to record


@pytest.mark.anyio
async def test_a_session_applied_before_the_rip_leaves_tracks_keyed_by_title_number() -> None:
    db, job = _numbered_job()
    before = _ticked(db)
    db.rows["transcode_presets"] = [_preset(TranscodeTool.NONE)]
    _park(db, job, _session(_preset(TranscodeTool.NONE)))
    await refresh_version_ticks(db, None, job, db.rows["tracks"])  # type: ignore[arg-type]
    assert _ticked(db) == before
