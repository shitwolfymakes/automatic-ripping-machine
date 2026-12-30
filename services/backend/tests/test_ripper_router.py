"""Ripper router endpoint coverage: config, register, identify, get_job,
in-flight-job, rip-start, update-track state machine, rip-complete.
Fake-session + mocked dispatcher/hub, service-token and drive-owner auth.

(heartbeat/resume/min-length are covered by their own modules.)
"""

from __future__ import annotations

import asyncio
import logging
import re
import secrets
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from typing import Any


from fastapi import FastAPI
from fastapi.testclient import TestClient

import pytest

from arm_backend.db import get_session
from arm_backend.job_failure import scan_failure_text
from arm_backend.metadata.base import MatchKind, MetadataResult
from arm_backend import identify_flow, rip_preset_resolution
from arm_backend.routers import ripper as ripper_router
from arm_backend.identity.sources.thediscdb_snapshot import DiscMatch
from arm_common import (
    Config,
    ContainerFormat,
    DiscFingerprint,
    DiscType,
    Drive,
    DriveKind,
    DriveLifecycle,
    DriveSourceKind,
    DriveStatus,
    Job,
    JobStatus,
    MediaType,
    RipInvocation,
    RipMethod,
    RipPreset,
    Session,
    SessionApplication,
    SessionRoute,
    SessionApplicationStatus,
    TrackStatus,
    TranscodePreset,
    TranscodeTool,
)
from arm_common.enums import (
    MissMediaType,
    MissTitlesKept,
    OutputMode,
    ScanFailureReason,
    TrackKind,
    TrackSelection,
)
from arm_common.schemas import ScanFailure
from arm_common.models import Track
from arm_common.schemas import JobView
from arm_common.schemas.job_metadata import flag_is_set

from tests._fakes import FakeSession
from tests._logs import LineCapture

_HOSTNAME = "ripper-host"
_SERVICE_AUTH = {"Authorization": "Bearer tok-service"}
_OWNER_HEADERS = {"Authorization": "Bearer tok-service", "X-ARM-Hostname": _HOSTNAME}


class _Hub:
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
        self.events.append({"event_type": event_type, "payload": payload})


class _Dispatcher:
    """Mock MetadataDispatcher. `result` is returned from identify,
    `fingerprint_result` from the fingerprint-only walk; set `raise_timeout`
    to simulate the asyncio.wait_for timeout path."""

    def __init__(
        self,
        result: MetadataResult | None = None,
        *,
        raise_timeout: bool = False,
        attempts: list[dict[str, Any]] | None = None,
        fingerprint_result: MetadataResult | None = None,
    ) -> None:
        self.result = result
        self.raise_timeout = raise_timeout
        self.fingerprint_result = fingerprint_result
        self.received_kwargs: dict[str, Any] = {}
        self.attempts = attempts or []
        self.last_attempts: list[dict[str, Any]] = []
        self.calls: list[str] = []

    async def identify(self, _scan: Any, _cfg: Any, **_kw: Any) -> MetadataResult | None:
        self.calls.append("identify")
        self.received_kwargs = _kw
        self.last_attempts = list(self.attempts)
        if self.raise_timeout:
            raise asyncio.TimeoutError
        return self.result

    async def identify_from_fingerprint(self, _scan: Any, _cfg: Any) -> MetadataResult | None:
        self.calls.append("identify_from_fingerprint")
        return self.fingerprint_result


@pytest.fixture
def signing_key() -> bytes:
    return secrets.token_bytes(32)


def _make_app(
    db: FakeSession,
    *,
    dispatcher: _Dispatcher | None = None,
    hub: _Hub | None = None,
) -> FastAPI:
    app = FastAPI()
    app.state.signing_key = secrets.token_bytes(32)
    app.state.dispatcher = dispatcher or _Dispatcher()
    app.state.ws_hub = hub or _Hub()
    app.include_router(ripper_router.router)

    async def _override_session() -> FakeSession:
        return db

    app.dependency_overrides[get_session] = _override_session
    return app


def _config(
    *,
    block_on_miss: bool = True,
    community_keydb_enabled: bool = True,
    makemkv_sdf_enabled: bool = True,
    hold_for_review: bool = False,
    ripping_paused: bool = False,
    thediscdb_enabled: bool = False,
    disc_hint_sources: list[str] | None = None,
    movie_auto_apply: bool = True,
    episode_auto_apply: bool = True,
    music_auto_apply: bool = True,
    miss_media_type: MissMediaType = MissMediaType.MOVIE,
    miss_titles_kept: MissTitlesKept = MissTitlesKept.ALL,
) -> Config:
    return Config(
        id=1,
        auto_transcode_on_idle=False,
        auto_rip_on_insert=True,
        block_on_miss=block_on_miss,
        community_keydb_enabled=community_keydb_enabled,
        makemkv_sdf_enabled=makemkv_sdf_enabled,
        hold_for_review=hold_for_review,
        ripping_paused=ripping_paused,
        thediscdb_enabled=thediscdb_enabled,
        movie_auto_apply=movie_auto_apply,
        episode_auto_apply=episode_auto_apply,
        music_auto_apply=music_auto_apply,
        miss_media_type=miss_media_type,
        miss_titles_kept=miss_titles_kept,
        **({"disc_hint_sources": disc_hint_sources} if disc_hint_sources is not None else {}),
        manual_wait_seconds=60,
    )


def _drive() -> Drive:
    return Drive(id="drv_x", hostname=_HOSTNAME, device_path="/dev/sr0", status=DriveStatus.ONLINE)


def _job(
    job_id: str = "job_01JZXR7K3M5Q8N4VWA00000001",
    *,
    status: JobStatus,
    disc_type: DiscType = DiscType.DVD,
    meta: dict | None = None,
    rip_method: RipMethod | None = None,
    rip_invocation: RipInvocation | None = None,
) -> Job:
    return Job(
        id=job_id,
        drive_id="drv_x",
        disc_type=disc_type,
        title="X",
        year=2000,
        status=status,
        metadata_json=meta if meta is not None else {},
        resumed_from_crash=False,
        rip_method=rip_method,
        rip_invocation=rip_invocation,
    )


def _track(
    track_id: str, *, status: TrackStatus, job_id: str = "job_01JZXR7K3M5Q8N4VWA00000001", index: int = 1
) -> Track:
    return Track(
        id=track_id,
        job_id=job_id,
        kind=TrackKind.VIDEO_TITLE,
        index=index,
        source_ref=str(index),
        status=status,
        attempts=0,
    )


def _movie_preset(preset_id: str = "rpr_builtin_movie_archive") -> RipPreset:
    return RipPreset(
        id=preset_id,
        name="Movie archive",
        media_type=MediaType.MOVIE,
        is_builtin=True,
        track_selection=TrackSelection.ALL_TRACKS,
        output_mode=OutputMode.TRACKS,
    )


def _scan_dict(disc_type: str = "dvd") -> dict[str, Any]:
    return {
        "disc_type": disc_type,
        "volume_label": "MY_DISC",
        "titles": [{"index": 1, "duration_seconds": 4200}],
        "fingerprints": [],
        "raw": {},
    }


# --- /config -----------------------------------------------------------------


def _session_row(session_id: str) -> Session:
    return Session(
        id=session_id,
        name=session_id,
        media_type=MediaType.MOVIE,
        is_builtin=False,
        output_path_template="{title}/{title}.mkv",
    )


def test_get_config_returns_flag() -> None:
    db = FakeSession()
    db.rows["config"] = [_config()]
    with TestClient(_make_app(db)) as client:
        r = client.get("/api/ripper/config", headers=_SERVICE_AUTH)
    assert r.status_code == 200
    assert r.json() == {
        "auto_rip_on_insert": True,
        "makemkv_key": None,
        "community_keydb_enabled": True,
        "makemkv_sdf_enabled": True,
        "ripping_paused": False,
        "manual_wait_seconds": 60,
        "min_title_length_seconds": 120,
        "scan_timeout_seconds": 1200,
        "scan_idle_timeout_seconds": 180,
    }


def test_get_config_reflects_community_keydb_disabled() -> None:
    db = FakeSession()
    db.rows["config"] = [_config(community_keydb_enabled=False)]
    with TestClient(_make_app(db)) as client:
        r = client.get("/api/ripper/config", headers=_SERVICE_AUTH)
    assert r.status_code == 200
    assert r.json()["community_keydb_enabled"] is False


def test_get_config_includes_makemkv_key() -> None:
    db = FakeSession()
    cfg = _config()
    cfg.makemkv_key = "T-abc123"
    db.rows["config"] = [cfg]
    with TestClient(_make_app(db)) as client:
        r = client.get("/api/ripper/config", headers=_SERVICE_AUTH)
    assert r.status_code == 200
    assert r.json()["makemkv_key"] == "T-abc123"


def test_get_config_missing_singleton_500() -> None:
    db = FakeSession()
    db.rows["config"] = []
    with TestClient(_make_app(db)) as client:
        r = client.get("/api/ripper/config", headers=_SERVICE_AUTH)
    assert r.status_code == 500
    assert "config singleton missing" in r.json()["detail"]


# --- /register (keyed on drive_id) ---------------------------

_BY_ID = "usb-PIONEER_BD-RW_BDR-S12JX_AAAABBBB000E-0:0"


def _enrolled(by_id_name: str | None = _BY_ID, **kw: Any) -> Drive:
    base: dict[str, Any] = dict(
        id="drv_x",
        hostname="scan-drv_x",
        device_path="/dev/sr0",
        status=DriveStatus.ONLINE,
        lifecycle=DriveLifecycle.ENROLLED,
        by_id_name=by_id_name,
        present=False,
    )
    base.update(kw)
    return Drive(**base)


def _register_body(**kw: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "drive_id": "drv_x",
        "hostname": _HOSTNAME,
        "device_path": "/dev/sr1",
        "ripper_version": "3.0.0",
        "by_id_name": _BY_ID,
    }
    body.update(kw)
    return body


def test_register_binds_hostname_and_node_to_the_enrolled_row() -> None:
    db = FakeSession()
    db.rows["drives"] = [_enrolled(last_error="stale", status=DriveStatus.ERROR)]
    with TestClient(_make_app(db)) as client:
        r = client.post("/api/ripper/register", json=_register_body(), headers=_SERVICE_AUTH)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["id"] == "drv_x" and body["hostname"] == _HOSTNAME and body["device_path"] == "/dev/sr1"
    row = db.rows["drives"][0]
    assert row.status is DriveStatus.ONLINE and row.present is True
    assert row.last_error is None and row.last_seen_at is not None


def test_register_unknown_drive_id_is_404() -> None:
    db = FakeSession()
    with TestClient(_make_app(db)) as client:
        r = client.post("/api/ripper/register", json=_register_body(drive_id="drv_nope"), headers=_SERVICE_AUTH)
    assert r.status_code == 404


def test_register_refuses_a_drive_that_is_not_enrolled() -> None:
    db = FakeSession()
    db.rows["drives"] = [_enrolled(lifecycle=DriveLifecycle.DETECTED)]
    with TestClient(_make_app(db)) as client:
        r = client.post("/api/ripper/register", json=_register_body(), headers=_SERVICE_AUTH)
    assert r.status_code == 409 and "not enrolled" in r.json()["detail"]
    assert db.rows["drives"][0].status is DriveStatus.ONLINE  # untouched


def test_register_not_enrolled_refusal_is_logged(caplog: pytest.LogCaptureFixture) -> None:
    """The not-enrolled 409 is logged at WARNING (the mismatch 409 is
    already logged at ERROR by test_register_identity_mismatch...)."""
    db = FakeSession()
    db.rows["drives"] = [_enrolled(lifecycle=DriveLifecycle.DETECTED)]
    with caplog.at_level(logging.WARNING, logger="arm_backend.routers.ripper"):
        with TestClient(_make_app(db)) as client:
            r = client.post("/api/ripper/register", json=_register_body(), headers=_SERVICE_AUTH)
    assert r.status_code == 409
    assert "register refused drive_id=drv_x" in caplog.text and "not enrolled" in caplog.text


def test_register_identity_mismatch_marks_the_row_error() -> None:
    db = FakeSession()
    db.rows["drives"] = [_enrolled()]
    with TestClient(_make_app(db)) as client:
        r = client.post(
            "/api/ripper/register", json=_register_body(by_id_name="usb-OTHER_DRIVE_ZZZ-0:0"), headers=_SERVICE_AUTH
        )
    assert r.status_code == 409, r.text
    assert "identity mismatch" in r.json()["detail"]
    row = db.rows["drives"][0]
    assert row.status is DriveStatus.ERROR
    assert row.last_error is not None and _BY_ID in row.last_error and "usb-OTHER_DRIVE_ZZZ-0:0" in row.last_error
    assert row.hostname == "scan-drv_x"  # not adopted


@pytest.mark.parametrize(
    ("row_by_id", "req_by_id", "expect_ok"),
    [
        (None, None, True),
        (None, _BY_ID, True),
        (_BY_ID, _BY_ID, True),
        # The row has a by-id binding — the ripper reporting no binding
        # at all counts as a mismatch, not an "unknown, skip the check" case.
        (_BY_ID, None, False),
    ],
)
def test_register_compares_identity_only_against_a_bound_row(
    row_by_id: str | None, req_by_id: str | None, expect_ok: bool
) -> None:
    db = FakeSession()
    db.rows["drives"] = [_enrolled(by_id_name=row_by_id)]
    with TestClient(_make_app(db)) as client:
        r = client.post("/api/ripper/register", json=_register_body(by_id_name=req_by_id), headers=_SERVICE_AUTH)
    row = db.rows["drives"][0]
    if expect_ok:
        assert r.status_code == 200, r.text
        assert row.by_id_name == row_by_id  # register never rewrites identity
    else:
        assert r.status_code == 409, r.text
        detail = r.json()["detail"]
        assert "identity mismatch" in detail
        assert row_by_id in detail  # type: ignore[operator]
        assert "no by-id binding" in detail
        assert "unenroll and re-enroll" in detail
        assert row.status is DriveStatus.ERROR
        assert row.last_error == detail


def test_register_accepts_enrolled_virtual_drive() -> None:
    """A virtual (ISO) drive row has no by-id identity at all (by_id_name is
    None on both sides) and a /source path instead of a /dev node — register
    needs no code change for this: the existing lifecycle + identity checks
    already accept it as-is. This test pins that behaviour."""
    db = FakeSession()
    db.rows["drives"] = [
        Drive(
            id="drv_iso",
            hostname="scan-drv_iso",
            device_path="/source/x.iso",
            status=DriveStatus.ONLINE,
            lifecycle=DriveLifecycle.ENROLLED,
            kind=DriveKind.VIRTUAL,
            source_kind=DriveSourceKind.ISO,
            source_path="Movies/x.iso",
            by_id_name=None,
            present=False,
        )
    ]
    with TestClient(_make_app(db)) as client:
        r = client.post(
            "/api/ripper/register",
            json=_register_body(
                drive_id="drv_iso",
                hostname="arm-ripper-iso-drv_iso",
                device_path="/source/x.iso",
                by_id_name=None,
            ),
            headers=_SERVICE_AUTH,
        )
    assert r.status_code == 200, r.text
    row = db.rows["drives"][0]
    assert row.hostname == "arm-ripper-iso-drv_iso"
    assert row.device_path == "/source/x.iso"
    assert row.status is DriveStatus.ONLINE


def test_register_refuses_a_retired_virtual_drive() -> None:
    db = FakeSession()
    db.rows["drives"] = [
        Drive(
            id="drv_iso",
            hostname="scan-drv_iso",
            device_path="/source/x.iso",
            status=DriveStatus.ONLINE,
            lifecycle=DriveLifecycle.RETIRED,
            kind=DriveKind.VIRTUAL,
            source_kind=DriveSourceKind.ISO,
            source_path="Movies/x.iso",
            by_id_name=None,
        )
    ]
    with TestClient(_make_app(db)) as client:
        r = client.post(
            "/api/ripper/register",
            json=_register_body(
                drive_id="drv_iso",
                hostname="arm-ripper-iso-drv_iso",
                device_path="/source/x.iso",
                by_id_name=None,
            ),
            headers=_SERVICE_AUTH,
        )
    assert r.status_code == 409, r.text
    assert "not enrolled" in r.json()["detail"]


# --- /identify ---------------------------------------------------------------


def _failed_scan_body(reason: str = "volume_key_unknown") -> dict[str, Any]:
    return {
        "drive_id": "drv_x",
        "scan_result": {
            "disc_type": "bluray",
            "failure": {"reason": reason, "detail": "makemkvcon reported it", "output_tail": ["MSG:3303,key unknown"]},
        },
    }


def test_identify_with_a_scan_failure_makes_a_failed_job_with_the_reason() -> None:
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config()]
    dispatcher = _Dispatcher(MetadataResult(title="Iron Man", year=2008, kind="movie", payload={}))
    hub = _Hub()
    app = _make_app(db, dispatcher=dispatcher, hub=hub)
    with TestClient(app) as client:
        r = client.post("/api/ripper/identify", json=_failed_scan_body(), headers=_SERVICE_AUTH)
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["status"] == "failed"
    assert out["disc_type"] == "bluray"
    assert out["failure_reason"] == scan_failure_text(
        ScanFailure(reason=ScanFailureReason.VOLUME_KEY_UNKNOWN, detail="d")
    )
    assert out["title"] is None
    assert dispatcher.calls == []
    assert [f for f in db.added if type(f).__name__ == "DiscFingerprint"] == []
    failed = [e for e in hub.events if e["event_type"] == "rip.failed"]
    assert len(failed) == 1
    assert failed[0]["payload"]["reason"] == out["failure_reason"]


@pytest.mark.parametrize("reason", list(ScanFailureReason))
def test_failure_text_has_a_sentence_for_every_reason(reason: ScanFailureReason) -> None:
    text = scan_failure_text(ScanFailure(reason=reason, detail="d"))
    assert text.endswith(".")


def test_failure_text_for_an_unknown_key_names_the_port_not_an_address() -> None:
    text = scan_failure_text(ScanFailure(reason=ScanFailureReason.VOLUME_KEY_UNKNOWN, detail="d"))
    assert "volume key is unknown" in text
    assert "HTTPS (TCP 443)" in text
    assert not re.search(r"\d+\.\d+\.\d+\.\d+", text)


def test_identify_unknown_drive_404() -> None:
    db = FakeSession()
    db.rows["drives"] = []
    body = {"drive_id": "drv_missing", "scan_result": _scan_dict()}
    with TestClient(_make_app(db)) as client:
        r = client.post("/api/ripper/identify", json=body, headers=_SERVICE_AUTH)
    assert r.status_code == 404


def test_identify_success_sets_identified_and_poster() -> None:
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config()]
    db.rows["sessions"] = [_session_row("ses_1")]
    result = MetadataResult(title="Iron Man", year=2008, kind="movie", payload={"poster_path": "/abc.jpg"})
    app = _make_app(db, dispatcher=_Dispatcher(result))
    scan = _scan_dict()
    scan["fingerprints"] = [
        {"algo": "crc64", "value": "deadbeef"},
        {"algo": "CRC64", "value": "dup-ignored"},
        {"algo": "", "value": "skip"},
    ]
    body = {"drive_id": "drv_x", "scan_result": scan, "pending_session_id": "ses_1"}
    with TestClient(app) as client:
        r = client.post("/api/ripper/identify", json=body, headers=_SERVICE_AUTH)
    assert r.status_code == 200
    out = r.json()
    assert out["status"] == "identified"
    assert out["title"] == "Iron Man"
    assert out["poster_url"] == "https://image.tmdb.org/t/p/w500/abc.jpg"
    assert out["pending_session_id"] == "ses_1"
    assert "pending_session_id" not in out["metadata_json"]
    fps = [r for r in db.added if type(r).__name__ == "DiscFingerprint"]
    assert {f.algo for f in fps} == {"crc64"}  # dedup + empty skipped


def test_identify_with_hold_parks_review(signing_key: bytes) -> None:
    """hold_for_review on + a genuine identify success -> AWAITING_REVIEW with a
    countdown anchor, a rip.awaiting_review event, AND the scan's titles persisted
    as Track rows (every title; preset-rejected ones excluded by default)."""
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config(hold_for_review=True)]
    db.rows["rip_presets"] = [_movie_preset()]  # ALL_TRACKS default (drops <60s)
    result = MetadataResult(title="Iron Man", year=2008, kind="movie", payload={})
    hub = _Hub()
    app = _make_app(db, dispatcher=_Dispatcher(result), hub=hub)
    scan = _scan_dict()
    # Two titles: a long feature (kept) + a sub-minlength stub (excluded default).
    scan["titles"] = [
        {"index": 1, "duration_seconds": 4200},
        {"index": 2, "duration_seconds": 5},
    ]
    with TestClient(app) as client:
        r = client.post(
            "/api/ripper/identify",
            json={"drive_id": "drv_x", "scan_result": scan},
            headers=_SERVICE_AUTH,
        )
    assert r.status_code == 200
    out = r.json()
    assert out["status"] == "awaiting_review"
    assert out["title"] == "Iron Man"
    assert out["wait_start_time"] is not None
    assert any(e["event_type"] == "rip.awaiting_review" for e in hub.events)
    tracks = [row for row in db.added if type(row).__name__ == "Track"]
    assert {t.source_ref for t in tracks} == {"1", "2"}  # every title persisted
    by_ref = {t.source_ref: t for t in tracks}
    assert by_ref["1"].excluded is False  # main feature kept by default
    assert by_ref["2"].excluded is True  # short extra excluded by default


def test_identify_hold_with_pending_session_uses_routed_preset() -> None:
    """A manual trigger (explicit session_id) with
    hold_for_review on must persist review tracks chosen by the ROUTED
    session's rip preset, not the drive/disc-type default. Before the fix,
    pending_session_id was assigned AFTER _persist_review_tracks ran, so
    resolve_rip_preset_for_job always fell back to the disc-type default
    (ALL_TRACKS here) instead of the routed session's MAIN_FEATURE preset —
    the held and unattended track sets diverged.
    """
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config(hold_for_review=True)]
    # Disc-type default is the ALL_TRACKS builtin; the routed session instead
    # points at a MAIN_FEATURE preset — the two must select different track
    # sets for the same scan so the test can tell which one actually ran.
    db.rows["rip_presets"] = [
        _movie_preset(),  # rpr_builtin_movie_archive, ALL_TRACKS (the WRONG default)
        RipPreset(
            id="rpr_main_feature",
            name="Main feature only",
            media_type=MediaType.MOVIE,
            is_builtin=False,
            track_selection=TrackSelection.MAIN_FEATURE,
            output_mode=OutputMode.TRACKS,
        ),
    ]
    db.rows["sessions"] = [
        Session(
            id="ses_routed",
            name="Main feature session",
            media_type=MediaType.MOVIE,
            is_builtin=False,
            rip_preset_id="rpr_main_feature",
            output_path_template="{title}/{title}.mkv",
        )
    ]
    result = MetadataResult(title="Iron Man", year=2008, kind="movie", payload={})
    app = _make_app(db, dispatcher=_Dispatcher(result))
    scan = _scan_dict()
    # Two long-enough titles: ALL_TRACKS keeps both; MAIN_FEATURE keeps only
    # the longer one.
    scan["titles"] = [
        {"index": 1, "duration_seconds": 4200},
        {"index": 2, "duration_seconds": 3000},
    ]
    body = {"drive_id": "drv_x", "scan_result": scan, "pending_session_id": "ses_routed"}
    with TestClient(app) as client:
        r = client.post("/api/ripper/identify", json=body, headers=_SERVICE_AUTH)
    assert r.status_code == 200
    assert r.json()["status"] == "awaiting_review"

    # select_tracks_for_review persists every title (review UI shows the full
    # list) but marks non-selected ones excluded=True using whichever preset
    # resolved. MAIN_FEATURE keeps only the longer title; ALL_TRACKS (the
    # WRONG pre-fix default) would keep both. This is the signal the pre-fix
    # code gets wrong.
    tracks = [row for row in db.added if type(row).__name__ == "Track"]
    by_ref = {t.source_ref: t for t in tracks}
    assert by_ref["1"].excluded is False  # the longer title: MAIN_FEATURE keeps it
    assert by_ref["2"].excluded is True  # MAIN_FEATURE drops it; ALL_TRACKS would keep it


async def test_persist_review_tracks_is_idempotent() -> None:
    """Idempotency: a title whose Track row already exists (ripper
    re-POSTed identify on the same held disc) is NOT re-inserted."""
    from arm_backend.identify_flow import _persist_review_tracks
    from arm_common import Job as _Job, Track as _Track, TrackKind as _TrackKind
    from arm_common.schemas import ScanResult as _ScanResult, ScanTitle as _ScanTitle

    db = FakeSession()
    db.rows["rip_presets"] = [_movie_preset()]
    job = _Job(
        id="job_01JZXR7K3M5Q8N4VWA0000I01", drive_id="drv_x", disc_type=DiscType.DVD, status=JobStatus.AWAITING_REVIEW
    )
    # Title index 1 already persisted (source_ref "1"); index 2 is new.
    db.rows["tracks"] = [_Track(id="trk_pre", job_id=job.id, kind=_TrackKind.VIDEO_TITLE, index=1, source_ref="1")]
    scan = _ScanResult(
        disc_type=DiscType.DVD,
        titles=[_ScanTitle(index=1, duration_seconds=4200), _ScanTitle(index=2, duration_seconds=3600)],
    )
    await _persist_review_tracks(db, job, scan)
    added_refs = {t.source_ref for t in db.added if type(t).__name__ == "Track"}
    assert added_refs == {"2"}  # index 1 skipped (already exists), only 2 added


async def test_persist_review_tracks_hands_the_thediscdb_main_claim_to_the_classifier() -> None:
    """A stored TheDiscDB MAIN claim breaks the classifier's tie between the
    decoy playlists, so the persisted default keeps the claimed title."""
    from arm_backend.identify_flow import _persist_review_tracks
    from arm_backend.identity.proposals import put_source
    from arm_common import Job as _Job
    from arm_common.enums import TrackRole
    from arm_common.schemas import ScanResult as _ScanResult, ScanTitle as _ScanTitle
    from arm_common.schemas.identity import SourceClaims, TrackClaim

    decoy_json = (
        Path(__file__).resolve().parents[3] / "packages/arm_common/tests/fixtures/scan_titles/bd_decoy_playlists.json"
    )
    # No title carries the disc's playlist name, so only the claim breaks the tie.
    titles = [
        _ScanTitle.model_validate({k: v for k, v in t.items() if k != "playlist_name"})
        for t in json.loads(decoy_json.read_text())
    ]
    db = FakeSession()
    db.rows["rip_presets"] = [_movie_preset()]
    job = _Job(
        id="job_01JZXR7K3M5Q8N4VWA0000I03",
        drive_id="drv_x",
        disc_type=DiscType.BLURAY,
        status=JobStatus.AWAITING_REVIEW,
    )
    put_source(job, "thediscdb", SourceClaims(tracks={"11": TrackClaim(role=TrackRole.MAIN)}))
    await _persist_review_tracks(db, job, _ScanResult(disc_type=DiscType.BLURAY, titles=titles))
    kept = {t.source_ref for t in db.added if type(t).__name__ == "Track" and not t.excluded}
    # Title 11 stays for the decoy group; title 0, the lowest index, would have without the claim.
    assert "11" in kept
    assert "0" not in kept


async def test_persist_review_tracks_no_new_titles_records_no_preset_claim() -> None:
    """Every title already has a Track row (a full re-POST idempotency case):
    no rows are added, so no preset proposal is recorded either."""
    from arm_backend.identify_flow import _persist_review_tracks
    from arm_common import Job as _Job, Track as _Track, TrackKind as _TrackKind
    from arm_common.schemas import ScanResult as _ScanResult, ScanTitle as _ScanTitle

    db = FakeSession()
    db.rows["rip_presets"] = [_movie_preset()]
    job = _Job(
        id="job_01JZXR7K3M5Q8N4VWA0000I02", drive_id="drv_x", disc_type=DiscType.DVD, status=JobStatus.AWAITING_REVIEW
    )
    db.rows["tracks"] = [_Track(id="trk_pre", job_id=job.id, kind=_TrackKind.VIDEO_TITLE, index=1, source_ref="1")]
    scan = _ScanResult(disc_type=DiscType.DVD, titles=[_ScanTitle(index=1, duration_seconds=4200)])
    await _persist_review_tracks(db, job, scan)
    assert [t for t in db.added if type(t).__name__ == "Track"] == []
    assert "identity_claims" not in (job.metadata_json or {})


def test_identify_with_hold_parks_without_preset_seeded() -> None:
    """hold_for_review on but the default rip preset isn't seeded -> still parks in
    AWAITING_REVIEW (review-track persistence is skipped, logged) rather than
    failing identify."""
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config(hold_for_review=True)]
    db.rows["rip_presets"] = []  # not seeded
    result = MetadataResult(title="Iron Man", year=2008, kind="movie", payload={})
    app = _make_app(db, dispatcher=_Dispatcher(result))
    with TestClient(app) as client:
        r = client.post(
            "/api/ripper/identify",
            json={"drive_id": "drv_x", "scan_result": _scan_dict()},
            headers=_SERVICE_AUTH,
        )
    assert r.status_code == 200
    assert r.json()["status"] == "awaiting_review"
    assert [row for row in db.added if type(row).__name__ == "Track"] == []


