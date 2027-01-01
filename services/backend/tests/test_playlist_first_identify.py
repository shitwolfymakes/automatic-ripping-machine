"""Playlist-first Blu-ray identify: tracks from the structure, the title map posted by the background MakeMKV
run, Start's dependence on it and the rip-start response's title numbers. DVD behaviour stays as it was."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient

from arm_backend.identify.place.disc_map import DiscMapPlacer
from arm_backend.identify.place.runner import default_placers
from arm_backend.identify.resolve.claims import claims_of, record_manual_job, record_manual_track, record_preset
from arm_backend.metadata.providers.thediscdb.snapshot import DiscMapMatch
from arm_backend.metadata.base import ProviderRecord
from arm_backend.routers import jobs as jobs_router
from arm_backend.routers import ripper as ripper_router
from arm_backend.title_map_service import title_numbers
from arm_backend.track_selection import select_tracks_for_review
from arm_backend.job_failure import scan_failure_text
from arm_common import DiscType, JobStatus, RipMethod, ScanFailureReason, TrackStatus
from arm_common.enums import TrackKind
from arm_common.models import Track
from arm_common.schemas import BdPlaylist, DiscFingerprintInput, ScanFailure, ScanResult, ScanTitle
from arm_common.title_classes import TitleClass
from tests._fakes import FakeSession
from tests._identify_app import FakeWork, placement_runner
from tests.bd_structure_scans import (
    EXTRA,
    OTHER_ANGLE,
    PICK,
    SUBSET,
    br3d_makemkv_titles,
    br3d_structure_scan,
)
from tests.test_ripper_router import (
    _OWNER_HEADERS,
    _SERVICE_AUTH,
    _config,
    _drive,
    _Hub,
    _job,
    _main_feature_default_preset,
    _make_app,
    _movie_preset,
    _scan_dict,
    _track,
)

JOB_ID = "job_01JZXR7K3M5Q8N4VWA00000001"


def _structure_job(
    scan: ScanResult, *, status: JobStatus = JobStatus.AWAITING_REVIEW, with_tracks: bool = True, db: FakeSession
) -> Any:
    job = _job(JOB_ID, status=status, disc_type=DiscType.BLURAY, meta={"scan_result": scan.model_dump(mode="json")})
    # An identified disc: the operator named it, so settling it again applies rather than misses.
    record_manual_job(job, {"title": "Feature"})
    db.rows["drives"] = [_drive()]
    db.rows.setdefault("config", [_config()])
    db.rows["jobs"] = [job]
    db.rows["rip_presets"] = [_movie_preset()]
    db.rows["tracks"] = []
    if with_tracks:
        tracks = select_tracks_for_review(JOB_ID, scan, _movie_preset())
        for n, track in enumerate(tracks):
            track.id, track.status, track.attempts = f"trk_{n}", TrackStatus.QUEUED, 0
        # The ticks are the preset's claim, as review persistence records them.
        record_preset(job, tracks, now=datetime.now(UTC))
        db.rows["tracks"] = tracks
    return job


def _post_titles(client: TestClient, body: dict[str, Any]) -> Any:
    return client.post(f"/api/ripper/jobs/{JOB_ID}/titles", json=body, headers=_OWNER_HEADERS)


def _mkv_titles(*, drop: str | None = None) -> list[dict[str, Any]]:
    """MakeMKV's list for the 3D disc; `drop` leaves out the title for that source file."""
    titles = [t for t in br3d_makemkv_titles() if t.source_file != drop]
    return [t.model_dump(mode="json") for t in titles]


def _by_ref(db: FakeSession) -> dict[str, Track]:
    return {t.source_ref: t for t in db.rows["tracks"]}


# --- identify builds tracks from the structure, before MakeMKV has run ---


