"""Replacing an earlier rip's output: a re-rip of the same disc takes over the paths a finished earlier job holds."""

from __future__ import annotations

import json
import secrets
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from arm_backend.auto_session import record_parked_reason
from arm_backend.path_template import DEFAULT_EXTRAS_TEMPLATES
from arm_common import (
    Job,
    JobStatus,
    ParkedReason,
    SessionApplication,
    SessionApplicationStatus,
    Track,
    TrackKind,
    TrackRole,
    TrackStatus,
    TranscodeTask,
    TranscodeTaskStatus,
)
from arm_common.enums import POST_RIP_JOB_STATUSES, DiscType
from arm_common.models.disc_fingerprint import DiscFingerprint
from arm_common.schemas import CollisionInfo, ParkedDetail

from tests._fakes import FakeSession
from tests.test_apply_session import _auth, _make_app, _seed
from tests.test_auto_session import CapturingHub

APPLYING = "job_01JZXR7K3M5Q8N4VWA00000001"
EARLIER = "job_01JZXR7K3M5Q8N4VWA00000000"
LATER = "job_01JZXR7K3M5Q8N4VWA0000000J"
OTHER_DISC = "job_01JZXR7K3M5Q8N4VW900000000"
EARLIEST = "job_01JZXR7K3M5Q8N4VW800000000"
FILM = "Iron Man (2008)/Iron Man - plex-1080p-h-265.mkv"
TRAILER = "Iron Man (2008)/Trailers/Theatrical Trailer - plex-1080p-h-265.mkv"
DISC = ("matrix256", "79ee")
EARLIER_CREATED = datetime(2026, 12, 12, 20, 0, tzinfo=UTC)
EARLIER_RIPPED = datetime(2026, 12, 12, 21, 30, tzinfo=UTC)


@pytest.fixture
def signing_key() -> bytes:
    return secrets.token_bytes(32)


def _seed_disc(db: FakeSession, *, applying_fingerprint: tuple[str, str] | None = DISC) -> None:
    _seed(db)
    db.rows["disc_fingerprints"] = (
        [DiscFingerprint(job_id=APPLYING, algo=applying_fingerprint[0], value=applying_fingerprint[1])]
        if applying_fingerprint
        else []
    )


def _hold(
    db: FakeSession,
    job_id: str,
    *,
    paths: tuple[str, ...] = (FILM,),
    task_status: TranscodeTaskStatus = TranscodeTaskStatus.DONE,
    job_status: JobStatus = JobStatus.RIPPED,
    fingerprint: tuple[str, str] | None = DISC,
    title: str = "Iron Man",
) -> None:
    """Seed `job_id` as a job whose one application holds `paths` with tasks in `task_status`."""
    db.rows["jobs"].append(
        Job(
            id=job_id,
            drive_id="drv_x",
            disc_type=DiscType.DVD,
            title=title,
            year=2008,
            status=job_status,
            metadata_json={},
            created_at=EARLIER_CREATED,
            ripped_at=EARLIER_RIPPED if job_status in POST_RIP_JOB_STATUSES else None,
        )
    )
    if fingerprint is not None:
        db.rows["disc_fingerprints"].append(DiscFingerprint(job_id=job_id, algo=fingerprint[0], value=fingerprint[1]))
    db.rows["session_applications"].append(
        SessionApplication(
            id=f"sap_{job_id}",
            session_id="ses_x",
            job_id=job_id,
            status=SessionApplicationStatus.DONE,
            overwrite=False,
        )
    )
    for n, path in enumerate(paths):
        db.rows["transcode_tasks"].append(
            TranscodeTask(
                id=f"txt_{job_id}_{n}",
                session_application_id=f"sap_{job_id}",
                source_track_id=f"trk_{job_id}_{n}",
                status=task_status,
                output_path=path,
                attempts=1,
                progress_pct=100,
            )
        )


def _with_trailer(db: FakeSession) -> None:
    """Give the applying job a trailer too, so the apply writes FILM and TRAILER."""
    db.rows["sessions"][0].extras_templates = dict(DEFAULT_EXTRAS_TEMPLATES)
    db.rows["tracks"].append(
        Track(
            id="trk_trailer",
            job_id=APPLYING,
            kind=TrackKind.VIDEO_TITLE,
            index=2,
            source_ref="2",
            expected_duration_seconds=144,
            role=TrackRole.TRAILER,
            episode_name="Theatrical Trailer",
            status=TrackStatus.DONE,
        )
    )