def test_identify_with_hold_parks_even_when_paused() -> None:
    """When hold_for_review is on, a paused machine still scans + identifies +
    parks (pause only suppresses auto-start at expiry) — it does NOT 409."""
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config(hold_for_review=True, ripping_paused=True)]
    result = MetadataResult(title="Iron Man", year=2008, kind="movie", payload={})
    app = _make_app(db, dispatcher=_Dispatcher(result))
    with TestClient(app) as client:
        r = client.post(
            "/api/ripper/identify",
            json={"drive_id": "drv_x", "scan_result": _scan_dict()},
            headers=_SERVICE_AUTH,
        )
    assert r.status_code == 200
    assert r.json()["status"] == "awaiting_review"


def test_identify_paused_without_hold_still_409s() -> None:
    """With hold_for_review off, pause keeps its original meaning: reject."""
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config(hold_for_review=False, ripping_paused=True)]
    app = _make_app(db, dispatcher=_Dispatcher(None))
    with TestClient(app) as client:
        r = client.post(
            "/api/ripper/identify",
            json={"drive_id": "drv_x", "scan_result": _scan_dict()},
            headers=_SERVICE_AUTH,
        )
    assert r.status_code == 409


def _main_feature_default_preset() -> RipPreset:
    """The disc-type default preset id, selecting only the main feature, so a
    miss that keeps every title is told apart from one that follows the preset."""
    return RipPreset(
        id="rpr_builtin_movie_archive",
        name="Main feature only",
        media_type=MediaType.MOVIE,
        is_builtin=True,
        track_selection=TrackSelection.MAIN_FEATURE,
        output_mode=OutputMode.TRACKS,
    )


def _four_title_scan(disc_type: str = "dvd") -> dict[str, Any]:
    scan = _scan_dict(disc_type)
    scan["titles"] = [
        {"index": 1, "duration_seconds": 4200},
        {"index": 2, "duration_seconds": 3000},
        {"index": 3, "duration_seconds": 600},
        {"index": 4, "duration_seconds": 30},
    ]
    return scan


def _miss_db(**cfg: Any) -> FakeSession:
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config(**cfg)]
    db.rows["rip_presets"] = [_main_feature_default_preset()]
    return db


def _added_tracks(db: FakeSession) -> list[Track]:
    return [row for row in db.added if type(row).__name__ == "Track"]


@pytest.mark.parametrize(
    ("block_on_miss", "hold_for_review", "status", "countdown"),
    [
        (True, False, "awaiting_review", False),
        (True, True, "awaiting_review", False),
        (False, True, "awaiting_review", True),
        (False, False, "identified", False),
    ],
)
def test_identify_video_miss_keeps_every_title_and_parks_per_setting(
    block_on_miss: bool, hold_for_review: bool, status: str, countdown: bool
) -> None:
    """A DVD that misses: flagged unidentified, the default media type stored,
    the label as title, every scanned title kept, and the status the
    block_on_miss / hold_for_review table gives."""
    db = _miss_db(block_on_miss=block_on_miss, hold_for_review=hold_for_review)
    out = _identify(_make_app(db, dispatcher=_Dispatcher(None)), _four_title_scan())
    assert out["status"] == status
    assert (out.get("wait_start_time") is not None) is countdown
    assert out["metadata_json"]["flags"]["unidentified"] is True
    assert out["media_type"] == "movie"
    assert out["title"] == "MY DISC"
    tracks = _added_tracks(db)
    assert {t.source_ref: t.excluded for t in tracks} == {"1": False, "2": False, "3": False, "4": False}
    preset_claims = out["metadata_json"]["identity_claims"]["sources"]["preset"]["tracks"]
    assert {ref: c["selected"] for ref, c in preset_claims.items()} == {"1": True, "2": True, "3": True, "4": True}


@pytest.mark.parametrize(("label", "title"), [("2001", "2001"), (None, None)])
def test_identify_video_miss_keeps_a_label_that_cleans_to_nothing(label: str | None, title: str | None) -> None:
    """A label the cleaner empties (a bare year) names the miss as written; no label leaves no title."""
    db = _miss_db(block_on_miss=True)
    scan = _four_title_scan()
    scan["volume_label"] = label
    out = _identify(_make_app(db, dispatcher=_Dispatcher(None)), scan)
    assert out["title"] == title


def test_identify_video_miss_is_named_from_the_cleaned_label() -> None:
    """A miss is named from the label the lookups searched for, underscores
    as spaces, so its files never land under the raw label."""
    db = _miss_db(block_on_miss=True)
    scan = _four_title_scan()
    scan["volume_label"] = "SCI_FI_CREATURE_CLASSICS"
    out = _identify(_make_app(db, dispatcher=_Dispatcher(None)), scan)
    assert out["title"] == "SCI FI CREATURE CLASSICS"


class _StaleCountdownDispatcher(_Dispatcher):
    """Misses, after stamping a stale countdown on the job being identified."""

    def __init__(self, db: FakeSession) -> None:
        super().__init__(None)
        self.db = db

    async def identify(self, _scan: Any, _cfg: Any, **_kw: Any) -> MetadataResult | None:
        for row in self.db.added:
            if isinstance(row, Job):
                row.wait_start_time = datetime(2026, 1, 1, tzinfo=timezone.utc)
        return await super().identify(_scan, _cfg, **_kw)


@pytest.mark.parametrize("hold_for_review", [False, True])
def test_identify_blocked_video_miss_is_marked_and_has_no_countdown(hold_for_review: bool) -> None:
    """A blocked miss carries the blocked_miss marker and no countdown, even
    over a stale one; the marker keeps unpause and resume from starting one."""
    db = _miss_db(block_on_miss=True, hold_for_review=hold_for_review)
    out = _identify(_make_app(db, dispatcher=_StaleCountdownDispatcher(db)), _four_title_scan())
    assert out["wait_start_time"] is None
    assert out["metadata_json"]["flags"]["blocked_miss"] is True


def test_identify_countdown_video_miss_is_not_marked_blocked() -> None:
    db = _miss_db(block_on_miss=False, hold_for_review=True)
    out = _identify(_make_app(db, dispatcher=_Dispatcher(None)), _four_title_scan())
    assert "blocked_miss" not in out["metadata_json"]["flags"]


@pytest.mark.parametrize(
    ("block_on_miss", "hold_for_review", "event_type"),
    [
        (True, False, "rip.needs_user_input"),
        (True, True, "rip.needs_user_input"),
        (False, True, "rip.awaiting_review"),
    ],
)
def test_identify_video_miss_parked_emits_the_event_its_wait_needs(
    block_on_miss: bool, hold_for_review: bool, event_type: str
) -> None:
    """A blocked miss waits for the operator with no countdown, so it raises the
    notifiable rip.needs_user_input; the countdown row is a plain review hold."""
    db = _miss_db(block_on_miss=block_on_miss, hold_for_review=hold_for_review)
    hub = _Hub()
    _identify(_make_app(db, dispatcher=_Dispatcher(None), hub=hub), _four_title_scan())
    assert [e["event_type"] for e in hub.events] == [event_type]


def test_identify_blocked_video_miss_held_as_previously_ripped_emits_awaiting_review() -> None:
    """The previously-ripped hold wins over the blocked miss: the disc waits for
    Rip again or Discard, a review hold."""
    db = _miss_db(block_on_miss=True)
    earlier = _job("job_01JZXR7K3M5Q8N4VWA0000PREV", status=JobStatus.RIPPED)
    db.rows["jobs"] = [earlier]
    db.rows["disc_fingerprints"] = [DiscFingerprint(job_id=earlier.id, algo="crc64", value="abc")]
    scan = _four_title_scan()
    scan["fingerprints"] = [{"algo": "crc64", "value": "abc"}]
    hub = _Hub()
    out = _identify(_make_app(db, dispatcher=_Dispatcher(None), hub=hub), scan)
    assert out["metadata_json"]["previously_ripped"] == {"job_id": earlier.id}
    assert [e["event_type"] for e in hub.events] == ["rip.awaiting_review"]


def test_identify_video_miss_as_tv_routes_the_tracks_through_the_tv_session() -> None:
    """miss_media_type=tv is stored before the tracks are picked, so the tv
    route's preset decides them (titles kept = preset, main feature only)."""
    db = _miss_db(miss_media_type=MissMediaType.TV, miss_titles_kept=MissTitlesKept.PRESET)
    db.rows["rip_presets"].append(
        RipPreset(
            id="rpr_tv_all",
            name="TV all",
            media_type=MediaType.TV,
            is_builtin=False,
            track_selection=TrackSelection.ALL_TRACKS,
            output_mode=OutputMode.TRACKS,
        )
    )
    db.rows["sessions"] = [
        Session(
            id="ses_tv",
            name="TV",
            media_type=MediaType.TV,
            is_builtin=False,
            rip_preset_id="rpr_tv_all",
            output_path_template="{title}",
        )
    ]
    db.rows["session_routes"] = [SessionRoute(media_type=MediaType.TV, disc_type=DiscType.DVD, session_id="ses_tv")]
    out = _identify(_make_app(db, dispatcher=_Dispatcher(None)), _four_title_scan())
    assert out["media_type"] == "tv"
    # The tv route's ALL_TRACKS preset keeps the three long titles and drops
    # the 30 s stub; the movie default (main feature only) would keep one.
    assert {t.source_ref: t.excluded for t in _added_tracks(db)} == {"1": False, "2": False, "3": False, "4": True}


def test_identify_data_disc_miss_keeps_awaiting_user_id_without_tracks() -> None:
    db = _miss_db(block_on_miss=True)
    out = _identify(_make_app(db, dispatcher=_Dispatcher(None)), _four_title_scan("data"))
    assert out["status"] == "awaiting_user_id"
    assert out["media_type"] is None
    assert "unidentified" not in (out["metadata_json"].get("flags") or {})
    assert _added_tracks(db) == []


def test_identify_video_miss_repost_adds_no_duplicate_tracks() -> None:
    """The ripper re-POSTs identify for the parked disc: the reused job keeps
    its four tracks and gains no copies."""
    db = _miss_db(block_on_miss=True)
    scan = _four_title_scan()
    scan["fingerprints"] = [{"algo": "crc64", "value": "abc"}]
    app = _make_app(db, dispatcher=_Dispatcher(None))
    first = _identify(app, scan)
    second = _identify(app, scan)
    assert second["id"] == first["id"]
    assert second["status"] == "awaiting_review"
    assert sorted(t.source_ref for t in db.rows["tracks"]) == ["1", "2", "3", "4"]


async def test_resolve_on_a_parked_miss_keeps_every_track_and_its_title() -> None:
    """Identifying the parked disc keeps it in review with all four tracks and
    the titles the operator gave them."""
    from arm_backend.identity.proposals import record_manual_track
    from arm_backend.identity.resolve_service import resolve_identity
    from arm_common.schemas import ResolveRequest

    db = _miss_db(block_on_miss=True)
    _identify(_make_app(db, dispatcher=_Dispatcher(None)), _four_title_scan())
    job = db.rows["jobs"][0]
    job.resumed_from_crash = False  # the column's server default, which the fake session does not apply
    for track in db.rows["tracks"]:
        record_manual_track(job, track, {"title": f"Part {track.source_ref}"})
        track.title = f"Part {track.source_ref}"
    out = await resolve_identity(
        db,  # type: ignore[arg-type]
        job,
        ResolveRequest(title="Box Set", year=2001),
        hub=_Hub(),  # type: ignore[arg-type]
        stage_runner=None,
    )
    assert out.job.status == JobStatus.AWAITING_REVIEW
    tracks = sorted(db.rows["tracks"], key=lambda t: t.source_ref)
    assert [(t.source_ref, t.title, t.excluded) for t in tracks] == [
        (ref, f"Part {ref}", False) for ref in ("1", "2", "3", "4")
    ]


@pytest.mark.parametrize(
    ("block_on_miss", "hold_for_review", "outcome"),
    [
        (True, False, "waiting for review"),
        (False, True, "ripping when the review countdown ends"),
        (False, False, "ripping as unidentified"),
    ],
)
def test_identify_video_miss_logs_what_happens_next(
    job_log: LineCapture, block_on_miss: bool, hold_for_review: bool, outcome: str
) -> None:
    db = _miss_db(block_on_miss=block_on_miss, hold_for_review=hold_for_review)
    out = _identify(_make_app(db, dispatcher=_Dispatcher(None)), _four_title_scan())
    [missed] = job_log.lines(event="identify.missed")
    assert missed["job_id"] == out["id"]
    assert missed["msg"].endswith(f"; {outcome}")


def test_identify_repost_on_held_disc_leaves_tracks_and_claims_alone(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ripper re-POSTs identify for a disc already parked in review after the
    operator re-enabled a preset-dropped title. The reused job takes the
    already-identified path: no review tracks are persisted again, no preset
    claim is recorded and the resolver does not run, so no duplicate Track
    rows appear and the operator's choice stands. The
    manual-over-preset precedence itself is
    `test_resolve_job_keeps_a_manual_reenable_over_a_preset_drop`."""

    def _must_not_run(*_a: Any, **_k: Any) -> None:
        raise AssertionError("the reuse path must not touch tracks or claims")

    monkeypatch.setattr(identify_flow, "_persist_review_tracks", _must_not_run)
    monkeypatch.setattr(identify_flow, "record_preset", _must_not_run)
    monkeypatch.setattr(identify_flow, "resolve_job", _must_not_run)
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config(hold_for_review=True)]
    claims = {
        "sources": {
            "preset": {"status": "ok", "tracks": {"1": {"selected": True}, "2": {"selected": False}}},
            "manual": {"status": "ok", "tracks": {"2": {"selected": True}}},
        }
    }
    held = _job(status=JobStatus.AWAITING_REVIEW, meta={"identity_claims": claims})
    db.rows["jobs"] = [held]
    db.rows["disc_fingerprints"] = [DiscFingerprint(job_id=held.id, algo="crc64", value="abc")]
    db.rows["tracks"] = [
        Track(
            id="trk_kept",
            job_id=held.id,
            kind=TrackKind.VIDEO_TITLE,
            index=1,
            source_ref="1",
            excluded=False,
        ),
        Track(
            id="trk_reenabled",
            job_id=held.id,
            kind=TrackKind.VIDEO_TITLE,
            index=2,
            source_ref="2",
            excluded=False,
            identity_provenance={"excluded": "manual"},
        ),
    ]

    app = _make_app(db, dispatcher=_Dispatcher(None))
    scan = _scan_dict()
    scan["fingerprints"] = [{"algo": "crc64", "value": "abc"}]

    with TestClient(app) as client:
        r = client.post(
            "/api/ripper/identify",
            json={"drive_id": "drv_x", "scan_result": scan},
            headers=_SERVICE_AUTH,
        )

    assert r.status_code == 200
    assert r.json()["id"] == held.id  # reused, not new
    assert len(db.rows["tracks"]) == 2  # no duplicate Track rows
    reenabled = next(t for t in db.rows["tracks"] if t.source_ref == "2")
    assert reenabled.excluded is False


@pytest.mark.asyncio
async def test_resolve_job_keeps_a_manual_reenable_over_a_preset_drop() -> None:
    """The precedence of a manual re-enable over a preset drop. A held disc
    whose preset dropped title 2 and whose operator re-enabled it: resolving
    the stored claims keeps title 2 selected, owned by the manual claim, and
    leaves the preset's choice for title 1 in place."""
    from arm_backend.identity.pipeline import resolve_job

    db = FakeSession()
    db.rows["config"] = [_config(hold_for_review=True)]
    claims = {
        "sources": {
            "preset": {"status": "ok", "tracks": {"1": {"selected": True}, "2": {"selected": False}}},
            "manual": {"status": "ok", "tracks": {"2": {"selected": True}}},
        }
    }
    held = _job(status=JobStatus.AWAITING_REVIEW, meta={"identity_claims": claims})
    db.rows["jobs"] = [held]
    db.rows["tracks"] = [
        Track(id="trk_1", job_id=held.id, kind=TrackKind.VIDEO_TITLE, index=1, source_ref="1", excluded=True),
        Track(id="trk_2", job_id=held.id, kind=TrackKind.VIDEO_TITLE, index=2, source_ref="2", excluded=True),
    ]
    await resolve_job(db, held)  # type: ignore[arg-type]
    by_ref = {t.source_ref: t for t in db.rows["tracks"]}
    assert by_ref["2"].excluded is False
    assert (by_ref["2"].identity_provenance or {}).get("excluded") == "manual"
    assert by_ref["1"].excluded is False
    assert (by_ref["1"].identity_provenance or {}).get("excluded") == "preset"


def test_identify_snapshots_drive_serial_onto_job() -> None:
    """The job created by identify carries the drive's hardware serial at
    that moment — a permanent record that survives the Drive row later
    being deleted (jobs.drive_id is SET NULL on delete)."""
    db = FakeSession()
    db.rows["drives"] = [
        Drive(id="drv_x", hostname=_HOSTNAME, device_path="/dev/sr0", serial="SN-ABC", status=DriveStatus.ONLINE)
    ]
    db.rows["config"] = [_config()]
    app = _make_app(db, dispatcher=_Dispatcher(None))
    body = {"drive_id": "drv_x", "scan_result": _scan_dict()}
    with TestClient(app) as client:
        r = client.post("/api/ripper/identify", json=body, headers=_SERVICE_AUTH)
    assert r.status_code == 200
    assert r.json()["drive_serial"] == "SN-ABC"


def test_identify_data_disc_miss_with_block_on_miss_awaits_user(signing_key: bytes) -> None:
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config(block_on_miss=True)]
    hub = _Hub()
    app = _make_app(db, dispatcher=_Dispatcher(None), hub=hub)
    with TestClient(app) as client:
        r = client.post(
            "/api/ripper/identify",
            json={"drive_id": "drv_x", "scan_result": _scan_dict("data")},
            headers=_SERVICE_AUTH,
        )
    assert r.status_code == 200
    assert r.json()["status"] == "awaiting_user_id"
    assert r.json()["title"] == "MY_DISC"
    assert any(e["event_type"] == "rip.needs_user_input" for e in hub.events)


def test_identify_data_disc_miss_without_block_rips_as_unidentified() -> None:
    """With block_on_miss off, a missed data disc does not wait for the
    operator: it is IDENTIFIED under its label, flagged unidentified."""
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config(block_on_miss=False)]
    hub = _Hub()
    app = _make_app(db, dispatcher=_Dispatcher(None), hub=hub)
    with TestClient(app) as client:
        r = client.post(
            "/api/ripper/identify",
            json={"drive_id": "drv_x", "scan_result": _scan_dict("data")},
            headers=_SERVICE_AUTH,
        )
    assert r.status_code == 200
    assert r.json()["status"] == "identified"
    assert r.json()["title"] == "MY_DISC"
    assert r.json()["metadata_json"]["flags"]["unidentified"] is True
    assert not any(e["event_type"] == "rip.needs_user_input" for e in hub.events)


def test_identify_cd_miss_without_block_marks_identified_unidentified() -> None:
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config(block_on_miss=False)]
    app = _make_app(db, dispatcher=_Dispatcher(None))
    with TestClient(app) as client:
        r = client.post(
            "/api/ripper/identify",
            json={"drive_id": "drv_x", "scan_result": _scan_dict("cd")},
            headers=_SERVICE_AUTH,
        )
    assert r.status_code == 200
    assert r.json()["status"] == "identified"
    assert r.json()["metadata_json"]["flags"]["unidentified"] is True


@pytest.mark.parametrize(("disc_type", "status"), [("dvd", "awaiting_review"), ("data", "awaiting_user_id")])
def test_identify_timeout_records_diagnostic(job_log: LineCapture, disc_type: str, status: str) -> None:
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config(block_on_miss=True)]
    app = _make_app(db, dispatcher=_Dispatcher(raise_timeout=True))
    with TestClient(app) as client:
        r = client.post(
            "/api/ripper/identify",
            json={"drive_id": "drv_x", "scan_result": _scan_dict(disc_type)},
            headers=_SERVICE_AUTH,
        )
    assert r.status_code == 200
    assert r.json()["status"] == status
    assert r.json()["metadata_json"]["flags"]["dispatch_timeout"] is True
    [timeout] = job_log.lines(logger_prefix="arm_backend.identify_flow", level="info")
    assert timeout["msg"] == "identify dispatch_timeout"
    assert timeout["job_id"] == r.json()["id"]


@pytest.mark.parametrize("block_on_miss", [True, False])
def test_identify_cd_miss_rips_unidentified_whatever_block_on_miss(block_on_miss: bool) -> None:
    """A CD MusicBrainz doesn't know never parks for identity: block_on_miss
    is for video discs. It goes straight to the rip, flagged unidentified."""
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config(block_on_miss=block_on_miss)]
    hub = _Hub()
    app = _make_app(db, dispatcher=_Dispatcher(None), hub=hub)
    with TestClient(app) as client:
        r = client.post(
            "/api/ripper/identify",
            json={"drive_id": "drv_x", "scan_result": _scan_dict("cd")},
            headers=_SERVICE_AUTH,
        )
    assert r.status_code == 200
    assert r.json()["status"] == "identified"
    assert r.json()["title"] == "MY_DISC"
    assert r.json()["metadata_json"]["flags"]["unidentified"] is True
    assert r.json()["metadata_json"]["flags"].get("dispatch_timeout", False) is False
    assert not any(e["event_type"] == "rip.needs_user_input" for e in hub.events)


def test_identify_cd_timeout_rips_unidentified_and_records_diagnostic() -> None:
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config(block_on_miss=True)]
    app = _make_app(db, dispatcher=_Dispatcher(raise_timeout=True))
    with TestClient(app) as client:
        r = client.post(
            "/api/ripper/identify",
            json={"drive_id": "drv_x", "scan_result": _scan_dict("cd")},
            headers=_SERVICE_AUTH,
        )
    assert r.status_code == 200
    assert r.json()["status"] == "identified"
    assert r.json()["metadata_json"]["flags"]["unidentified"] is True
    assert r.json()["metadata_json"]["flags"]["dispatch_timeout"] is True


_MISS = {"source": "tmdb", "step": "title", "kind": "movie", "outcome": "miss", "detail": "MY DISC"}


def _identify(app: FastAPI, scan: dict[str, Any] | None = None) -> dict[str, Any]:
    with TestClient(app) as client:
        r = client.post(
            "/api/ripper/identify",
            json={"drive_id": "drv_x", "scan_result": scan or _scan_dict()},
            headers=_SERVICE_AUTH,
        )
    assert r.status_code == 200
    out: dict[str, Any] = r.json()
    return out


def test_identify_miss_stores_the_attempts() -> None:
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config(block_on_miss=True)]
    out = _identify(_make_app(db, dispatcher=_Dispatcher(None, attempts=[_MISS])))
    assert out["status"] == "awaiting_review"
    assert out["metadata_json"]["identify_attempts"] == [_MISS]


def test_identify_miss_keeps_at_most_twenty_attempts() -> None:
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config(block_on_miss=False)]
    many = [{**_MISS, "detail": f"T{i}"} for i in range(30)]
    out = _identify(_make_app(db, dispatcher=_Dispatcher(None, attempts=many)))
    assert out["metadata_json"]["flags"]["unidentified"] is True
    assert out["metadata_json"]["identify_attempts"] == many[-20:]


def test_identify_timeout_keeps_the_timeout_entry_last_under_the_cap() -> None:
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config(block_on_miss=True)]
    many = [{**_MISS, "detail": f"T{i}"} for i in range(30)]
    out = _identify(_make_app(db, dispatcher=_Dispatcher(raise_timeout=True, attempts=many)))
    stored = out["metadata_json"]["identify_attempts"]
    assert len(stored) == 20
    assert stored[:-1] == many[-19:]
    assert stored[-1]["outcome"] == "timeout" and stored[-1]["source"] is None


def test_identify_real_dispatch_timeout_keeps_the_partial_attempts(monkeypatch: pytest.MonkeyPatch) -> None:
    """wait_for cancels identify mid-walk: what it tried so far is still stored."""

    import contextvars

    # Like the real dispatcher, the attempts live in the identify call's own
    # context, so the route must read them inside the task wait_for runs.
    attempts_var: contextvars.ContextVar[list[dict[str, Any]]] = contextvars.ContextVar("attempts", default=[])

    class _Slow(_Dispatcher):
        @property  # type: ignore[override]
        def last_attempts(self) -> list[dict[str, Any]]:
            return attempts_var.get()

        @last_attempts.setter
        def last_attempts(self, value: list[dict[str, Any]]) -> None:
            pass

        async def identify(self, _scan: Any, _cfg: Any, **_kw: Any) -> MetadataResult | None:
            attempts_var.set([_MISS])
            await asyncio.sleep(5)
            return None

    monkeypatch.setattr(identify_flow, "DISPATCH_TIMEOUT_SECONDS", 0.05)
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config(block_on_miss=True)]
    out = _identify(_make_app(db, dispatcher=_Slow()))
    assert out["metadata_json"]["flags"]["dispatch_timeout"] is True
    stored = out["metadata_json"]["identify_attempts"]
    assert stored[0] == _MISS
    assert stored[-1]["outcome"] == "timeout" and stored[-1]["detail"].startswith("lookup took longer than")
    assert len(stored) == 2


def test_identify_walk_runs_inside_the_dispatch_deadline() -> None:
    """The walk's external calls see the dispatch budget, so a provider call
    never outlives the 25 s dispatch."""
    from arm_backend.external_http import time_left

    seen: list[float | None] = []

    class _Probe(_Dispatcher):
        async def identify(self, _scan: Any, _cfg: Any, **_kw: Any) -> MetadataResult | None:
            seen.append(time_left())
            return None

    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config(block_on_miss=True)]
    _identify(_make_app(db, dispatcher=_Probe()))
    assert seen
    assert all(left is not None and 0 < left <= identify_flow.DISPATCH_TIMEOUT_SECONDS for left in seen)


def test_identify_hit_stores_no_attempts() -> None:
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config()]
    hit = MetadataResult(title="Heat", year=1995, kind="movie", provider="tmdb")
    out = _identify(_make_app(db, dispatcher=_Dispatcher(hit, attempts=[_MISS])))
    assert out["metadata_json"].get("identify_attempts") is None


def test_identify_hit_removes_stale_attempts() -> None:
    """A hit drops an identify_attempts list already on the job. A reused job never
    re-identifies, so the stale list is planted on the fresh job mid-dispatch."""
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config()]
    hit = MetadataResult(title="Heat", year=1995, kind="movie", provider="tmdb")

    class _Stale(_Dispatcher):
        async def identify(self, _scan: Any, _cfg: Any, **_kw: Any) -> MetadataResult | None:
            for row in db.added:
                if isinstance(row, Job):
                    row.metadata_json = {**(row.metadata_json or {}), "identify_attempts": [_MISS]}
            return hit

    out = _identify(_make_app(db, dispatcher=_Stale(hit, attempts=[])))
    assert "identify_attempts" not in out["metadata_json"]


def test_identify_dispatch_timeout_stores_the_timeout_attempt() -> None:
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config(block_on_miss=True)]
    out = _identify(_make_app(db, dispatcher=_Dispatcher(raise_timeout=True, attempts=[_MISS])))
    assert out["metadata_json"]["flags"]["dispatch_timeout"] is True
    assert out["metadata_json"]["identify_attempts"] == [
        _MISS,
        {"source": None, "step": "title", "kind": None, "outcome": "timeout", "detail": "lookup took longer than 25 s"},
    ]


def test_identify_miss_stores_the_exact_and_the_fuzzy_attempts() -> None:
    imdb_miss = {"source": "tmdb", "step": "imdb", "kind": "movie", "outcome": "miss", "detail": "tt0000001"}

    class _BothMiss(_Dispatcher):
        def has_imdb_lookup(self, _cfg: Any, _kind: Any) -> bool:
            return True

        async def identify_from_imdb(self, *a: Any, **kw: Any) -> MetadataResult | None:
            self.last_attempts = [imdb_miss]
            return None

    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config(block_on_miss=True, thediscdb_enabled=True)]
    app = _make_app(db, dispatcher=_BothMiss(None, attempts=[_MISS]))
    app.state.thediscdb = _FakeStore(_thediscdb_match())
    scan = _scan_dict("bluray")
    scan["titles"] = [{"index": 0, "duration_seconds": 7894, "source_file": "00001.mpls"}]
    scan["fingerprints"] = [{"algo": "thediscdb", "value": "2D61282D8DA5EAC2CA87B451BCE9A055"}]
    out = _identify(app, scan)
    assert out["metadata_json"]["identify_attempts"] == [imdb_miss, _MISS]


# --- /identify (background episode stage trigger) -----------------------------


class _StageRunner:
    """Recording fake `EpisodeStageRunner`: records every job_id
    `schedule` was called with, without running anything for real."""

    def __init__(self) -> None:
        self.scheduled: list[str] = []

    def schedule(self, job_id: str) -> None:
        self.scheduled.append(job_id)


def test_identify_tv_disc_schedules_episode_stage() -> None:
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config()]
    result = MetadataResult(title="Some Show", year=2020, kind="tv", payload={})
    app = _make_app(db, dispatcher=_Dispatcher(result))
    stage_runner = _StageRunner()
    app.state.episode_stage = stage_runner
    with TestClient(app) as client:
        r = client.post(
            "/api/ripper/identify",
            json={"drive_id": "drv_x", "scan_result": _scan_dict()},
            headers=_SERVICE_AUTH,
        )
    assert r.status_code == 200
    assert stage_runner.scheduled == [r.json()["id"]]


def test_identify_movie_does_not_schedule_episode_stage() -> None:
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config()]
    result = MetadataResult(title="Iron Man", year=2008, kind="movie", payload={})
    app = _make_app(db, dispatcher=_Dispatcher(result))
    stage_runner = _StageRunner()
    app.state.episode_stage = stage_runner
    with TestClient(app) as client:
        r = client.post(
            "/api/ripper/identify",
            json={"drive_id": "drv_x", "scan_result": _scan_dict()},
            headers=_SERVICE_AUTH,
        )
    assert r.status_code == 200
    assert stage_runner.scheduled == []