def test_identify_with_a_structure_scan_parks_the_card_with_tracks_keyed_by_title_ref() -> None:
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config(hold_for_review=True)]
    db.rows["rip_presets"] = [_movie_preset()]
    hub = _Hub()
    app = _make_app(db, work=FakeWork(ProviderRecord(title="Feature", year=2017, kind="movie")), hub=hub)
    scan = br3d_structure_scan()
    with TestClient(app) as client:
        r = client.post(
            "/api/ripper/identify",
            json={"drive_id": "drv_x", "scan_result": scan.model_dump(mode="json")},
            headers=_SERVICE_AUTH,
        )
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "awaiting_review"
    tracks = {t.source_ref: t for t in db.added if isinstance(t, Track)}
    assert set(tracks) == {EXTRA, PICK, OTHER_ANGLE, SUBSET}
    assert [tracks[r].excluded for r in (EXTRA, PICK, OTHER_ANGLE, SUBSET)] == [False, False, True, True]
    assert (tracks[OTHER_ANGLE].title_class, tracks[OTHER_ANGLE].title_class_ref) == (TitleClass.ANGLE, PICK)
    stored = ScanResult.model_validate(db.rows["jobs"][0].metadata_json["scan_result"])
    assert stored.titles == [] and len(stored.playlists) == 3  # MakeMKV's titles are not there yet


def test_a_structure_scan_is_placed_from_the_disc_map_once_its_title_map_lands() -> None:
    """Identify of a structure scan waits for MakeMKV's titles: nothing is placed until the title map is posted,
    then the disc map's placements are keyed by the structure's refs."""
    match = DiscMapMatch(
        kind="movie",
        title_slug="feature-2017",
        release_slug="r",
        disc={"Titles": [{"SourceFile": "00102.mpls", "Duration": "0:04:47", "Item": {"Type": "Featurette"}}]},
        metadata={"Title": "Feature", "Year": 2017},
        release={},
    )
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config(hold_for_review=True, thediscdb=True)]
    db.rows["rip_presets"] = [_movie_preset()]
    holder: list[Any] = []
    runner = placement_runner(db, holder, {**default_placers(), "disc_map": DiscMapPlacer(lambda _facts: match)})
    app = _make_app(db, work=FakeWork(ProviderRecord(title="Feature", year=2017, kind="movie")), placement=runner)
    holder.append(app.state.identify)
    scan = br3d_structure_scan().model_copy(
        update={"fingerprints": [DiscFingerprintInput(algo="thediscdb", value="ABC")]}
    )
    with TestClient(app) as client:
        r = client.post(
            "/api/ripper/identify",
            json={"drive_id": "drv_x", "scan_result": scan.model_dump(mode="json")},
            headers=_SERVICE_AUTH,
        )
        assert r.status_code == 200, r.text
        client.portal.call(runner.drain)  # type: ignore[union-attr]
        job = db.rows["jobs"][0]
        assert "placement:disc_map" not in claims_of(job).sources
        for track in db.rows["tracks"]:
            track.status, track.attempts = TrackStatus.QUEUED, 0
        posted = client.post(
            f"/api/ripper/jobs/{job.id}/titles", json={"titles": _mkv_titles()}, headers=_OWNER_HEADERS
        )
        assert posted.status_code == 204, posted.text
        client.portal.call(runner.drain)  # type: ignore[union-attr]
    assert set(claims_of(job).sources["placement:disc_map"].tracks) == {EXTRA}


# --- the title map arrives ---


def test_titles_post_stores_makemkvs_titles_and_refreshes_sizes_and_names() -> None:
    db = FakeSession()
    scan = br3d_structure_scan()
    _structure_job(scan, db=db)
    mkv = _mkv_titles()
    mkv[1]["playlist_name"] = "FPL_MainFeature"
    mkv[1]["size_bytes"] = 43_000_000_000
    hub = _Hub()
    with TestClient(_make_app(db, hub=hub)) as client:
        r = _post_titles(client, {"titles": mkv})
    assert r.status_code == 204, r.text
    stored = ScanResult.model_validate(db.rows["jobs"][0].metadata_json["scan_result"])
    assert [t.index for t in stored.titles] == [0, 1, 2, 3] and len(stored.playlists) == 3
    pick = _by_ref(db)[PICK]
    assert (pick.expected_size_bytes, pick.playlist_name) == (43_000_000_000, "FPL_MainFeature")
    assert any(e["event_type"] == "job.identity_updated" for e in hub.events)
    assert {e["payload"]["track_id"] for e in hub.events if e["event_type"] == "track.updated"} >= {"trk_1"}