def _apply(signing_key: bytes, db: FakeSession, tmp_path: Path, **body: Any) -> Any:
    app, token = _make_app(signing_key, db, tmp_path)
    with TestClient(app) as client:
        return client.post(
            f"/api/jobs/{APPLYING}/transcode", json={"session_id": "ses_x", **body}, headers=_auth(token)
        )


def _task_ids(db: FakeSession) -> set[str]:
    return {t.id for t in db.rows["transcode_tasks"]}


def _replace(signing_key: bytes, db: FakeSession, tmp_path: Path, *job_ids: str) -> Any:
    return _apply(signing_key, db, tmp_path, overwrite=True, replace_job_ids=list(job_ids))


# --- what the collision says of the job holding the path -----------------------


def test_collision_with_an_earlier_finished_rip_names_it_as_replaceable(signing_key: bytes, tmp_path: Path) -> None:
    db = FakeSession()
    _seed_disc(db)
    _hold(db, EARLIER, title="Iron Man (first rip)")

    r = _apply(signing_key, db, tmp_path)

    assert r.status_code == 409
    (collision,) = r.json()["detail"]["collisions"]
    assert collision["existing_job_id"] == EARLIER
    assert collision["on_filesystem"] is False
    held_by = collision["existing_job"]
    assert held_by["id"] == EARLIER
    assert held_by["title"] == "Iron Man (first rip)"
    assert datetime.fromisoformat(held_by["created_at"]) == EARLIER_CREATED
    assert datetime.fromisoformat(held_by["ripped_at"]) == EARLIER_RIPPED
    assert held_by["same_disc"] is True
    assert held_by["earlier_rip_of_this_disc"] is True
    assert held_by["finished"] is True
    assert held_by["replaceable"] is True


def test_an_existing_task_whose_file_is_on_disk_is_on_the_filesystem(signing_key: bytes, tmp_path: Path) -> None:
    db = FakeSession()
    _seed_disc(db)
    _hold(db, EARLIER)
    (tmp_path / FILM).parent.mkdir(parents=True)
    (tmp_path / FILM).write_text("x")

    (collision,) = _apply(signing_key, db, tmp_path).json()["detail"]["collisions"]

    assert collision["reason"] == "existing_task"
    assert collision["on_filesystem"] is True


def test_the_applying_jobs_own_task_names_no_holding_job(signing_key: bytes, tmp_path: Path) -> None:
    db = FakeSession()
    _seed_disc(db)
    db.rows["session_applications"].append(
        SessionApplication(
            id="sap_own", session_id="ses_x", job_id=APPLYING, status=SessionApplicationStatus.DONE, overwrite=False
        )
    )
    db.rows["transcode_tasks"].append(
        TranscodeTask(
            id="txt_own",
            session_application_id="sap_own",
            source_track_id="trk_1",
            status=TranscodeTaskStatus.DONE,
            output_path=FILM,
        )
    )

    (collision,) = _apply(signing_key, db, tmp_path).json()["detail"]["collisions"]

    assert collision["existing_job_id"] == APPLYING
    assert collision["existing_job"] is None


def test_a_job_on_another_disc_is_not_an_earlier_rip(signing_key: bytes, tmp_path: Path) -> None:
    db = FakeSession()
    _seed_disc(db)
    _hold(db, OTHER_DISC, fingerprint=("matrix256", "0bad"))

    (collision,) = _apply(signing_key, db, tmp_path).json()["detail"]["collisions"]

    assert collision["existing_job"]["same_disc"] is False
    assert collision["existing_job"]["earlier_rip_of_this_disc"] is False
    assert collision["existing_job"]["finished"] is True
    assert collision["existing_job"]["replaceable"] is False


def test_a_job_without_fingerprints_never_qualifies(signing_key: bytes, tmp_path: Path) -> None:
    db = FakeSession()
    _seed_disc(db, applying_fingerprint=None)
    _hold(db, EARLIER, fingerprint=None)

    (collision,) = _apply(signing_key, db, tmp_path).json()["detail"]["collisions"]

    assert collision["existing_job"]["same_disc"] is False
    assert collision["existing_job"]["earlier_rip_of_this_disc"] is False
    assert collision["existing_job"]["replaceable"] is False


def test_a_later_job_of_the_same_disc_is_not_an_earlier_rip(signing_key: bytes, tmp_path: Path) -> None:
    db = FakeSession()
    _seed_disc(db)
    _hold(db, LATER)

    (collision,) = _apply(signing_key, db, tmp_path).json()["detail"]["collisions"]

    assert collision["existing_job"]["same_disc"] is True
    assert collision["existing_job"]["earlier_rip_of_this_disc"] is False
    assert collision["existing_job"]["replaceable"] is False