def test_identify_without_a_stage_runner_configured_skips_scheduling() -> None:
    """No `app.state.episode_stage` (every other test in this module, and
    real routers-under-test elsewhere): the dependency returns None and
    identify proceeds exactly as when no stage runner is configured."""
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config()]
    result = MetadataResult(title="Some Show", year=2020, kind="tv", payload={})
    app = _make_app(db, dispatcher=_Dispatcher(result))
    with TestClient(app) as client:
        r = client.post(
            "/api/ripper/identify",
            json={"drive_id": "drv_x", "scan_result": _scan_dict()},
            headers=_SERVICE_AUTH,
        )
    assert r.status_code == 200


def test_identify_without_hold_then_rip_start_schedules_episode_stage() -> None:
    """With the default config (no review hold) identify creates no Track
    rows, so the stage it schedules sees nothing to match. rip-start is where
    the tracks appear, so rip-start must schedule the stage too."""
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config()]
    db.rows["rip_presets"] = [_movie_preset()]
    result = MetadataResult(title="Some Show", year=2020, kind="tv", payload={})
    app = _make_app(db, dispatcher=_Dispatcher(result))
    stage_runner = _StageRunner()
    app.state.episode_stage = stage_runner
    with TestClient(app) as client:
        r = client.post(
            "/api/ripper/identify",
            json={"drive_id": "drv_x", "scan_result": _scan_dict()},
            headers=_SERVICE_AUTH,
        )
        assert r.status_code == 200
        job_id = r.json()["id"]
        assert r.json()["status"] == "identified"
        assert db.rows.get("tracks", []) == []
        db.rows["jobs"][0].resumed_from_crash = False
        new = [_track("trk_new", status=TrackStatus.QUEUED, job_id=job_id)]
        with _patch_rip_selection(new):
            r2 = client.post(f"/api/ripper/jobs/{job_id}/rip-start", headers=_OWNER_HEADERS)
    assert r2.status_code == 200
    assert stage_runner.scheduled == [job_id, job_id]


def test_rip_start_of_a_straight_auto_rip_miss_announces_the_rip_and_schedules_the_stage() -> None:
    """A miss that rips straight away already has its tracks from identify,
    yet rip-start still emits rip.started (once) and schedules the stage."""
    db = _miss_db(block_on_miss=False, hold_for_review=False, miss_media_type=MissMediaType.TV)
    hub = _Hub()
    app = _make_app(db, dispatcher=_Dispatcher(None), hub=hub)
    stage_runner = _StageRunner()
    app.state.episode_stage = stage_runner
    out = _identify(app, _four_title_scan())
    assert out["status"] == "identified"
    db.rows["jobs"][0].resumed_from_crash = False
    for track in db.rows["tracks"]:  # the column defaults a real insert applies
        track.status, track.attempts = TrackStatus.QUEUED, 0
    with TestClient(app) as client:
        r = client.post(f"/api/ripper/jobs/{out['id']}/rip-start", headers=_OWNER_HEADERS)
    assert r.status_code == 200
    assert db.rows["jobs"][0].status == JobStatus.RIPPING
    assert [e["event_type"] for e in hub.events].count("rip.started") == 1
    assert stage_runner.scheduled == [out["id"], out["id"]]


def test_rip_start_after_the_operators_start_announces_nothing_more() -> None:
    """The operator's Start moved the job to RIPPING and emitted rip.started;
    the ripper's rip-start that follows adds no second one."""
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    job = _job(status=JobStatus.RIPPING)
    job.media_type = MediaType.TV
    db.rows["jobs"] = [job]
    db.rows["tracks"] = [_track("trk_1", status=TrackStatus.QUEUED)]
    hub = _Hub()
    app = _make_app(db, hub=hub)
    stage_runner = _StageRunner()
    app.state.episode_stage = stage_runner
    with TestClient(app) as client:
        r = client.post("/api/ripper/jobs/job_01JZXR7K3M5Q8N4VWA00000001/rip-start", headers=_OWNER_HEADERS)
    assert r.status_code == 200
    assert "rip.started" not in [e["event_type"] for e in hub.events]
    assert stage_runner.scheduled == []


def test_rip_start_movie_does_not_schedule_episode_stage() -> None:
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    job = _job(status=JobStatus.IDENTIFIED, meta={"scan_result": _scan_dict()})
    job.media_type = MediaType.MOVIE
    db.rows["jobs"] = [job]
    db.rows["tracks"] = []
    db.rows["rip_presets"] = [_movie_preset()]
    app = _make_app(db)
    stage_runner = _StageRunner()
    app.state.episode_stage = stage_runner
    with TestClient(app) as client, _patch_rip_selection([_track("trk_new", status=TrackStatus.QUEUED)]):
        r = client.post("/api/ripper/jobs/job_01JZXR7K3M5Q8N4VWA00000001/rip-start", headers=_OWNER_HEADERS)
    assert r.status_code == 200
    assert stage_runner.scheduled == []


# --- /identify (TheDiscDB match) ----------------------------------------------


class _ImdbExactDispatcher:
    """Fake dispatcher for the TheDiscDB exact-identity path: identify_from_imdb
    returns a hit and identify(...) must NEVER be called (exact path wins)."""

    last_attempts: list[dict[str, Any]] = []

    def __init__(self, result: MetadataResult | None) -> None:
        self.result = result
        self.identify_from_imdb_calls: list[str] = []
        self.kinds: list[Any] = []

    def has_imdb_lookup(self, _cfg: Any, _kind: Any) -> bool:
        return True

    async def identify_from_imdb(self, imdb_id: str, _cfg: Any, **kw: Any) -> MetadataResult | None:
        self.identify_from_imdb_calls.append(imdb_id)
        self.kinds.append(kw.get("kind"))
        return self.result

    async def identify(self, _scan: Any, _cfg: Any, **_kw: Any) -> MetadataResult | None:
        pytest.fail("dispatcher.identify must not be called when the exact TheDiscDB identity succeeds")


def _thediscdb_match() -> DiscMatch:
    return DiscMatch(
        kind="movie",
        title_slug="round-midnight-1986",
        release_slug="2022-criterion-blu-ray",
        disc={
            "Titles": [
                {
                    "SourceFile": "00001.mpls",
                    "Duration": "2:11:34",
                    "Comment": "Main.mkv",
                    "Item": {"Title": "Round Midnight", "Type": "MainMovie"},
                }
            ]
        },
        metadata={"ExternalIds": {"Imdb": "tt0090557"}},
        release={},
    )


def _thediscdb_match_series() -> DiscMatch:
    return DiscMatch(
        kind="series",
        title_slug="lost-2004",
        release_slug="s1",
        disc={"Titles": []},
        metadata={"Title": "Lost", "Year": 2004, "ExternalIds": {"Imdb": "tt0411008"}},
        release={},
    )


def _scan_dict_with_hash() -> dict[str, Any]:
    scan = _scan_dict()
    scan["fingerprints"] = [{"algo": "thediscdb", "value": "2D61282D8DA5EAC2CA87B451BCE9A055"}]
    return scan


class _FakeStore:
    def __init__(self, match: DiscMatch | None) -> None:
        self.match = match
        self.called_with: list[str] = []

    def lookup(self, content_hash: str) -> DiscMatch | None:
        self.called_with.append(content_hash)
        return self.match


def test_identify_thediscdb_match_stamps_map_and_uses_exact_identity(job_log: LineCapture) -> None:
    """A TheDiscDB content-hash match on a new job: the exact-identity path
    (identify_from_imdb) wins over fuzzy identify, the match is stored as an
    identity_claims source, and it is resolved onto the review Track row
    persisted by the hold_for_review path."""
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config(hold_for_review=True, thediscdb_enabled=True)]
    db.rows["rip_presets"] = [_movie_preset()]
    dispatcher = _ImdbExactDispatcher(MetadataResult(title="Round Midnight", year=1986, kind="movie"))
    app = _make_app(db, dispatcher=dispatcher)  # type: ignore[arg-type]
    app.state.thediscdb = _FakeStore(_thediscdb_match())

    scan = _scan_dict("bluray")
    scan["titles"] = [{"index": 0, "duration_seconds": 7894, "source_file": "00001.mpls"}]
    scan["fingerprints"] = [{"algo": "thediscdb", "value": "2D61282D8DA5EAC2CA87B451BCE9A055"}]

    with TestClient(app) as client:
        r = client.post(
            "/api/ripper/identify",
            json={"drive_id": "drv_x", "scan_result": scan},
            headers=_SERVICE_AUTH,
        )
    assert r.status_code == 200
    out = r.json()
    assert out["title"] == "Round Midnight"
    assert out["metadata_json"]["identity_claims"]["sources"]["thediscdb"]["tracks"]["0"]["role"] == "main"
    assert app.state.thediscdb.called_with == ["2D61282D8DA5EAC2CA87B451BCE9A055"]
    assert dispatcher.identify_from_imdb_calls == ["tt0090557"]
    [matched] = [
        line for line in job_log.lines(logger_prefix="arm_backend.identify_flow") if "thediscdb" in line["msg"]
    ]
    assert matched["job_id"] == out["id"]
    assert matched["msg"] == "thediscdb: matched release=2022-criterion-blu-ray"

    tracks = [row for row in db.added if type(row).__name__ == "Track"]
    by_ref = {t.source_ref: t for t in tracks}
    assert by_ref["0"].role == "main"
    assert by_ref["0"].identity_provenance["role"] == "thediscdb"
    assert by_ref["0"].custom_filename == "Main.mkv"
    assert by_ref["0"].excluded is False


def test_identify_thediscdb_disabled_store_not_consulted() -> None:
    """thediscdb_enabled=False -> the store must never be queried and normal
    fuzzy-identify behavior is unchanged."""
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config(thediscdb_enabled=False)]
    result = MetadataResult(title="Iron Man", year=2008, kind="movie", payload={})
    app = _make_app(db, dispatcher=_Dispatcher(result))
    app.state.thediscdb = _FakeStore(_thediscdb_match())

    scan = _scan_dict("bluray")
    scan["fingerprints"] = [{"algo": "thediscdb", "value": "2D61282D8DA5EAC2CA87B451BCE9A055"}]

    with TestClient(app) as client:
        r = client.post(
            "/api/ripper/identify",
            json={"drive_id": "drv_x", "scan_result": scan},
            headers=_SERVICE_AUTH,
        )
    assert r.status_code == 200
    out = r.json()
    assert out["title"] == "Iron Man"
    assert "thediscdb" not in (out["metadata_json"] or {})
    assert app.state.thediscdb.called_with == []  # store never consulted


class _RaisingStore:
    """Simulates a corrupt sqlite index / any lookup failure."""

    def __init__(self, exc: Exception) -> None:
        self.exc = exc
        self.called_with: list[str] = []

    def lookup(self, content_hash: str) -> DiscMatch | None:
        self.called_with.append(content_hash)
        raise self.exc


def test_identify_thediscdb_lookup_raises_behaves_as_no_match() -> None:
    """A TheDiscDB failure (e.g. corrupt sqlite index) must never block
    identify: the endpoint still returns 200 and behaves exactly as if the
    store had no match — normal fuzzy identify proceeds and no "thediscdb"
    key is stamped onto metadata_json."""
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config(thediscdb_enabled=True)]
    result = MetadataResult(title="Iron Man", year=2008, kind="movie", payload={})
    app = _make_app(db, dispatcher=_Dispatcher(result))
    app.state.thediscdb = _RaisingStore(RuntimeError("index corrupt"))

    scan = _scan_dict("bluray")
    scan["fingerprints"] = [{"algo": "thediscdb", "value": "2D61282D8DA5EAC2CA87B451BCE9A055"}]

    with TestClient(app) as client:
        r = client.post(
            "/api/ripper/identify",
            json={"drive_id": "drv_x", "scan_result": scan},
            headers=_SERVICE_AUTH,
        )
    assert r.status_code == 200
    out = r.json()
    assert out["title"] == "Iron Man"
    assert "thediscdb" not in (out["metadata_json"] or {})
    assert app.state.thediscdb.called_with == ["2D61282D8DA5EAC2CA87B451BCE9A055"]


def test_identify_thediscdb_enabled_without_a_store_skips_the_lookup() -> None:
    """thediscdb_enabled but app.state.thediscdb is None: no lookup, fuzzy identify proceeds."""
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config(thediscdb_enabled=True)]
    result = MetadataResult(title="Iron Man", year=2008, kind="movie", payload={})
    app = _make_app(db, dispatcher=_Dispatcher(result))
    app.state.thediscdb = None
    with TestClient(app) as client:
        r = client.post(
            "/api/ripper/identify",
            json={"drive_id": "drv_x", "scan_result": _scan_dict_with_hash()},
            headers=_SERVICE_AUTH,
        )
    assert r.status_code == 200, r.text
    assert r.json()["title"] == "Iron Man"
    assert "thediscdb" not in r.json()["metadata_json"].get("identity_claims", {}).get("sources", {})


def test_identify_thediscdb_lookup_returning_none_puts_no_claims() -> None:
    """The store answers None for the hash: no claims are put and fuzzy identify carries on."""
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config(thediscdb_enabled=True)]
    result = MetadataResult(title="Iron Man", year=2008, kind="movie", payload={})
    app = _make_app(db, dispatcher=_Dispatcher(result))
    app.state.thediscdb = _FakeStore(None)
    with TestClient(app) as client:
        r = client.post(
            "/api/ripper/identify",
            json={"drive_id": "drv_x", "scan_result": _scan_dict_with_hash()},
            headers=_SERVICE_AUTH,
        )
    assert r.status_code == 200, r.text
    assert app.state.thediscdb.called_with == ["2D61282D8DA5EAC2CA87B451BCE9A055"]
    assert r.json()["title"] == "Iron Man"
    assert "thediscdb" not in r.json()["metadata_json"].get("identity_claims", {}).get("sources", {})


def test_identify_thediscdb_match_without_an_imdb_id_goes_to_fuzzy_identify() -> None:
    """A match with no IMDb id: no IMDb lookup and no release result; fuzzy identify names the job."""
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config(thediscdb_enabled=True)]

    class _Tracking(_Dispatcher):
        async def identify_from_imdb(self, imdb_id: str, _cfg: Any, **kw: Any) -> MetadataResult | None:
            pytest.fail("no IMDb id, so no IMDb lookup")

    dispatcher = _Tracking(MetadataResult(title="Iron Man", year=2008, kind="movie", provider="tmdb"))
    app = _make_app(db, dispatcher=dispatcher)
    app.state.thediscdb = _FakeStore(
        DiscMatch(kind="movie", title_slug="t", release_slug="r", disc={"Titles": []}, metadata={}, release={})
    )
    with TestClient(app) as client:
        r = client.post(
            "/api/ripper/identify",
            json={"drive_id": "drv_x", "scan_result": _scan_dict_with_hash()},
            headers=_SERVICE_AUTH,
        )
    assert r.status_code == 200, r.text
    assert dispatcher.received_kwargs  # fuzzy identify() ran
    assert r.json()["title"] == "Iron Man"
    assert r.json()["metadata_json"]["identity"]["provider"] == "tmdb"


class _AllMissDispatcher:
    """Both the exact-identity and fuzzy paths miss — the total-miss branch."""

    last_attempts: list[dict[str, Any]] = []

    def has_imdb_lookup(self, _cfg: Any, _kind: Any) -> bool:
        return True

    async def identify_from_imdb(self, _imdb_id: str, _cfg: Any, **_kw: Any) -> MetadataResult | None:
        return None

    async def identify(self, _scan: Any, _cfg: Any, **_kw: Any) -> MetadataResult | None:
        return None


def test_identify_thediscdb_match_survives_total_identify_miss() -> None:
    """A TheDiscDB match was found, but BOTH identify_from_imdb and the fuzzy
    fallback miss (block_on_miss=False -> synthetic unidentified IDENTIFIED).
    The stamped identity_claims source must survive the miss-path's
    metadata_json assignment (a full overwrite here would silently orphan the
    claims, making rip_start's resolve_job a no-op even though good disc-map
    data exists)."""
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config(block_on_miss=False, thediscdb_enabled=True)]
    app = _make_app(db, dispatcher=_AllMissDispatcher())  # type: ignore[arg-type]
    app.state.thediscdb = _FakeStore(_thediscdb_match())

    scan = _scan_dict("bluray")
    scan["titles"] = [{"index": 0, "duration_seconds": 7894, "source_file": "00001.mpls"}]
    scan["fingerprints"] = [{"algo": "thediscdb", "value": "2D61282D8DA5EAC2CA87B451BCE9A055"}]

    with TestClient(app) as client:
        r = client.post(
            "/api/ripper/identify",
            json={"drive_id": "drv_x", "scan_result": scan},
            headers=_SERVICE_AUTH,
        )
    assert r.status_code == 200
    out = r.json()
    assert out["status"] == "identified"  # unchanged synthetic-miss behavior
    assert out["metadata_json"]["flags"]["unidentified"] is True
    assert out["metadata_json"]["identity_claims"]["sources"]["thediscdb"]["tracks"]  # claims survived the overwrite


# --- /jobs/{id} & in-flight --------------------------------------------------


def test_get_job_found_and_404() -> None:
    db = FakeSession()
    db.rows["jobs"] = [_job(status=JobStatus.IDENTIFIED)]
    with TestClient(_make_app(db)) as client:
        found = client.get("/api/ripper/jobs/job_01JZXR7K3M5Q8N4VWA00000001", headers=_SERVICE_AUTH)
        missing = client.get("/api/ripper/jobs/job_01JZXR7K3M5Q8N4VWA0000000M", headers=_SERVICE_AUTH)
    assert found.status_code == 200
    assert found.json()["id"] == "job_01JZXR7K3M5Q8N4VWA00000001"
    assert missing.status_code == 404


def test_in_flight_unknown_drive_404() -> None:
    db = FakeSession()
    db.rows["drives"] = []
    with TestClient(_make_app(db)) as client:
        r = client.get("/api/ripper/drives/drv_x/in-flight-job", headers=_SERVICE_AUTH)
    assert r.status_code == 404
    assert "unknown drive_id" in r.json()["detail"]


def test_in_flight_no_job_404() -> None:
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["jobs"] = [_job(status=JobStatus.IDENTIFIED)]
    with TestClient(_make_app(db)) as client:
        r = client.get("/api/ripper/drives/drv_x/in-flight-job", headers=_SERVICE_AUTH)
    assert r.status_code == 404
    assert "no in-flight job" in r.json()["detail"]


def test_in_flight_single_returns_job() -> None:
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["jobs"] = [_job("job_01JZXR7K3M5Q8N4VWA00000002", status=JobStatus.RIPPING)]
    with TestClient(_make_app(db)) as client:
        r = client.get("/api/ripper/drives/drv_x/in-flight-job", headers=_SERVICE_AUTH)
    assert r.status_code == 200
    assert r.json()["id"] == "job_01JZXR7K3M5Q8N4VWA00000002"


def test_in_flight_single_and_multi(caplog: pytest.LogCaptureFixture) -> None:
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["jobs"] = [
        _job("job_01JZXR7K3M5Q8N4VWA00000002", status=JobStatus.RIPPING),
        _job("job_01JZXR7K3M5Q8N4VWA00000003", status=JobStatus.RIPPING),
    ]
    with TestClient(_make_app(db)) as client:
        with caplog.at_level("ERROR", logger="arm_backend.routers.ripper"):
            r = client.get("/api/ripper/drives/drv_x/in-flight-job", headers=_SERVICE_AUTH)
    assert r.status_code == 200
    assert r.json()["id"] == "job_01JZXR7K3M5Q8N4VWA00000002"
    assert any("data-model violation" in rec.message for rec in caplog.records)


# --- /held-job + /recovery-abandon (timed review gate reboot recovery) --------


def test_held_job_unknown_drive_404() -> None:
    db = FakeSession()
    db.rows["drives"] = []
    with TestClient(_make_app(db)) as client:
        r = client.get("/api/ripper/drives/drv_x/held-job", headers=_SERVICE_AUTH)
    assert r.status_code == 404
    assert "unknown drive_id" in r.json()["detail"]


def test_held_job_none_404() -> None:
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["jobs"] = [_job(status=JobStatus.RIPPING)]
    with TestClient(_make_app(db)) as client:
        r = client.get("/api/ripper/drives/drv_x/held-job", headers=_SERVICE_AUTH)
    assert r.status_code == 404
    assert "no held job" in r.json()["detail"]


def test_held_job_returns_job_unpaused() -> None:
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config(ripping_paused=False)]
    db.rows["jobs"] = [_job("job_01JZXR7K3M5Q8N4VWA0000H01", status=JobStatus.AWAITING_REVIEW)]
    with TestClient(_make_app(db)) as client:
        r = client.get("/api/ripper/drives/drv_x/held-job", headers=_SERVICE_AUTH)
    assert r.status_code == 200
    out = r.json()
    assert out["job"]["id"] == "job_01JZXR7K3M5Q8N4VWA0000H01"
    assert out["paused"] is False


def test_held_job_paused_flag_from_global() -> None:
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config(ripping_paused=True)]
    db.rows["jobs"] = [_job("job_01JZXR7K3M5Q8N4VWA0000H02", status=JobStatus.AWAITING_REVIEW)]
    with TestClient(_make_app(db)) as client:
        r = client.get("/api/ripper/drives/drv_x/held-job", headers=_SERVICE_AUTH)
    assert r.status_code == 200
    assert r.json()["paused"] is True


def test_held_job_blocked_miss_reports_paused() -> None:
    """A blocked miss waits for the operator with no countdown, so a ripper
    restart re-parks it instead of abandoning it."""
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config(ripping_paused=False)]
    meta = {"flags": {"unidentified": True, "blocked_miss": True}}
    db.rows["jobs"] = [_job("job_01JZXR7K3M5Q8N4VWA0000H03", status=JobStatus.AWAITING_REVIEW, meta=meta)]
    with TestClient(_make_app(db)) as client:
        r = client.get("/api/ripper/drives/drv_x/held-job", headers=_SERVICE_AUTH)
    assert r.status_code == 200
    assert r.json()["paused"] is True


_SUGGESTION = {
    "provider": "tmdb",
    "title": "Iron Man",
    "year": 2008,
    "kind": "movie",
    "poster_url": "https://image.tmdb.org/t/p/w500/abc.jpg",
    "external_ids": {"imdb": "tt0371746", "tmdb": "1726", "tmdb_kind": "movie"},
    "overview": "Tony Stark.",
    "payload": {"id": 1726, "poster_path": "/abc.jpg"},
    "suggested_at": "2026-10-15T10:00:00Z",
}


def test_held_job_paused_flag_from_per_job_manual_pause() -> None:
    """paused is global ripping_paused OR this disc's manual_pause — a per-job
    pause alone (global off) still marks it paused for reboot recovery."""
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config(ripping_paused=False)]
    held = _job("job_01JZXR7K3M5Q8N4VWA0000H07", status=JobStatus.AWAITING_REVIEW)
    held.manual_pause = True
    db.rows["jobs"] = [held]
    with TestClient(_make_app(db)) as client:
        r = client.get("/api/ripper/drives/drv_x/held-job", headers=_SERVICE_AUTH)
    assert r.status_code == 200
    assert r.json()["paused"] is True


def test_held_job_paused_flag_from_a_guessed_episode_placement() -> None:
    """A guessed placement holds the countdown; the hold must survive a ripper
    restart the same way a per-job pause does."""
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config(ripping_paused=False)]
    held = _job(
        "job_01JZXR7K3M5Q8N4VWA0000H09",
        status=JobStatus.AWAITING_REVIEW,
        meta={"identity_claims": {"sources": {"episodes_tmdb": {"status": "ok", "suggestion": True}}, "unsure": True}},
    )
    held.media_type = MediaType.TV
    db.rows["jobs"] = [held]
    with TestClient(_make_app(db)) as client:
        r = client.get("/api/ripper/drives/drv_x/held-job", headers=_SERVICE_AUTH)
    assert r.status_code == 200
    assert r.json()["paused"] is True
    assert r.json()["job"]["episodes_unsure"] is True


def test_held_job_paused_flag_from_a_suggestion_hold() -> None:
    """A held identity suggestion waits for the operator with no pause flag set."""
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config(ripping_paused=False)]
    held = _job("job_01JZXR7K3M5Q8N4VWA0000H08", status=JobStatus.AWAITING_REVIEW)
    held.manual_pause = False
    held.metadata_json = {"identity_suggestion": _SUGGESTION, "flags": {"unidentified": True}}
    db.rows["jobs"] = [held]
    with TestClient(_make_app(db)) as client:
        r = client.get("/api/ripper/drives/drv_x/held-job", headers=_SERVICE_AUTH)
    assert r.status_code == 200
    assert r.json()["paused"] is True


def test_held_job_multi_row_logs_and_returns_first(caplog: pytest.LogCaptureFixture) -> None:
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config()]
    db.rows["jobs"] = [
        _job("job_01JZXR7K3M5Q8N4VWA0000H03", status=JobStatus.AWAITING_REVIEW),
        _job("job_01JZXR7K3M5Q8N4VWA0000H04", status=JobStatus.AWAITING_REVIEW),
    ]
    with TestClient(_make_app(db)) as client:
        with caplog.at_level("ERROR", logger="arm_backend.routers.ripper"):
            r = client.get("/api/ripper/drives/drv_x/held-job", headers=_SERVICE_AUTH)
    assert r.status_code == 200
    assert r.json()["job"]["id"] == "job_01JZXR7K3M5Q8N4VWA0000H03"
    assert any("data-model violation" in rec.message for rec in caplog.records)


def test_recovery_abandon_transitions_and_emits() -> None:
    db = FakeSession()
    hub = _Hub()
    db.rows["jobs"] = [_job("job_01JZXR7K3M5Q8N4VWA00000H05", status=JobStatus.AWAITING_REVIEW)]
    with TestClient(_make_app(db, hub=hub)) as client:
        r = client.post("/api/ripper/jobs/job_01JZXR7K3M5Q8N4VWA00000H05/recovery-abandon", headers=_SERVICE_AUTH)
    assert r.status_code == 200
    assert r.json()["status"] == "abandoned"
    # The ripper is the caller: it gets no job.abandoned command.
    assert [e["event_type"] for e in hub.events] == ["rip.abandoned"]
    # The abandon is saved, not just flushed and rolled back with the request.
    assert db.committed == 1


# --- /disc-removed (the disc left the drive while the job waited to rip) -------

_REMOVED_ID = "job_01JZXR7K3M5Q8N4VWA00000R01"


def _post_disc_removed(db: FakeSession, hub: _Hub) -> Any:
    with TestClient(_make_app(db, hub=hub)) as client:
        return client.post(f"/api/ripper/jobs/{_REMOVED_ID}/disc-removed", headers=_SERVICE_AUTH)


@pytest.mark.parametrize(
    "status", [JobStatus.CREATED, JobStatus.AWAITING_USER_ID, JobStatus.IDENTIFIED, JobStatus.AWAITING_REVIEW]
)
def test_disc_removed_abandons_a_waiting_job_without_commanding_the_ripper(status: JobStatus) -> None:
    """A job still waiting to rip is abandoned and saved. The ripper is the
    caller and has already stopped waiting, so it gets no job.abandoned command
    (and nothing to eject: the disc is already out)."""
    db = FakeSession()
    hub = _Hub()
    db.rows["jobs"] = [_job(_REMOVED_ID, status=status)]
    r = _post_disc_removed(db, hub)
    assert r.status_code == 200
    assert r.json()["status"] == "abandoned"
    assert [e["event_type"] for e in hub.events] == ["rip.abandoned"]
    assert db.committed == 1


@pytest.mark.parametrize(
    "status",
    [JobStatus.RIPPING, JobStatus.RIPPED, JobStatus.RIPPED_AWAITING_IDENTIFY, JobStatus.ABANDONED, JobStatus.FAILED],
)
def test_disc_removed_leaves_a_ripping_or_finished_job_alone(status: JobStatus) -> None:
    """Idempotent: a job that is ripping (the rip handles drive loss itself),
    finished, or already abandoned is returned unchanged."""
    db = FakeSession()
    hub = _Hub()
    db.rows["jobs"] = [_job(_REMOVED_ID, status=status)]
    r = _post_disc_removed(db, hub)
    assert r.status_code == 200
    assert r.json()["status"] == status.value
    assert hub.events == []
    assert db.committed == 0


def test_disc_removed_unknown_job_404() -> None:
    r = _post_disc_removed(FakeSession(), _Hub())
    assert r.status_code == 404
    assert r.json() == {"detail": f"unknown job_id: {_REMOVED_ID}"}


def test_disc_removed_requires_the_service_token() -> None:
    db = FakeSession()
    db.rows["jobs"] = [_job(_REMOVED_ID, status=JobStatus.AWAITING_REVIEW)]
    with TestClient(_make_app(db)) as client:
        r = client.post(f"/api/ripper/jobs/{_REMOVED_ID}/disc-removed")
    assert r.status_code == 401
    assert db.rows["jobs"][0].status is JobStatus.AWAITING_REVIEW


def test_disc_removed_logs_why_in_the_jobs_context(job_log: LineCapture) -> None:
    db = FakeSession()
    db.rows["jobs"] = [_job(_REMOVED_ID, status=JobStatus.AWAITING_REVIEW)]
    _post_disc_removed(db, _Hub())
    (line,) = job_log.lines(event="job.disc_removed")
    assert line["msg"] == "disc removed from the drive; job abandoned"
    assert line["job_id"] == _REMOVED_ID


