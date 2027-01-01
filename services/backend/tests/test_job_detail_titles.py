"""The job detail's title facts for the review card: whether MakeMKV's titles are in, which tracks it cannot
rip and which are 3D."""

from __future__ import annotations

import secrets
from typing import Any

import pytest
from arm_backend.identify.resolve.precedence import DISC_MAP_PREFIX
from arm_backend.job_failure import scan_failure_text
from arm_backend.track_selection import select_tracks_for_review
from arm_common import (
    Config,
    DiscType,
    JobStatus,
    RipInvocation,
    RipMethod,
    ScanFailureReason,
    TitleClass,
    TrackKind,
    TrackStatus,
)

from arm_common.enums import TrackRole
from arm_common.models import Track
from arm_common.schemas import ScanFailure, ScanResult
from fastapi.testclient import TestClient
from tests._fakes import FakeSession
from tests.bd_structure_scans import (
    EXTRA,
    OTHER_ANGLE,
    PICK,
    SUBSET,
    br3d_makemkv_titles,
    br3d_structure_scan,
    decoy_structure_scan,
)
from tests.test_jobs_router import _auth, _job, _make_app
from tests.test_ripper_router import _movie_preset

JOB_ID = "job_01JZXR7K3M5Q8N4VWA00000001"


@pytest.fixture
def signing_key() -> bytes:
    return secrets.token_bytes(32)


def _get_detail(signing_key: bytes, db: FakeSession) -> dict[str, Any]:
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.get(f"/api/jobs/{JOB_ID}", headers=_auth(token))
    assert r.status_code == 200, r.text
    body: dict[str, Any] = r.json()
    return body


def _held_db(scan: ScanResult, *, extra_meta: dict[str, Any] | None = None) -> FakeSession:
    db = FakeSession()
    job = _job(
        JOB_ID,
        status=JobStatus.AWAITING_REVIEW,
        meta={"scan_result": scan.model_dump(mode="json"), **(extra_meta or {})},
    )
    job.disc_type = DiscType.BLURAY
    db.rows["jobs"] = [job]
    tracks = select_tracks_for_review(JOB_ID, scan, _movie_preset())
    for n, track in enumerate(tracks):
        track.id, track.status, track.attempts = f"trk_{n}", TrackStatus.QUEUED, 0
    db.rows["tracks"] = tracks
    return db


def _detail(signing_key: bytes, scan: ScanResult, *, extra_meta: dict[str, Any] | None = None) -> dict[str, Any]:
    return _get_detail(signing_key, _held_db(scan, extra_meta=extra_meta))