def test_a_title_makemkv_gives_no_size_keeps_the_structures_estimate() -> None:
    db = FakeSession()
    _structure_job(br3d_structure_scan(), db=db)
    estimate = _by_ref(db)[EXTRA].expected_size_bytes
    mkv = _mkv_titles()
    mkv[0]["size_bytes"] = None
    with TestClient(_make_app(db)) as client:
        _post_titles(client, {"titles": mkv})
    assert estimate is not None and _by_ref(db)[EXTRA].expected_size_bytes == estimate


def test_a_playlist_makemkv_does_not_list_is_unticked_through_the_preset_claim() -> None:
    db = FakeSession()
    scan = br3d_structure_scan()
    job = _structure_job(scan, db=db)
    with TestClient(_make_app(db)) as client:
        r = _post_titles(client, {"titles": _mkv_titles(drop="00102.mpls")})
    assert r.status_code == 204, r.text
    tracks = _by_ref(db)
    assert tracks[EXTRA].excluded is True
    assert tracks[PICK].excluded is False
    assert claims_of(job).sources["preset"].tracks[EXTRA].selected is False


def test_a_thediscdb_tick_on_an_unrippable_ref_does_not_outrank_the_drop() -> None:
    from arm_backend.identify.resolve.claims import put_source
    from arm_common.schemas.identity import SourceClaims, TrackClaim

    db = FakeSession()
    job = _structure_job(br3d_structure_scan(), db=db)
    put_source(job, "placement:disc_map", SourceClaims(tracks={EXTRA: TrackClaim(selected=True)}, status="ok"))
    with TestClient(_make_app(db)) as client:
        _post_titles(client, {"titles": _mkv_titles(drop="00102.mpls")})
    assert _by_ref(db)[EXTRA].excluded is True
    with TestClient(_make_app(db)) as client:  # a later resolve keeps it dropped
        _post_titles(client, {"titles": _mkv_titles(drop="00102.mpls")})
    assert _by_ref(db)[EXTRA].excluded is True


def test_an_operator_tick_made_before_the_map_is_dropped_for_an_unrippable_ref() -> None:
    db = FakeSession()
    job = _structure_job(br3d_structure_scan(), db=db)
    extra = _by_ref(db)[EXTRA]
    extra.excluded = True  # the operator ticks a title the preset left unticked...
    assert record_manual_track(job, extra, {"excluded": False})  # ...so a manual claim is recorded
    extra.excluded = False
    with TestClient(_make_app(db)) as client:
        _post_titles(client, {"titles": _mkv_titles(drop="00102.mpls")})
    assert extra.excluded is True
    manual = claims_of(job).sources.get("manual")
    assert manual is None or EXTRA not in manual.tracks  # the tick is withdrawn, not just outvoted


# A video disc waiting for the operator is a blocked miss on its card (awaiting_review), never awaiting_user_id.
@pytest.mark.parametrize("held", [JobStatus.AWAITING_REVIEW])
def test_a_titles_failure_is_stored_and_keeps_the_job_where_it_is(held: JobStatus) -> None:
    """The failure is stored for the card's outcomes (retry, whole-disc rip, eject); the job is not failed."""
    db = FakeSession()
    db.rows["config"] = [_config(hold_for_review=True)]
    job = _structure_job(br3d_structure_scan(), status=held, db=db)
    hub = _Hub()
    with TestClient(_make_app(db, hub=hub)) as client:
        r = _post_titles(client, {"failure": {"reason": "timed_out", "detail": "makemkvcon timed out"}})
    assert r.status_code == 204, r.text
    assert job.status == held
    assert job.metadata_json["makemkv_failure"] == {
        "reason": "timed_out",
        "detail": "makemkvcon timed out",
        "output_tail": [],
    }
    assert any(e["event_type"] == "job.identity_updated" for e in hub.events)