def test_recovery_abandon_unknown_404() -> None:
    db = FakeSession()
    with TestClient(_make_app(db)) as client:
        r = client.post("/api/ripper/jobs/job_01JZXR7K3M5Q8N4VWA0000404/recovery-abandon", headers=_SERVICE_AUTH)
    assert r.status_code == 404


def test_recovery_abandon_wrong_status_409() -> None:
    db = FakeSession()
    db.rows["jobs"] = [_job("job_01JZXR7K3M5Q8N4VWA0000H06", status=JobStatus.RIPPING)]
    with TestClient(_make_app(db)) as client:
        r = client.post("/api/ripper/jobs/job_01JZXR7K3M5Q8N4VWA0000H06/recovery-abandon", headers=_SERVICE_AUTH)
    assert r.status_code == 409
    assert "awaiting_review" in r.json()["detail"]


def test_recovery_abandon_unknown_status_409_not_500() -> None:
    """A forward-incompatible status (raw str from _StrEnumString) must yield the
    intended 409 here, not an AttributeError 500 from f-string `.value`."""
    db = FakeSession()
    job = _job("job_01JZXR7K3M5Q8N4VWA0000H08", status=JobStatus.RIPPING)
    object.__setattr__(job, "status", "some_future_status")
    db.rows["jobs"] = [job]
    with TestClient(_make_app(db)) as client:
        r = client.post("/api/ripper/jobs/job_01JZXR7K3M5Q8N4VWA0000H08/recovery-abandon", headers=_SERVICE_AUTH)
    assert r.status_code == 409
    assert "some_future_status" in r.json()["detail"]


# --- /rip-start --------------------------------------------------------------


def test_rip_start_no_default_preset_422() -> None:
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["jobs"] = [_job(status=JobStatus.IDENTIFIED, disc_type=DiscType.UNKNOWN)]
    with TestClient(_make_app(db)) as client:
        r = client.post("/api/ripper/jobs/job_01JZXR7K3M5Q8N4VWA00000001/rip-start", headers=_OWNER_HEADERS)
    assert r.status_code == 422
    assert "no default rip preset" in r.json()["detail"]


def test_rip_start_returns_existing_tracks() -> None:
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["jobs"] = [_job(status=JobStatus.RIPPING)]
    db.rows["tracks"] = [_track("trk_1", status=TrackStatus.IN_PROGRESS)]
    with TestClient(_make_app(db)) as client:
        r = client.post("/api/ripper/jobs/job_01JZXR7K3M5Q8N4VWA00000001/rip-start", headers=_OWNER_HEADERS)
    assert r.status_code == 200
    assert [t["id"] for t in r.json()["tracks"]] == ["trk_1"]


def test_rip_start_existing_tracks_transitions_non_ripping() -> None:
    """Timed-review auto-start: rip-start on a held job whose review tracks were
    pre-persisted must transition AWAITING_REVIEW -> RIPPING, not
    return early without transitioning. started_at is stamped (was None)."""
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["jobs"] = [_job(status=JobStatus.AWAITING_REVIEW)]
    db.rows["tracks"] = [_track("trk_1", status=TrackStatus.QUEUED)]
    with TestClient(_make_app(db)) as client:
        r = client.post("/api/ripper/jobs/job_01JZXR7K3M5Q8N4VWA00000001/rip-start", headers=_OWNER_HEADERS)
    assert r.status_code == 200
    assert db.rows["jobs"][0].status == JobStatus.RIPPING
    assert db.rows["jobs"][0].started_at is not None


def test_rip_start_countdown_release_keeps_the_unidentified_flag() -> None:
    """The review countdown releasing a parked miss is not the operator
    matching it: the flag stays, so auto-apply still waits after the rip."""
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["jobs"] = [_job(status=JobStatus.AWAITING_REVIEW, meta={"flags": {"unidentified": True}})]
    db.rows["tracks"] = [_track("trk_1", status=TrackStatus.QUEUED)]
    with TestClient(_make_app(db)) as client:
        r = client.post("/api/ripper/jobs/job_01JZXR7K3M5Q8N4VWA00000001/rip-start", headers=_OWNER_HEADERS)
    assert r.status_code == 200
    assert db.rows["jobs"][0].status == JobStatus.RIPPING
    assert flag_is_set(db.rows["jobs"][0].metadata_json, "unidentified")


def test_rip_start_existing_tracks_restamps_started_at() -> None:
    """A ripper starting a rip on a RIPPING job (a restarted ripper re-acquiring
    it) stamps started_at with the new attempt's start."""
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    job = _job(status=JobStatus.RIPPING)
    earlier = datetime(2026, 1, 1, tzinfo=timezone.utc)
    job.started_at = earlier
    db.rows["jobs"] = [job]
    db.rows["tracks"] = [_track("trk_1", status=TrackStatus.IN_PROGRESS)]
    with TestClient(_make_app(db)) as client:
        r = client.post("/api/ripper/jobs/job_01JZXR7K3M5Q8N4VWA00000001/rip-start", headers=_OWNER_HEADERS)
    assert r.status_code == 200
    assert db.rows["jobs"][0].status == JobStatus.RIPPING
    started = db.rows["jobs"][0].started_at
    assert started is not None and started > earlier


def test_rip_start_awaiting_review_no_tracks_selects_and_rips() -> None:
    """Timed-review auto-start where NO review tracks were persisted (a genuinely
    identified disc whose scan yielded zero persistable titles -> select_tracks_for_review
    added nothing). rip-start must fall through and select tracks now, exactly as
    for a never-parked IDENTIFIED disc — NOT 409. A 409 here is non-retryable on the
    ripper, so the disc would be stuck in AWAITING_REVIEW forever."""
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["jobs"] = [_job(status=JobStatus.AWAITING_REVIEW, meta={"scan_result": _scan_dict()})]
    db.rows["tracks"] = []
    db.rows["rip_presets"] = [_movie_preset()]
    new = [_track("trk_new", status=TrackStatus.QUEUED)]
    with TestClient(_make_app(db)) as client, _patch_rip_selection(new):
        r = client.post("/api/ripper/jobs/job_01JZXR7K3M5Q8N4VWA00000001/rip-start", headers=_OWNER_HEADERS)
    assert r.status_code == 200
    assert [t["id"] for t in r.json()["tracks"]] == ["trk_new"]
    assert db.rows["jobs"][0].status == JobStatus.RIPPING


def test_rip_start_not_identified_409() -> None:
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["jobs"] = [_job(status=JobStatus.CREATED)]
    db.rows["tracks"] = []
    with TestClient(_make_app(db)) as client:
        r = client.post("/api/ripper/jobs/job_01JZXR7K3M5Q8N4VWA00000001/rip-start", headers=_OWNER_HEADERS)
    assert r.status_code == 409
    assert "not in identified state" in r.json()["detail"]


def test_rip_start_unknown_status_409_not_500() -> None:
    """A forward-incompatible status (loaded as a raw str by _StrEnumString) on the
    no-existing-tracks branch must produce the intended 409, not an AttributeError
    500 from f-string `.value` access. enum_value_str renders the raw string."""
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    job = _job(status=JobStatus.IDENTIFIED)
    object.__setattr__(job, "status", "some_future_status")  # simulate post-load raw string
    db.rows["jobs"] = [job]
    db.rows["tracks"] = []
    with TestClient(_make_app(db)) as client:
        r = client.post("/api/ripper/jobs/job_01JZXR7K3M5Q8N4VWA00000001/rip-start", headers=_OWNER_HEADERS)
    assert r.status_code == 409
    assert "some_future_status" in r.json()["detail"]


def test_rip_start_missing_scan_result_409() -> None:
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["jobs"] = [_job(status=JobStatus.IDENTIFIED, meta={})]
    db.rows["tracks"] = []
    with TestClient(_make_app(db)) as client:
        r = client.post("/api/ripper/jobs/job_01JZXR7K3M5Q8N4VWA00000001/rip-start", headers=_OWNER_HEADERS)
    assert r.status_code == 409
    assert "missing scan_result" in r.json()["detail"]


def test_rip_start_preset_not_seeded_500() -> None:
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["jobs"] = [_job(status=JobStatus.IDENTIFIED, meta={"scan_result": _scan_dict()})]
    db.rows["tracks"] = []
    db.rows["rip_presets"] = []
    with TestClient(_make_app(db)) as client:
        r = client.post("/api/ripper/jobs/job_01JZXR7K3M5Q8N4VWA00000001/rip-start", headers=_OWNER_HEADERS)
    assert r.status_code == 500
    assert "not seeded" in r.json()["detail"]


def test_rip_start_zero_tracks_422() -> None:
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["jobs"] = [_job(status=JobStatus.IDENTIFIED, meta={"scan_result": _scan_dict()})]
    db.rows["tracks"] = []
    db.rows["rip_presets"] = [_movie_preset()]
    with TestClient(_make_app(db)) as client, _patch_rip_selection([]):
        r = client.post("/api/ripper/jobs/job_01JZXR7K3M5Q8N4VWA00000001/rip-start", headers=_OWNER_HEADERS)
    assert r.status_code == 422
    assert "zero tracks" in r.json()["detail"]


def test_rip_start_success_creates_tracks_and_emits() -> None:
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["jobs"] = [_job(status=JobStatus.IDENTIFIED, meta={"scan_result": _scan_dict()})]
    db.rows["tracks"] = []
    db.rows["rip_presets"] = [_movie_preset()]
    hub = _Hub()
    app = _make_app(db, hub=hub)
    new = [_track("trk_new", status=TrackStatus.QUEUED)]
    with TestClient(app) as client, _patch_rip_selection(new):
        r = client.post("/api/ripper/jobs/job_01JZXR7K3M5Q8N4VWA00000001/rip-start", headers=_OWNER_HEADERS)
    assert r.status_code == 200
    assert [t["id"] for t in r.json()["tracks"]] == ["trk_new"]
    assert any(e["event_type"] == "rip.started" for e in hub.events)


def test_rip_start_applies_stored_thediscdb_claims_to_new_tracks() -> None:
    """A job whose identify run stored TheDiscDB claims must have them
    resolved onto the freshly-created rip-start Track rows."""
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    claims = {
        "sources": {
            "thediscdb": {
                "status": "ok",
                "tracks": {"1": {"role": "main", "filename": "Main.mkv", "selected": True}},
            }
        }
    }
    db.rows["jobs"] = [_job(status=JobStatus.IDENTIFIED, meta={"scan_result": _scan_dict(), "identity_claims": claims})]
    db.rows["tracks"] = []
    db.rows["rip_presets"] = [_movie_preset()]
    new = [_track("trk_new", status=TrackStatus.QUEUED, index=1)]
    with TestClient(_make_app(db)) as client, _patch_rip_selection(new):
        r = client.post("/api/ripper/jobs/job_01JZXR7K3M5Q8N4VWA00000001/rip-start", headers=_OWNER_HEADERS)
    assert r.status_code == 200
    out_track = r.json()["tracks"][0]
    assert out_track["role"] == "main"
    assert out_track["custom_filename"] == "Main.mkv"
    assert out_track["excluded"] is False
    assert out_track["identity_provenance"]["role"] == "thediscdb"
    stored = db.rows["jobs"][0].metadata_json["identity_claims"]["sources"]
    assert stored["preset"]["tracks"]["1"] == {"selected": True}


# --- rip-start stores every video title (MakeMKV output pairing) --------------


def _selection_preset(
    selection: TrackSelection,
    *,
    filters: dict[str, Any] | None = None,
    preset_id: str = "rpr_builtin_movie_archive",
    media_type: MediaType = MediaType.MOVIE,
) -> RipPreset:
    return RipPreset(
        id=preset_id,
        name=preset_id,
        media_type=media_type,
        is_builtin=True,
        track_selection=selection,
        track_filters_json=filters,
        output_mode=OutputMode.TRACKS,
    )


def _titled_scan(durations: dict[int, int], disc_type: str = "dvd") -> dict[str, Any]:
    return {
        "disc_type": disc_type,
        "volume_label": "MY_DISC",
        "titles": [{"index": i, "duration_seconds": d} for i, d in durations.items()],
        "fingerprints": [],
        "raw": {},
    }


class _ServerDefaultsSession(FakeSession):
    """Fills the Track columns Postgres defaults (status, attempts) as rows are added."""

    def add(self, obj: Any) -> None:
        if isinstance(obj, Track):
            obj.status = obj.status or TrackStatus.QUEUED
            obj.attempts = obj.attempts or 0
        super().add(obj)


def _rip_start_with(
    preset: RipPreset,
    scan: dict[str, Any],
    *,
    disc_type: DiscType = DiscType.DVD,
    rip_method: RipMethod | None = None,
) -> tuple[Any, FakeSession, _Hub]:
    db = _ServerDefaultsSession()
    db.rows["drives"] = [_drive()]
    db.rows["jobs"] = [
        _job(status=JobStatus.IDENTIFIED, disc_type=disc_type, meta={"scan_result": scan}, rip_method=rip_method)
    ]
    db.rows["tracks"] = []
    db.rows["rip_presets"] = [preset]
    hub = _Hub()
    with TestClient(_make_app(db, hub=hub)) as client:
        r = client.post("/api/ripper/jobs/job_01JZXR7K3M5Q8N4VWA00000001/rip-start", headers=_OWNER_HEADERS)
    return r, db, hub


def _excluded_by_index(tracks: list[Track]) -> dict[int, bool]:
    return {t.index: t.excluded for t in tracks}


def _response_excluded_by_index(r: Any) -> dict[int, bool]:
    return {t["index"]: t["excluded"] for t in r.json()["tracks"]}


def _rip_started_count(hub: _Hub) -> int:
    return next(e["payload"]["track_count"] for e in hub.events if e["event_type"] == "rip.started")


def test_rip_start_main_feature_stores_every_dvd_title_with_the_rest_excluded(
    caplog: pytest.LogCaptureFixture,
) -> None:
    preset = _selection_preset(TrackSelection.MAIN_FEATURE)
    with caplog.at_level(logging.DEBUG, logger=ripper_router.logger.name):
        r, db, hub = _rip_start_with(preset, _titled_scan({1: 600, 2: 300, 3: 7200}))
    assert r.status_code == 200, r.text
    assert _excluded_by_index(db.rows["tracks"]) == {1: True, 2: True, 3: False}
    assert _response_excluded_by_index(r) == {1: True, 2: True, 3: False}
    assert _rip_started_count(hub) == 1
    assert any("tracks=1" in rec.getMessage() for rec in caplog.records if "rip-start" in rec.getMessage())


@pytest.mark.parametrize(
    ("method", "invocation", "rejected_status"),
    [
        (RipMethod.PER_TITLE, RipInvocation.PER_TITLE, "skipped"),
        (RipMethod.MKV_ALL, RipInvocation.MKV_ALL, "queued"),
        # The preset dropped two eligible titles: Auto reads per title, so they are never read.
        (RipMethod.AUTO, RipInvocation.PER_TITLE, "skipped"),
    ],
)
def test_rip_start_without_a_hold_freezes_the_plan_and_skips_the_presets_rejects_in_a_per_title_rip(
    method: RipMethod, invocation: RipInvocation, rejected_status: str
) -> None:
    """Every DVD title is stored on a rip-start with no review hold; in a per-title rip the preset's rejects are
    SKIPPED, as Start skips a held disc's unticked titles, so they are never read."""
    preset = _selection_preset(TrackSelection.MAIN_FEATURE)
    r, db, _hub = _rip_start_with(preset, _titled_scan({1: 600, 2: 300, 3: 7200}), rip_method=method)
    assert r.status_code == 200, r.text
    assert r.json()["rip_invocation"] == invocation.value
    assert db.rows["jobs"][0].rip_invocation is invocation
    assert {t["index"]: t["status"] for t in r.json()["tracks"]} == {
        1: rejected_status,
        2: rejected_status,
        3: "queued",
    }


def test_rip_start_auto_without_a_hold_reads_the_whole_disc_when_the_preset_drops_only_short_titles() -> None:
    preset = _selection_preset(TrackSelection.MAIN_FEATURE)
    r, _db, _hub = _rip_start_with(preset, _titled_scan({1: 60, 2: 30, 3: 7200}), rip_method=RipMethod.AUTO)
    assert r.status_code == 200, r.text
    assert r.json()["rip_invocation"] == "mkv_all"
    assert {t["index"]: t["status"] for t in r.json()["tracks"]} == {1: "queued", 2: "queued", 3: "queued"}


def test_rip_start_custom_preset_keeps_the_titles_around_a_dropped_long_one() -> None:
    preset = _selection_preset(TrackSelection.CUSTOM, filters={"title_indices_exclude": [2]})
    r, db, hub = _rip_start_with(preset, _titled_scan({1: 3000, 2: 4000, 3: 5000}))
    assert r.status_code == 200, r.text
    assert _excluded_by_index(db.rows["tracks"]) == {1: False, 2: True, 3: False}
    assert len(r.json()["tracks"]) == 3
    assert _rip_started_count(hub) == 2


def test_rip_start_video_preset_keeping_nothing_is_still_422() -> None:
    preset = _selection_preset(TrackSelection.CUSTOM, filters={"title_indices": [99]})
    r, db, _hub = _rip_start_with(preset, _titled_scan({1: 3000, 2: 4000}))
    assert r.status_code == 422
    assert r.json()["detail"] == "track selection produced zero tracks"
    assert db.rows["tracks"] == []


def test_rip_start_cd_custom_selection_stores_only_the_selected_tracks() -> None:
    preset = _selection_preset(
        TrackSelection.CUSTOM,
        filters={"title_indices": [1, 3]},
        preset_id="rpr_builtin_music_standard",
        media_type=MediaType.MUSIC,
    )
    r, db, hub = _rip_start_with(preset, _titled_scan({1: 200, 2: 210, 3: 220}, "cd"), disc_type=DiscType.CD)
    assert r.status_code == 200, r.text
    assert _excluded_by_index(db.rows["tracks"]) == {1: False, 3: False}
    assert _rip_started_count(hub) == 2