@pytest.mark.parametrize("task_status", [TranscodeTaskStatus.QUEUED, TranscodeTaskStatus.IN_PROGRESS])
def test_an_earlier_rip_still_transcoding_is_not_finished(
    signing_key: bytes, tmp_path: Path, task_status: TranscodeTaskStatus
) -> None:
    db = FakeSession()
    _seed_disc(db)
    _hold(db, EARLIER, task_status=task_status)

    (collision,) = _apply(signing_key, db, tmp_path).json()["detail"]["collisions"]

    assert collision["existing_job"]["earlier_rip_of_this_disc"] is True
    assert collision["existing_job"]["finished"] is False
    assert collision["existing_job"]["transcoding"] is True
    assert collision["existing_job"]["replaceable"] is False


def test_an_earlier_job_that_did_not_rip_is_not_finished_and_not_transcoding(
    signing_key: bytes, tmp_path: Path
) -> None:
    db = FakeSession()
    _seed_disc(db)
    _hold(db, EARLIER, job_status=JobStatus.FAILED)

    (collision,) = _apply(signing_key, db, tmp_path).json()["detail"]["collisions"]

    assert collision["existing_job"]["finished"] is False
    assert collision["existing_job"]["transcoding"] is False
    assert collision["existing_job"]["ripped_at"] is None


def test_one_unfinished_task_of_the_earlier_rip_leaves_it_unfinished(signing_key: bytes, tmp_path: Path) -> None:
    db = FakeSession()
    _seed_disc(db)
    _with_trailer(db)
    _hold(db, EARLIER, paths=(FILM, TRAILER))
    db.rows["transcode_tasks"][-1].status = TranscodeTaskStatus.QUEUED

    collisions = _apply(signing_key, db, tmp_path).json()["detail"]["collisions"]

    assert [c["existing_job"]["finished"] for c in collisions] == [False, False]


# --- replacing it ------------------------------------------------------------------


def test_replace_evicts_the_earlier_rips_tasks_and_queues_the_apply(signing_key: bytes, tmp_path: Path) -> None:
    db = FakeSession()
    _seed_disc(db)
    _hold(db, EARLIER)

    r = _replace(signing_key, db, tmp_path, EARLIER)

    assert r.status_code == 200, r.text
    body = r.json()
    assert body["session_application"]["status"] == "queued"
    assert [t["output_path"] for t in body["tasks"]] == [FILM]
    assert f"txt_{EARLIER}_0" not in _task_ids(db)
    # The earlier application held nothing else: it goes too.
    assert [a.job_id for a in db.rows["session_applications"]] == [APPLYING]
    # The earlier job and its records stay.
    assert any(j.id == EARLIER for j in db.rows["jobs"])


def test_replace_keeps_an_earlier_application_with_other_outputs(signing_key: bytes, tmp_path: Path) -> None:
    db = FakeSession()
    _seed_disc(db)
    _hold(db, EARLIER, paths=(FILM, "Iron Man (2008)/Iron Man - other.mkv"))

    r = _replace(signing_key, db, tmp_path, EARLIER)

    assert r.status_code == 200, r.text
    assert _task_ids(db) >= {f"txt_{EARLIER}_1"}
    assert f"txt_{EARLIER}_0" not in _task_ids(db)
    assert any(a.id == f"sap_{EARLIER}" for a in db.rows["session_applications"])


def test_replace_leaves_a_failed_task_of_the_earlier_rip_that_holds_no_path(signing_key: bytes, tmp_path: Path) -> None:
    """A failed task holds no path, so it does not collide and is not replaced."""
    db = FakeSession()
    _seed_disc(db)
    _with_trailer(db)
    _hold(db, EARLIER, paths=(FILM, TRAILER))
    db.rows["transcode_tasks"][-1].status = TranscodeTaskStatus.FAILED

    r = _replace(signing_key, db, tmp_path, EARLIER)

    assert r.status_code == 200, r.text
    assert f"txt_{EARLIER}_0" not in _task_ids(db)
    assert f"txt_{EARLIER}_1" in _task_ids(db)