@pytest.mark.parametrize("over", [JobStatus.FAILED, JobStatus.ABANDONED, JobStatus.RIPPED])
def test_a_titles_report_for_a_job_that_is_over_is_refused(over: JobStatus) -> None:
    db = FakeSession()
    job = _structure_job(br3d_structure_scan(), status=over, db=db)
    with TestClient(_make_app(db)) as client:
        r = _post_titles(client, {"titles": _mkv_titles()})
    assert r.status_code == 409
    assert over.value in r.json()["detail"]
    assert job.status == over and not job.metadata_json["scan_result"]["titles"]


@pytest.mark.parametrize("unheld", [JobStatus.RIPPING, JobStatus.IDENTIFIED])
def test_a_titles_failure_fails_a_job_no_review_card_holds_with_the_reason(unheld: JobStatus) -> None:
    """RIPPING: Start was pressed while MakeMKV was still reading, and the rip waits for a map that will never
    come. IDENTIFIED: no hold, so the disc would rip as soon as the titles were in. Neither has a card to offer the
    outcomes on, so the job fails with the reason instead of hanging."""
    db = FakeSession()
    job = _structure_job(br3d_structure_scan(), status=unheld, db=db)
    hub = _Hub()
    with TestClient(_make_app(db, hub=hub)) as client:
        r = _post_titles(client, {"failure": {"reason": "volume_key_unknown", "detail": "d"}})
    assert r.status_code == 204, r.text
    assert job.status == JobStatus.FAILED
    failed = [e for e in hub.events if e["event_type"] == "rip.failed"]
    assert failed and failed[0]["payload"]["reason"] == scan_failure_text(
        ScanFailure(reason=ScanFailureReason.VOLUME_KEY_UNKNOWN, detail="d")
    )


def test_a_later_titles_post_clears_an_earlier_failure() -> None:
    db = FakeSession()
    job = _structure_job(br3d_structure_scan(), db=db)
    job.metadata_json = {**job.metadata_json, "makemkv_failure": {"reason": "timed_out", "detail": "old"}}
    with TestClient(_make_app(db)) as client:
        _post_titles(client, {"titles": _mkv_titles()})
    assert "makemkv_failure" not in job.metadata_json


def test_titles_post_for_a_disc_without_a_structure_scan_is_refused() -> None:
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["jobs"] = [_job(JOB_ID, status=JobStatus.AWAITING_REVIEW, meta={"scan_result": _scan_dict()})]
    with TestClient(_make_app(db)) as client:
        r = _post_titles(client, {"titles": _mkv_titles()})
    assert r.status_code == 409


def test_titles_post_without_a_stored_scan_is_refused() -> None:
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["jobs"] = [_job(JOB_ID, status=JobStatus.AWAITING_REVIEW)]
    with TestClient(_make_app(db)) as client:
        r = _post_titles(client, {"titles": _mkv_titles()})
    assert r.status_code == 409


# --- Start depends on the map ---


def test_rip_start_before_the_titles_arrive_is_refused_as_pending() -> None:
    db = FakeSession()
    _structure_job(br3d_structure_scan(), db=db)
    with TestClient(_make_app(db)) as client:
        r = client.post(f"/api/ripper/jobs/{JOB_ID}/rip-start", headers=_OWNER_HEADERS)
    assert r.status_code == 409
    assert "titles_pending" in r.json()["detail"]