def test_rip_start_checks_only_the_kept_tracks_for_a_tv_candidate(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[list[int]] = []

    def _record(_job: Any, tracks: Any) -> bool:
        seen.append(sorted(t.index for t in tracks))
        return False

    monkeypatch.setattr(ripper_router, "is_tv_candidate", _record)
    db = _ServerDefaultsSession()
    db.rows["drives"] = [_drive()]
    db.rows["jobs"] = [_job(status=JobStatus.IDENTIFIED, meta={"scan_result": _titled_scan({1: 600, 2: 300, 3: 7200})})]
    db.rows["tracks"] = []
    db.rows["rip_presets"] = [_selection_preset(TrackSelection.MAIN_FEATURE)]
    app = _make_app(db)
    app.state.episode_stage = _StageRunner()
    with TestClient(app) as client:
        r = client.post("/api/ripper/jobs/job_01JZXR7K3M5Q8N4VWA00000001/rip-start", headers=_OWNER_HEADERS)
    assert r.status_code == 200, r.text
    assert seen == [[3]]


# --- /resume (no-default-preset branch; happy path is in test_ripper_resume) --


def test_resume_no_default_preset_422() -> None:
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["jobs"] = [_job(status=JobStatus.RIPPING, disc_type=DiscType.UNKNOWN)]
    with TestClient(_make_app(db)) as client:
        r = client.post("/api/ripper/jobs/job_01JZXR7K3M5Q8N4VWA00000001/resume", headers=_OWNER_HEADERS)
    assert r.status_code == 422
    assert "no default rip preset" in r.json()["detail"]


# --- /tracks/{id} state machine ----------------------------------------------


def _track_app(db: FakeSession, track: Track, hub: _Hub | None = None) -> FastAPI:
    db.rows["tracks"] = [track]
    db.rows["jobs"] = [_job(status=JobStatus.RIPPING)]
    db.rows["drives"] = [_drive()]
    return _make_app(db, hub=hub)


def test_update_track_queued_to_in_progress() -> None:
    db = FakeSession()
    app = _track_app(db, _track("trk_1", status=TrackStatus.QUEUED))
    with TestClient(app) as client:
        r = client.patch("/api/ripper/tracks/trk_1", json={"status": "in_progress"}, headers=_OWNER_HEADERS)
    assert r.status_code == 200
    assert r.json()["status"] == "in_progress"


def test_update_track_bad_to_in_progress_409() -> None:
    db = FakeSession()
    app = _track_app(db, _track("trk_1", status=TrackStatus.DONE))
    with TestClient(app) as client:
        r = client.patch("/api/ripper/tracks/trk_1", json={"status": "in_progress"}, headers=_OWNER_HEADERS)
    assert r.status_code == 409
    assert "-> in_progress" in r.json()["detail"]


def test_update_track_done_emits_completed() -> None:
    db = FakeSession()
    hub = _Hub()
    app = _track_app(db, _track("trk_1", status=TrackStatus.IN_PROGRESS), hub=hub)
    body = {"status": "done", "output_path": "/m/a.mkv", "size_bytes": 99, "duration_seconds": 42}
    with TestClient(app) as client:
        r = client.patch("/api/ripper/tracks/trk_1", json=body, headers=_OWNER_HEADERS)
    assert r.status_code == 200
    assert r.json()["output_path"] == "/m/a.mkv"
    assert any(e["event_type"] == "track.completed" for e in hub.events)


def test_update_track_done_hands_the_track_to_early_staging(monkeypatch: pytest.MonkeyPatch) -> None:
    staged: list[str] = []

    async def stage(_db: Any, _hub: Any, track: Track) -> None:
        staged.append(track.id)

    monkeypatch.setattr(ripper_router, "stage_finished_track", stage)
    db = FakeSession()
    app = _track_app(db, _track("trk_1", status=TrackStatus.IN_PROGRESS), hub=_Hub())
    with TestClient(app) as client:
        client.patch("/api/ripper/tracks/trk_1", json={"status": "done"}, headers=_OWNER_HEADERS)
    assert staged == ["trk_1"]


def test_update_track_done_answers_with_the_committed_track_whatever_early_staging_does(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def stage(_db: Any, _hub: Any, track: Track) -> None:
        # A failed early stage rolls the request session back, which expires the track it holds.
        for name in ("output_path", "size_bytes", "status"):
            setattr(track, name, None)

    monkeypatch.setattr(ripper_router, "stage_finished_track", stage)
    db = FakeSession()
    app = _track_app(db, _track("trk_1", status=TrackStatus.IN_PROGRESS), hub=_Hub())
    body = {"status": "done", "output_path": "/m/a.mkv", "size_bytes": 99}
    with TestClient(app) as client:
        r = client.patch("/api/ripper/tracks/trk_1", json=body, headers=_OWNER_HEADERS)
    assert r.status_code == 200
    assert (r.json()["status"], r.json()["output_path"], r.json()["size_bytes"]) == ("done", "/m/a.mkv", 99)


def test_update_track_done_without_optional_fields() -> None:
    """status=done with no output_path/size/sha/duration — every `is not
    None` guard takes its false branch."""
    db = FakeSession()
    hub = _Hub()
    app = _track_app(db, _track("trk_1", status=TrackStatus.IN_PROGRESS), hub=hub)
    with TestClient(app) as client:
        r = client.patch("/api/ripper/tracks/trk_1", json={"status": "done"}, headers=_OWNER_HEADERS)
    assert r.status_code == 200
    assert r.json()["status"] == "done"
    assert r.json()["output_path"] is None


def test_update_track_failed_without_last_error() -> None:
    db = FakeSession()
    app = _track_app(db, _track("trk_1", status=TrackStatus.IN_PROGRESS))
    with TestClient(app) as client:
        r = client.patch("/api/ripper/tracks/trk_1", json={"status": "failed"}, headers=_OWNER_HEADERS)
    assert r.status_code == 200
    assert r.json()["status"] == "failed"


def test_update_track_queued_to_done_accepted_for_ripping_job() -> None:
    """A track the backend reset to queued (restart recovery) while its ripper
    kept ripping: the ripper's done report is accepted, not 409."""
    db = FakeSession()
    hub = _Hub()
    app = _track_app(db, _track("trk_1", status=TrackStatus.QUEUED), hub=hub)
    body = {"status": "done", "output_path": "/m/a.mkv", "size_bytes": 99}
    with TestClient(app) as client:
        r = client.patch("/api/ripper/tracks/trk_1", json=body, headers=_OWNER_HEADERS)
    assert r.status_code == 200
    assert r.json()["status"] == "done"
    assert r.json()["output_path"] == "/m/a.mkv"
    assert any(e["event_type"] == "track.completed" for e in hub.events)


def test_update_track_queued_to_done_409_when_job_not_ripping() -> None:
    db = FakeSession()
    app = _track_app(db, _track("trk_1", status=TrackStatus.QUEUED))
    db.rows["jobs"] = [_job(status=JobStatus.RIPPED)]
    with TestClient(app) as client:
        r = client.patch("/api/ripper/tracks/trk_1", json={"status": "done"}, headers=_OWNER_HEADERS)
    assert r.status_code == 409
    assert "queued -> done" in r.json()["detail"]


def test_update_track_done_to_done_409() -> None:
    db = FakeSession()
    app = _track_app(db, _track("trk_1", status=TrackStatus.DONE))
    with TestClient(app) as client:
        r = client.patch("/api/ripper/tracks/trk_1", json={"status": "done"}, headers=_OWNER_HEADERS)
    assert r.status_code == 409


def test_update_track_failed_emits_failed() -> None:
    db = FakeSession()
    hub = _Hub()
    app = _track_app(db, _track("trk_1", status=TrackStatus.IN_PROGRESS), hub=hub)
    with TestClient(app) as client:
        r = client.patch(
            "/api/ripper/tracks/trk_1",
            json={"status": "failed", "last_error": "boom"},
            headers=_OWNER_HEADERS,
        )
    assert r.status_code == 200
    assert any(e["event_type"] == "track.failed" for e in hub.events)


def test_update_track_done_logs_track_ripped_once(job_log: LineCapture) -> None:
    db = FakeSession()
    track = _track("trk_1", status=TrackStatus.IN_PROGRESS)
    app = _track_app(db, track)
    db.rows["tracks"] = [track, _track("trk_2", status=TrackStatus.QUEUED, index=2)]
    body = {"status": "done", "size_bytes": 43_100_000, "duration_seconds": 244}
    with TestClient(app) as client:
        client.patch("/api/ripper/tracks/trk_1", json=body, headers=_OWNER_HEADERS)
        again = client.patch("/api/ripper/tracks/trk_1", json=body, headers=_OWNER_HEADERS)
    assert again.status_code == 409
    (line,) = job_log.lines(event="track.ripped")
    assert line["job_id"] == "job_01JZXR7K3M5Q8N4VWA00000001"
    assert line["track_id"] == "trk_1"
    assert line["msg"] == "track 1/2 ripped (41.1 MB, 4:04)"
    assert set(line["fields"]) == {"track_index", "track_total", "title", "size_bytes", "duration_seconds"}


def test_update_track_failed_logs_a_warning(job_log: LineCapture) -> None:
    db = FakeSession()
    app = _track_app(db, _track("trk_1", status=TrackStatus.IN_PROGRESS))
    with TestClient(app) as client:
        client.patch(
            "/api/ripper/tracks/trk_1", json={"status": "failed", "last_error": "boom"}, headers=_OWNER_HEADERS
        )
    (line,) = job_log.lines(event="track.failed")
    assert line["level"] == "warning"
    assert line["msg"] == "track 1/1 failed: boom"


def test_update_track_survives_a_failing_milestone_log(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def _boom(*_a: Any) -> None:
        raise RuntimeError("label lookup broke")

    monkeypatch.setattr(ripper_router.job_events, "log_track_ripped", _boom)
    db = FakeSession()
    app = _track_app(db, _track("trk_1", status=TrackStatus.IN_PROGRESS))
    with caplog.at_level(logging.ERROR), TestClient(app) as client:
        r = client.patch("/api/ripper/tracks/trk_1", json={"status": "done"}, headers=_OWNER_HEADERS)
    assert r.status_code == 200
    assert r.json()["status"] == "done"
    assert any(rec.exc_info and "label lookup broke" in str(rec.exc_info[1]) for rec in caplog.records)


def test_update_track_in_progress_logs_no_track_event(job_log: LineCapture) -> None:
    db = FakeSession()
    app = _track_app(db, _track("trk_1", status=TrackStatus.QUEUED))
    with TestClient(app) as client:
        client.patch("/api/ripper/tracks/trk_1", json={"status": "in_progress"}, headers=_OWNER_HEADERS)
    assert job_log.lines(event="track.ripped") == []
    assert job_log.lines(event="track.failed") == []


def test_update_track_queued_to_failed_accepted_for_ripping_job() -> None:
    db = FakeSession()
    app = _track_app(db, _track("trk_1", status=TrackStatus.QUEUED))
    with TestClient(app) as client:
        r = client.patch("/api/ripper/tracks/trk_1", json={"status": "failed"}, headers=_OWNER_HEADERS)
    assert r.status_code == 200
    assert r.json()["status"] == "failed"


def test_update_track_done_to_failed_409() -> None:
    db = FakeSession()
    app = _track_app(db, _track("trk_1", status=TrackStatus.DONE))
    with TestClient(app) as client:
        r = client.patch("/api/ripper/tracks/trk_1", json={"status": "failed"}, headers=_OWNER_HEADERS)
    assert r.status_code == 409


def test_update_track_invalid_target_409() -> None:
    db = FakeSession()
    app = _track_app(db, _track("trk_1", status=TrackStatus.IN_PROGRESS))
    with TestClient(app) as client:
        r = client.patch("/api/ripper/tracks/trk_1", json={"status": "queued"}, headers=_OWNER_HEADERS)
    assert r.status_code == 409
    assert "not allowed via PATCH" in r.json()["detail"]


# --- /rip-complete -----------------------------------------------------------


def _rip_complete(db: FakeSession, hub: _Hub, monkeypatch: pytest.MonkeyPatch) -> Any:
    """POST rip-complete with the auto-apply half of after_rip noop'd.

    rip-complete now runs `after_rip` (drain parked applications, then
    auto-apply). The drain stays REAL — the parked-application tests below
    depend on it — while auto-apply is patched out at its own module so
    these tests need no drive-default/config seeding.
    """
    from arm_backend import session_drain as session_drain_mod

    async def _noop(*_a: Any, **_k: Any) -> None:
        return None

    monkeypatch.setattr(session_drain_mod, "maybe_auto_apply_session", _noop)
    app = _make_app(db, hub=hub)
    with TestClient(app) as client:
        return client.post(
            "/api/ripper/jobs/job_01JZXR7K3M5Q8N4VWA00000001/rip-complete", json={}, headers=_OWNER_HEADERS
        )


def test_rip_complete_not_ripping_409(monkeypatch: pytest.MonkeyPatch) -> None:
    db = FakeSession()
    db.rows["jobs"] = [_job(status=JobStatus.IDENTIFIED)]
    db.rows["drives"] = [_drive()]
    r = _rip_complete(db, _Hub(), monkeypatch)
    assert r.status_code == 409
    assert "not in ripping state" in r.json()["detail"]


def test_rip_complete_all_done_ripped(monkeypatch: pytest.MonkeyPatch) -> None:
    db = FakeSession()
    db.rows["jobs"] = [_job(status=JobStatus.RIPPING)]
    db.rows["drives"] = [_drive()]
    db.rows["tracks"] = [_track("t1", status=TrackStatus.DONE)]
    hub = _Hub()
    r = _rip_complete(db, hub, monkeypatch)
    assert r.status_code == 200
    assert r.json()["status"] == "ripped"
    assert any(e["event_type"] == "rip.completed" for e in hub.events)


def test_rip_complete_logs_rip_completed_with_elapsed(monkeypatch: pytest.MonkeyPatch, job_log: LineCapture) -> None:
    db = FakeSession()
    job = _job(status=JobStatus.RIPPING)
    job.started_at = datetime.now(timezone.utc) - timedelta(seconds=402)
    db.rows["jobs"] = [job]
    db.rows["drives"] = [_drive()]
    db.rows["tracks"] = [_track("t1", status=TrackStatus.DONE), _track("t2", status=TrackStatus.FAILED, index=2)]
    r = _rip_complete(db, _Hub(), monkeypatch)
    assert r.status_code == 200
    (line,) = job_log.lines(event="rip.completed")
    assert line["job_id"] == job.id
    assert line["msg"].startswith("rip complete: 1/2 tracks in 6m")
    assert line["fields"]["status"] == "ripped_partial"
    assert line["fields"]["failed"] == 1


def test_rip_complete_without_started_at_logs_no_elapsed(monkeypatch: pytest.MonkeyPatch, job_log: LineCapture) -> None:
    db = FakeSession()
    db.rows["jobs"] = [_job(status=JobStatus.RIPPING)]
    db.rows["drives"] = [_drive()]
    db.rows["tracks"] = [_track("t1", status=TrackStatus.DONE)]
    _rip_complete(db, _Hub(), monkeypatch)
    (line,) = job_log.lines(event="rip.completed")
    assert line["msg"] == "rip complete: 1/1 tracks"
    assert line["fields"]["elapsed_seconds"] is None


def test_rip_complete_partial(monkeypatch: pytest.MonkeyPatch) -> None:
    db = FakeSession()
    db.rows["jobs"] = [_job(status=JobStatus.RIPPING)]
    db.rows["drives"] = [_drive()]
    db.rows["tracks"] = [
        _track("t1", status=TrackStatus.DONE, index=1),
        _track("t2", status=TrackStatus.FAILED, index=2),
    ]
    hub = _Hub()
    r = _rip_complete(db, hub, monkeypatch)
    assert r.status_code == 200
    assert r.json()["status"] == "ripped_partial"
    assert any(e["event_type"] == "rip.partial" for e in hub.events)


def test_rip_complete_no_done_failed(monkeypatch: pytest.MonkeyPatch) -> None:
    db = FakeSession()
    db.rows["jobs"] = [_job(status=JobStatus.RIPPING)]
    db.rows["drives"] = [_drive()]
    db.rows["tracks"] = [_track("t1", status=TrackStatus.FAILED)]
    hub = _Hub()
    r = _rip_complete(db, hub, monkeypatch)
    assert r.status_code == 200
    assert r.json()["status"] == "failed"
    assert any(e["event_type"] == "rip.failed" for e in hub.events)


def test_rip_complete_zero_tracks_failed(monkeypatch: pytest.MonkeyPatch) -> None:
    db = FakeSession()
    db.rows["jobs"] = [_job(status=JobStatus.RIPPING)]
    db.rows["drives"] = [_drive()]
    db.rows["tracks"] = []
    r = _rip_complete(db, _Hub(), monkeypatch)
    assert r.status_code == 200
    assert r.json()["status"] == "failed"


def test_rip_complete_ignores_an_excluded_track_in_the_outcome_and_totals(monkeypatch: pytest.MonkeyPatch) -> None:
    db = FakeSession()
    db.rows["jobs"] = [_job(status=JobStatus.RIPPING)]
    db.rows["drives"] = [_drive()]
    dropped = _track("t1", status=TrackStatus.FAILED, index=1)
    dropped.excluded = True
    db.rows["tracks"] = [dropped, _track("t3", status=TrackStatus.DONE, index=3)]
    hub = _Hub()
    r = _rip_complete(db, hub, monkeypatch)
    assert r.status_code == 200
    assert r.json()["status"] == "ripped"
    payload = next(e["payload"] for e in hub.events if e["event_type"] == "rip.completed")
    assert (payload["tracks_done"], payload["tracks_failed"], payload["tracks_total"]) == (1, 0, 1)


# --- helpers -----------------------------------------------------------------


class _patch_rip_selection:
    """Context manager swapping ripper_router.select_rip_tracks for a fixed list."""

    def __init__(self, tracks: list[Track]) -> None:
        self._tracks = tracks
        self._orig: Any = None

    def __enter__(self) -> None:
        self._orig = ripper_router.select_rip_tracks
        ripper_router.select_rip_tracks = lambda *_a, **_k: self._tracks  # type: ignore[assignment]

    def __exit__(self, *_exc: Any) -> None:
        ripper_router.select_rip_tracks = self._orig  # type: ignore[assignment]


# --- dedupe / reuse (identify wires find_reusable_job_for_disc) ------


def test_identify_reuses_pre_rip_job_no_duplicate() -> None:
    """A re-scanned disc whose fingerprint matches an existing AWAITING_USER_ID job
    must reuse that job (same id), preserve its title, and add neither a duplicate
    Job row nor a duplicate DiscFingerprint row (the algo already exists)."""
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config(block_on_miss=True, hold_for_review=False)]
    existing = _job("job_exist", status=JobStatus.AWAITING_USER_ID, disc_type="dvd")
    existing.title = "Operator Title"  # a resolved identity to protect
    db.rows["jobs"] = [existing]
    db.rows["disc_fingerprints"] = [DiscFingerprint(job_id="job_exist", algo="crc64", value="abc")]

    dispatcher = _Dispatcher(result=None)  # must NOT be consulted on reuse-of-identified
    hub = _Hub()
    app = _make_app(db, dispatcher=dispatcher, hub=hub)
    scan = _scan_dict("dvd")
    scan["fingerprints"] = [{"algo": "crc64", "value": "abc"}]

    with TestClient(app) as client:
        resp = client.post(
            "/api/ripper/identify",
            json={"drive_id": "drv_x", "scan_result": scan},
            headers=_SERVICE_AUTH,
        )

    assert resp.status_code == 200
    assert resp.json()["id"] == "job_exist"  # reused, not new
    assert resp.json()["title"] == "Operator Title"  # identity preserved
    new_jobs = [r for r in db.added if type(r).__name__ == "Job"]
    assert new_jobs == []  # no duplicate Job
    new_fps = [r for r in db.added if type(r).__name__ == "DiscFingerprint"]
    assert new_fps == []  # no duplicate fingerprint rows


def _identify_with_fingerprint(db: FakeSession, hub: _Hub, value: str) -> Any:
    scan = _scan_dict("dvd")
    scan["fingerprints"] = [{"algo": "crc64", "value": value}]
    with TestClient(_make_app(db, dispatcher=_Dispatcher(result=None), hub=hub)) as client:
        return client.post(
            "/api/ripper/identify", json={"drive_id": "drv_x", "scan_result": scan}, headers=_SERVICE_AUTH
        )


def test_identify_of_a_different_disc_abandons_the_drives_waiting_jobs(job_log: LineCapture) -> None:
    """A drive holds one disc: a new disc identified on it means the drive's
    jobs still waiting to rip lost theirs. They are abandoned (no ripper
    command; the ripper is the caller) with a job-log line saying why. A
    ripping job, and waiting jobs on other drives, are left alone."""
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config(block_on_miss=True, hold_for_review=False)]
    held = _job("job_01JZXR7K3M5Q8N4VWA0000HD01", status=JobStatus.AWAITING_REVIEW, disc_type="dvd")
    ripping = _job("job_ripping", status=JobStatus.RIPPING, disc_type="dvd")
    elsewhere = _job("job_elsewhere", status=JobStatus.AWAITING_USER_ID, disc_type="dvd")
    elsewhere.drive_id = "drv_y"
    db.rows["jobs"] = [held, ripping, elsewhere]
    db.rows["disc_fingerprints"] = [DiscFingerprint(job_id="job_01JZXR7K3M5Q8N4VWA0000HD01", algo="crc64", value="abc")]
    hub = _Hub()

    resp = _identify_with_fingerprint(db, hub, "xyz")

    assert resp.status_code == 200
    assert resp.json()["id"] not in {"job_01JZXR7K3M5Q8N4VWA0000HD01", "job_ripping", "job_elsewhere"}
    assert held.status is JobStatus.ABANDONED
    assert ripping.status is JobStatus.RIPPING
    assert elsewhere.status is JobStatus.AWAITING_USER_ID
    abandoned = [e for e in hub.events if e["event_type"] in {"rip.abandoned", "job.abandoned"}]
    assert [(e["event_type"], e["payload"]["job_id"]) for e in abandoned] == [
        ("rip.abandoned", "job_01JZXR7K3M5Q8N4VWA0000HD01")
    ]
    (line,) = job_log.lines(event="job.disc_replaced")
    assert line["msg"] == "a different disc went into the drive; job abandoned"
    assert line["job_id"] == "job_01JZXR7K3M5Q8N4VWA0000HD01"


def test_a_failed_identify_logs_no_disc_replaced_line(job_log: LineCapture) -> None:
    """The abandon of a replaced disc's job is part of identify's transaction: when identify fails before it
    commits, the abandon rolls back, so no job-log line may say the job was abandoned."""
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config(block_on_miss=True, hold_for_review=False)]
    db.rows["jobs"] = [_job("job_01JZXR7K3M5Q8N4VWA0000HD01", status=JobStatus.AWAITING_REVIEW, disc_type="dvd")]
    db.rows["disc_fingerprints"] = [DiscFingerprint(job_id="job_01JZXR7K3M5Q8N4VWA0000HD01", algo="crc64", value="abc")]
    db.commit_raises = RuntimeError("database went away")

    with pytest.raises(RuntimeError, match="database went away"):
        _identify_with_fingerprint(db, _Hub(), "xyz")

    assert job_log.lines(event="job.disc_replaced") == []


def test_identify_of_the_same_disc_keeps_its_hold() -> None:
    """The same disc seen again (a re-seat or a spin-up) lands in its waiting
    job unchanged: still held, per-job pause and countdown anchor kept."""
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config(block_on_miss=True, hold_for_review=True, ripping_paused=True)]
    held = _job("job_01JZXR7K3M5Q8N4VWA0000HD01", status=JobStatus.AWAITING_REVIEW, disc_type="dvd")
    anchor = datetime(2026, 11, 1, tzinfo=timezone.utc)
    held.manual_pause = True
    held.wait_start_time = anchor
    db.rows["jobs"] = [held]
    db.rows["disc_fingerprints"] = [DiscFingerprint(job_id="job_01JZXR7K3M5Q8N4VWA0000HD01", algo="crc64", value="abc")]
    hub = _Hub()

    resp = _identify_with_fingerprint(db, hub, "abc")

    assert resp.status_code == 200
    assert resp.json()["id"] == "job_01JZXR7K3M5Q8N4VWA0000HD01"
    assert held.status is JobStatus.AWAITING_REVIEW
    assert held.manual_pause is True
    assert held.wait_start_time == anchor
    assert not [e for e in hub.events if e["event_type"] in {"rip.abandoned", "job.abandoned"}]


def _held_dvd_with_crc64() -> Job:
    """A paused DVD held for review: crc64 and scan stored by its identify, an operator-edited title, a countdown anchor."""
    held = _job(
        "job_01JZXR7K3M5Q8N4VWA0000HD01", status=JobStatus.AWAITING_REVIEW, meta={"scan_result": _scan_dict("dvd")}
    )
    held.title = "Operator Title"
    held.manual_pause = True
    held.wait_start_time = datetime(2026, 11, 1, tzinfo=timezone.utc)
    return held


def _identify_without_fingerprints(db: FakeSession, hub: _Hub, scan: dict[str, Any]) -> Any:
    with TestClient(_make_app(db, dispatcher=_Dispatcher(result=None), hub=hub)) as client:
        return client.post(
            "/api/ripper/identify",
            json={"drive_id": "drv_x", "scan_result": {**scan, "fingerprints": []}},
            headers=_SERVICE_AUTH,
        )


def test_identify_of_the_same_disc_without_fingerprints_keeps_its_hold(job_log: LineCapture) -> None:
    """A probe that missed (slow spin-up, ripper restart) sends no fingerprints;
    the held disc's stored scan still matches, so its job, pause, identity and
    countdown anchor are kept and nothing is abandoned."""
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config(block_on_miss=True, hold_for_review=True)]
    held = _held_dvd_with_crc64()
    db.rows["jobs"] = [held]
    db.rows["disc_fingerprints"] = [DiscFingerprint(job_id="job_01JZXR7K3M5Q8N4VWA0000HD01", algo="crc64", value="abc")]
    hub = _Hub()

    resp = _identify_without_fingerprints(db, hub, _scan_dict("dvd"))

    assert resp.status_code == 200
    assert resp.json()["id"] == "job_01JZXR7K3M5Q8N4VWA0000HD01"
    assert held.status is JobStatus.AWAITING_REVIEW
    assert held.manual_pause is True
    assert held.title == "Operator Title"
    assert held.wait_start_time == datetime(2026, 11, 1, tzinfo=timezone.utc)
    assert [r for r in db.added if type(r).__name__ == "Job"] == []
    assert not [e for e in hub.events if e["event_type"] in {"rip.abandoned", "job.abandoned"}]
    assert job_log.lines(event="job.disc_replaced") == []


@pytest.mark.parametrize(
    "change",
    [{"volume_label": "OTHER_DISC"}, {"titles": [{"index": 1, "duration_seconds": 3000}]}],
    ids=["label", "titles"],
)
def test_identify_of_a_different_disc_without_fingerprints_abandons_the_held_job(
    change: dict[str, Any], job_log: LineCapture
) -> None:
    """With no fingerprints to go on, a different label or title list is a different disc."""
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config(block_on_miss=True, hold_for_review=True)]
    held = _held_dvd_with_crc64()
    db.rows["jobs"] = [held]
    db.rows["disc_fingerprints"] = [DiscFingerprint(job_id="job_01JZXR7K3M5Q8N4VWA0000HD01", algo="crc64", value="abc")]

    resp = _identify_without_fingerprints(db, _Hub(), {**_scan_dict("dvd"), **change})

    assert resp.status_code == 200
    assert resp.json()["id"] != "job_01JZXR7K3M5Q8N4VWA0000HD01"
    assert held.status is JobStatus.ABANDONED
    (line,) = job_log.lines(event="job.disc_replaced")
    assert line["job_id"] == "job_01JZXR7K3M5Q8N4VWA0000HD01"


def test_identify_on_a_virtual_drive_reuses_its_parked_job_without_fingerprints() -> None:
    """A ripper started again for a rip parked at a review gate re-identifies
    the ISO; ISO scans carry no fingerprints, so the parked job is matched by
    the virtual drive itself instead of a second job appearing on it."""
    db = FakeSession()
    drive = _drive()
    drive.kind = DriveKind.VIRTUAL
    db.rows["drives"] = [drive]
    db.rows["config"] = [_config(block_on_miss=True, hold_for_review=False)]
    existing = _job("job_01JZXR7K3M5Q8N4VWA0000PK01", status=JobStatus.AWAITING_REVIEW, disc_type="dvd")
    existing.title = "Kolchak: The Night Stalker"
    db.rows["jobs"] = [existing]
    dispatcher = _Dispatcher(result=None)
    app = _make_app(db, dispatcher=dispatcher, hub=_Hub())
    scan = _scan_dict("dvd")
    scan["fingerprints"] = []

    with TestClient(app) as client:
        resp = client.post(
            "/api/ripper/identify", json={"drive_id": "drv_x", "scan_result": scan}, headers=_SERVICE_AUTH
        )

    assert resp.status_code == 200
    assert resp.json()["id"] == "job_01JZXR7K3M5Q8N4VWA0000PK01"
    assert [r for r in db.added if type(r).__name__ == "Job"] == []


_CD_DISC_ID = "Wn8eRBtfLDfM0qjYPdxrz.Zjs_U-"


def _cd_job(job_id: str, *, status: JobStatus, drive_id: str = "drv_x") -> Job:
    """A CD job whose stored scan carries `_CD_DISC_ID`, as identify leaves it."""
    job = _job(
        job_id,
        status=status,
        disc_type=DiscType.CD,
        meta={"scan_result": {**_scan_dict("cd"), "musicbrainz_disc_id": _CD_DISC_ID}},
    )
    job.drive_id = drive_id
    return job


def _identify_cd(db: FakeSession, hub: _Hub, disc_id: str) -> Any:
    """Identify an audio CD on drv_x: like every CD scan, no fingerprints, only a disc id and TOC."""
    scan = {**_scan_dict("cd"), "musicbrainz_disc_id": disc_id, "cd_toc": "1 2 30000 150 15000"}
    with TestClient(_make_app(db, dispatcher=_Dispatcher(result=None), hub=hub)) as client:
        return client.post(
            "/api/ripper/identify", json={"drive_id": "drv_x", "scan_result": scan}, headers=_SERVICE_AUTH
        )


@pytest.mark.parametrize("status", [JobStatus.AWAITING_REVIEW, JobStatus.AWAITING_USER_ID])
def test_identify_of_the_same_cd_keeps_its_hold(status: JobStatus, job_log: LineCapture) -> None:
    """A CD scan has no fingerprints; the held CD seen again (a re-seat or a long
    spin-up) is matched by its MusicBrainz disc id and lands in its waiting job
    unchanged: still held, per-job pause and countdown anchor kept, nothing abandoned."""
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config(block_on_miss=True, hold_for_review=True, ripping_paused=True)]
    held = _cd_job("job_01JZXR7K3M5Q8N4VWA0000HD01", status=status)
    anchor = datetime(2026, 11, 1, tzinfo=timezone.utc)
    held.manual_pause = True
    held.wait_start_time = anchor
    db.rows["jobs"] = [held]
    hub = _Hub()

    resp = _identify_cd(db, hub, _CD_DISC_ID)

    assert resp.status_code == 200
    assert resp.json()["id"] == "job_01JZXR7K3M5Q8N4VWA0000HD01"
    assert held.status is status
    assert held.manual_pause is True
    assert held.wait_start_time == anchor
    assert [r for r in db.added if type(r).__name__ == "Job"] == []
    assert not [e for e in hub.events if e["event_type"] in {"rip.abandoned", "job.abandoned"}]
    assert job_log.lines(event="job.disc_replaced") == []


def test_identify_of_a_different_cd_abandons_the_held_one(job_log: LineCapture) -> None:
    """A CD with another disc id is another disc: a new job, and the held CD's job is abandoned."""
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config(block_on_miss=True, hold_for_review=True)]
    held = _cd_job("job_01JZXR7K3M5Q8N4VWA0000HD01", status=JobStatus.AWAITING_REVIEW)
    db.rows["jobs"] = [held]
    hub = _Hub()

    resp = _identify_cd(db, hub, "a-different-disc-id")

    assert resp.status_code == 200
    assert resp.json()["id"] != "job_01JZXR7K3M5Q8N4VWA0000HD01"
    assert held.status is JobStatus.ABANDONED
    (line,) = job_log.lines(event="job.disc_replaced")
    assert line["job_id"] == "job_01JZXR7K3M5Q8N4VWA0000HD01"


def test_identify_does_not_reuse_a_held_cd_on_another_drive() -> None:
    """The disc id match is per drive: the same CD held on drv_y does not take drv_x's scan."""
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config(block_on_miss=True, hold_for_review=True)]
    elsewhere = _cd_job("job_elsewhere", status=JobStatus.AWAITING_REVIEW, drive_id="drv_y")
    db.rows["jobs"] = [elsewhere]

    resp = _identify_cd(db, _Hub(), _CD_DISC_ID)

    assert resp.status_code == 200
    assert resp.json()["id"] != "job_elsewhere"
    assert elsewhere.status is JobStatus.AWAITING_REVIEW


def test_a_failed_scan_on_a_virtual_drive_leaves_its_parked_job_alone() -> None:
    """A ripper restarted for a parked rip whose scan fails carries no fingerprints: it gets a failed job of its
    own, and the parked job, with the operator's edits, stays where it was."""
    db = FakeSession()
    drive = _drive()
    drive.kind = DriveKind.VIRTUAL
    db.rows["drives"] = [drive]
    db.rows["config"] = [_config()]
    existing = _job("job_01JZXR7K3M5Q8N4VWA0000PK01", status=JobStatus.AWAITING_REVIEW, disc_type="bluray")
    existing.title = "Kolchak: The Night Stalker"
    db.rows["jobs"] = [existing]
    app = _make_app(db, dispatcher=_Dispatcher(result=None), hub=_Hub())

    with TestClient(app) as client:
        resp = client.post("/api/ripper/identify", json=_failed_scan_body(), headers=_SERVICE_AUTH)

    assert resp.status_code == 200, resp.text
    assert resp.json()["id"] != "job_01JZXR7K3M5Q8N4VWA0000PK01"
    assert resp.json()["status"] == "failed"
    assert existing.status is JobStatus.AWAITING_REVIEW
    assert existing.title == "Kolchak: The Night Stalker"


def test_identify_terminal_match_mints_fresh() -> None:
    """A fingerprint matching only a terminal (RIPPED) job must mint a brand-new
    Job — terminal jobs are excluded from the reuse candidates."""
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config(block_on_miss=True, hold_for_review=False)]
    db.rows["jobs"] = [_job("job_done", status=JobStatus.RIPPED, disc_type="dvd")]
    db.rows["disc_fingerprints"] = [DiscFingerprint(job_id="job_done", algo="crc64", value="abc")]
    dispatcher = _Dispatcher(result=None)
    app = _make_app(db, dispatcher=dispatcher, hub=_Hub())
    scan = _scan_dict("dvd")
    scan["fingerprints"] = [{"algo": "crc64", "value": "abc"}]

    with TestClient(app) as client:
        resp = client.post(
            "/api/ripper/identify",
            json={"drive_id": "drv_x", "scan_result": scan},
            headers=_SERVICE_AUTH,
        )

    assert resp.status_code == 200
    assert resp.json()["id"] != "job_done"
    assert [r for r in db.added if type(r).__name__ == "Job"]  # a fresh Job was persisted


# --- /current-job (heartbeat re-probe: any non-terminal status) ---------------


def test_current_job_returns_non_terminal() -> None:
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["jobs"] = [_job("job_01JZXR7K3M5Q8N4VWA0000C01", status=JobStatus.IDENTIFIED, disc_type=DiscType.DVD)]
    with TestClient(_make_app(db)) as client:
        r = client.get("/api/ripper/drives/drv_x/current-job", headers=_SERVICE_AUTH)
    assert r.status_code == 200
    assert r.json()["id"] == "job_01JZXR7K3M5Q8N4VWA0000C01"


def test_current_job_404_when_only_terminal() -> None:
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["jobs"] = [_job("job_done", status=JobStatus.RIPPED, disc_type=DiscType.DVD)]
    with TestClient(_make_app(db)) as client:
        r = client.get("/api/ripper/drives/drv_x/current-job", headers=_SERVICE_AUTH)
    assert r.status_code == 404


def test_current_job_404_unknown_drive() -> None:
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    with TestClient(_make_app(db)) as client:
        r = client.get("/api/ripper/drives/drv_UNKNOWN/current-job", headers=_SERVICE_AUTH)
    assert r.status_code == 404
    assert "unknown drive_id" in r.json()["detail"]


def test_sdf_status_persists_state() -> None:
    db = FakeSession()
    db.rows["config"] = [_config()]
    with TestClient(_make_app(db)) as client:
        r = client.post("/api/ripper/sdf-status", headers=_SERVICE_AUTH, json={"state": "updated"})
    assert r.status_code == 204
    cfg = db.rows["config"][0]
    assert cfg.makemkv_sdf_state == "updated"
    assert cfg.makemkv_sdf_checked_at is not None


def test_sdf_status_404_when_no_config() -> None:
    db = FakeSession()
    db.rows["config"] = []
    with TestClient(_make_app(db)) as client:
        r = client.post("/api/ripper/sdf-status", headers=_SERVICE_AUTH, json={"state": "updated"})
    assert r.status_code == 404


def test_get_config_reflects_makemkv_sdf_enabled() -> None:
    db = FakeSession()
    db.rows["config"] = [_config(makemkv_sdf_enabled=False)]
    with TestClient(_make_app(db)) as client:
        r = client.get("/api/ripper/config", headers=_SERVICE_AUTH)
    assert r.status_code == 200
    assert r.json()["makemkv_sdf_enabled"] is False


# --- rip-complete drains applications parked before the rip -----------------