def test_replace_leaves_the_earlier_rips_task_at_a_path_it_does_not_hold(signing_key: bytes, tmp_path: Path) -> None:
    """The earlier rip failed its trailer, whose path the apply also collides with as a file on disk: Replace
    takes only the paths that rip holds, so its failed trailer row, and so its application, stay."""
    db = FakeSession()
    _seed_disc(db)
    _with_trailer(db)
    _hold(db, EARLIER, paths=(FILM, TRAILER))
    db.rows["transcode_tasks"][-1].status = TranscodeTaskStatus.FAILED
    (tmp_path / TRAILER).parent.mkdir(parents=True)
    (tmp_path / TRAILER).write_text("x")

    r = _replace(signing_key, db, tmp_path, EARLIER)

    assert r.status_code == 200, r.text
    assert f"txt_{EARLIER}_0" not in _task_ids(db)
    assert f"txt_{EARLIER}_1" in _task_ids(db)
    assert any(a.id == f"sap_{EARLIER}" for a in db.rows["session_applications"])


def test_replace_touches_no_other_jobs_rows_at_a_replaced_path(signing_key: bytes, tmp_path: Path) -> None:
    """A job the apply does not name has a cancelled row at the replaced path (not live, so no collision): the
    eviction is scoped to the named jobs, and that row stays."""
    db = FakeSession()
    _seed_disc(db)
    _hold(db, EARLIER)
    _hold(db, OTHER_DISC, task_status=TranscodeTaskStatus.CANCELLED, fingerprint=("matrix256", "0bad"))

    r = _replace(signing_key, db, tmp_path, EARLIER)

    assert r.status_code == 200, r.text
    assert f"txt_{EARLIER}_0" not in _task_ids(db)
    assert f"txt_{OTHER_DISC}_0" in _task_ids(db)
    assert any(a.id == f"sap_{OTHER_DISC}" for a in db.rows["session_applications"])


def test_replace_is_refused_when_two_tracks_of_the_apply_share_a_replaced_path(
    signing_key: bytes, tmp_path: Path
) -> None:
    """Two tracks resolve to the path the earlier rip holds: replacing it would still write both to one file."""
    db = FakeSession()
    _seed_disc(db)
    _hold(db, EARLIER)
    db.rows["tracks"].append(
        Track(
            id="trk_2",
            job_id=APPLYING,
            kind=TrackKind.VIDEO_TITLE,
            index=2,
            source_ref="2",
            expected_duration_seconds=7000,
            status=TrackStatus.DONE,
        )
    )
    before = _task_ids(db)

    r = _replace(signing_key, db, tmp_path, EARLIER)

    assert r.status_code == 409
    (c,) = r.json()["detail"]["collisions"]
    assert (c["reason"], c["track_ids"]) == ("existing_task", ["trk_1", "trk_2"])
    assert c["cause"]["field"] == "template"
    assert _task_ids(db) == before


def test_replace_logs_the_eviction_and_tells_the_replaced_job(signing_key: bytes, tmp_path: Path) -> None:
    db = FakeSession()
    _seed_disc(db)
    _hold(db, EARLIER)
    hub = CapturingHub()
    app, token = _make_app(signing_key, db, tmp_path, hub=hub)

    with TestClient(app) as client:
        r = client.post(
            f"/api/jobs/{APPLYING}/transcode",
            json={"session_id": "ses_x", "overwrite": True, "replace_job_ids": [EARLIER]},
            headers=_auth(token),
        )

    assert r.status_code == 200, r.text
    (replaced,) = [e for e in hub.events if e["event_type"] == "session.output_replaced"]
    assert replaced["topic"] == "transcode.events"
    assert replaced["job_id"] == EARLIER
    assert replaced["payload"] == {"job_id": EARLIER, "replaced_by_job_id": APPLYING, "paths": [FILM]}


def test_replace_fills_a_session_parked_on_the_collision(signing_key: bytes, tmp_path: Path) -> None:
    db = FakeSession()
    _seed_disc(db)
    _hold(db, EARLIER)
    parked = SessionApplication(
        id="sap_parked",
        session_id="ses_x",
        job_id=APPLYING,
        status=SessionApplicationStatus.WAITING_IDENTIFY,
        overwrite=False,
        parked_reason=ParkedReason.COLLISIONS,
        parked_detail={"collisions": []},
    )
    db.rows["session_applications"].append(parked)

    r = _replace(signing_key, db, tmp_path, EARLIER)

    assert r.status_code == 200, r.text
    assert r.json()["session_application"]["id"] == "sap_parked"
    assert parked.status == SessionApplicationStatus.QUEUED
    assert parked.parked_reason is None
    assert f"txt_{EARLIER}_0" not in _task_ids(db)


def test_replace_without_overwrite_is_422(signing_key: bytes, tmp_path: Path) -> None:
    db = FakeSession()
    _seed_disc(db)
    _hold(db, EARLIER)

    r = _apply(signing_key, db, tmp_path, replace_job_ids=[EARLIER])

    assert r.status_code == 422
    assert f"txt_{EARLIER}_0" in _task_ids(db)