def test_rip_start_after_a_titles_failure_is_refused() -> None:
    """A disc held for review keeps its card, and the failure with it, for the outcomes."""
    db = FakeSession()
    job = _structure_job(br3d_structure_scan(), db=db)
    job.metadata_json = {**job.metadata_json, "makemkv_failure": {"reason": "volume_key_unknown", "detail": "d"}}
    with TestClient(_make_app(db)) as client:
        r = client.post(f"/api/ripper/jobs/{JOB_ID}/rip-start", headers=_OWNER_HEADERS)
    assert r.status_code == 409
    assert r.json()["detail"] == "makemkv_failed: volume_key_unknown: d"
    assert job.status == JobStatus.AWAITING_REVIEW


@pytest.mark.parametrize(
    ("unheld", "route"),
    [(JobStatus.IDENTIFIED, "rip-start"), (JobStatus.RIPPING, "rip-start"), (JobStatus.RIPPING, "resume")],
)
def test_a_rip_of_a_disc_makemkv_could_not_read_fails_a_job_no_review_card_holds(unheld: JobStatus, route: str) -> None:
    """An identified job reaches rip-start with an older failure once its identity is accepted with no hold; nothing
    else would end it, and the ripper would ask again on every heartbeat."""
    db = FakeSession()
    job = _structure_job(br3d_structure_scan(), status=unheld, db=db)
    job.metadata_json = {**job.metadata_json, "makemkv_failure": {"reason": "volume_key_unknown", "detail": "d"}}
    hub = _Hub()
    with TestClient(_make_app(db, hub=hub)) as client:
        r = client.post(f"/api/ripper/jobs/{JOB_ID}/{route}", headers=_OWNER_HEADERS)
    assert r.status_code == 409
    assert r.json()["detail"] == "makemkv_failed: volume_key_unknown: d"
    assert job.status == JobStatus.FAILED
    [failed] = [e for e in hub.events if e["event_type"] == "rip.failed"]
    assert failed["payload"]["reason"] == scan_failure_text(
        ScanFailure(reason=ScanFailureReason.VOLUME_KEY_UNKNOWN, detail="d")
    )


def test_rip_start_answers_the_title_numbers_of_the_map() -> None:
    db = FakeSession()
    _structure_job(br3d_structure_scan(), db=db)
    with TestClient(_make_app(db)) as client:
        _post_titles(client, {"titles": _mkv_titles()})
        r = client.post(f"/api/ripper/jobs/{JOB_ID}/rip-start", headers=_OWNER_HEADERS)
    assert r.status_code == 200, r.text
    assert r.json()["title_numbers"] == {EXTRA: 0, PICK: 1, OTHER_ANGLE: 2, SUBSET: 3}
    assert {t["source_ref"] for t in r.json()["tracks"]} == {EXTRA, PICK, OTHER_ANGLE, SUBSET}


def _status_by_ref(response: Any) -> dict[str, str]:
    return {t["source_ref"]: t["status"] for t in response.json()["tracks"]}


def test_rip_start_skips_an_unticked_title_makemkv_did_not_list() -> None:
    """The rip cannot read it, so it is skipped rather than failed; the unticked titles MakeMKV did list are still
    read by a whole-disc rip."""
    db = FakeSession()
    _structure_job(br3d_structure_scan(), db=db)
    with TestClient(_make_app(db)) as client:
        _post_titles(client, {"titles": _mkv_titles(drop=EXTRA)})
        r = client.post(f"/api/ripper/jobs/{JOB_ID}/rip-start", headers=_OWNER_HEADERS)
    assert r.status_code == 200, r.text
    assert _status_by_ref(r) == {EXTRA: "skipped", PICK: "queued", OTHER_ANGLE: "queued", SUBSET: "queued"}