def _by_ref(body: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {t["source_ref"]: t for t in body["tracks"]}


def test_a_structure_scan_without_makemkvs_titles_is_pending(signing_key: bytes) -> None:
    body = _detail(signing_key, br3d_structure_scan())
    assert body["titles_read"] == {"state": "pending", "failure": None, "message": None}
    assert not any(t["unrippable"] for t in body["tracks"])


def test_a_makemkv_failure_is_reported_with_its_typed_reason_and_sentence(signing_key: bytes) -> None:
    failure = ScanFailure(reason=ScanFailureReason.TIMED_OUT, detail="makemkv timed out")
    body = _detail(signing_key, br3d_structure_scan(), extra_meta={"makemkv_failure": failure.model_dump(mode="json")})
    assert body["titles_read"]["state"] == "failed"
    assert body["titles_read"]["failure"]["reason"] == "timed_out"
    assert body["titles_read"]["message"] == scan_failure_text(failure)


def test_titles_in_and_a_playlist_makemkv_does_not_list_is_unrippable(signing_key: bytes) -> None:
    scan = br3d_structure_scan().model_copy(
        update={"titles": [t for t in br3d_makemkv_titles() if t.source_file != "00102.mpls"]}
    )
    body = _detail(signing_key, scan)
    assert body["titles_read"] == {"state": "ready", "failure": None, "message": None}
    tracks = _by_ref(body)
    assert tracks[EXTRA]["unrippable"] is True
    assert not any(tracks[ref]["unrippable"] for ref in (PICK, OTHER_ANGLE, SUBSET))


def test_the_3d_playlists_are_marked(signing_key: bytes) -> None:
    tracks = _by_ref(_detail(signing_key, br3d_structure_scan()))
    assert [tracks[ref]["stereo_3d"] for ref in (EXTRA, PICK, OTHER_ANGLE, SUBSET)] == [False, True, True, True]


def test_a_whole_disc_dump_does_not_wait_for_makemkvs_titles(signing_key: bytes) -> None:
    """The same rule as Start: a data dump names no titles, so MakeMKV's list does not hold it."""
    db = _held_db(br3d_structure_scan())
    db.rows["tracks"] = [
        Track(
            id="trk_dump",
            job_id=JOB_ID,
            kind=TrackKind.DATA_DUMP,
            index=0,
            source_ref="disc",
            status=TrackStatus.QUEUED,
            attempts=0,
        )
    ]
    body = _get_detail(signing_key, db)
    assert body["titles_read"] == {"state": "ready", "failure": None, "message": None}


def test_a_job_without_a_structure_scan_is_ready_with_nothing_flagged(signing_key: bytes) -> None:
    db = FakeSession()
    db.rows["jobs"] = [_job(JOB_ID, status=JobStatus.AWAITING_REVIEW)]
    db.rows["tracks"] = []
    body = _get_detail(signing_key, db)
    assert body["titles_read"] == {"state": "ready", "failure": None, "message": None}


def test_a_makemkv_scan_flags_no_track(signing_key: bytes) -> None:
    """Only a structure scan's refs carry the facts: a disc MakeMKV scanned up front waits for nothing."""
    titles = br3d_makemkv_titles()
    assert any(t.stereo_3d for t in titles)
    body = _detail(signing_key, ScanResult(disc_type=DiscType.BLURAY, titles=titles))
    assert body["titles_read"] == {"state": "ready", "failure": None, "message": None}
    assert body["tracks"]
    assert not any(t["stereo_3d"] or t["unrippable"] for t in body["tracks"])


def test_a_job_keeping_one_version_names_none(signing_key: bytes) -> None:
    assert not any(t["version_name"] for t in _detail(signing_key, br3d_structure_scan())["tracks"])


def test_each_kept_version_of_the_film_carries_its_name(signing_key: bytes) -> None:
    db = _held_db(br3d_structure_scan())
    for track in db.rows["tracks"]:
        if track.source_ref == OTHER_ANGLE:
            track.excluded = False
    tracks = _by_ref(_get_detail(signing_key, db))
    assert (tracks[PICK]["version_name"], tracks[OTHER_ANGLE]["version_name"]) == ("Angle 1", "Angle 2")
    assert tracks[EXTRA]["version_name"] is None


@pytest.mark.parametrize(("method", "invocation"), [(RipMethod.MKV_ALL, "mkv_all"), (RipMethod.PER_TITLE, "per_title")])
def test_a_held_disc_says_how_start_would_rip_it(signing_key: bytes, method: RipMethod, invocation: str) -> None:
    db = _held_db(br3d_structure_scan().model_copy(update={"titles": br3d_makemkv_titles()}))
    db.rows["jobs"][0].rip_method = method
    db.rows["config"] = [Config(id=1, rip_method=method)]
    plan = _get_detail(signing_key, db)["job"]["rip_plan"]
    assert plan["invocation"] == invocation
    assert plan["titles"] > 0


def test_the_plan_is_made_with_the_routed_sessions_minimum_title_length(
    signing_key: bytes, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def longer_than_any_title(_session: object, _job: object) -> int:
        return 100_000

    monkeypatch.setattr("arm_backend.job_views.resolve_min_length_override", longer_than_any_title)
    db = _held_db(br3d_structure_scan().model_copy(update={"titles": br3d_makemkv_titles()}))
    db.rows["jobs"][0].rip_method = RipMethod.MKV_ALL
    plan = _get_detail(signing_key, db)["job"]["rip_plan"]
    assert (plan["min_length_seconds"], plan["titles"]) == (100_000, 0)


def test_a_started_disc_has_no_plan_only_the_recorded_invocation(signing_key: bytes) -> None:
    db = _held_db(br3d_structure_scan())
    job = db.rows["jobs"][0]
    job.rip_method, job.rip_invocation, job.status = RipMethod.AUTO, RipInvocation.PER_TITLE, JobStatus.RIPPING
    body = _get_detail(signing_key, db)["job"]
    assert (body["rip_plan"], body["rip_invocation"]) == (None, "per_title")


def test_an_abandoned_disc_that_never_started_has_no_plan(signing_key: bytes) -> None:
    db = _held_db(br3d_structure_scan())
    db.rows["jobs"][0].rip_method, db.rows["jobs"][0].status = RipMethod.AUTO, JobStatus.ABANDONED
    assert _get_detail(signing_key, db)["job"]["rip_plan"] is None


def _kept_and_decoy(signing_key: bytes, meta: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """A kept title and one decoy of it, served by the detail with the job's `meta`."""
    db = FakeSession()
    scan = decoy_structure_scan().model_dump(mode="json")
    db.rows["jobs"] = [_job(JOB_ID, status=JobStatus.AWAITING_REVIEW, meta={"scan_result": scan, **meta})]
    db.rows["tracks"] = [
        Track(
            id=f"trk_{n}",
            job_id=JOB_ID,
            kind=TrackKind.VIDEO_TITLE,
            index=n,
            source_ref=ref,
            status=TrackStatus.QUEUED,
            attempts=0,
            title_class=cls,
            title_class_ref=of,
        )
        for n, (ref, cls, of) in enumerate(
            [("00001.mpls", TitleClass.PRIMARY, None), ("00002.mpls", TitleClass.DECOY, "00001.mpls")]
        )
    ]
    return _by_ref(_get_detail(signing_key, db))


def test_the_kept_title_says_thediscdb_chose_it_when_the_claims_name_it_the_main_movie(signing_key: bytes) -> None:
    # TheDiscDB's main-movie call is placed as the disc map's claim.
    claims = {"sources": {DISC_MAP_PREFIX: {"tracks": {"00001.mpls": {"role": "main"}}}}}
    tracks = _kept_and_decoy(signing_key, {"identity_claims": claims})
    assert tracks["00001.mpls"]["title_class_reason"] == "thediscdb"
    assert tracks["00002.mpls"]["title_class_reason"] is None


def test_the_kept_title_is_first_listed_when_nothing_sets_it_apart(signing_key: bytes) -> None:
    tracks = _kept_and_decoy(signing_key, {})
    assert tracks["00001.mpls"]["title_class_reason"] == "first_listed"
    assert tracks["00002.mpls"]["title_class_reason"] is None


def test_a_version_filed_as_an_extra_gives_the_film_no_name(signing_key: bytes) -> None:
    """The names are the ones the files take: a film kept once beside a version filed as an extra has none."""
    db = _held_db(br3d_structure_scan())
    for track in db.rows["tracks"]:
        if track.source_ref == OTHER_ANGLE:
            track.excluded, track.role = False, TrackRole.EXTRA
    tracks = _by_ref(_get_detail(signing_key, db))
    assert (tracks[PICK]["version_name"], tracks[OTHER_ANGLE]["version_name"]) == (None, None)