def _seed_parked_session(db: FakeSession, *, session_exists: bool = True) -> None:
    """A session applied before rip-start: parked as waiting_identify with no
    tasks because no Track rows existed at apply time."""
    db.rows["rip_presets"] = [_movie_preset("rpr_x")]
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
    db.rows["sessions"] = (
        [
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
        if session_exists
        else []
    )
    db.rows["session_applications"] = [
        SessionApplication(
            id="sap_parked",
            session_id="ses_x",
            job_id="job_01JZXR7K3M5Q8N4VWA00000001",
            status=SessionApplicationStatus.WAITING_IDENTIFY,
            overwrite=False,
        )
    ]
    db.rows["transcode_tasks"] = []


def test_rip_complete_fans_out_parked_application(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from arm_backend import config as bcfg

    bcfg.settings.MEDIA_ROOT = str(tmp_path)
    db = FakeSession()
    db.rows["jobs"] = [_job(status=JobStatus.RIPPING)]
    db.rows["drives"] = [_drive()]
    db.rows["tracks"] = [_track("t1", status=TrackStatus.DONE)]
    _seed_parked_session(db)
    hub = _Hub()
    r = _rip_complete(db, hub, monkeypatch)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "ripped"

    app_row = db.rows["session_applications"][0]
    assert app_row.status == SessionApplicationStatus.QUEUED
    tasks = db.rows["transcode_tasks"]
    assert len(tasks) == 1
    assert tasks[0].session_application_id == "sap_parked"
    assert tasks[0].source_track_id == "t1"
    queued = [e for e in hub.events if e["event_type"] == "session.queued"]
    assert len(queued) == 1
    assert queued[0]["payload"]["session_application_id"] == "sap_parked"


def test_rip_complete_parked_application_with_missing_session_does_not_break(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from arm_backend import config as bcfg

    bcfg.settings.MEDIA_ROOT = str(tmp_path)
    db = FakeSession()
    db.rows["jobs"] = [_job(status=JobStatus.RIPPING)]
    db.rows["drives"] = [_drive()]
    db.rows["tracks"] = [_track("t1", status=TrackStatus.DONE)]
    _seed_parked_session(db, session_exists=False)
    r = _rip_complete(db, _Hub(), monkeypatch)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "ripped"
    assert db.rows["session_applications"][0].status == SessionApplicationStatus.WAITING_IDENTIFY
    assert db.rows["transcode_tasks"] == []


def test_rip_complete_failed_rip_cancels_parked_application(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Nothing was ripped, so no drain will ever fill the parked
    application; it is cancelled and no tasks are created."""
    from arm_backend import config as bcfg

    bcfg.settings.MEDIA_ROOT = str(tmp_path)
    db = FakeSession()
    db.rows["jobs"] = [_job(status=JobStatus.RIPPING)]
    db.rows["drives"] = [_drive()]
    db.rows["tracks"] = [_track("t1", status=TrackStatus.FAILED)]
    _seed_parked_session(db)
    r = _rip_complete(db, _Hub(), monkeypatch)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "failed"
    assert db.rows["session_applications"][0].status == SessionApplicationStatus.CANCELLED
    assert db.rows["transcode_tasks"] == []


def test_rip_complete_survives_parked_drain_failure(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """The drain hook must never break the ripper's rip-complete call."""
    from arm_backend import config as bcfg
    from arm_backend import session_drain as session_drain_mod

    bcfg.settings.MEDIA_ROOT = str(tmp_path)

    async def _boom(*_a: Any, **_k: Any) -> None:
        raise RuntimeError("db exploded")

    monkeypatch.setattr(session_drain_mod, "fan_out_waiting_identify_applications", _boom)
    db = FakeSession()
    db.rows["jobs"] = [_job(status=JobStatus.RIPPING)]
    db.rows["drives"] = [_drive()]
    db.rows["tracks"] = [_track("t1", status=TrackStatus.DONE)]
    _seed_parked_session(db)
    r = _rip_complete(db, _Hub(), monkeypatch)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "ripped"
    assert db.rows["session_applications"][0].status == SessionApplicationStatus.WAITING_IDENTIFY


# --- rip-start honours the routed session's rip preset ----------------


def _session_row(session_id: str = "ses_r", rip_preset_id: str = "rpr_session") -> Session:
    return Session(
        id=session_id,
        name="Routed",
        media_type=MediaType.MOVIE,
        is_builtin=False,
        rip_preset_id=rip_preset_id,
        transcode_preset_id=None,
        output_path_template="{title} ({year})/{title}.mkv",
    )


def test_rip_start_uses_pending_session_rip_preset() -> None:
    """A rip started with an explicit session choice rips that session's
    track shape, not the disc-type default."""
    db = FakeSession()
    db.rows["config"] = [_config()]
    db.rows["drives"] = [_drive()]
    routed_job = _job(status=JobStatus.IDENTIFIED, meta={"scan_result": _scan_dict()})
    routed_job.pending_session_id = "ses_r"
    db.rows["jobs"] = [routed_job]
    db.rows["tracks"] = []
    db.rows["sessions"] = [_session_row()]
    db.rows["rip_presets"] = [_movie_preset(), _movie_preset("rpr_session")]
    new = [_track("trk_new", status=TrackStatus.QUEUED)]
    with TestClient(_make_app(db)) as client, _patch_rip_selection(new):
        r = client.post("/api/ripper/jobs/job_01JZXR7K3M5Q8N4VWA00000001/rip-start", headers=_OWNER_HEADERS)
    assert r.status_code == 200, r.text
    assert r.json()["rip_preset_id"] == "rpr_session"


def test_rip_start_resolves_routed_session_exactly_once() -> None:
    """Rip-start must resolve the routed session ONE
    time per request (preset choice + min-length override both derive from
    that single resolution), not once per consumer. Before the fix,
    resolve_rip_preset_id_for_job, resolve_rip_preset_for_job, and
    resolve_min_length_override each independently called
    resolve_routed_session_id (and re-queried the Session row) -- up to
    three redundant resolutions for a single rip-start on the no-existing-
    tracks path."""
    db = FakeSession()
    db.rows["config"] = [_config()]
    db.rows["drives"] = [_drive()]
    routed_job = _job(status=JobStatus.IDENTIFIED, meta={"scan_result": _scan_dict()})
    routed_job.pending_session_id = "ses_r"
    db.rows["jobs"] = [routed_job]
    db.rows["tracks"] = []
    db.rows["sessions"] = [_session_row()]
    db.rows["rip_presets"] = [_movie_preset(), _movie_preset("rpr_session")]
    new = [_track("trk_new", status=TrackStatus.QUEUED)]

    calls: list[str] = []
    orig = rip_preset_resolution.resolve_routed_session_id

    async def _counting(db_arg: Any, job_arg: Any) -> Any:
        calls.append(job_arg.id)
        return await orig(db_arg, job_arg)

    rip_preset_resolution.resolve_routed_session_id = _counting  # type: ignore[assignment]
    try:
        with TestClient(_make_app(db)) as client, _patch_rip_selection(new):
            r = client.post("/api/ripper/jobs/job_01JZXR7K3M5Q8N4VWA00000001/rip-start", headers=_OWNER_HEADERS)
    finally:
        rip_preset_resolution.resolve_routed_session_id = orig  # type: ignore[assignment]

    assert r.status_code == 200, r.text
    assert r.json()["rip_preset_id"] == "rpr_session"
    assert len(calls) == 1  # exactly one resolution for the whole request


def test_rip_start_uses_drive_default_session_preset_without_auto_flag() -> None:
    """Routing ignores auto_transcode_on_idle: the drive default shapes the
    rip even when unattended transcoding is off."""
    db = FakeSession()
    db.rows["config"] = [_config()]  # auto_transcode_on_idle=False
    drive = _drive()
    drive.default_session_id = "ses_r"
    db.rows["drives"] = [drive]
    db.rows["jobs"] = [_job(status=JobStatus.IDENTIFIED, meta={"scan_result": _scan_dict()})]
    db.rows["tracks"] = []
    db.rows["sessions"] = [_session_row()]
    db.rows["rip_presets"] = [_movie_preset(), _movie_preset("rpr_session")]
    new = [_track("trk_new", status=TrackStatus.QUEUED)]
    with TestClient(_make_app(db)) as client, _patch_rip_selection(new):
        r = client.post("/api/ripper/jobs/job_01JZXR7K3M5Q8N4VWA00000001/rip-start", headers=_OWNER_HEADERS)
    assert r.status_code == 200, r.text
    assert r.json()["rip_preset_id"] == "rpr_session"


def test_rip_start_falls_back_when_routed_session_row_missing() -> None:
    """A pending id whose Session row is gone (deleted between trigger and
    rip) must not fail the rip: fall back to the disc-type default."""
    db = FakeSession()
    db.rows["config"] = [_config()]
    db.rows["drives"] = [_drive()]
    routed_job = _job(status=JobStatus.IDENTIFIED, meta={"scan_result": _scan_dict()})
    routed_job.pending_session_id = "ses_ghost"
    db.rows["jobs"] = [routed_job]
    db.rows["tracks"] = []
    db.rows["sessions"] = []
    db.rows["rip_presets"] = [_movie_preset()]
    new = [_track("trk_new", status=TrackStatus.QUEUED)]
    with TestClient(_make_app(db)) as client, _patch_rip_selection(new):
        r = client.post("/api/ripper/jobs/job_01JZXR7K3M5Q8N4VWA00000001/rip-start", headers=_OWNER_HEADERS)
    assert r.status_code == 200, r.text
    assert r.json()["rip_preset_id"] == "rpr_builtin_movie_archive"


def test_rip_start_routed_session_preset_not_seeded_500() -> None:
    """A session that references a missing rip preset is the same deployment
    bug as the built-in map pointing at an unseeded row: 500, retryable —
    mirrors apply_session_internal's handling."""
    db = FakeSession()
    db.rows["config"] = [_config()]
    db.rows["drives"] = [_drive()]
    routed_job = _job(status=JobStatus.IDENTIFIED, meta={"scan_result": _scan_dict()})
    routed_job.pending_session_id = "ses_r"
    db.rows["jobs"] = [routed_job]
    db.rows["tracks"] = []
    db.rows["sessions"] = [_session_row(rip_preset_id="rpr_ghost")]
    db.rows["rip_presets"] = [_movie_preset()]
    with TestClient(_make_app(db)) as client:
        r = client.post("/api/ripper/jobs/job_01JZXR7K3M5Q8N4VWA00000001/rip-start", headers=_OWNER_HEADERS)
    assert r.status_code == 500
    assert "not seeded" in r.json()["detail"]


# --- rip-complete of unidentified rips ----------------------------------


def test_rip_complete_unidentified_video_rip_finishes_ripped_and_drains(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """An unidentified DVD rip finishes plain ripped and runs after_rip: the
    operator's parked application fans out (named from the disc title)."""
    from arm_backend import config as bcfg

    bcfg.settings.MEDIA_ROOT = str(tmp_path)
    db = FakeSession()
    db.rows["jobs"] = [_job(status=JobStatus.RIPPING, meta={"flags": {"unidentified": True}})]
    db.rows["drives"] = [_drive()]
    db.rows["tracks"] = [_track("t1", status=TrackStatus.DONE)]
    _seed_parked_session(db)
    hub = _Hub()
    r = _rip_complete(db, hub, monkeypatch)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "ripped"
    assert any(e["event_type"] == "rip.completed" for e in hub.events)
    assert db.rows["session_applications"][0].status == SessionApplicationStatus.QUEUED
    assert len(db.rows["transcode_tasks"]) == 1


def test_rip_complete_unidentified_video_rip_runs_auto_apply(monkeypatch: pytest.MonkeyPatch) -> None:
    """after_rip reaches the auto-apply hook for an unidentified video rip;
    whether it queues anything is auto_apply_allowed's call."""
    from arm_backend import session_drain as session_drain_mod

    calls: list[str] = []

    async def _record(_db: Any, job: Any, _hub: Any) -> None:
        calls.append(job.id)

    monkeypatch.setattr(session_drain_mod, "maybe_auto_apply_session", _record)
    db = FakeSession()
    db.rows["jobs"] = [_job(status=JobStatus.RIPPING, meta={"flags": {"unidentified": True}})]
    db.rows["drives"] = [_drive()]
    db.rows["tracks"] = [_track("t1", status=TrackStatus.DONE)]
    with TestClient(_make_app(db, hub=_Hub())) as client:
        r = client.post("/api/ripper/jobs/job_01JZXR7K3M5Q8N4VWA00000001/rip-complete", json={}, headers=_OWNER_HEADERS)
    assert r.status_code == 200, r.text
    assert calls == ["job_01JZXR7K3M5Q8N4VWA00000001"]


def test_rip_complete_unidentified_video_rip_with_an_excluded_failure_runs_after_rip(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """An unidentified DVD rip whose only failure is a title the preset excluded
    finishes RIPPED (excluded titles do not count) and runs after_rip, queuing
    the parked application."""
    from arm_backend import config as bcfg

    bcfg.settings.MEDIA_ROOT = str(tmp_path)
    db = FakeSession()
    db.rows["jobs"] = [_job(status=JobStatus.RIPPING, meta={"flags": {"unidentified": True}})]
    db.rows["drives"] = [_drive()]
    failed_track = _track("t2", status=TrackStatus.FAILED, index=2)
    failed_track.excluded = True
    db.rows["tracks"] = [_track("t1", status=TrackStatus.DONE, index=1), failed_track]
    _seed_parked_session(db)
    r = _rip_complete(db, _Hub(), monkeypatch)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "ripped"
    assert db.rows["session_applications"][0].status == SessionApplicationStatus.QUEUED


def test_rip_complete_unidentified_data_disc_parks_awaiting_identify(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A data-disc placeholder rip (identify missed, block_on_miss=false) that ripped
    clean parks at ripped_awaiting_identify: transcode is gated on identity,
    so neither the parked application nor auto-apply may fire yet."""
    from arm_backend import config as bcfg

    bcfg.settings.MEDIA_ROOT = str(tmp_path)
    db = FakeSession()
    db.rows["jobs"] = [_job(status=JobStatus.RIPPING, disc_type=DiscType.DATA, meta={"unidentified": True})]
    db.rows["drives"] = [_drive()]
    db.rows["tracks"] = [_track("t1", status=TrackStatus.DONE)]
    _seed_parked_session(db)
    hub = _Hub()
    r = _rip_complete(db, hub, monkeypatch)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "ripped_awaiting_identify"
    assert any(e["event_type"] == "rip.completed" for e in hub.events)
    # The parked application waits for resolve; nothing fanned out.
    assert db.rows["session_applications"][0].status == SessionApplicationStatus.WAITING_IDENTIFY
    assert db.rows["transcode_tasks"] == []


def test_rip_complete_partial_unidentified_cd_stays_ripped_partial(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Partiality wins over the placeholder flag: the enum has no
    partial+unidentified value and hiding failed tracks would be worse.
    RIPPED_PARTIAL stays resolvable (PRESERVE) for the identity edit."""
    from arm_backend import config as bcfg

    bcfg.settings.MEDIA_ROOT = str(tmp_path)
    db = FakeSession()
    db.rows["jobs"] = [_job(status=JobStatus.RIPPING, disc_type=DiscType.CD, meta={"unidentified": True})]
    db.rows["drives"] = [_drive()]
    db.rows["tracks"] = [
        _track("t1", status=TrackStatus.DONE, index=1),
        _track("t2", status=TrackStatus.FAILED, index=2),
    ]
    r = _rip_complete(db, _Hub(), monkeypatch)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "ripped_partial"


def test_rip_complete_partial_unidentified_cd_does_not_run_after_rip(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A RIPPED_PARTIAL placeholder (identify missed,
    block_on_miss=false) must NOT run after_rip. Before the fix the
    unidentified-flag gate only covered the failed==0 (RIPPED) branch, so a
    partial placeholder fell through unconditionally and fanned out
    transcodes with paths built from the raw volume label under the wrong
    identity. Status handling is unchanged (still RIPPED_PARTIAL); the
    parked application must stay parked and drain normally once resolve
    supplies the real identity."""
    from arm_backend import config as bcfg

    bcfg.settings.MEDIA_ROOT = str(tmp_path)
    db = FakeSession()
    db.rows["jobs"] = [_job(status=JobStatus.RIPPING, disc_type=DiscType.CD, meta={"unidentified": True})]
    db.rows["drives"] = [_drive()]
    db.rows["tracks"] = [
        _track("t1", status=TrackStatus.DONE, index=1),
        _track("t2", status=TrackStatus.FAILED, index=2),
    ]
    _seed_parked_session(db)
    hub = _Hub()
    r = _rip_complete(db, hub, monkeypatch)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "ripped_partial"
    # No fan-out, no auto-apply: the parked application is untouched.
    assert db.rows["session_applications"][0].status == SessionApplicationStatus.WAITING_IDENTIFY
    assert db.rows["transcode_tasks"] == []
    assert not any(e["event_type"] == "session.queued" for e in hub.events)


@pytest.mark.parametrize(
    ("track_statuses", "expected"),
    [([TrackStatus.DONE], "ripped"), ([TrackStatus.DONE, TrackStatus.FAILED], "ripped_partial")],
)
def test_rip_complete_unidentified_cd_is_applied_at_once(
    monkeypatch: pytest.MonkeyPatch, track_statuses: list[TrackStatus], expected: str
) -> None:
    """A CD MusicBrainz missed does not wait for its identity: rip-complete
    leaves it RIPPED (or RIPPED_PARTIAL) and runs the after-rip step, so its
    files are named with what is known."""
    import arm_backend.routers.ripper as ripper_mod

    calls: list[str] = []

    async def _spy_after_rip(_session: Any, job: Job, _hub: Any) -> list[Any]:
        calls.append(job.id)
        return []

    monkeypatch.setattr(ripper_mod, "after_rip", _spy_after_rip)
    db = FakeSession()
    cd = _job(status=JobStatus.RIPPING, meta={"flags": {"unidentified": True}})
    cd.disc_type = DiscType.CD
    db.rows["jobs"] = [cd]
    db.rows["drives"] = [_drive()]
    db.rows["tracks"] = [_track(f"t{i}", status=st, index=i) for i, st in enumerate(track_statuses, start=1)]
    r = _rip_complete(db, _Hub(), monkeypatch)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == expected
    assert calls == [cd.id]


# --- identify records the identified kind + pending session --


def test_identify_sets_media_type_from_kind() -> None:
    """The provider's kind (movie/tv/music) lands on jobs.media_type
    so routing and the UI can tell a TV disc from a movie."""
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config()]
    result = MetadataResult(title="Iron Man", year=2008, kind="movie", payload={})
    app = _make_app(db, dispatcher=_Dispatcher(result))
    body = {"drive_id": "drv_x", "scan_result": _scan_dict()}
    with TestClient(app) as client:
        r = client.post("/api/ripper/identify", json=body, headers=_SERVICE_AUTH)
    assert r.status_code == 200
    assert r.json()["media_type"] == "movie"
    assert db.rows["jobs"][0].media_type == MediaType.MOVIE


def test_identify_tv_kind_sets_media_type_tv() -> None:
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config()]
    result = MetadataResult(title="The West Wing", year=1999, kind="tv", payload={})
    app = _make_app(db, dispatcher=_Dispatcher(result))
    body = {"drive_id": "drv_x", "scan_result": _scan_dict()}
    with TestClient(app) as client:
        r = client.post("/api/ripper/identify", json=body, headers=_SERVICE_AUTH)
    assert r.status_code == 200
    assert db.rows["jobs"][0].media_type == MediaType.TV


def test_identify_cd_miss_leaves_media_type_unset() -> None:
    """A missed CD knows nothing about the kind; the column stays None
    for resolve to fill."""
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config()]
    app = _make_app(db, dispatcher=_Dispatcher(None))
    body = {"drive_id": "drv_x", "scan_result": _scan_dict("cd")}
    with TestClient(app) as client:
        r = client.post("/api/ripper/identify", json=body, headers=_SERVICE_AUTH)
    assert r.status_code == 200
    assert db.rows["jobs"][0].media_type is None


def test_identify_pending_session_lands_on_column() -> None:
    """pending_session_id is a job column; identify writes only
    the column, never a metadata_json mirror."""
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config()]
    db.rows["sessions"] = [_session_row("ses_1")]
    result = MetadataResult(title="Iron Man", year=2008, kind="movie", payload={})
    app = _make_app(db, dispatcher=_Dispatcher(result))
    body = {"drive_id": "drv_x", "scan_result": _scan_dict(), "pending_session_id": "ses_1"}
    with TestClient(app) as client:
        r = client.post("/api/ripper/identify", json=body, headers=_SERVICE_AUTH)
    assert r.status_code == 200
    job = db.rows["jobs"][0]
    assert job.pending_session_id == "ses_1"
    assert "pending_session_id" not in job.metadata_json


def test_identify_writes_no_pending_mirror() -> None:
    """Response body's metadata_json must not carry the mirror either."""
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config()]
    db.rows["sessions"] = [_session_row("ses_builtin_movie_plex_1080p")]
    result = MetadataResult(title="Iron Man", year=2008, kind="movie", payload={})
    app = _make_app(db, dispatcher=_Dispatcher(result))
    body = {"drive_id": "drv_x", "scan_result": _scan_dict(), "pending_session_id": "ses_builtin_movie_plex_1080p"}
    with TestClient(app) as client:
        r = client.post("/api/ripper/identify", json=body, headers=_SERVICE_AUTH)
    assert r.status_code == 200
    job = r.json()
    assert job["pending_session_id"] == "ses_builtin_movie_plex_1080p"
    assert "pending_session_id" not in job["metadata_json"]


# --- identify files provider output under identity/provider_raw


def test_identify_writes_identity_and_provider_raw_not_top_level() -> None:
    """The raw payload lands under provider_raw[<provider>], the conclusions
    under identity; nothing from a provider reaches the top level, so a
    re-identify with a different provider cannot leave stale keys behind."""
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config()]
    result = MetadataResult(
        title="Iron Man",
        year=2008,
        kind="movie",
        payload={"id": 1726, "overview": "Tony Stark.", "poster_path": "/a.jpg", "imdb_id": "tt0371746"},
        provider="tmdb",
    )
    app = _make_app(db, dispatcher=_Dispatcher(result))
    body = {"drive_id": "drv_x", "scan_result": _scan_dict()}
    with TestClient(app) as client:
        r = client.post("/api/ripper/identify", json=body, headers=_SERVICE_AUTH)
    assert r.status_code == 200
    md = r.json()["metadata_json"]
    assert md["identity"]["provider"] == "tmdb"
    assert md["identity"]["external_ids"]["imdb"] == "tt0371746"
    assert md["identity"]["external_ids"]["tmdb"] == "1726"
    assert md["identity"]["overview"] == "Tony Stark."
    assert md["provider_raw"]["tmdb"]["poster_path"] == "/a.jpg"
    for legacy_key in ("id", "overview", "poster_path", "imdb_id"):
        assert legacy_key not in md


def test_identify_music_fills_music_section_and_disc_number() -> None:
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config()]
    result = MetadataResult(
        title="Abbey Road",
        year=1969,
        kind="music",
        payload={
            "id": "mbid-123",
            "artist": "The Beatles",
            "album": "Abbey Road",
            "tracks": [{"title": "Come Together", "position": 1}],
            "disc": 2,
        },
        provider="musicbrainz",
    )
    app = _make_app(db, dispatcher=_Dispatcher(result))
    body = {"drive_id": "drv_x", "scan_result": _scan_dict("cd")}
    with TestClient(app) as client:
        r = client.post("/api/ripper/identify", json=body, headers=_SERVICE_AUTH)
    assert r.status_code == 200
    job = db.rows["jobs"][0]
    md = job.metadata_json
    assert md["music"]["artist"] == "The Beatles"
    assert md["music"]["tracks"][0]["title"] == "Come Together"
    assert md["identity"]["external_ids"]["musicbrainz_release"] == "mbid-123"
    assert job.disc_number == 2
    assert job.media_type == MediaType.MUSIC
    assert "artist" not in md and "tracks" not in md


# --- disc hints wired into identify --------------------------------------


def test_identify_records_hint_claims_and_applies_job_fields() -> None:
    """DVD, label-only hints: identify runs run_disc_hints before dispatch and
    resolve_job after, so season/disc_number land on the job with provenance,
    and both hint sources are recorded (label ok, bd_title skipped — not a
    Blu-ray)."""
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config()]
    result = MetadataResult(title="Lost", year=2004, kind="tv", payload={})
    app = _make_app(db, dispatcher=_Dispatcher(result))
    scan = _scan_dict()
    scan["volume_label"] = "LOST_S2D3"
    body = {"drive_id": "drv_x", "scan_result": scan}
    with TestClient(app) as client:
        r = client.post("/api/ripper/identify", json=body, headers=_SERVICE_AUTH)
    assert r.status_code == 200
    job = db.rows["jobs"][0]
    assert job.season == 2
    assert job.disc_number == 3
    assert job.identity_provenance == {"season": "label", "disc_number": "label"}
    sources = job.metadata_json["identity_claims"]["sources"]
    assert sources["label"]["status"] == "ok"
    assert sources["bd_title"]["status"] == "skipped"


def test_identify_bd_title_beats_label() -> None:
    """BLURAY with both a season/disc-shaped label AND BDMT meta: bd_title
    outranks label (DEFAULT_RANKS), so its season/disc_number/disc_total win
    even though label's own disc_number claim is still stored."""
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config()]
    result = MetadataResult(title="The West Wing", year=1999, kind="tv", payload={})
    app = _make_app(db, dispatcher=_Dispatcher(result))
    scan = _scan_dict("bluray")
    scan["volume_label"] = "WW_D3"
    scan["bd_meta"] = {"name": "The West Wing Season 3", "set_number": 2, "num_sets": 6}
    body = {"drive_id": "drv_x", "scan_result": scan}
    with TestClient(app) as client:
        r = client.post("/api/ripper/identify", json=body, headers=_SERVICE_AUTH)
    assert r.status_code == 200
    job = db.rows["jobs"][0]
    assert job.disc_number == 2
    assert job.disc_total == 6
    assert job.season == 3
    assert job.identity_provenance == {"season": "bd_title", "disc_number": "bd_title", "disc_total": "bd_title"}
    sources = job.metadata_json["identity_claims"]["sources"]
    assert sources["label"]["job"]["disc_number"] == 3


def test_identify_disc_hint_sources_excludes_bd_title() -> None:
    """`disc_hint_sources=["label"]` narrows run_disc_hints (and the
    hint_title/hint_is_tv read that follows) to label only -- bd_title is
    neither run nor recorded, even on a Blu-ray with BDMT meta."""
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    cfg = _config()
    cfg.disc_hint_sources = ["label"]
    db.rows["config"] = [cfg]
    result = MetadataResult(title="The West Wing", year=1999, kind="tv", payload={})
    app = _make_app(db, dispatcher=_Dispatcher(result))
    scan = _scan_dict("bluray")
    scan["volume_label"] = "WW_D3"
    scan["bd_meta"] = {"name": "The West Wing Season 3", "set_number": 2, "num_sets": 6}
    body = {"drive_id": "drv_x", "scan_result": scan}
    with TestClient(app) as client:
        r = client.post("/api/ripper/identify", json=body, headers=_SERVICE_AUTH)
    assert r.status_code == 200
    job = db.rows["jobs"][0]
    sources = job.metadata_json["identity_claims"]["sources"]
    assert "bd_title" not in sources
    assert sources["label"]["status"] == "ok"


def test_identify_on_a_virtual_drive_records_the_iso_name_claim() -> None:
    """An ISO rip's drive carries the file's library path; identify reads its
    stem as the iso_name hint source. The year it proposes stays a hint:
    job.year is not written from it."""
    db = FakeSession()
    drive = _drive()
    drive.kind = DriveKind.VIRTUAL
    drive.source_path = "movies/Blade_Runner_2049_(2017)_[3D].iso"
    db.rows["drives"] = [drive]
    db.rows["config"] = [_config()]
    dispatcher = _Dispatcher(result=None)
    app = _make_app(db, dispatcher=dispatcher)
    scan = _scan_dict("bluray")
    scan["fingerprints"] = []
    with TestClient(app) as client:
        r = client.post("/api/ripper/identify", json={"drive_id": "drv_x", "scan_result": scan}, headers=_SERVICE_AUTH)
    assert r.status_code == 200
    job = db.rows["jobs"][0]
    entry = job.metadata_json["identity_claims"]["sources"]["iso_name"]
    assert entry["status"] == "ok"
    assert entry["inputs"] == {"source_name": "Blade_Runner_2049_(2017)_[3D]"}
    assert entry["job"] == {"title": "blade runner 2049", "year": 2017}
    assert job.year is None
    # The year narrows the dispatcher's search of the hint title instead.
    assert dispatcher.received_kwargs.get("title_hint") == "blade runner 2049"
    assert dispatcher.received_kwargs.get("year_hint") == 2017


def test_identify_on_an_optical_drive_skips_iso_name() -> None:
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config()]
    app = _make_app(db, dispatcher=_Dispatcher(result=None))
    with TestClient(app) as client:
        r = client.post(
            "/api/ripper/identify",
            json={"drive_id": "drv_x", "scan_result": _scan_dict("bluray")},
            headers=_SERVICE_AUTH,
        )
    assert r.status_code == 200
    assert db.rows["jobs"][0].metadata_json["identity_claims"]["sources"]["iso_name"]["status"] == "skipped"


def test_identify_passes_hint_title_to_dispatcher() -> None:
    """The BDMT-derived hint title reaches the dispatcher as title_hint."""
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config()]
    dispatcher = _Dispatcher(MetadataResult(title="Arrival", year=2016, kind="movie", payload={}))
    app = _make_app(db, dispatcher=dispatcher)
    scan = _scan_dict("bluray")
    scan["bd_meta"] = {"name": "Arrival"}
    body = {"drive_id": "drv_x", "scan_result": scan}
    with TestClient(app) as client:
        r = client.post("/api/ripper/identify", json=body, headers=_SERVICE_AUTH)
    assert r.status_code == 200
    assert dispatcher.received_kwargs.get("title_hint") == "arrival"
    assert dispatcher.received_kwargs.get("title_hint_is_tv") is False
    assert dispatcher.received_kwargs.get("year_hint") is None


def test_identify_passes_title_hint_is_tv_true_for_season_label() -> None:
    """A season-bearing label hint reaches the dispatcher as title_hint_is_tv=True."""
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config()]
    dispatcher = _Dispatcher(MetadataResult(title="Lost", year=2004, kind="tv", payload={}))
    app = _make_app(db, dispatcher=dispatcher)
    scan = _scan_dict()
    scan["volume_label"] = "LOST_S2D3"
    body = {"drive_id": "drv_x", "scan_result": scan}
    with TestClient(app) as client:
        r = client.post("/api/ripper/identify", json=body, headers=_SERVICE_AUTH)
    assert r.status_code == 200
    assert dispatcher.received_kwargs.get("title_hint") == "lost"
    assert dispatcher.received_kwargs.get("title_hint_is_tv") is True


def test_identify_without_bd_meta_key_still_uses_label() -> None:
    """An old ripper's scan_result has no `bd_meta` key at
    all (not even null). identify must still run label hints and identify
    exactly as before."""
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config()]
    result = MetadataResult(title="Lost", year=2004, kind="tv", payload={})
    app = _make_app(db, dispatcher=_Dispatcher(result))
    scan = _scan_dict()
    scan["volume_label"] = "LOST_S2D3"
    assert "bd_meta" not in scan
    body = {"drive_id": "drv_x", "scan_result": scan}
    with TestClient(app) as client:
        r = client.post("/api/ripper/identify", json=body, headers=_SERVICE_AUTH)
    assert r.status_code == 200
    job = db.rows["jobs"][0]
    assert job.season == 2
    assert job.disc_number == 3
    sources = job.metadata_json["identity_claims"]["sources"]
    assert sources["label"]["status"] == "ok"
    assert sources["bd_title"]["status"] == "skipped"


def test_identify_reuse_records_no_new_hint_claims() -> None:
    """Guard 1 extended: a re-POSTed identify that reuses an existing job
    (fingerprint match) must not run disc hints at all — already_identified
    skips run_disc_hints/resolve_job entirely, so a season/disc-shaped label
    on the re-scan is neither computed nor applied to the existing job."""
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config(block_on_miss=True, hold_for_review=False)]
    existing = _job("job_exist", status=JobStatus.AWAITING_USER_ID, disc_type="dvd")
    existing.title = "Operator Title"
    db.rows["jobs"] = [existing]
    db.rows["disc_fingerprints"] = [DiscFingerprint(job_id="job_exist", algo="crc64", value="abc")]
    dispatcher = _Dispatcher(result=None)  # must NOT be consulted on reuse
    app = _make_app(db, dispatcher=dispatcher)
    scan = _scan_dict("dvd")
    scan["fingerprints"] = [{"algo": "crc64", "value": "abc"}]
    scan["volume_label"] = "LOST_S2D3"

    with TestClient(app) as client:
        resp = client.post(
            "/api/ripper/identify",
            json={"drive_id": "drv_x", "scan_result": scan},
            headers=_SERVICE_AUTH,
        )
    assert resp.status_code == 200
    assert resp.json()["id"] == "job_exist"
    assert existing.season is None
    assert existing.disc_number is None
    assert existing.identity_provenance is None
    assert "identity_claims" not in (existing.metadata_json or {})