def test_rip_start_leaves_a_ticked_unlisted_title_to_fail() -> None:
    """The operator asked for it, so the ripper reports that MakeMKV has no number for it."""
    db = FakeSession()
    _structure_job(br3d_structure_scan(), db=db)
    with TestClient(_make_app(db)) as client:
        _post_titles(client, {"titles": _mkv_titles(drop=EXTRA)})
        next(t for t in db.rows["tracks"] if t.source_ref == EXTRA).excluded = False
        r = client.post(f"/api/ripper/jobs/{JOB_ID}/rip-start", headers=_OWNER_HEADERS)
    assert r.status_code == 200, r.text
    assert _status_by_ref(r)[EXTRA] == "queued"


@pytest.mark.parametrize("left_as", [TrackStatus.QUEUED, TrackStatus.FAILED])
def test_resume_skips_an_unticked_title_makemkv_did_not_list(left_as: TrackStatus) -> None:
    """A rip begins on resume when the ripper was away at Start, so it never went through rip-start; and a title
    an earlier attempt failed for want of a title number is set back to queued by the reset, then skipped."""
    db = FakeSession()
    _structure_job(br3d_structure_scan(), status=JobStatus.RIPPING, db=db)
    with TestClient(_make_app(db)) as client:
        _post_titles(client, {"titles": _mkv_titles(drop=EXTRA)})
        next(t for t in db.rows["tracks"] if t.source_ref == EXTRA).status = left_as
        r = client.post(f"/api/ripper/jobs/{JOB_ID}/resume", headers=_OWNER_HEADERS)
    assert r.status_code == 200, r.text
    assert _status_by_ref(r) == {EXTRA: "skipped", PICK: "queued", OTHER_ANGLE: "queued", SUBSET: "queued"}


def test_resume_leaves_a_ticked_unlisted_title_to_fail() -> None:
    db = FakeSession()
    _structure_job(br3d_structure_scan(), status=JobStatus.RIPPING, db=db)
    with TestClient(_make_app(db)) as client:
        _post_titles(client, {"titles": _mkv_titles(drop=EXTRA)})
        next(t for t in db.rows["tracks"] if t.source_ref == EXTRA).excluded = False
        r = client.post(f"/api/ripper/jobs/{JOB_ID}/resume", headers=_OWNER_HEADERS)
    assert r.status_code == 200, r.text
    assert _status_by_ref(r)[EXTRA] == "queued"


def test_resume_answers_the_same_title_numbers() -> None:
    db = FakeSession()
    _structure_job(br3d_structure_scan(), status=JobStatus.RIPPING, db=db)
    with TestClient(_make_app(db)) as client:
        _post_titles(client, {"titles": _mkv_titles()})
        r = client.post(f"/api/ripper/jobs/{JOB_ID}/resume", headers=_OWNER_HEADERS)
    assert r.status_code == 200, r.text
    assert r.json()["title_numbers"] == {EXTRA: 0, PICK: 1, OTHER_ANGLE: 2, SUBSET: 3}


def _select_with_db_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    """Give the tracks rip-start selects the column defaults a real database would."""
    real_select = ripper_router.select_rip_tracks

    def _select(*args: Any, **kwargs: Any) -> list[Track]:
        tracks = real_select(*args, **kwargs)
        for n, track in enumerate(tracks):
            track.id, track.status, track.attempts = f"trk_{n}", TrackStatus.QUEUED, 0
        return tracks

    monkeypatch.setattr(ripper_router, "select_rip_tracks", _select)


def test_rip_start_without_review_tracks_selects_from_the_structure_and_skips_unrippable_refs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _select_with_db_defaults(monkeypatch)
    db = FakeSession()
    _structure_job(br3d_structure_scan(), status=JobStatus.IDENTIFIED, with_tracks=False, db=db)
    with TestClient(_make_app(db)) as client:
        _post_titles(client, {"titles": _mkv_titles(drop="00102.mpls")})
        r = client.post(f"/api/ripper/jobs/{JOB_ID}/rip-start", headers=_OWNER_HEADERS)
    assert r.status_code == 200, r.text
    assert {t["source_ref"] for t in r.json()["tracks"] if not t["excluded"]} == {PICK}
    assert _status_by_ref(r)[EXTRA] == "skipped"