@pytest.mark.parametrize(
    ("holder", "hold"),
    [
        (OTHER_DISC, {"fingerprint": ("matrix256", "0bad")}),
        (LATER, {}),
        (EARLIER, {"task_status": TranscodeTaskStatus.QUEUED}),
        (EARLIER, {"task_status": TranscodeTaskStatus.IN_PROGRESS}),
    ],
)
def test_replace_of_a_job_that_is_not_replaceable_is_409_and_deletes_nothing(
    signing_key: bytes, tmp_path: Path, holder: str, hold: dict[str, Any]
) -> None:
    db = FakeSession()
    _seed_disc(db)
    _hold(db, holder, **hold)
    before = _task_ids(db)

    r = _replace(signing_key, db, tmp_path, holder)

    assert r.status_code == 409
    assert r.json()["detail"]["collisions"][0]["existing_job_id"] == holder
    assert _task_ids(db) == before
    assert len(db.rows["session_applications"]) == 1


def test_a_named_job_that_is_not_replaceable_blocks_the_valid_one_too(signing_key: bytes, tmp_path: Path) -> None:
    db = FakeSession()
    _seed_disc(db)
    _with_trailer(db)
    _hold(db, EARLIER, paths=(FILM,))
    _hold(db, OTHER_DISC, paths=(TRAILER,), fingerprint=("matrix256", "0bad"))
    before = _task_ids(db)

    r = _replace(signing_key, db, tmp_path, EARLIER, OTHER_DISC)

    assert r.status_code == 409
    assert {c["existing_job_id"] for c in r.json()["detail"]["collisions"]} == {EARLIER, OTHER_DISC}
    assert _task_ids(db) == before
    assert len(db.rows["session_applications"]) == 2


def test_a_cross_job_collision_not_named_still_blocks(signing_key: bytes, tmp_path: Path) -> None:
    db = FakeSession()
    _seed_disc(db)
    _with_trailer(db)
    _hold(db, EARLIER, paths=(FILM,))
    _hold(db, EARLIEST, paths=(TRAILER,))
    before = _task_ids(db)

    r = _replace(signing_key, db, tmp_path, EARLIER)

    assert r.status_code == 409
    assert len(r.json()["detail"]["collisions"]) == 2
    assert _task_ids(db) == before


def test_replace_of_two_earlier_rips_takes_both(signing_key: bytes, tmp_path: Path) -> None:
    db = FakeSession()
    _seed_disc(db)
    _with_trailer(db)
    _hold(db, EARLIER, paths=(FILM,))
    _hold(db, EARLIEST, paths=(TRAILER,))

    r = _replace(signing_key, db, tmp_path, EARLIER, EARLIEST)

    assert r.status_code == 200, r.text
    assert sorted(t["output_path"] for t in r.json()["tasks"]) == sorted([FILM, TRAILER])
    assert [a.job_id for a in db.rows["session_applications"]] == [APPLYING]


# --- a parked note keeps the holding job -----------------------------------------


def test_a_parked_collision_stores_the_holding_job_as_json() -> None:
    application = SessionApplication(
        id="sap_p", session_id="ses_x", job_id=APPLYING, status=SessionApplicationStatus.WAITING_IDENTIFY
    )
    collision = CollisionInfo.model_validate(
        {
            "output_path": FILM,
            "existing_task_id": f"txt_{EARLIER}_0",
            "on_filesystem": True,
            "reason": "existing_task",
            "existing_job_id": EARLIER,
            "existing_job": {
                "id": EARLIER,
                "title": "Iron Man",
                "created_at": EARLIER_CREATED,
                "earlier_rip_of_this_disc": True,
                "finished": True,
                "replaceable": True,
            },
        }
    )

    record_parked_reason(application, "collisions", ParkedDetail(collisions=[collision]))

    stored = json.loads(json.dumps(application.parked_detail))
    assert stored["collisions"][0]["existing_job"]["id"] == EARLIER
    assert stored["collisions"][0]["existing_job"]["replaceable"] is True


def test_a_collision_stored_before_the_holding_job_was_recorded_has_none() -> None:
    old = CollisionInfo.model_validate(
        {
            "output_path": FILM,
            "existing_task_id": f"txt_{EARLIER}_0",
            "on_filesystem": False,
            "reason": "existing_task",
            "existing_job_id": EARLIER,
        }
    )
    assert old.existing_job is None