def test_identify_blocked_miss_still_applies_label_hints() -> None:
    """A total identify miss with block_on_miss on still runs disc hints and
    resolve_job: the label-derived season/disc land on the job even though
    the job parks in review for the operator to identify."""
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config(block_on_miss=True)]
    app = _make_app(db, dispatcher=_Dispatcher(None))
    scan = _scan_dict()
    scan["volume_label"] = "LOST_S2D3"
    body = {"drive_id": "drv_x", "scan_result": scan}
    with TestClient(app) as client:
        r = client.post("/api/ripper/identify", json=body, headers=_SERVICE_AUTH)
    assert r.status_code == 200
    assert r.json()["status"] == "awaiting_review"
    job = db.rows["jobs"][0]
    assert job.season == 2
    assert job.disc_number == 3
    assert job.identity_provenance == {"season": "label", "disc_number": "label"}


async def test_resolve_manual_season_beats_label_hint() -> None:
    """A hint-derived season is overridden by an operator
    resolve, and that manual value survives a later resolve_job re-run."""
    from arm_backend.jwt_utils import issue_access_token
    from arm_backend.routers import jobs as jobs_router
    from arm_backend.identity.pipeline import resolve_job
    from arm_common import User

    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config()]
    result = MetadataResult(title="Lost", year=2004, kind="tv", payload={})
    ripper_app = _make_app(db, dispatcher=_Dispatcher(result))
    scan = _scan_dict()
    scan["volume_label"] = "LOST_S2D3"
    body = {"drive_id": "drv_x", "scan_result": scan}
    with TestClient(ripper_app) as client:
        r = client.post("/api/ripper/identify", json=body, headers=_SERVICE_AUTH)
    assert r.status_code == 200
    job = db.rows["jobs"][0]
    assert job.season == 2  # from the label hint
    assert job.identity_provenance is not None and job.identity_provenance.get("season") == "label"
    # The identify endpoint's internally-created Job doesn't set this column
    # (it has no default at the Python level, only a server_default); JobView
    # (used by /resolve's response) requires a bool, so seed it as the DB's
    # server default would.
    job.resumed_from_crash = False

    signing_key = secrets.token_bytes(32)
    jobs_app = FastAPI()
    jobs_app.state.signing_key = signing_key
    jobs_app.state.ws_hub = _Hub()
    jobs_app.include_router(jobs_router.router)

    async def _override() -> FakeSession:
        return db

    jobs_app.dependency_overrides[get_session] = _override
    db.rows.setdefault("users", []).append(
        User(id="usr_admin", username="admin", password_hash="x", password_must_change=False)
    )
    token, _ = issue_access_token("usr_admin", "admin", signing_key)

    with TestClient(jobs_app) as client:
        r2 = client.post(
            f"/api/jobs/{job.id}/resolve",
            json={"title": job.title, "year": job.year, "season": 5},
            headers={"Authorization": f"Bearer {token}"},
        )
    assert r2.status_code == 200
    job2 = db.rows["jobs"][0]
    assert job2.season == 5
    assert job2.identity_provenance is not None and job2.identity_provenance.get("season") == "manual"

    # A later resolve_job re-run (e.g. triggered by a plain field PATCH) must
    # not let the lower-tier label hint reclaim the operator's season.
    outcome = await resolve_job(db, job2)
    assert outcome.changed == 0
    assert job2.season == 5
    assert job2.identity_provenance.get("season") == "manual"


# --- rip-start: an ISO image with no titles fails like a disc, never a silent dump --


def _virtual_drive() -> Drive:
    return Drive(
        id="drv_x",
        hostname=_HOSTNAME,
        device_path="/source/movie.iso",
        status=DriveStatus.ONLINE,
        kind=DriveKind.VIRTUAL,
    )


def _iso_dump_preset() -> RipPreset:
    return RipPreset(
        id="rpr_builtin_iso_dump",
        name="ISO: Full-disc dump",
        media_type=MediaType.ISO,
        is_builtin=True,
        track_selection=TrackSelection.ALL_TRACKS,
        output_mode=OutputMode.ISO,
    )


def _iso_dump_session() -> Session:
    return Session(
        id="ses_builtin_iso_dump",
        name="ISO: Full-disc dump",
        media_type=MediaType.ISO,
        is_builtin=True,
        rip_preset_id="rpr_builtin_iso_dump",
        transcode_preset_id=None,
        output_path_template="{title} ({year})/{title} ({year}).iso",
    )


def _bd_backup_preset() -> RipPreset:
    return RipPreset(
        id="rpr_builtin_bd_backup",
        name="Blu-ray: Decrypted backup",
        media_type=MediaType.ISO,
        is_builtin=True,
        track_selection=TrackSelection.ALL_TRACKS,
        output_mode=OutputMode.FOLDER,
    )


def _bd_backup_session() -> Session:
    return Session(
        id="ses_builtin_bd_backup",
        name="Blu-ray: Decrypted backup",
        media_type=MediaType.ISO,
        is_builtin=True,
        rip_preset_id="rpr_builtin_bd_backup",
        transcode_preset_id=None,
        output_path_template="{title} ({year?})",
    )


def _titleless_bluray_job() -> Job:
    scan = _scan_dict("bluray")
    scan["titles"] = []
    job = _job(status=JobStatus.IDENTIFIED, disc_type=DiscType.BLURAY, meta={"scan_result": scan})
    job.pending_session_id = "ses_r"
    return job


class _RecordingHub:
    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    async def emit(self, topic, event_type, payload, *, persist=True, job_id=None, track_id=None, session=None):
        self.events.append({"topic": topic, "event_type": event_type, "payload": payload})


def test_rip_start_iso_without_titles_fails_the_job_instead_of_dumping_it() -> None:
    """MakeMKV found no titles in the image, not even unpacked: the job fails
    with that reason, like a disc with no titles. It is never switched to the
    full-disc dump behind the operator's back (that copied the .iso into the
    library where a movie was expected)."""
    db = FakeSession()
    db.rows["config"] = [_config()]
    db.rows["drives"] = [_virtual_drive()]
    job = _titleless_bluray_job()
    db.rows["jobs"] = [job]
    db.rows["tracks"] = []
    db.rows["sessions"] = [_session_row(), _iso_dump_session()]
    db.rows["rip_presets"] = [_movie_preset(), _movie_preset("rpr_session"), _iso_dump_preset()]
    hub = _RecordingHub()
    app = _make_app(db)
    app.state.ws_hub = hub
    with TestClient(app) as client:
        r = client.post("/api/ripper/jobs/job_01JZXR7K3M5Q8N4VWA00000001/rip-start", headers=_OWNER_HEADERS)
    assert r.status_code == 422
    assert "no titles" in r.json()["detail"]
    assert job.status == JobStatus.FAILED
    assert job.pending_session_id == "ses_r"
    assert db.rows["tracks"] == []
    failed = [e for e in hub.events if e["event_type"] == "rip.failed"]
    assert len(failed) == 1
    assert "no titles" in failed[0]["payload"]["reason"]
    assert job.failure_reason == failed[0]["payload"]["reason"]


def test_rip_start_iso_dump_still_works_when_the_operator_chose_it() -> None:
    """Picking the "ISO: Full-disc dump" session on purpose still copies the
    image whole, titles or not."""
    db = FakeSession()
    db.rows["config"] = [_config()]
    db.rows["drives"] = [_virtual_drive()]
    job = _titleless_bluray_job()
    job.pending_session_id = "ses_builtin_iso_dump"
    db.rows["jobs"] = [job]
    db.rows["tracks"] = []
    db.rows["sessions"] = [_session_row(), _iso_dump_session()]
    db.rows["rip_presets"] = [_movie_preset(), _movie_preset("rpr_session"), _iso_dump_preset()]
    with TestClient(_make_app(db)) as client:
        r = client.post("/api/ripper/jobs/job_01JZXR7K3M5Q8N4VWA00000001/rip-start", headers=_OWNER_HEADERS)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["rip_preset_id"] == "rpr_builtin_iso_dump"
    assert [t["kind"] for t in body["tracks"]] == ["data_dump"]
    assert job.status == JobStatus.RIPPING


def test_rip_start_iso_dump_of_a_bluray_with_titles_dumps_it() -> None:
    """A physical Blu-ray whose scan found titles, with the "ISO: Full-disc
    dump" session picked: one full-disc dump track, not a MakeMKV rip of the
    titles."""
    db = FakeSession()
    db.rows["config"] = [_config()]
    db.rows["drives"] = [_drive()]
    job = _job(status=JobStatus.IDENTIFIED, disc_type=DiscType.BLURAY, meta={"scan_result": _scan_dict("bluray")})
    job.pending_session_id = "ses_builtin_iso_dump"
    db.rows["jobs"] = [job]
    db.rows["tracks"] = []
    db.rows["sessions"] = [_session_row(), _iso_dump_session()]
    db.rows["rip_presets"] = [_movie_preset(), _movie_preset("rpr_session"), _iso_dump_preset()]
    with TestClient(_make_app(db)) as client:
        r = client.post("/api/ripper/jobs/job_01JZXR7K3M5Q8N4VWA00000001/rip-start", headers=_OWNER_HEADERS)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["rip_preset_id"] == "rpr_builtin_iso_dump"
    assert [t["kind"] for t in body["tracks"]] == ["data_dump"]


def test_rip_start_bd_backup_of_a_bluray_gives_one_backup_track() -> None:
    db = FakeSession()
    db.rows["config"] = [_config()]
    db.rows["drives"] = [_drive()]
    job = _job(status=JobStatus.IDENTIFIED, disc_type=DiscType.BLURAY, meta={"scan_result": _scan_dict("bluray")})
    job.pending_session_id = "ses_builtin_bd_backup"
    db.rows["jobs"] = [job]
    db.rows["tracks"] = []
    db.rows["sessions"] = [_session_row(), _bd_backup_session()]
    db.rows["rip_presets"] = [_movie_preset(), _movie_preset("rpr_session"), _bd_backup_preset()]
    with TestClient(_make_app(db)) as client:
        r = client.post("/api/ripper/jobs/job_01JZXR7K3M5Q8N4VWA00000001/rip-start", headers=_OWNER_HEADERS)
    assert r.status_code == 200, r.text
    assert [t["kind"] for t in r.json()["tracks"]] == ["disc_backup"]


def test_rip_start_bd_backup_of_a_dvd_is_422() -> None:
    db = FakeSession()
    db.rows["config"] = [_config()]
    db.rows["drives"] = [_drive()]
    job = _job(status=JobStatus.IDENTIFIED, disc_type=DiscType.DVD, meta={"scan_result": _scan_dict("dvd")})
    job.pending_session_id = "ses_builtin_bd_backup"
    db.rows["jobs"] = [job]
    db.rows["tracks"] = []
    db.rows["sessions"] = [_session_row(), _bd_backup_session()]
    db.rows["rip_presets"] = [_movie_preset(), _movie_preset("rpr_session"), _bd_backup_preset()]
    hub = _RecordingHub()
    app = _make_app(db)
    app.state.ws_hub = hub
    with TestClient(app) as client:
        r = client.post("/api/ripper/jobs/job_01JZXR7K3M5Q8N4VWA00000001/rip-start", headers=_OWNER_HEADERS)
    assert r.status_code == 422
    assert r.json()["detail"] == "disc backup needs a Blu-ray, not disc_type=dvd"
    assert db.rows["tracks"] == []
    # The job fails visibly, with the reason on its event, instead of sitting
    # IDENTIFIED with no explanation after the ripper gives up on the 422.
    assert job.status == JobStatus.FAILED
    failed = [e for e in hub.events if e["event_type"] == "rip.failed"]
    assert len(failed) == 1
    assert "disc backup needs a Blu-ray" in failed[0]["payload"]["reason"]
    assert job.failure_reason == "disc backup needs a Blu-ray, not disc_type=dvd"


async def test_persist_review_tracks_skips_a_dvd_under_the_backup_session() -> None:
    from arm_backend.identify_flow import _persist_review_tracks
    from arm_common import Job as _Job
    from arm_common.schemas import ScanResult as _ScanResult, ScanTitle as _ScanTitle

    db = FakeSession()
    db.rows["sessions"] = [_bd_backup_session()]
    db.rows["rip_presets"] = [_movie_preset(), _bd_backup_preset()]
    db.rows["tracks"] = []
    job = _Job(
        id="job_01JZXR7K3M5Q8N4VWA0000I02", drive_id="drv_x", disc_type=DiscType.DVD, status=JobStatus.AWAITING_REVIEW
    )
    job.pending_session_id = "ses_builtin_bd_backup"
    scan = _ScanResult(disc_type=DiscType.DVD, titles=[_ScanTitle(index=1, duration_seconds=4200)])
    await _persist_review_tracks(db, job, scan)
    assert [t for t in db.added if type(t).__name__ == "Track"] == []


def test_rip_start_optical_without_titles_is_still_422() -> None:
    """The fallback is for ISO sources only: a physical disc that scans to no
    titles keeps the 422 (the ripper abandons it, as before)."""
    db = FakeSession()
    db.rows["config"] = [_config()]
    db.rows["drives"] = [_drive()]
    db.rows["jobs"] = [_titleless_bluray_job()]
    db.rows["tracks"] = []
    db.rows["sessions"] = [_session_row(), _iso_dump_session()]
    db.rows["rip_presets"] = [_movie_preset(), _movie_preset("rpr_session"), _iso_dump_preset()]
    with TestClient(_make_app(db)) as client:
        r = client.post("/api/ripper/jobs/job_01JZXR7K3M5Q8N4VWA00000001/rip-start", headers=_OWNER_HEADERS)
    assert r.status_code == 422
    assert "zero tracks" in r.json()["detail"]


def test_rip_start_titleless_disc_folder_says_folder_not_iso() -> None:
    db = FakeSession()
    db.rows["config"] = [_config()]
    drive = _virtual_drive()
    drive.source_kind = DriveSourceKind.FOLDER
    db.rows["drives"] = [drive]
    db.rows["jobs"] = [_titleless_bluray_job()]
    db.rows["tracks"] = []
    db.rows["sessions"] = [_session_row()]
    db.rows["rip_presets"] = [_movie_preset(), _movie_preset("rpr_session")]
    with TestClient(_make_app(db)) as client:
        r = client.post("/api/ripper/jobs/job_01JZXR7K3M5Q8N4VWA00000001/rip-start", headers=_OWNER_HEADERS)
    assert r.status_code == 422
    assert r.json()["detail"].startswith("MakeMKV found no titles in this disc folder.")


def test_rip_start_job_without_drive_is_not_treated_as_an_iso() -> None:
    """A job with no drive (its drive row was removed) is not an ISO source: a
    plain 422, and the job is not failed."""
    db = FakeSession()
    db.rows["config"] = [_config()]
    db.rows["drives"] = [_virtual_drive()]
    job = _titleless_bluray_job()
    db.rows["jobs"] = [job]
    db.rows["tracks"] = []
    db.rows["sessions"] = [_session_row(), _iso_dump_session()]
    db.rows["rip_presets"] = [_movie_preset(), _movie_preset("rpr_session"), _iso_dump_preset()]
    from arm_backend.routers import ripper as ripper_router

    async def _no_drive(_db, _job):  # type: ignore[no-untyped-def]
        return await _real_is_iso(_db, _job.model_copy(update={"drive_id": None}))

    _real_is_iso = ripper_router._virtual_source_drive
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(ripper_router, "_virtual_source_drive", _no_drive)
        with TestClient(_make_app(db)) as client:
            r = client.post("/api/ripper/jobs/job_01JZXR7K3M5Q8N4VWA00000001/rip-start", headers=_OWNER_HEADERS)
    assert r.status_code == 422
    assert job.status == JobStatus.IDENTIFIED


# --- per-drive auto-rip override ---


@pytest.mark.parametrize(
    ("mode", "global_value", "expected"),
    [(None, True, True), (None, False, False), ("manual", True, False), ("auto", False, True)],
)
def test_get_config_resolves_per_drive_mode(mode: str | None, global_value: bool, expected: bool) -> None:
    from arm_common.enums import DriveMode

    db = FakeSession()
    cfg = _config()
    cfg.auto_rip_on_insert = global_value
    db.rows["config"] = [cfg]
    db.rows["drives"] = [
        Drive(id="drv_1", hostname="h", device_path="/dev/sr0", drive_mode=DriveMode(mode) if mode else None)
    ]
    with TestClient(_make_app(db)) as client:
        r = client.get("/api/ripper/config", params={"drive_id": "drv_1"}, headers=_SERVICE_AUTH)
    assert r.status_code == 200
    assert r.json()["auto_rip_on_insert"] is expected


@pytest.mark.parametrize(("override", "expected"), [(None, 1200), (900, 900)])
def test_get_config_resolves_the_drive_scan_timeout(override: int | None, expected: int) -> None:
    """#325: the drive's scan timeout override, else the default the scan always used."""
    db = FakeSession()
    db.rows["config"] = [_config()]
    db.rows["drives"] = [Drive(id="drv_1", hostname="h", device_path="/dev/sr0", prescan_timeout=override)]
    with TestClient(_make_app(db)) as client:
        r = client.get("/api/ripper/config", params={"drive_id": "drv_1"}, headers=_SERVICE_AUTH)
    assert r.status_code == 200
    assert r.json()["scan_timeout_seconds"] == expected


@pytest.mark.parametrize(("override", "expected"), [(None, 180), (90, 90)])
def test_get_config_resolves_the_drive_scan_idle_limit(override: int | None, expected: int) -> None:
    """The drive's idle limit override, else the 180 s the watcher always used."""
    db = FakeSession()
    db.rows["config"] = [_config()]
    db.rows["drives"] = [Drive(id="drv_1", hostname="h", device_path="/dev/sr0", scan_idle_timeout_seconds=override)]
    with TestClient(_make_app(db)) as client:
        r = client.get("/api/ripper/config", params={"drive_id": "drv_1"}, headers=_SERVICE_AUTH)
    assert r.status_code == 200
    assert r.json()["scan_idle_timeout_seconds"] == expected


def test_get_config_scan_timeout_without_a_drive_is_the_default() -> None:
    db = FakeSession()
    db.rows["config"] = [_config()]
    with TestClient(_make_app(db)) as client:
        r = client.get("/api/ripper/config", params={"drive_id": "nope"}, headers=_SERVICE_AUTH)
    assert r.json()["scan_timeout_seconds"] == 1200


def test_get_config_unknown_drive_falls_back_to_global() -> None:
    db = FakeSession()
    cfg = _config()
    cfg.auto_rip_on_insert = False
    db.rows["config"] = [cfg]
    with TestClient(_make_app(db)) as client:
        r = client.get("/api/ripper/config", params={"drive_id": "nope"}, headers=_SERVICE_AUTH)
    assert r.json()["auto_rip_on_insert"] is False


def test_identify_asks_for_tv_first_when_the_disc_is_episodic() -> None:
    """Kolchak: five ~51 minute titles and an extra, label without a season ->
    identify must still search TV first (arm_common.disc_shape)."""
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config()]
    dispatcher = _Dispatcher(MetadataResult(title="Kolchak: The Night Stalker", year=1974, kind="tv", payload={}))
    scan = _scan_dict("bluray")
    scan["volume_label"] = "Kolchak The Night Stalker Disc 1"
    scan["titles"] = [{"index": i, "duration_seconds": d} for i, d in enumerate((3093, 3033, 3092, 3070, 3078, 542))]
    with TestClient(_make_app(db, dispatcher=dispatcher)) as client:
        r = client.post("/api/ripper/identify", json={"drive_id": "drv_x", "scan_result": scan}, headers=_SERVICE_AUTH)
    assert r.status_code == 200, r.text
    assert dispatcher.received_kwargs["prefer_tv"] is True


def test_identify_keeps_movie_first_for_a_feature_disc() -> None:
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config()]
    dispatcher = _Dispatcher(MetadataResult(title="Arrival", year=2016, kind="movie", payload={}))
    scan = _scan_dict("bluray")
    scan["titles"] = [{"index": 0, "duration_seconds": 6960}, {"index": 1, "duration_seconds": 900}]
    with TestClient(_make_app(db, dispatcher=dispatcher)) as client:
        r = client.post("/api/ripper/identify", json={"drive_id": "drv_x", "scan_result": scan}, headers=_SERVICE_AUTH)
    assert r.status_code == 200, r.text
    assert dispatcher.received_kwargs["prefer_tv"] is False


# --- coverage gaps: in-flight re-scan, multi-job current-job, orphaned job ---


def test_identify_in_flight_match_returns_live_job_untouched() -> None:
    """Re-scanning a disc whose rip is still in flight (ripper restart race)
    must hand back the live RIPPING job as-is — no new Job, no re-identify."""
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config(block_on_miss=True, hold_for_review=False)]
    live = _job("job_live", status=JobStatus.RIPPING, disc_type=DiscType.DVD)
    live.title = "Mid-Rip Title"
    db.rows["jobs"] = [live]
    db.rows["disc_fingerprints"] = [DiscFingerprint(job_id="job_live", algo="crc64", value="abc")]
    dispatcher = _Dispatcher(result=None)  # must NOT be consulted
    app = _make_app(db, dispatcher=dispatcher, hub=_Hub())
    scan = _scan_dict("dvd")
    scan["fingerprints"] = [{"algo": "crc64", "value": "abc"}]

    with TestClient(app) as client:
        resp = client.post(
            "/api/ripper/identify",
            json={"drive_id": "drv_x", "scan_result": scan},
            headers=_SERVICE_AUTH,
        )

    assert resp.status_code == 200
    assert resp.json()["id"] == "job_live"
    assert resp.json()["title"] == "Mid-Rip Title"
    assert resp.json()["status"] == JobStatus.RIPPING.value
    assert [r for r in db.added if type(r).__name__ == "Job"] == []


def test_current_job_multiple_non_terminal_logs_violation_returns_first(caplog: pytest.LogCaptureFixture) -> None:
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["jobs"] = [
        _job("job_first", status=JobStatus.IDENTIFIED, disc_type=DiscType.DVD),
        _job("job_second", status=JobStatus.RIPPING, disc_type=DiscType.DVD),
    ]
    with TestClient(_make_app(db)) as client:
        r = client.get("/api/ripper/drives/drv_x/current-job", headers=_SERVICE_AUTH)
    assert r.status_code == 200
    assert r.json()["id"] == "job_first"
    assert any("data-model violation" in rec.message for rec in caplog.records)


def test_owner_check_rejects_job_whose_drive_was_deleted() -> None:
    """jobs.drive_id is ON DELETE SET NULL: a job with no owning drive can't be
    claimed by any ripper hostname — 403 before any drive lookup."""
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config()]
    orphan = _job(status=JobStatus.IDENTIFIED)
    orphan.drive_id = None
    db.rows["jobs"] = [orphan]
    with TestClient(_make_app(db)) as client:
        r = client.post(f"/api/ripper/jobs/{orphan.id}/rip-start", headers=_OWNER_HEADERS)
    assert r.status_code == 403
    assert r.json()["detail"] == "job has no owning drive"


def test_identify_drops_a_pending_session_that_no_longer_exists(caplog: pytest.LogCaptureFixture) -> None:
    """The session chosen at manual trigger was deleted before
    identify. Writing its id into the FK column would 500 (and the ripper
    would retry forever); identify drops it with a warning instead."""
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config()]
    result = MetadataResult(title="Iron Man", year=2008, kind="movie", payload={})
    app = _make_app(db, dispatcher=_Dispatcher(result))
    body = {"drive_id": "drv_x", "scan_result": _scan_dict(), "pending_session_id": "ses_deleted"}
    with caplog.at_level("WARNING"), TestClient(app) as client:
        r = client.post("/api/ripper/identify", json=body, headers=_SERVICE_AUTH)
    assert r.status_code == 200, r.text
    assert r.json()["pending_session_id"] is None
    assert "ses_deleted no longer exists" in caplog.text


def test_identify_thediscdb_exact_walk_receives_the_release_kind() -> None:
    """The route passes the TheDiscDB kind so a series id asks the TV sources."""
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config(block_on_miss=True, thediscdb_enabled=True)]
    dispatcher = _ImdbExactDispatcher(MetadataResult(title="Lost", year=2004, kind="tv", provider="omdb"))
    app = _make_app(db, dispatcher=dispatcher)
    app.state.thediscdb = _FakeStore(_thediscdb_match_series())
    with TestClient(app) as client:
        r = client.post(
            "/api/ripper/identify",
            json={"drive_id": "drv_x", "scan_result": _scan_dict_with_hash()},
            headers=_SERVICE_AUTH,
        )
    assert r.status_code == 200, r.text
    assert dispatcher.identify_from_imdb_calls == ["tt0411008"]
    assert dispatcher.kinds == ["tv"]
    assert r.json()["media_type"] == "tv"


def test_identify_thediscdb_without_an_imdb_capable_source_uses_the_release() -> None:
    """No enabled source offers an IMDb lookup → no online call; the job is
    identified from the release's own title/year/kind with provider thediscdb."""
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config(block_on_miss=True, thediscdb_enabled=True)]

    class _NoLookup(_Dispatcher):
        def has_imdb_lookup(self, _cfg: Any, _kind: Any) -> bool:
            return False

        async def identify_from_imdb(self, *a: Any, **kw: Any) -> MetadataResult | None:
            self.calls.append("identify_from_imdb")
            return None

    dispatcher = _NoLookup()
    app = _make_app(db, dispatcher=dispatcher)
    app.state.thediscdb = _FakeStore(_thediscdb_match())
    with TestClient(app) as client:
        r = client.post(
            "/api/ripper/identify",
            json={"drive_id": "drv_x", "scan_result": _scan_dict_with_hash()},
            headers=_SERVICE_AUTH,
        )
    out = r.json()
    assert r.status_code == 200, r.text
    # The keyless community database is still consulted (it needs no key, so it
    # is the one source this install has); only the fuzzy title search, which
    # would outrank an exact content-hash match, is skipped.
    assert dispatcher.calls == ["identify_from_fingerprint"]
    assert out["status"] == "identified"
    assert (out["title"], out["year"], out["media_type"]) == ("Round Midnight", 1986, "movie")
    assert out["metadata_json"]["identity"]["provider"] == "thediscdb"
    assert out["metadata_json"]["identity"]["external_ids"]["imdb"] == "tt0090557"
    assert "thediscdb" in out["metadata_json"]["provider_raw"]


def test_identify_keyless_install_still_reaches_the_community_database() -> None:
    """A keyless install (no TMDb/OMDb key) has exactly one usable online
    source: the community CRC64 database, which needs no key. Returning the
    slug-derived release title straight away skipped it on the installs that
    have nothing else, so its hit must still win."""
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config(block_on_miss=True, thediscdb_enabled=True)]

    class _NoLookup(_Dispatcher):
        def has_imdb_lookup(self, _cfg: Any, _kind: Any) -> bool:
            return False

    dispatcher = _NoLookup(
        fingerprint_result=MetadataResult(title="Round Midnight", year=1986, kind="movie", provider="arm_server")
    )
    app = _make_app(db, dispatcher=dispatcher)
    app.state.thediscdb = _FakeStore(_thediscdb_match())
    scan = _scan_dict_with_hash()
    scan["fingerprints"].append({"algo": "crc64", "value": "0123456789abcdef"})
    with TestClient(app) as client:
        r = client.post(
            "/api/ripper/identify",
            json={"drive_id": "drv_x", "scan_result": scan},
            headers=_SERVICE_AUTH,
        )
    out = r.json()
    assert r.status_code == 200, r.text
    # The fingerprint answered, so the fuzzy title search never ran.
    assert dispatcher.calls == ["identify_from_fingerprint"]
    assert out["metadata_json"]["identity"]["provider"] == "arm_server"
    assert (out["title"], out["year"]) == ("Round Midnight", 1986)


def test_identify_thediscdb_exact_miss_falls_through_to_fuzzy_identify() -> None:
    """A source exists but does not know the id (review focus 1): fuzzy identify runs."""
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config(block_on_miss=True, thediscdb_enabled=True)]

    class _ExactMiss(_Dispatcher):
        def has_imdb_lookup(self, _cfg: Any, _kind: Any) -> bool:
            return True

        async def identify_from_imdb(self, *a: Any, **kw: Any) -> MetadataResult | None:
            return None

    dispatcher = _ExactMiss(MetadataResult(title="Iron Man", year=2008, kind="movie", provider="tmdb"))
    app = _make_app(db, dispatcher=dispatcher)
    app.state.thediscdb = _FakeStore(_thediscdb_match())
    with TestClient(app) as client:
        r = client.post(
            "/api/ripper/identify",
            json={"drive_id": "drv_x", "scan_result": _scan_dict_with_hash()},
            headers=_SERVICE_AUTH,
        )
    assert r.status_code == 200, r.text
    assert r.json()["title"] == "Iron Man"
    assert dispatcher.received_kwargs  # identify() was called