def _two_copies_scan() -> ScanResult:
    """The same film as two playlists; the classifier keeps the first and calls the second its duplicate."""
    copies = [
        BdPlaylist(name=name, clips=[1, 2], clip_seconds=[3000.0, 3000.0], duration_seconds=6000, chapter_count=4)
        for name in ("00800.mpls", "00801.mpls")
    ]
    return ScanResult(disc_type=DiscType.BLURAY, min_title_length_seconds=120, playlists=copies)


def _makemkv_title(index: int, source_file: str, seconds: int) -> dict[str, Any]:
    return ScanTitle(index=index, duration_seconds=seconds, source_file=source_file, segment_map=[1, 2]).model_dump(
        mode="json"
    )


def test_rip_start_takes_the_copy_makemkv_lists_when_it_does_not_list_the_original(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _select_with_db_defaults(monkeypatch)
    db = FakeSession()
    _structure_job(_two_copies_scan(), status=JobStatus.IDENTIFIED, with_tracks=False, db=db)
    db.rows["rip_presets"] = [_main_feature_default_preset()]
    with TestClient(_make_app(db)) as client:
        _post_titles(client, {"titles": [_makemkv_title(0, "00801.mpls", 6000)]})
        r = client.post(f"/api/ripper/jobs/{JOB_ID}/rip-start", headers=_OWNER_HEADERS)
    assert r.status_code == 200, r.text
    assert {t["source_ref"] for t in r.json()["tracks"] if not t["excluded"]} == {"00801.mpls"}
    assert r.json()["title_numbers"] == {"00801.mpls": 0}


def test_rip_start_tracks_carry_makemkvs_length_not_the_structures(monkeypatch: pytest.MonkeyPatch) -> None:
    """`--minlength` filters on MakeMKV's length, and the ripper pairs files with the tracks at least that long."""
    _select_with_db_defaults(monkeypatch)
    db = FakeSession()
    _structure_job(_two_copies_scan(), status=JobStatus.IDENTIFIED, with_tracks=False, db=db)
    titles = [_makemkv_title(0, "00800.mpls", 5999), _makemkv_title(1, "00801.mpls", 5999)]
    with TestClient(_make_app(db)) as client:
        _post_titles(client, {"titles": titles})
        r = client.post(f"/api/ripper/jobs/{JOB_ID}/rip-start", headers=_OWNER_HEADERS)
    assert r.status_code == 200, r.text
    assert {t["source_ref"]: t["expected_duration_seconds"] for t in r.json()["tracks"]} == {
        "00800.mpls": 5999,
        "00801.mpls": 5999,
    }


def test_titles_post_gives_held_tracks_makemkvs_length() -> None:
    db = FakeSession()
    _structure_job(_two_copies_scan(), db=db)
    assert {t.expected_duration_seconds for t in db.rows["tracks"]} == {6000}
    with TestClient(_make_app(db)) as client:
        r = _post_titles(client, {"titles": [_makemkv_title(0, "00800.mpls", 5999)]})
    assert r.status_code == 204
    assert {ref: t.expected_duration_seconds for ref, t in _by_ref(db).items()} == {
        "00800.mpls": 5999,
        "00801.mpls": 6000,  # MakeMKV did not list it: the structure's figure stays
    }


def _titles_with_a_raw_stream_first() -> list[dict[str, Any]]:
    """MakeMKV's list with a stream file no playlist stands for as title 0: every other number moves up by one."""
    raw = ScanTitle(index=0, duration_seconds=300, source_file="00999.m2ts")
    moved = [t.model_copy(update={"index": t.index + 1}) for t in br3d_makemkv_titles()]
    return [t.model_dump(mode="json") for t in [raw, *moved]]


@pytest.mark.parametrize("method", [RipMethod.MKV_ALL, RipMethod.AUTO])
async def test_start_pressed_before_the_titles_arrive_leaves_the_plan_to_rip_start(method: RipMethod) -> None:
    """The plan is made of MakeMKV's numbers. Frozen at Start from an empty title list it would be `mkv all`, and
    the stream file's output would shift every later file onto the wrong track."""
    db = FakeSession()
    job = _structure_job(br3d_structure_scan(), db=db)
    job.rip_method = method
    await jobs_router._start_held_job(db, _Hub(), job)
    assert job.status == JobStatus.RIPPING
    assert job.rip_invocation is None
    with TestClient(_make_app(db)) as client:
        assert _post_titles(client, {"titles": _titles_with_a_raw_stream_first()}).status_code == 204
        r = client.post(f"/api/ripper/jobs/{JOB_ID}/rip-start", headers=_OWNER_HEADERS)
    assert r.status_code == 200, r.text
    assert r.json()["rip_invocation"] == "per_title"


def test_a_held_blu_ray_scanned_before_tracks_were_keyed_by_playlist_keeps_its_title_numbers() -> None:
    """Such a job stored its playlists beside MakeMKV's titles, with tracks numbered by title."""
    db = FakeSession()
    scan = br3d_structure_scan().model_copy(update={"titles": br3d_makemkv_titles()})
    _structure_job(scan, with_tracks=False, db=db)
    db.rows["tracks"] = [_track(f"trk_{i}", status=TrackStatus.QUEUED, index=i) for i in range(4)]
    with TestClient(_make_app(db)) as client:
        r = client.post(f"/api/ripper/jobs/{JOB_ID}/rip-start", headers=_OWNER_HEADERS)
    assert r.status_code == 200, r.text
    numbers = r.json()["title_numbers"]
    assert {t["source_ref"]: numbers[t["source_ref"]] for t in r.json()["tracks"]} == {"0": 0, "1": 1, "2": 2, "3": 3}


def test_rip_start_of_a_dvd_answers_the_identity_map() -> None:
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["jobs"] = [_job(JOB_ID, status=JobStatus.RIPPING, meta={"scan_result": _scan_dict()})]
    db.rows["tracks"] = [_track("trk_1", status=TrackStatus.QUEUED, index=1)]
    full = _track("trk_2", status=TrackStatus.QUEUED, index=0)
    full.source_ref, full.kind = "full", TrackKind.DATA_DUMP
    db.rows["tracks"].append(full)
    with TestClient(_make_app(db)) as client:
        r = client.post(f"/api/ripper/jobs/{JOB_ID}/rip-start", headers=_OWNER_HEADERS)
    assert r.status_code == 200, r.text
    assert r.json()["title_numbers"] == {"1": 1}


def test_title_numbers_of_a_structure_scan_come_only_from_the_map() -> None:
    """A ref the map does not number gets none, even one that happens to look like a title number."""
    scan = br3d_structure_scan().model_copy(update={"titles": br3d_makemkv_titles()})
    stray = _track("trk_9", status=TrackStatus.QUEUED, index=7)
    stray.source_ref = "7"
    assert title_numbers(scan, [stray]) == {EXTRA: 0, PICK: 1, OTHER_ANGLE: 2, SUBSET: 3}


def test_a_fallback_blu_ray_answers_the_identity_map() -> None:
    db = FakeSession()
    scan = ScanResult(disc_type=DiscType.BLURAY, titles=[ScanTitle(index=4, duration_seconds=7000)])
    _structure_job(scan, status=JobStatus.RIPPING, with_tracks=False, db=db)
    db.rows["tracks"] = [_track("trk_1", status=TrackStatus.QUEUED, index=4)]
    with TestClient(_make_app(db)) as client:
        r = client.post(f"/api/ripper/jobs/{JOB_ID}/rip-start", headers=_OWNER_HEADERS)
    assert r.json()["title_numbers"] == {"4": 4}