def test_identify_thediscdb_release_without_a_title_falls_through_to_fuzzy_identify() -> None:
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config(block_on_miss=True, thediscdb_enabled=True)]

    class _NoLookup(_Dispatcher):
        def has_imdb_lookup(self, _cfg: Any, _kind: Any) -> bool:
            return False

    dispatcher = _NoLookup(MetadataResult(title="Iron Man", year=2008, kind="movie", provider="tmdb"))
    app = _make_app(db, dispatcher=dispatcher)
    app.state.thediscdb = _FakeStore(
        DiscMatch(
            kind="movie",
            title_slug="",
            release_slug="r",
            disc={"Titles": []},
            metadata={"ExternalIds": {"Imdb": "tt1"}},
            release={},
        )
    )
    with TestClient(app) as client:
        r = client.post(
            "/api/ripper/identify",
            json={"drive_id": "drv_x", "scan_result": _scan_dict_with_hash()},
            headers=_SERVICE_AUTH,
        )
    assert r.status_code == 200, r.text
    assert r.json()["title"] == "Iron Man"
    assert dispatcher.received_kwargs  # identify() was called


def test_identify_miss_title_uses_the_bdmt_hint_but_not_the_label_hint() -> None:
    def _miss(scan: dict[str, Any], **cfg: Any) -> str:
        db = FakeSession()
        db.rows["drives"] = [_drive()]
        db.rows["config"] = [_config(block_on_miss=True, **cfg)]
        app = _make_app(db, dispatcher=_Dispatcher(None))
        with TestClient(app) as client:
            r = client.post(
                "/api/ripper/identify", json={"drive_id": "drv_x", "scan_result": scan}, headers=_SERVICE_AUTH
            )
        assert r.status_code == 200 and r.json()["status"] == "awaiting_review"
        return str(r.json()["title"])

    bd = _scan_dict("bluray")
    bd["volume_label"] = "THE_OFFICE_S1_D2"
    bd["bd_meta"] = {"name": "The Office: Season One"}
    assert _miss(bd) == "The Office: Season One"  # the disc's name as written
    assert _miss(bd, disc_hint_sources=["label"]) == "THE OFFICE S1 D2"  # bd_title off: gate
    dvd = _scan_dict()
    dvd["volume_label"] = "THE_OFFICE_S1_D2"
    assert _miss(dvd) == "THE OFFICE S1 D2"


def test_identify_miss_title_prefers_release_then_label() -> None:
    """Miss title: TheDiscDB release title → cleaned label (with every hint off)."""
    # 1. Release title beats the raw label when every lookup misses.
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config(block_on_miss=True, thediscdb_enabled=True, disc_hint_sources=[])]

    class _AllMiss:
        last_attempts: list[dict[str, Any]] = []

        def has_imdb_lookup(self, _cfg: Any, _kind: Any) -> bool:
            return True

        async def identify_from_imdb(self, *a: Any, **kw: Any) -> MetadataResult | None:
            return None

        async def identify(self, *a: Any, **kw: Any) -> MetadataResult | None:
            return None

    app = _make_app(db, dispatcher=_AllMiss())
    app.state.thediscdb = _FakeStore(_thediscdb_match())
    with TestClient(app) as client:
        r = client.post(
            "/api/ripper/identify",
            json={"drive_id": "drv_x", "scan_result": _scan_dict_with_hash()},
            headers=_SERVICE_AUTH,
        )
    assert r.status_code == 200 and r.json()["status"] == "awaiting_review"
    assert r.json()["title"] == "Round Midnight"
    # 2. With every hint off and no match, the label is the last resort (review focus 3).
    db2 = FakeSession()
    db2.rows["drives"] = [_drive()]
    db2.rows["config"] = [_config(block_on_miss=True, disc_hint_sources=[])]
    app2 = _make_app(db2, dispatcher=_Dispatcher(None))
    with TestClient(app2) as client:
        r2 = client.post(
            "/api/ripper/identify", json={"drive_id": "drv_x", "scan_result": _scan_dict()}, headers=_SERVICE_AUTH
        )
    assert r2.json()["title"] == "MY DISC"


# --- identify: auto-apply switches off -----------------------------------------


def _identify_with(db: FakeSession, result: MetadataResult, scan: dict[str, Any], hub: _Hub | None = None) -> Any:
    app = _make_app(db, dispatcher=_Dispatcher(result), hub=hub)
    with TestClient(app) as client:
        return client.post(
            "/api/ripper/identify", json={"drive_id": "drv_x", "scan_result": scan}, headers=_SERVICE_AUTH
        )


def _suggestion_db(**cfg: Any) -> FakeSession:
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config(**cfg)]
    db.rows["rip_presets"] = [_movie_preset()]
    return db


def test_identify_movie_hit_with_auto_apply_off_is_held_as_a_suggestion() -> None:
    """movie_auto_apply off + a confident movie hit -> the hit is stored, not
    applied; the disc parks in AWAITING_REVIEW with no countdown, keeps the
    miss title and the unidentified flag, persists its review tracks and
    emits rip.awaiting_review. Only `media_type` is taken from the hit, as
    the routing key the review tracks' preset is resolved through."""
    db = _suggestion_db(movie_auto_apply=False)
    result = MetadataResult(
        title="Iron Man", year=2008, kind="movie", payload={"id": 1726, "poster_path": "/abc.jpg"}, provider="tmdb"
    )
    hub = _Hub()
    r = _identify_with(db, result, _scan_dict(), hub)
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["status"] == "awaiting_review"
    assert out["wait_start_time"] is None
    assert out["title"] == "MY_DISC"  # the miss title, not the hit
    assert out.get("year") is None and out.get("poster_url") is None
    # The routing media type IS taken, so _persist_review_tracks below resolves
    # the preset of the session this disc will rip into rather than the
    # never-identified default; accept never re-persists these rows.
    assert out["media_type"] == "movie"
    assert out["metadata_json"].get("identity") is None
    assert out["metadata_json"]["flags"]["unidentified"] is True
    s = out["metadata_json"]["identity_suggestion"]
    assert (s["provider"], s["title"], s["year"], s["kind"]) == ("tmdb", "Iron Man", 2008, "movie")
    assert s["poster_url"] == "https://image.tmdb.org/t/p/w500/abc.jpg"
    assert any(e["event_type"] == "rip.awaiting_review" for e in hub.events)
    tracks = [row for row in db.added if type(row).__name__ == "Track"]
    assert {t.source_ref for t in tracks} == {"1"}


def test_identify_auto_apply_off_routes_review_tracks_through_the_hit() -> None:
    """The held hit's kind is the routing key: `session_routes` is keyed on
    (media_type, disc_type) and SKIPPED entirely when media_type is None, so
    leaving it unset made the review tracks carry the never-identified
    default preset's keep/drop defaults -- and accept never re-persists them,
    so the operator would rip that wrong set."""
    db = _suggestion_db(movie_auto_apply=False)
    db.rows["rip_presets"].append(
        RipPreset(
            id="rpr_test_main_only",
            name="Main feature only",
            media_type=MediaType.MOVIE,
            is_builtin=False,
            track_selection=TrackSelection.MAIN_FEATURE,
            output_mode=OutputMode.TRACKS,
        )
    )
    db.rows["sessions"] = [
        Session(
            id="ses_movies",
            name="Movies",
            media_type=MediaType.MOVIE,
            is_builtin=False,
            rip_preset_id="rpr_test_main_only",
            output_path_template="{title}",
        )
    ]
    db.rows["session_routes"] = [
        SessionRoute(media_type=MediaType.MOVIE, disc_type=DiscType.DVD, session_id="ses_movies")
    ]
    scan = _scan_dict()
    scan["titles"] = [{"index": 1, "duration_seconds": 4200}, {"index": 2, "duration_seconds": 300}]
    result = MetadataResult(title="Iron Man", year=2008, kind="movie", payload={}, provider="tmdb")
    r = _identify_with(db, result, scan)
    assert r.status_code == 200, r.text
    tracks = [row for row in db.added if type(row).__name__ == "Track"]
    # The routed session's MAIN_FEATURE preset drops the 5-minute extra; the
    # disc-type default (ALL_TRACKS) would have kept both.
    assert {t.source_ref: t.excluded for t in tracks} == {"1": False, "2": True}
    preset_claims = r.json()["metadata_json"]["identity_claims"]["sources"]["preset"]["tracks"]
    assert {ref: c["selected"] for ref, c in preset_claims.items()} == {"1": True, "2": False}


def test_identify_hold_for_review_with_auto_apply_off_has_no_countdown() -> None:
    db = _suggestion_db(hold_for_review=True, movie_auto_apply=False)
    result = MetadataResult(title="Iron Man", year=2008, kind="movie", payload={}, provider="tmdb")
    out = _identify_with(db, result, _scan_dict()).json()
    assert out["status"] == "awaiting_review"
    assert out["wait_start_time"] is None
    assert out["metadata_json"]["identity_suggestion"]["title"] == "Iron Man"
    tracks = {id(row) for row in db.added if type(row).__name__ == "Track"}
    assert len(tracks) == len(_scan_dict()["titles"])  # persisted once, not twice


def test_identify_tv_hit_follows_the_episode_switch() -> None:
    db = _suggestion_db(episode_auto_apply=False, movie_auto_apply=True)
    result = MetadataResult(title="Lost", year=2004, kind="tv", payload={"id": 123}, provider="tvmaze")
    out = _identify_with(db, result, _scan_dict()).json()
    assert out["status"] == "awaiting_review" and out["wait_start_time"] is None
    assert out["media_type"] == "tv"  # the routing key, see the movie case
    assert out["metadata_json"]["identity_suggestion"]["kind"] == "tv"


def test_identify_music_hit_with_auto_apply_off_keeps_disc_number_unset() -> None:
    db = _suggestion_db(music_auto_apply=False)
    result = MetadataResult(title="Album", year=1999, kind="music", payload={"disc": 2}, provider="musicbrainz")
    out = _identify_with(db, result, _scan_dict("cd")).json()
    assert out["status"] == "awaiting_review"
    assert out.get("disc_number") is None
    assert out["metadata_json"]["identity_suggestion"]["payload"]["disc"] == 2


def test_identify_switch_off_for_another_kind_still_applies_this_one() -> None:
    db = _suggestion_db(music_auto_apply=False, episode_auto_apply=False)
    result = MetadataResult(title="Iron Man", year=2008, kind="movie", payload={}, provider="tmdb")
    out = _identify_with(db, result, _scan_dict()).json()
    assert out["status"] == "identified" and out["title"] == "Iron Man"
    assert out["metadata_json"].get("identity_suggestion") is None


def test_identify_ambiguous_fuzzy_cd_hit_is_held_even_with_music_auto_apply_on(
    caplog: pytest.LogCaptureFixture,
) -> None:
    db = _suggestion_db(music_auto_apply=True)
    cands = [{"id": "a", "title": "Album", "date": "1999", "artist": "X"}, {"id": "b", "title": "Album (Deluxe)"}]
    result = MetadataResult(
        title="Album",
        year=1999,
        kind="music",
        payload={"toc_candidates": cands},
        match=MatchKind.TRACK_LAYOUT,
        provider="musicbrainz",
    )
    with caplog.at_level(logging.INFO, logger="arm_backend.job_events"):
        out = _identify_with(db, result, _scan_dict("cd")).json()
    assert "(several releases fit the track layout)" in caplog.text
    assert "auto-apply off" not in caplog.text
    assert out["status"] == "awaiting_review"
    assert out["wait_start_time"] is None
    assert out["metadata_json"]["identity_suggestion"]["title"] == "Album"
    assert out["metadata_json"].get("identity") is None


def test_identify_single_fuzzy_cd_hit_is_applied_with_music_auto_apply_on() -> None:
    db = _suggestion_db(music_auto_apply=True)
    result = MetadataResult(
        title="Album", year=1999, kind="music", match=MatchKind.TRACK_LAYOUT, provider="musicbrainz"
    )
    out = _identify_with(db, result, _scan_dict("cd")).json()
    assert out["status"] == "identified" and out["title"] == "Album"
    assert out["metadata_json"].get("identity_suggestion") is None


# --- rip-start carries the scan's minimum title length (#647) ---------------


def _floor_of(db: FakeSession, endpoint: str = "rip-start") -> Any:
    with TestClient(_make_app(db)) as client:
        r = client.post(f"/api/ripper/jobs/job_01JZXR7K3M5Q8N4VWA00000001/{endpoint}", headers=_OWNER_HEADERS)
    assert r.status_code == 200, r.text
    return r.json()["min_title_length_seconds"]


def test_rip_start_returns_the_minimum_the_scan_listed_titles_with() -> None:
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config()]
    db.rows["config"][0].min_title_length_seconds = 300
    scan = {**_scan_dict(), "min_title_length_seconds": 60}
    db.rows["jobs"] = [_job(status=JobStatus.RIPPING, meta={"scan_result": scan})]
    db.rows["tracks"] = [_track("trk_1", status=TrackStatus.QUEUED)]
    assert _floor_of(db) == 60


def test_rip_start_falls_back_to_the_configured_minimum_for_an_older_scan() -> None:
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config()]
    db.rows["config"][0].min_title_length_seconds = 90
    db.rows["jobs"] = [_job(status=JobStatus.RIPPING, meta={"scan_result": _scan_dict()})]
    db.rows["tracks"] = [_track("trk_1", status=TrackStatus.QUEUED)]
    assert _floor_of(db) == 90


def test_rip_start_without_a_config_row_uses_the_env_seed() -> None:
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["jobs"] = [_job(status=JobStatus.RIPPING)]
    db.rows["tracks"] = [_track("trk_1", status=TrackStatus.QUEUED)]
    assert _floor_of(db) == 120


def test_resume_returns_the_minimum_the_scan_listed_titles_with() -> None:
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    scan = {**_scan_dict(), "min_title_length_seconds": 45}
    db.rows["jobs"] = [_job(status=JobStatus.RIPPING, meta={"scan_result": scan})]
    db.rows["tracks"] = [_track("trk_1", status=TrackStatus.QUEUED)]
    assert _floor_of(db, "resume") == 45


def _start_held_with_an_unticked_title(db: FakeSession, method: RipMethod) -> Track:
    db.rows["drives"] = [_drive()]
    scan = _titled_scan({1: 7200, 2: 7200})
    db.rows["jobs"] = [_job(status=JobStatus.AWAITING_REVIEW, meta={"scan_result": scan}, rip_method=method)]
    unticked = _track("trk_2", status=TrackStatus.QUEUED, index=2)
    unticked.excluded = True
    db.rows["tracks"] = [_track("trk_1", status=TrackStatus.QUEUED), unticked]
    return unticked


@pytest.mark.parametrize("method", [RipMethod.AUTO, RipMethod.PER_TITLE])
def test_rip_start_existing_tracks_per_title_skips_the_unticked_titles(method: RipMethod) -> None:
    """The countdown's auto-start reaches rip-start without the operator's Start; the unticked title is SKIPPED
    in what the ripper receives, and a repeat call changes nothing."""
    db = FakeSession()
    unticked = _start_held_with_an_unticked_title(db, method)
    for _ in range(2):
        with TestClient(_make_app(db)) as client:
            r = client.post("/api/ripper/jobs/job_01JZXR7K3M5Q8N4VWA00000001/rip-start", headers=_OWNER_HEADERS)
        assert r.status_code == 200
        assert {t["id"]: t["status"] for t in r.json()["tracks"]} == {"trk_1": "queued", "trk_2": "skipped"}
        assert r.json()["rip_invocation"] == "per_title"
    assert unticked.status == TrackStatus.SKIPPED


def test_rip_start_existing_tracks_mkv_all_keeps_the_unticked_titles_queued() -> None:
    db = FakeSession()
    unticked = _start_held_with_an_unticked_title(db, RipMethod.MKV_ALL)
    with TestClient(_make_app(db)) as client:
        r = client.post("/api/ripper/jobs/job_01JZXR7K3M5Q8N4VWA00000001/rip-start", headers=_OWNER_HEADERS)
    assert r.status_code == 200
    assert r.json()["rip_invocation"] == "mkv_all"
    assert unticked.status == TrackStatus.QUEUED


def test_rip_start_keeps_the_invocation_an_earlier_start_chose_whatever_the_settings_say() -> None:
    db = FakeSession()
    unticked = _start_held_with_an_unticked_title(db, RipMethod.PER_TITLE)
    job = db.rows["jobs"][0]
    job.rip_invocation = RipInvocation.MKV_ALL
    db.rows["config"] = [_config()]
    with TestClient(_make_app(db)) as client:
        r = client.post("/api/ripper/jobs/job_01JZXR7K3M5Q8N4VWA00000001/rip-start", headers=_OWNER_HEADERS)
    assert r.status_code == 200
    assert r.json()["rip_invocation"] == "mkv_all"
    assert unticked.status == TrackStatus.QUEUED


def test_rip_complete_done_and_skipped_is_ripped_not_partial(monkeypatch: pytest.MonkeyPatch) -> None:
    db = FakeSession()
    db.rows["jobs"] = [_job(status=JobStatus.RIPPING)]
    db.rows["drives"] = [_drive()]
    db.rows["tracks"] = [_track("t1", status=TrackStatus.DONE), _track("t2", status=TrackStatus.SKIPPED, index=2)]
    r = _rip_complete(db, _Hub(), monkeypatch)
    assert r.status_code == 200
    assert r.json()["status"] == "ripped"


def test_the_ripper_job_response_carries_the_jobs_rip_method_and_invocation() -> None:
    """A JobView built outside the list/detail views (here the ripper's get_job response) reports what the job
    recorded."""
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["jobs"] = [
        _job(status=JobStatus.RIPPING, rip_method=RipMethod.AUTO, rip_invocation=RipInvocation.PER_TITLE)
    ]
    with TestClient(_make_app(db)) as client:
        r = client.get("/api/ripper/jobs/job_01JZXR7K3M5Q8N4VWA00000001", headers=_SERVICE_AUTH)
    assert r.json()["rip_method"] == "auto"
    assert r.json()["rip_invocation"] == "per_title"


def test_a_job_view_built_for_an_event_carries_the_jobs_rip_method_and_invocation() -> None:
    view = JobView.model_validate(
        _job(status=JobStatus.RIPPING, rip_method=RipMethod.PER_TITLE, rip_invocation=RipInvocation.PER_TITLE)
    )
    assert (view.rip_method, view.rip_invocation) == (RipMethod.PER_TITLE, RipInvocation.PER_TITLE)


# --- job log context ----------------------------------------------------------

_JOB_ID = "job_01JZXR7K3M5Q8N4VWA00000001"


class _LoggingHub(_Hub):
    """A hub that logs on every emit, so a test sees the context the handler was in."""

    async def emit(self, topic: str, event_type: str, payload: dict[str, Any], **kw: Any) -> None:
        logging.getLogger("arm_backend.test_hub").info("emitted %s", event_type)
        await super().emit(topic, event_type, payload, **kw)


def _assert_all_in_job_context(job_log: LineCapture, job_id: str) -> None:
    emitted = job_log.lines(logger_prefix="arm_backend")
    assert emitted
    assert {line["job_id"] for line in emitted} == {job_id}
    assert not [line["msg"] for line in emitted if "job_id=" in line["msg"]]


def test_identify_logs_in_the_new_jobs_context_and_emits_resolved(job_log: LineCapture) -> None:
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config()]
    result = MetadataResult(title="Iron Man", year=2008, kind="movie", payload={})
    result.provider = "tmdb"
    dispatcher = _Dispatcher(
        result,
        attempts=[{"source": "tmdb", "step": "title", "kind": "movie", "outcome": "hit", "detail": "Iron Man"}],
    )
    with TestClient(_make_app(db, dispatcher=dispatcher)) as client:
        r = client.post(
            "/api/ripper/identify", json={"drive_id": "drv_x", "scan_result": _scan_dict()}, headers=_SERVICE_AUTH
        )
    job_id = r.json()["id"]
    assert job_log.lines(logger_prefix="arm_backend.identify_flow") == []
    [resolved] = job_log.lines(event="identify.resolved")
    assert resolved["job_id"] == job_id
    assert resolved["fields"]["provider"] == "tmdb"
    assert resolved["fields"]["method"] == "title"
    assert resolved["fields"]["media_type"] == "movie"
    assert job_log.lines(event="identify.missed") == []
    assert not any(line["msg"].startswith("identify job_id=") for line in job_log.lines())


def test_identify_resolved_without_a_matching_attempt_names_the_release(job_log: LineCapture) -> None:
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config()]
    result = MetadataResult(title="Iron Man", year=2008, kind="movie", payload={})
    with TestClient(_make_app(db, dispatcher=_Dispatcher(result))) as client:
        client.post(
            "/api/ripper/identify", json={"drive_id": "drv_x", "scan_result": _scan_dict()}, headers=_SERVICE_AUTH
        )
    [resolved] = job_log.lines(event="identify.resolved")
    assert resolved["fields"]["provider"] == "unknown"
    assert resolved["fields"]["method"] == "release"


def test_identify_miss_emits_missed_with_the_attempt_reason(job_log: LineCapture) -> None:
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config(block_on_miss=True)]
    attempts = [
        {"source": "tmdb", "step": "title", "kind": "movie", "outcome": "miss", "detail": "MY_DISC"},
        {
            "source": "musicbrainz",
            "step": "disc_id",
            "kind": "music",
            "outcome": "miss",
            "detail": "no release fits the track layout",
        },
    ]
    with TestClient(_make_app(db, dispatcher=_Dispatcher(None, attempts=attempts))) as c:
        r = c.post(
            "/api/ripper/identify", json={"drive_id": "drv_x", "scan_result": _scan_dict("cd")}, headers=_SERVICE_AUTH
        )
    assert r.json()["status"] == "identified"
    [missed] = job_log.lines(event="identify.missed")
    assert missed["job_id"] == r.json()["id"]
    assert missed["fields"] == {"provider": "musicbrainz", "reason": "no release fits the track layout"}
    assert job_log.lines(event="identify.resolved") == []


def test_identify_miss_without_attempts_reports_no_source(job_log: LineCapture) -> None:
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config(block_on_miss=True)]
    with TestClient(_make_app(db, dispatcher=_Dispatcher(None))) as client:
        client.post(
            "/api/ripper/identify", json={"drive_id": "drv_x", "scan_result": _scan_dict()}, headers=_SERVICE_AUTH
        )
    [missed] = job_log.lines(event="identify.missed")
    assert missed["fields"] == {"provider": None, "reason": "no source answered"}


def test_identify_miss_unblocked_emits_missed_for_the_placeholder_rip(job_log: LineCapture) -> None:
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config(block_on_miss=False)]
    with TestClient(_make_app(db, dispatcher=_Dispatcher(None))) as client:
        r = client.post(
            "/api/ripper/identify", json={"drive_id": "drv_x", "scan_result": _scan_dict()}, headers=_SERVICE_AUTH
        )
    assert r.json()["status"] == "identified"
    [missed] = job_log.lines(event="identify.missed")
    assert missed["job_id"] == r.json()["id"]
    assert missed["msg"].endswith("ripping as unidentified")


def test_rip_start_logs_in_the_jobs_context(job_log: LineCapture) -> None:
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["jobs"] = [_job(status=JobStatus.IDENTIFIED, meta={"scan_result": _scan_dict()})]
    db.rows["tracks"] = []
    db.rows["rip_presets"] = [_movie_preset()]
    hub = _LoggingHub()
    with TestClient(_make_app(db, hub=hub)) as client:
        with _patch_rip_selection([_track("trk_new", status=TrackStatus.QUEUED)]):
            r = client.post(f"/api/ripper/jobs/{_JOB_ID}/rip-start", headers=_OWNER_HEADERS)
    assert r.status_code == 200
    assert any(e["event_type"] == "rip.started" for e in hub.events)
    _assert_all_in_job_context(job_log, _JOB_ID)


def test_resume_logs_in_the_jobs_context(job_log: LineCapture) -> None:
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["jobs"] = [_job(status=JobStatus.RIPPING)]
    db.rows["tracks"] = []
    db.rows["rip_presets"] = [_movie_preset()]
    with TestClient(_make_app(db, hub=_LoggingHub())) as client:
        r = client.post(f"/api/ripper/jobs/{_JOB_ID}/resume", headers=_OWNER_HEADERS)
    assert r.status_code == 200
    _assert_all_in_job_context(job_log, _JOB_ID)


def test_recovery_abandon_logs_in_the_jobs_context(job_log: LineCapture) -> None:
    db = FakeSession()
    db.rows["jobs"] = [_job(status=JobStatus.AWAITING_REVIEW)]
    with TestClient(_make_app(db, hub=_LoggingHub())) as client:
        r = client.post(f"/api/ripper/jobs/{_JOB_ID}/recovery-abandon", headers=_SERVICE_AUTH)
    assert r.status_code == 200
    _assert_all_in_job_context(job_log, _JOB_ID)


def test_update_track_logs_in_the_job_and_track_context(job_log: LineCapture) -> None:
    db = FakeSession()
    app = _track_app(db, _track("trk_1", status=TrackStatus.IN_PROGRESS), hub=_LoggingHub())
    with TestClient(app) as client:
        r = client.patch("/api/ripper/tracks/trk_1", json={"status": "done"}, headers=_OWNER_HEADERS)
    assert r.status_code == 200
    _assert_all_in_job_context(job_log, _JOB_ID)
    assert {line["track_id"] for line in job_log.lines(logger_prefix="arm_backend")} == {"trk_1"}


def test_rip_complete_logs_in_the_jobs_context(monkeypatch: pytest.MonkeyPatch, job_log: LineCapture) -> None:
    db = FakeSession()
    db.rows["jobs"] = [_job(status=JobStatus.RIPPING)]
    db.rows["drives"] = [_drive()]
    db.rows["tracks"] = [_track("t1", status=TrackStatus.DONE)]
    r = _rip_complete(db, _LoggingHub(), monkeypatch)
    assert r.status_code == 200
    _assert_all_in_job_context(job_log, _JOB_ID)


def test_identify_flow_warnings_carry_the_new_jobs_context(job_log: LineCapture) -> None:
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config()]
    body = {"drive_id": "drv_x", "scan_result": _scan_dict("cd"), "pending_session_id": "ses_gone"}
    with TestClient(_make_app(db, dispatcher=_Dispatcher(None))) as client:
        r = client.post("/api/ripper/identify", json=body, headers=_SERVICE_AUTH)
    [warning] = job_log.lines(logger_prefix="arm_backend.identify_flow", level="warning")
    assert warning["job_id"] == r.json()["id"]


def test_identify_music_hit_names_the_artist(job_log: LineCapture) -> None:
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["config"] = [_config()]
    result = MetadataResult(
        title="The Essential Electric Light Orchestra",
        year=2011,
        kind="music",
        payload={"artist": "Electric Light Orchestra"},
        provider="musicbrainz",
    )
    attempts = [{"source": "musicbrainz", "step": "disc_id", "kind": "music", "outcome": "hit", "detail": "x"}]
    with TestClient(_make_app(db, dispatcher=_Dispatcher(result, attempts=attempts))) as client:
        client.post(
            "/api/ripper/identify", json={"drive_id": "drv_x", "scan_result": _scan_dict("cd")}, headers=_SERVICE_AUTH
        )
    [resolved] = job_log.lines(event="identify.resolved")
    assert resolved["fields"]["artist"] == "Electric Light Orchestra"
    assert resolved["msg"] == (
        "identified: Electric Light Orchestra - The Essential Electric Light Orchestra (2011), MusicBrainz disc ID"
    )


def test_rip_start_leaves_the_info_line_to_the_rippers_rip_started(job_log: LineCapture) -> None:
    db = FakeSession()
    db.rows["drives"] = [_drive()]
    db.rows["jobs"] = [_job(status=JobStatus.IDENTIFIED, meta={"scan_result": _scan_dict()})]
    db.rows["tracks"] = []
    db.rows["rip_presets"] = [_movie_preset()]
    with TestClient(_make_app(db, hub=_LoggingHub())) as client:
        with _patch_rip_selection([_track("trk_new", status=TrackStatus.QUEUED)]):
            r = client.post(f"/api/ripper/jobs/{_JOB_ID}/rip-start", headers=_OWNER_HEADERS)
    assert r.status_code == 200
    assert not [
        line for line in job_log.lines(logger_prefix="arm_backend.routers.ripper") if "rip-start" in line["msg"]
    ]


def test_rip_complete_leaves_the_info_line_to_rip_completed(
    monkeypatch: pytest.MonkeyPatch, job_log: LineCapture
) -> None:
    db = FakeSession()
    db.rows["jobs"] = [_job(status=JobStatus.RIPPING)]
    db.rows["drives"] = [_drive()]
    db.rows["tracks"] = [_track("t1", status=TrackStatus.DONE)]
    assert _rip_complete(db, _Hub(), monkeypatch).status_code == 200
    assert [line["event"] for line in job_log.lines(logger_prefix="arm_backend.routers.ripper")] == []
    assert len(job_log.lines(event="rip.completed")) == 1


def test_rip_complete_survives_a_failing_milestone_log(monkeypatch: pytest.MonkeyPatch, job_log: LineCapture) -> None:
    def _boom(*_a: Any) -> None:
        raise RuntimeError("log bug")

    monkeypatch.setattr(ripper_router.job_events, "log_rip_completed", _boom)
    db = FakeSession()
    db.rows["jobs"] = [_job(status=JobStatus.RIPPING)]
    db.rows["drives"] = [_drive()]
    db.rows["tracks"] = [_track("t1", status=TrackStatus.DONE)]
    hub = _Hub()
    r = _rip_complete(db, hub, monkeypatch)
    assert r.status_code == 200 and r.json()["status"] == "ripped"
    assert any(e["event_type"] == "rip.completed" for e in hub.events)
    assert job_log.lines(level="error")[-1]["msg"] == "could not log the rip.completed milestone"
