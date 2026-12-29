"""End-to-end tests for the `/api/transcoder/*` endpoints.

Uses the same FakeSession + TestClient pattern as the other router tests.
Service-token auth (no JWT plumbing required).
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, AsyncIterator


import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from arm_backend.config import staging_root
from arm_backend.db import get_session
from arm_backend.handbrake_schema_store import SchemaStore
from arm_backend.routers import transcoder as transcoder_router
from arm_backend.routers.images import ImageTooLarge, ImageUnavailable
from arm_backend.ws import WSHub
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
    RipPreset,
    Session,
    SessionApplication,
    SessionApplicationStatus,
    StageStatus,
    Track,
    TrackKind,
    TrackSelection,
    TrackStage,
    TrackStatus,
    TranscodePreset,
    TranscodeTask,
    TranscodeTaskStatus,
    TranscodeTool,
)
from arm_common.enums import DeinterlaceBehaviour, HwDecodeBehaviour, MusicCoverMaxSize, MusicCoverSize
from arm_common.transcode_behaviours import IMPORT_START_BEHAVIOURS
from tests._fakes import FakeSession
from tests._hb_schema import fixture_schema
from tests._logs import LineCapture, log_commits
from tests._settle_hooks import assert_both_hooks_ran, record_settle_hooks

_HOSTNAME = "arm-transcode-abc123"
_SERVICE_AUTH = {"Authorization": "Bearer tok-service", "X-ARM-Hostname": _HOSTNAME}
_JOB = "job_01JZXR7K3M5Q8N4VWA00000001"


def _stage_row(status: StageStatus = StageStatus.STAGED) -> TrackStage:
    dest = staging_root(transcoder_router.request_settings()) / _JOB / "title_t01.mkv"
    return TrackStage(
        id="stg_1",
        track_id="trk_1",
        job_id=_JOB,
        status=status,
        source_path=f"/raw/{_JOB}/title_t01.mkv",
        dest_path=str(dest),
    )


def _seed(db: FakeSession, *, task_status: TranscodeTaskStatus = TranscodeTaskStatus.QUEUED) -> None:
    db.rows["jobs"] = [
        Job(
            id="job_01JZXR7K3M5Q8N4VWA00000001",
            drive_id="drv_x",
            disc_type=DiscType.DVD,
            title="Iron Man",
            year=2008,
            status=JobStatus.RIPPED,
            metadata_json={},
        )
    ]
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
            preset_ref="H.265 MKV 1080p30",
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
            output_path="/raw/job_01JZXR7K3M5Q8N4VWA00000001/title_t01.mkv",
            attempts=0,
        )
    ]
    db.rows["session_applications"] = [
        SessionApplication(
            id="sap_x",
            session_id="ses_x",
            job_id="job_01JZXR7K3M5Q8N4VWA00000001",
            status=SessionApplicationStatus.QUEUED,
            overwrite=False,
        )
    ]
    db.rows["transcode_tasks"] = [
        TranscodeTask(
            id="txt_1",
            session_application_id="sap_x",
            source_track_id="trk_1",
            status=task_status,
            output_path="Iron Man (2008)/Iron Man - plex-1080p-h-265.mkv",
            attempts=0,
            progress_pct=0,
            claimed_by=_HOSTNAME if task_status == TranscodeTaskStatus.IN_PROGRESS else None,
            claim_heartbeat_at=datetime.now(UTC) if task_status == TranscodeTaskStatus.IN_PROGRESS else None,
        )
    ]
    db.rows["track_stages"] = [_stage_row()]


def _set_stage(db: FakeSession, status: StageStatus | None) -> None:
    """Replace the seeded STAGED row with one at `status`, or with none."""
    db.rows["track_stages"] = [] if status is None else [_stage_row(status)]


class _FakeRunner:
    def __init__(self) -> None:
        self.requested: list[str] = []

    def request_refresh_if_hash_differs(self, schema_hash: str) -> None:
        self.requested.append(schema_hash)


def _make_app(db: FakeSession, *, store: SchemaStore | None = None, runner: _FakeRunner | None = None) -> FastAPI:
    app = FastAPI()
    app.state.ws_hub = WSHub()
    app.state.handbrake_schema_store = store if store is not None else SchemaStore()
    if runner is not None:
        app.state.handbrake_schema_runner = runner
    app.include_router(transcoder_router.router)

    async def _override() -> AsyncIterator[FakeSession]:
        yield db

    app.dependency_overrides[get_session] = _override
    return app


def test_register_returns_bundle() -> None:
    db = FakeSession()
    _seed(db)
    app = _make_app(db)
    with TestClient(app) as client:
        r = client.post(
            "/api/transcoder/register",
            json={
                "task_id": "txt_1",
                "hostname": _HOSTNAME,
                "hw_caps": {"cpu_count": 8},
            },
            headers=_SERVICE_AUTH,
        )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["task"]["id"] == "txt_1"
    assert body["source_path"] == f"/staging/{_JOB}/title_t01.mkv"
    assert "raw_input_path" not in body
    assert body["transcode_preset"]["preset_ref"] == "H.265 MKV 1080p30"
    assert body["session"]["id"] == "ses_x"
    # A video job's track carries no music tags.
    assert body["music_tags"] is None


def test_register_returns_music_tags_for_a_cd_track() -> None:
    db = FakeSession()
    _seed(db)
    job = db.rows["jobs"][0]
    job.disc_type = DiscType.CD
    job.media_type = MediaType.MUSIC
    job.title = "OK Computer"
    job.year = 1997
    job.metadata_json = {
        "identity": {"provider": "musicbrainz", "external_ids": {"musicbrainz_release": "mb-rel-1"}},
        "music": {"artist": "Radiohead", "album": "OK Computer", "tracks": [{"title": "Airbag"}]},
    }
    db.rows["tracks"][0].kind = TrackKind.AUDIO_TRACK
    app = _make_app(db)
    with TestClient(app) as client:
        r = client.post(
            "/api/transcoder/register",
            json={"task_id": "txt_1", "hostname": _HOSTNAME, "hw_caps": {"cpu_count": 4}},
            headers=_SERVICE_AUTH,
        )
    assert r.status_code == 200, r.text
    assert r.json()["music_tags"] == {
        "artist": "Radiohead",
        "album_artist": "Radiohead",
        "album": "OK Computer",
        "title": "Airbag",
        "year": 1997,
        "genre": None,
        "disc_number": None,
        "track_number": 1,
        "track_total": 1,
        "musicbrainz_release_id": "mb-rel-1",
    }


def test_register_sends_the_track_genres_up_to_the_session_genre_limit() -> None:
    db = FakeSession()
    _seed(db)
    db.rows["sessions"][0].music_tag_fields = ["genre"]
    db.rows["sessions"][0].music_genre_limit = "2"
    job = db.rows["jobs"][0]
    job.disc_type = DiscType.CD
    job.media_type = MediaType.MUSIC
    job.metadata_json = {
        "music": {
            "genres": [{"name": "Alternative Rock"}],
            "tracks": [
                {"title": "Airbag", "genres": [{"name": "Electronic"}, {"name": "Art Rock"}, {"name": "Trip Hop"}]}
            ],
        }
    }
    db.rows["tracks"][0].kind = TrackKind.AUDIO_TRACK
    with TestClient(_make_app(db)) as client:
        r = client.post(
            "/api/transcoder/register",
            json={"task_id": "txt_1", "hostname": _HOSTNAME, "hw_caps": {"cpu_count": 4}},
            headers=_SERVICE_AUTH,
        )
    assert r.status_code == 200, r.text
    assert r.json()["music_tags"]["genre"] == ["Electronic", "Art Rock"]


def test_register_chooses_the_track_genres_by_the_session_minimal_usage() -> None:
    db = FakeSession()
    _seed(db)
    db.rows["sessions"][0].music_tag_fields = ["genre"]
    db.rows["sessions"][0].music_genre_min_usage = 90
    job = db.rows["jobs"][0]
    job.disc_type = DiscType.CD
    job.media_type = MediaType.MUSIC
    job.metadata_json = {
        "music": {
            "tracks": [
                {
                    "title": "Airbag",
                    "genres": [
                        {"name": "Acid Jazz", "votes": 10},
                        {"name": "Funk", "votes": 6},
                        {"name": "Electronic", "votes": 5},
                    ],
                }
            ],
        }
    }
    db.rows["tracks"][0].kind = TrackKind.AUDIO_TRACK
    with TestClient(_make_app(db)) as client:
        r = client.post(
            "/api/transcoder/register",
            json={"task_id": "txt_1", "hostname": _HOSTNAME, "hw_caps": {"cpu_count": 4}},
            headers=_SERVICE_AUTH,
        )
    assert r.status_code == 200, r.text
    assert r.json()["music_tags"]["genre"] == ["Acid Jazz"]


def test_register_sends_only_the_switched_on_tags() -> None:
    db = FakeSession()
    _seed(db)
    db.rows["sessions"][0].music_tag_fields = ["title", "track_number"]
    job = db.rows["jobs"][0]
    job.disc_type = DiscType.CD
    job.media_type = MediaType.MUSIC
    job.year = 1997
    job.metadata_json = {"music": {"artist": "Radiohead", "album": "OK Computer", "tracks": [{"title": "Airbag"}]}}
    db.rows["tracks"][0].kind = TrackKind.AUDIO_TRACK
    with TestClient(_make_app(db)) as client:
        r = client.post(
            "/api/transcoder/register",
            json={"task_id": "txt_1", "hostname": _HOSTNAME, "hw_caps": {"cpu_count": 4}},
            headers=_SERVICE_AUTH,
        )
    assert r.status_code == 200, r.text
    assert r.json()["music_tags"] == {
        "artist": None,
        "album_artist": None,
        "album": None,
        "title": "Airbag",
        "year": None,
        "genre": None,
        "disc_number": None,
        "track_number": 1,
        "track_total": None,
        "musicbrainz_release_id": None,
    }


_AUTO_COVER = "https://coverartarchive.org/release/rel-1/front-250"
_AUTO_COVER_FULL = "https://coverartarchive.org/release/rel-1/front-500"
_MANUAL_COVER = "https://posters.lan/mine.jpg"


def _seed_cd(db: FakeSession, *, poster_url: str | None = _AUTO_COVER, manual: str | None = None) -> None:
    _seed(db)
    job = db.rows["jobs"][0]
    job.disc_type = DiscType.CD
    job.media_type = MediaType.MUSIC
    job.poster_url = poster_url
    job.poster_url_manual = manual


def _stub_images(
    monkeypatch: pytest.MonkeyPatch,
    served: dict[str, tuple[bytes, str]],
    *,
    too_large: frozenset[str] = frozenset(),
    caps: list[int | None] | None = None,
) -> list[str]:
    """Serve `served` by URL through the image fetch the endpoint uses; a URL in
    `too_large` is over any cap, and every other URL is unavailable. `caps`
    collects the size cap of each fetch."""
    requested: list[str] = []

    async def fake_fetch(url: str, max_bytes: int | None = None) -> tuple[bytes, str]:
        requested.append(url)
        if caps is not None:
            caps.append(max_bytes)
        if url in too_large:
            raise ImageTooLarge
        if url not in served:
            raise ImageUnavailable("Image unavailable")
        return served[url]

    monkeypatch.setattr(transcoder_router, "fetch_allowed_image", fake_fetch)
    return requested


def _get_cover(db: FakeSession, task_id: str = "txt_1") -> Any:
    with TestClient(_make_app(db)) as client:
        return client.get(f"/api/transcoder/tasks/{task_id}/cover-art", headers=_SERVICE_AUTH)


def test_cover_art_serves_the_operator_override_first(monkeypatch: pytest.MonkeyPatch) -> None:
    db = FakeSession()
    _seed_cd(db, manual=_MANUAL_COVER)
    requested = _stub_images(
        monkeypatch, {_MANUAL_COVER: (b"MINE", "image/jpeg"), _AUTO_COVER_FULL: (b"AUTO", "image/jpeg")}
    )

    r = _get_cover(db)

    assert r.status_code == 200
    assert r.content == b"MINE"
    assert r.headers["content-type"] == "image/jpeg"
    assert requested == [_MANUAL_COVER]


def test_cover_art_falls_back_to_the_automatic_cover(monkeypatch: pytest.MonkeyPatch) -> None:
    db = FakeSession()
    _seed_cd(db, manual=_MANUAL_COVER)
    requested = _stub_images(monkeypatch, {_AUTO_COVER_FULL: (b"AUTO", "image/png")})

    r = _get_cover(db)

    assert r.status_code == 200
    assert r.content == b"AUTO"
    assert r.headers["content-type"] == "image/png"
    assert requested == [_MANUAL_COVER, _AUTO_COVER_FULL]


def test_cover_art_skips_an_image_type_the_files_cannot_embed(monkeypatch: pytest.MonkeyPatch) -> None:
    db = FakeSession()
    _seed_cd(db, manual=_MANUAL_COVER)
    _stub_images(monkeypatch, {_MANUAL_COVER: (b"WEBP", "image/webp"), _AUTO_COVER_FULL: (b"AUTO", "image/jpeg")})

    r = _get_cover(db)

    assert r.status_code == 200
    assert r.content == b"AUTO"


def test_cover_art_404_when_no_cover_can_be_fetched(monkeypatch: pytest.MonkeyPatch) -> None:
    db = FakeSession()
    _seed_cd(db, manual=_MANUAL_COVER)
    _stub_images(monkeypatch, {})

    r = _get_cover(db)

    assert r.status_code == 404
    assert r.json()["detail"] == "no cover art"


def test_cover_art_404_when_the_job_has_no_cover(monkeypatch: pytest.MonkeyPatch) -> None:
    db = FakeSession()
    _seed_cd(db, poster_url=None)
    requested = _stub_images(monkeypatch, {})

    assert _get_cover(db).status_code == 404
    assert requested == []


def test_cover_art_404_for_a_video_job(monkeypatch: pytest.MonkeyPatch) -> None:
    db = FakeSession()
    _seed(db)
    db.rows["jobs"][0].poster_url = "https://image.tmdb.org/t/p/w500/x.jpg"
    requested = _stub_images(monkeypatch, {"https://image.tmdb.org/t/p/w500/x.jpg": (b"P", "image/jpeg")})

    assert _get_cover(db).status_code == 404
    assert requested == []


def test_cover_art_comes_in_the_session_size(monkeypatch: pytest.MonkeyPatch) -> None:
    db = FakeSession()
    _seed_cd(db)
    db.rows["sessions"][0].music_cover_size = MusicCoverSize.PX_1200
    big = "https://coverartarchive.org/release/rel-1/front-1200"
    requested = _stub_images(monkeypatch, {big: (b"BIG", "image/jpeg"), _AUTO_COVER_FULL: (b"MID", "image/jpeg")})

    r = _get_cover(db)

    assert r.status_code == 200
    assert r.content == b"BIG"
    assert requested == [big]


def test_cover_art_404_when_the_cover_is_switched_off(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    db = FakeSession()
    _seed_cd(db)
    db.rows["sessions"][0].music_tag_fields = ["artist", "title"]
    requested = _stub_images(monkeypatch, {_AUTO_COVER_FULL: (b"AUTO", "image/jpeg")})

    with caplog.at_level(logging.INFO, logger="arm_backend.routers.transcoder"):
        r = _get_cover(db)

    # Told apart from "none could be fetched", in the response and in the log.
    assert r.status_code == 404
    assert r.json()["detail"] == "cover art switched off"
    assert f"cover art task_id=txt_1 skipped: switched off in session {db.rows['sessions'][0].id}" in caplog.messages
    assert requested == []


def test_cover_art_served_when_the_cover_is_switched_on(monkeypatch: pytest.MonkeyPatch) -> None:
    db = FakeSession()
    _seed_cd(db)
    db.rows["sessions"][0].music_tag_fields = ["cover"]
    _stub_images(monkeypatch, {_AUTO_COVER_FULL: (b"AUTO", "image/jpeg")})

    r = _get_cover(db)

    assert r.status_code == 200
    assert r.content == b"AUTO"


_CAA = "https://coverartarchive.org/release/rel-1/"


def test_cover_art_too_large_in_the_original_steps_down_to_the_next_size(monkeypatch: pytest.MonkeyPatch) -> None:
    db = FakeSession()
    _seed_cd(db)
    db.rows["sessions"][0].music_cover_size = MusicCoverSize.SOURCE
    requested = _stub_images(
        monkeypatch,
        {_CAA + "front-1200": (b"1200", "image/jpeg"), _AUTO_COVER_FULL: (b"500", "image/jpeg")},
        too_large=frozenset({_CAA + "front"}),
    )

    r = _get_cover(db)

    assert r.status_code == 200
    assert r.content == b"1200"
    assert requested == [_CAA + "front", _CAA + "front-1200"]


def test_cover_art_steps_down_as_far_as_it_must(monkeypatch: pytest.MonkeyPatch) -> None:
    db = FakeSession()
    _seed_cd(db)
    db.rows["sessions"][0].music_cover_size = MusicCoverSize.SOURCE
    requested = _stub_images(
        monkeypatch,
        {_AUTO_COVER: (b"250", "image/jpeg")},
        too_large=frozenset({_CAA + "front", _CAA + "front-1200", _AUTO_COVER_FULL}),
    )

    r = _get_cover(db)

    assert r.content == b"250"
    assert requested == [_CAA + "front", _CAA + "front-1200", _AUTO_COVER_FULL, _AUTO_COVER]


def test_cover_art_404_when_every_size_is_too_large(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    db = FakeSession()
    _seed_cd(db)
    db.rows["sessions"][0].music_cover_max_size = MusicCoverMaxSize.KB_500
    _stub_images(monkeypatch, {}, too_large=frozenset({_AUTO_COVER_FULL, _AUTO_COVER}))

    with caplog.at_level(logging.INFO, logger="arm_backend.routers.transcoder"):
        r = _get_cover(db)

    assert r.status_code == 404
    assert r.json()["detail"] == "no cover art"
    assert f"cover art task_id=txt_1 url={_AUTO_COVER} skipped: over 512000 bytes" in caplog.messages


def test_cover_art_original_of_a_type_it_cannot_embed_steps_down(monkeypatch: pytest.MonkeyPatch) -> None:
    db = FakeSession()
    _seed_cd(db)
    db.rows["sessions"][0].music_cover_size = MusicCoverSize.SOURCE
    _stub_images(monkeypatch, {_CAA + "front": (b"WEBP", "image/webp"), _CAA + "front-1200": (b"1200", "image/jpeg")})

    assert _get_cover(db).content == b"1200"


def test_cover_art_missing_cover_does_not_try_smaller_sizes(monkeypatch: pytest.MonkeyPatch) -> None:
    # A cover with no art has none in any size: no request per size.
    db = FakeSession()
    _seed_cd(db)
    db.rows["sessions"][0].music_cover_size = MusicCoverSize.SOURCE
    requested = _stub_images(monkeypatch, {_AUTO_COVER: (b"250", "image/jpeg")})

    assert _get_cover(db).status_code == 404
    assert requested == [_CAA + "front"]


def test_cover_art_override_too_large_gives_way_to_the_automatic_cover(monkeypatch: pytest.MonkeyPatch) -> None:
    db = FakeSession()
    _seed_cd(db, manual=_MANUAL_COVER)
    requested = _stub_images(
        monkeypatch, {_AUTO_COVER_FULL: (b"AUTO", "image/jpeg")}, too_large=frozenset({_MANUAL_COVER})
    )

    assert _get_cover(db).content == b"AUTO"
    assert requested == [_MANUAL_COVER, _AUTO_COVER_FULL]


@pytest.mark.parametrize(
    ("max_size", "cap"),
    [
        (None, 2 * 1024 * 1024),
        (MusicCoverMaxSize.MB_10, 10 * 1024 * 1024),
        (MusicCoverMaxSize.UNLIMITED, None),
    ],
)
def test_cover_art_fetches_within_the_session_file_size_limit(
    monkeypatch: pytest.MonkeyPatch, max_size: MusicCoverMaxSize | None, cap: int | None
) -> None:
    db = FakeSession()
    _seed_cd(db)
    if max_size is not None:
        db.rows["sessions"][0].music_cover_max_size = max_size
    caps: list[int | None] = []
    _stub_images(monkeypatch, {_AUTO_COVER_FULL: (b"AUTO", "image/jpeg")}, caps=caps)

    assert _get_cover(db).status_code == 200
    assert caps == [cap]


def test_cover_art_404_unknown_task() -> None:
    db = FakeSession()
    _seed_cd(db)

    assert _get_cover(db, task_id="txt_missing").status_code == 404


_REGISTER_BODY = {"task_id": "txt_1", "hostname": _HOSTNAME, "hw_caps": {"cpu_count": 4}}


@pytest.mark.parametrize(
    "stage_status",
    [None, StageStatus.PENDING, StageStatus.COPYING, StageStatus.STALLED, StageStatus.FAILED],
)
def test_register_409_until_the_source_is_staged(stage_status: StageStatus | None) -> None:
    db = FakeSession()
    _seed(db)
    _set_stage(db, stage_status)
    with TestClient(_make_app(db)) as client:
        r = client.post("/api/transcoder/register", json=_REGISTER_BODY, headers=_SERVICE_AUTH)
    assert r.status_code == 409
    assert r.json()["detail"] == "source not staged yet"


def test_register_translates_a_staging_outside_raw_to_the_transcoder_mount(monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = transcoder_router.request_settings().model_copy(
        update={"ARM_HOST_STAGING_PATH": "/mnt/fast", "STAGING_ROOT": "/staging-backend"}
    )
    monkeypatch.setattr(transcoder_router, "request_settings", lambda: cfg)
    db = FakeSession()
    _seed(db)
    with TestClient(_make_app(db)) as client:
        r = client.post("/api/transcoder/register", json=_REGISTER_BODY, headers=_SERVICE_AUTH)
    assert r.status_code == 200, r.text
    assert r.json()["source_path"] == f"/staging/{_JOB}/title_t01.mkv"


@pytest.mark.parametrize("stage_status", [None, StageStatus.PENDING, StageStatus.COPYING, StageStatus.FAILED])
def test_claim_409_until_the_source_is_staged(stage_status: StageStatus | None) -> None:
    db = FakeSession()
    _seed(db)
    _set_stage(db, stage_status)
    with TestClient(_make_app(db)) as client:
        r = client.post("/api/transcoder/tasks/txt_1/claim", headers=_SERVICE_AUTH)
    assert r.status_code == 409
    assert r.json()["detail"] == "source not staged yet"
    assert db.rows["transcode_tasks"][0].status == TranscodeTaskStatus.QUEUED


def _complete(db: FakeSession) -> Any:
    with TestClient(_make_app(db)) as client:
        return client.patch(
            "/api/transcoder/tasks/txt_1/complete",
            json={"output_path": "Iron Man (2008)/Iron Man.mkv", "size_bytes": 1, "duration_seconds": 1},
            headers=_SERVICE_AUTH,
        )


def test_complete_releases_the_staged_copy_of_the_last_task(tmp_path: Path) -> None:
    db = FakeSession()
    _seed(db, task_status=TranscodeTaskStatus.IN_PROGRESS)
    staged = tmp_path / "t.mkv"
    staged.write_bytes(b"x")
    db.rows["track_stages"][0].dest_path = str(staged)
    assert _complete(db).status_code == 200
    assert not staged.exists()
    assert db.rows["track_stages"] == []


def test_a_failed_commit_leaves_the_staged_copy_in_place(tmp_path: Path) -> None:
    db = FakeSession()
    _seed(db, task_status=TranscodeTaskStatus.IN_PROGRESS)
    staged = tmp_path / "t.mkv"
    staged.write_bytes(b"x")
    db.rows["track_stages"][0].dest_path = str(staged)
    db.commit_raises = RuntimeError("commit failed")
    with pytest.raises(RuntimeError, match="commit failed"):
        _complete(db)
    assert staged.exists()


def test_complete_keeps_the_staged_copy_while_a_sibling_task_is_not_done(tmp_path: Path) -> None:
    db = FakeSession()
    _seed(db, task_status=TranscodeTaskStatus.IN_PROGRESS)
    _add_second_task(db, TranscodeTaskStatus.QUEUED)
    staged = tmp_path / "t.mkv"
    staged.write_bytes(b"x")
    db.rows["track_stages"][0].dest_path = str(staged)
    assert _complete(db).status_code == 200
    assert staged.exists()
    assert len(db.rows["track_stages"]) == 1


def test_register_404_unknown_task() -> None:
    db = FakeSession()
    _seed(db)
    app = _make_app(db)
    with TestClient(app) as client:
        r = client.post(
            "/api/transcoder/register",
            json={"task_id": "txt_unknown", "hostname": _HOSTNAME, "hw_caps": {"cpu_count": 4}},
            headers=_SERVICE_AUTH,
        )
    assert r.status_code == 404


def test_claim_transitions_task_and_application() -> None:
    db = FakeSession()
    _seed(db)
    app = _make_app(db)
    with TestClient(app) as client:
        r = client.post("/api/transcoder/tasks/txt_1/claim", headers=_SERVICE_AUTH)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["task"]["status"] == "in_progress"
    assert body["task"]["claimed_by"] == _HOSTNAME
    assert body["task"]["attempts"] == 1
    # started_at marks the claim so the UI measures encode time, not queue wait.
    assert db.rows["transcode_tasks"][0].started_at is not None
    assert body["task"]["started_at"] is not None
    assert db.rows["session_applications"][0].status == SessionApplicationStatus.RUNNING


def test_claim_resets_the_previous_attempts_telemetry() -> None:
    # A retry must not show the failed attempt's ETA or frame rate until its
    # own first heartbeat.
    db = FakeSession()
    _seed(db)
    row = db.rows["transcode_tasks"][0]
    row.current_pass, row.eta_seconds, row.fps, row.avg_fps = "1/1", 600, 45.7, 23.5
    with TestClient(_make_app(db)) as client:
        r = client.post("/api/transcoder/tasks/txt_1/claim", headers=_SERVICE_AUTH)
    assert r.status_code == 200, r.text
    task = r.json()["task"]
    assert (task["current_pass"], task["eta_seconds"], task["fps"], task["avg_fps"]) == (None, None, None, None)


class _RecordingHub(WSHub):
    """A hub that records (event_type, payload) instead of publishing."""

    def __init__(self) -> None:
        super().__init__()
        self.events: list[tuple[str, dict[str, Any]]] = []

    async def emit(  # type: ignore[override]
        self, *, topic: str, event_type: str, payload: dict[str, Any], **_kw: Any
    ) -> None:
        self.events.append((event_type, payload))


def _app_with_hub(db: FakeSession) -> tuple[FastAPI, _RecordingHub]:
    app = _make_app(db)
    hub = _RecordingHub()
    app.state.ws_hub = hub
    return app, hub


def _add_second_task(db: FakeSession, status: TranscodeTaskStatus) -> None:
    """A sibling task of the same application, still unfinished."""
    db.rows["transcode_tasks"].append(
        TranscodeTask(
            id="txt_2",
            session_application_id="sap_x",
            source_track_id="trk_1",
            status=status,
            output_path="Iron Man (2008)/Iron Man - other.mkv",
            attempts=0,
            progress_pct=0,
        )
    )


def test_claim_on_a_running_application_emits_only_the_task_event() -> None:
    """The application is already RUNNING: no session.started, the claim still succeeds."""
    db = FakeSession()
    _seed(db)
    db.rows["session_applications"][0].status = SessionApplicationStatus.RUNNING
    app, hub = _app_with_hub(db)
    with TestClient(app) as client:
        r = client.post("/api/transcoder/tasks/txt_1/claim", headers=_SERVICE_AUTH)
    assert r.status_code == 200, r.text
    assert r.json()["task"]["status"] == "in_progress"
    assert [e for e, _ in hub.events] == ["task.started"]
    assert db.rows["session_applications"][0].status == SessionApplicationStatus.RUNNING


def test_complete_with_another_task_still_queued_emits_no_application_event() -> None:
    """A sibling task is unfinished: only task.completed is emitted, the task update commits."""
    db = FakeSession()
    _seed(db, task_status=TranscodeTaskStatus.IN_PROGRESS)
    _add_second_task(db, TranscodeTaskStatus.QUEUED)
    db.rows["session_applications"][0].status = SessionApplicationStatus.RUNNING
    app, hub = _app_with_hub(db)
    with TestClient(app) as client:
        r = client.patch(
            "/api/transcoder/tasks/txt_1/complete",
            json={
                "output_path": "Iron Man (2008)/Iron Man - plex-1080p-h-265.mkv",
                "size_bytes": 1,
                "duration_seconds": 1,
            },
            headers=_SERVICE_AUTH,
        )
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "done"
    assert db.rows["transcode_tasks"][0].status == TranscodeTaskStatus.DONE
    assert [e for e, _ in hub.events] == ["task.completed"]
    assert db.rows["session_applications"][0].status == SessionApplicationStatus.RUNNING
    assert db.rows["session_applications"][0].completed_at is None


def test_fail_with_another_task_still_running_emits_no_application_event() -> None:
    """A sibling task is unfinished: only task.failed is emitted, the task update commits."""
    db = FakeSession()
    _seed(db, task_status=TranscodeTaskStatus.IN_PROGRESS)
    _add_second_task(db, TranscodeTaskStatus.IN_PROGRESS)
    db.rows["session_applications"][0].status = SessionApplicationStatus.RUNNING
    app, hub = _app_with_hub(db)
    with TestClient(app) as client:
        r = client.patch(
            "/api/transcoder/tasks/txt_1/fail",
            json={"last_error": "HandBrakeCLI exited rc=1"},
            headers=_SERVICE_AUTH,
        )
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "failed"
    assert db.rows["transcode_tasks"][0].status == TranscodeTaskStatus.FAILED
    assert [e for e, _ in hub.events] == ["task.failed"]
    assert db.rows["session_applications"][0].status == SessionApplicationStatus.RUNNING


def test_claim_idempotent_for_same_host() -> None:
    db = FakeSession()
    _seed(db, task_status=TranscodeTaskStatus.IN_PROGRESS)
    app = _make_app(db)
    with TestClient(app) as client:
        r = client.post("/api/transcoder/tasks/txt_1/claim", headers=_SERVICE_AUTH)
    assert r.status_code == 200
    # Idempotent — no attempts increment, status unchanged.
    assert db.rows["transcode_tasks"][0].attempts == 0


def test_claim_409_when_not_queued_and_other_host() -> None:
    db = FakeSession()
    _seed(db, task_status=TranscodeTaskStatus.IN_PROGRESS)
    db.rows["transcode_tasks"][0].claimed_by = "arm-transcode-other"
    app = _make_app(db)
    with TestClient(app) as client:
        r = client.post("/api/transcoder/tasks/txt_1/claim", headers=_SERVICE_AUTH)
    assert r.status_code == 409


def test_heartbeat_updates_progress_and_timestamp() -> None:
    db = FakeSession()
    _seed(db, task_status=TranscodeTaskStatus.IN_PROGRESS)
    app = _make_app(db)
    with TestClient(app) as client:
        r = client.patch(
            "/api/transcoder/tasks/txt_1/heartbeat",
            json={"progress_pct": 42, "current_pass": "main", "eta_seconds": 600, "fps": 45.7, "avg_fps": 23.5},
            headers=_SERVICE_AUTH,
        )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["progress_pct"] == 42
    row = db.rows["transcode_tasks"][0]
    assert row.progress_pct == 42
    # The reported telemetry lands on the row and the view, so a polling
    # client sees the same ETA and frame rate as the live event.
    assert (row.current_pass, row.eta_seconds, row.fps, row.avg_fps) == ("main", 600, 45.7, 23.5)
    assert (body["current_pass"], body["eta_seconds"], body["fps"], body["avg_fps"]) == ("main", 600, 45.7, 23.5)


def test_heartbeat_without_telemetry_clears_the_previous_values() -> None:
    # HandBrake's early ticks carry no ETA or fps; the row follows the latest
    # report rather than keeping a stale one.
    db = FakeSession()
    _seed(db, task_status=TranscodeTaskStatus.IN_PROGRESS)
    row = db.rows["transcode_tasks"][0]
    row.eta_seconds, row.fps = 600, 45.7
    with TestClient(_make_app(db)) as client:
        r = client.patch("/api/transcoder/tasks/txt_1/heartbeat", json={"progress_pct": 1}, headers=_SERVICE_AUTH)
    assert r.status_code == 200, r.text
    assert (row.current_pass, row.eta_seconds, row.fps, row.avg_fps) == (None, None, None, None)


def test_heartbeat_403_when_not_owner() -> None:
    db = FakeSession()
    _seed(db, task_status=TranscodeTaskStatus.IN_PROGRESS)
    db.rows["transcode_tasks"][0].claimed_by = "someone-else"
    app = _make_app(db)
    with TestClient(app) as client:
        r = client.patch(
            "/api/transcoder/tasks/txt_1/heartbeat",
            json={"progress_pct": 50},
            headers=_SERVICE_AUTH,
        )
    assert r.status_code == 403


def test_complete_marks_done_and_aggregates_application() -> None:
    db = FakeSession()
    _seed(db, task_status=TranscodeTaskStatus.IN_PROGRESS)
    db.rows["session_applications"][0].status = SessionApplicationStatus.RUNNING
    app = _make_app(db)
    with TestClient(app) as client:
        r = client.patch(
            "/api/transcoder/tasks/txt_1/complete",
            json={
                "output_path": "Iron Man (2008)/Iron Man - plex-1080p-h-265.mkv",
                "size_bytes": 1024000,
                "duration_seconds": 8000,
            },
            headers=_SERVICE_AUTH,
        )
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "done"
    assert db.rows["transcode_tasks"][0].status == TranscodeTaskStatus.DONE
    assert db.rows["session_applications"][0].status == SessionApplicationStatus.DONE
    assert db.rows["session_applications"][0].completed_at is not None


def test_fail_of_the_jobs_last_task_releases_the_copies_no_task_reads(tmp_path: Path) -> None:
    """The job's last live task failing settles the job: a track staged that no task encodes loses its copy,
    while the failed task's own track keeps its copy."""
    db = FakeSession()
    _seed(db, task_status=TranscodeTaskStatus.IN_PROGRESS)
    db.rows["tracks"].append(
        Track(id="trk_2", job_id=_JOB, kind=TrackKind.VIDEO_TITLE, index=2, status=TrackStatus.DONE, attempts=0)
    )
    failed_copy, unread_copy = tmp_path / "t1.mkv", tmp_path / "t2.mkv"
    failed_copy.write_bytes(b"x")
    unread_copy.write_bytes(b"x")
    db.rows["track_stages"][0].dest_path = str(failed_copy)
    unread = _stage_row()
    unread.id, unread.track_id, unread.dest_path = "stg_2", "trk_2", str(unread_copy)
    db.rows["track_stages"].append(unread)
    with TestClient(_make_app(db)) as client:
        r = client.patch("/api/transcoder/tasks/txt_1/fail", json={"last_error": "rc=1"}, headers=_SERVICE_AUTH)
    assert r.status_code == 200, r.text
    assert [s.id for s in db.rows["track_stages"]] == ["stg_1"]
    assert failed_copy.exists()
    assert not unread_copy.exists()


def test_fail_marks_failed_and_aggregates() -> None:
    db = FakeSession()
    _seed(db, task_status=TranscodeTaskStatus.IN_PROGRESS)
    db.rows["session_applications"][0].status = SessionApplicationStatus.RUNNING
    app = _make_app(db)
    with TestClient(app) as client:
        r = client.patch(
            "/api/transcoder/tasks/txt_1/fail",
            json={"last_error": "HandBrakeCLI exited rc=1"},
            headers=_SERVICE_AUTH,
        )
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "failed"
    assert db.rows["session_applications"][0].status == SessionApplicationStatus.FAILED


def test_fail_during_the_dispatchers_cancel_records_the_task_silently(job_log: LineCapture) -> None:
    """A transcoder honouring a cancel calls /fail: the task is FAILED (so the cancel skips the docker-stop),
    but nothing is announced or settled, since the cancel's delete settles the application."""
    from arm_backend.task_cancel import cancelling

    db = FakeSession()
    _seed(db, task_status=TranscodeTaskStatus.IN_PROGRESS)
    db.rows["session_applications"][0].status = SessionApplicationStatus.RUNNING
    app = _make_app(db)
    events: list[str] = []

    async def _record(*, event_type: str, **_: Any) -> None:
        events.append(event_type)

    app.state.ws_hub.emit = _record
    with cancelling("txt_1"), TestClient(app) as client:
        r = client.patch(
            "/api/transcoder/tasks/txt_1/fail", json={"last_error": "cancelled by user"}, headers=_SERVICE_AUTH
        )
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "failed"
    assert db.rows["session_applications"][0].status == SessionApplicationStatus.RUNNING
    assert events == []
    assert job_log.lines(event="transcode.failed") == []
    assert job_log.lines(event="session.completed") == []


def test_complete_409_on_wrong_status() -> None:
    db = FakeSession()
    _seed(db, task_status=TranscodeTaskStatus.QUEUED)  # never claimed
    db.rows["transcode_tasks"][0].claimed_by = _HOSTNAME
    app = _make_app(db)
    with TestClient(app) as client:
        r = client.patch(
            "/api/transcoder/tasks/txt_1/complete",
            json={"output_path": "x.mkv"},
            headers=_SERVICE_AUTH,
        )
    assert r.status_code == 409


def test_jwt_rejected_on_transcoder_endpoint() -> None:
    db = FakeSession()
    _seed(db)
    app = _make_app(db)
    with TestClient(app) as client:
        r = client.post(
            "/api/transcoder/tasks/txt_1/claim",
            headers={"Authorization": "Bearer aa.bb.cc", "X-ARM-Hostname": _HOSTNAME},
        )
    assert r.status_code == 401
    assert "service endpoint requires service token" in r.json()["detail"]


# --- residual guard coverage -------------------------------------------------

_NO_HOST_AUTH = {"Authorization": "Bearer tok-service"}


def test_register_409_when_task_terminal() -> None:
    db = FakeSession()
    _seed(db, task_status=TranscodeTaskStatus.DONE)
    with TestClient(_make_app(db)) as client:
        r = client.post(
            "/api/transcoder/register",
            json={"task_id": "txt_1", "hostname": _HOSTNAME, "hw_caps": {"cpu_count": 4}},
            headers=_SERVICE_AUTH,
        )
    assert r.status_code == 409
    assert "terminal status" in r.json()["detail"]


def test_register_409_when_claimed_by_other_host_in_progress() -> None:
    db = FakeSession()
    _seed(db, task_status=TranscodeTaskStatus.IN_PROGRESS)
    db.rows["transcode_tasks"][0].claimed_by = "some-other-host"
    with TestClient(_make_app(db)) as client:
        r = client.post(
            "/api/transcoder/register",
            json={"task_id": "txt_1", "hostname": _HOSTNAME, "hw_caps": {"cpu_count": 4}},
            headers=_SERVICE_AUTH,
        )
    assert r.status_code == 409
    assert "claimed by a different host" in r.json()["detail"]


def test_claim_400_missing_hostname() -> None:
    db = FakeSession()
    _seed(db)
    with TestClient(_make_app(db)) as client:
        r = client.post("/api/transcoder/tasks/txt_1/claim", headers=_NO_HOST_AUTH)
    assert r.status_code == 400
    assert "missing X-ARM-Hostname" in r.json()["detail"]


def test_heartbeat_400_missing_hostname() -> None:
    db = FakeSession()
    _seed(db, task_status=TranscodeTaskStatus.IN_PROGRESS)
    with TestClient(_make_app(db)) as client:
        r = client.patch(
            "/api/transcoder/tasks/txt_1/heartbeat",
            json={"progress_pct": 10},
            headers=_NO_HOST_AUTH,
        )
    assert r.status_code == 400
    assert "missing X-ARM-Hostname" in r.json()["detail"]


def test_heartbeat_409_when_not_in_progress() -> None:
    db = FakeSession()
    _seed(db, task_status=TranscodeTaskStatus.QUEUED)
    db.rows["transcode_tasks"][0].claimed_by = _HOSTNAME
    with TestClient(_make_app(db)) as client:
        r = client.patch(
            "/api/transcoder/tasks/txt_1/heartbeat",
            json={"progress_pct": 10},
            headers=_SERVICE_AUTH,
        )
    assert r.status_code == 409
    assert "not in_progress" in r.json()["detail"]


def test_fail_409_when_not_in_progress() -> None:
    db = FakeSession()
    _seed(db, task_status=TranscodeTaskStatus.QUEUED)
    db.rows["transcode_tasks"][0].claimed_by = _HOSTNAME
    with TestClient(_make_app(db)) as client:
        r = client.patch(
            "/api/transcoder/tasks/txt_1/fail",
            json={"last_error": "boom"},
            headers=_SERVICE_AUTH,
        )
    assert r.status_code == 409
    assert "not in_progress" in r.json()["detail"]


def test_register_returns_no_preset_when_session_has_none() -> None:
    db = FakeSession()
    _seed(db)
    db.rows["sessions"][0].transcode_preset_id = None
    with TestClient(_make_app(db)) as client:
        r = client.post(
            "/api/transcoder/register",
            json={"task_id": "txt_1", "hostname": _HOSTNAME, "hw_caps": {"cpu_count": 4}},
            headers=_SERVICE_AUTH,
        )
    assert r.status_code == 200, r.text
    assert r.json()["transcode_preset"] is None


# --- schema_hash guard and refresh -------------------------------------------

_SETTINGS = {"common": {"PictureWidth": 1280}}
_PREDATES = "transcode image predates HandBrake settings; rebuild or pull it"


def _register(app: FastAPI, **extra: Any) -> Any:
    body = {"task_id": "txt_1", "hostname": _HOSTNAME, "hw_caps": {"cpu_count": 4}, **extra}
    with TestClient(app) as client:
        return client.post("/api/transcoder/register", json=body, headers=_SERVICE_AUTH)


def _loaded_store() -> SchemaStore:
    store = SchemaStore()
    store.replace(fixture_schema())
    return store


def test_register_refuses_an_image_without_schema_hash_when_the_preset_has_settings() -> None:
    db = FakeSession()
    _seed(db)
    db.rows["transcode_presets"][0].handbrake_settings = _SETTINGS
    r = _register(_make_app(db))
    assert r.status_code == 409
    assert r.json()["detail"] == _PREDATES


def test_register_accepts_an_image_without_schema_hash_when_the_preset_has_no_settings() -> None:
    db = FakeSession()
    _seed(db)
    r = _register(_make_app(db))
    assert r.status_code == 200, r.text


def test_register_returns_the_full_preset_view_with_settings() -> None:
    db = FakeSession()
    _seed(db)
    db.rows["transcode_presets"][0].handbrake_settings = _SETTINGS
    r = _register(_make_app(db), schema_hash="abc")
    assert r.status_code == 200, r.text
    preset = r.json()["transcode_preset"]
    assert preset["handbrake_settings"]["common"] == _SETTINGS["common"]
    assert "issues" in preset and "host_notes" in preset


def test_register_requests_a_refresh_when_the_hash_differs() -> None:
    db = FakeSession()
    _seed(db)
    runner = _FakeRunner()
    r = _register(_make_app(db, store=_loaded_store(), runner=runner), schema_hash="other")
    assert r.status_code == 200, r.text
    assert runner.requested == ["other"]


def test_register_requests_a_refresh_when_no_schema_is_loaded() -> None:
    db = FakeSession()
    _seed(db)
    runner = _FakeRunner()
    r = _register(_make_app(db, runner=runner), schema_hash="other")
    assert r.status_code == 200, r.text
    assert runner.requested == ["other"]


def test_register_skips_the_refresh_when_the_hash_matches() -> None:
    db = FakeSession()
    _seed(db)
    store = _loaded_store()
    schema = store.current()
    assert schema is not None
    runner = _FakeRunner()
    r = _register(_make_app(db, store=store, runner=runner), schema_hash=schema.content_hash)
    assert r.status_code == 200, r.text
    assert runner.requested == []


def test_register_skips_the_refresh_when_the_image_reports_no_hash() -> None:
    db = FakeSession()
    _seed(db)
    runner = _FakeRunner()
    r = _register(_make_app(db, runner=runner))
    assert r.status_code == 200, r.text
    assert runner.requested == []


def test_register_without_a_runner_is_a_no_op_refresh() -> None:
    db = FakeSession()
    _seed(db)
    r = _register(_make_app(db), schema_hash="other")
    assert r.status_code == 200, r.text


# --- schema_hash guard and refresh -------------------------------------------

_SETTINGS = {"common": {"PictureWidth": 1280}}
_PREDATES = "transcode image predates HandBrake settings; rebuild or pull it"


# --- job-log milestones ----------------------------------------------------


def test_container_task_logs_its_milestones(job_log: LineCapture) -> None:
    """Claim, a heartbeat run and complete log started once, each quarter crossed once, and completed."""
    db = FakeSession()
    _seed(db)
    with TestClient(_make_app(db)) as client:
        assert client.post("/api/transcoder/tasks/txt_1/claim", headers=_SERVICE_AUTH).status_code == 200
        for pct in (10, 30, 30, 80, 100):
            r = client.patch("/api/transcoder/tasks/txt_1/heartbeat", json={"progress_pct": pct}, headers=_SERVICE_AUTH)
            assert r.status_code == 200, r.text
        r = client.patch(
            "/api/transcoder/tasks/txt_1/complete",
            json={"output_path": "Iron Man (2008)/Iron Man.mkv", "size_bytes": 1024000},
            headers=_SERVICE_AUTH,
        )
        assert r.status_code == 200, r.text

    (started,) = job_log.lines(event="transcode.started")
    assert started["msg"] == "transcoding track 1/1 to Plex 1080p H.265"
    assert started["job_id"] == "job_01JZXR7K3M5Q8N4VWA00000001" and started["track_id"] == "trk_1"
    progress = job_log.lines(event="transcode.progress")
    assert [line["fields"]["percent"] for line in progress] == [25, 75, 100]
    (completed,) = job_log.lines(event="transcode.completed")
    assert completed["fields"]["size_bytes"] == 1024000
    assert completed["fields"]["output"] == "Iron Man (2008)/Iron Man.mkv"
    (session_done,) = job_log.lines(event="session.completed")
    assert session_done["msg"] == "transcode complete: 1/1" and session_done["session_application_id"] == "sap_x"
    assert job_log.lines(logger_prefix="arm_backend.routers.transcoder") == []


def test_container_task_failure_logs_an_error(job_log: LineCapture) -> None:
    db = FakeSession()
    _seed(db, task_status=TranscodeTaskStatus.IN_PROGRESS)
    db.rows["session_applications"][0].status = SessionApplicationStatus.RUNNING
    with TestClient(_make_app(db)) as client:
        r = client.patch(
            "/api/transcoder/tasks/txt_1/fail", json={"last_error": "HandBrakeCLI exited rc=1"}, headers=_SERVICE_AUTH
        )
    assert r.status_code == 200, r.text
    (line,) = job_log.lines(event="transcode.failed")
    assert line["level"] == "error" and line["msg"] == "track 1/1 transcode failed: HandBrakeCLI exited rc=1"
    (session_done,) = job_log.lines(event="session.completed")
    assert session_done["msg"] == "transcode failed: 0/1" and session_done["level"] == "warning"


@pytest.mark.parametrize(
    ("method", "path", "body", "status", "announcer"),
    [
        ("post", "claim", None, TranscodeTaskStatus.QUEUED, "announce_started"),
        ("patch", "heartbeat", {"progress_pct": 50}, TranscodeTaskStatus.IN_PROGRESS, "announce_progress"),
        ("patch", "complete", {"output_path": "a.mkv"}, TranscodeTaskStatus.IN_PROGRESS, "announce_completed"),
        ("patch", "fail", {"last_error": "x"}, TranscodeTaskStatus.IN_PROGRESS, "announce_failed"),
    ],
)
def test_a_failed_milestone_log_does_not_fail_the_request(
    job_log: LineCapture,
    monkeypatch: pytest.MonkeyPatch,
    method: str,
    path: str,
    body: dict[str, Any] | None,
    status: TranscodeTaskStatus,
    announcer: str,
) -> None:
    async def _broken(*_args: Any) -> None:
        raise RuntimeError("log bug")

    monkeypatch.setattr(transcoder_router.transcode_task_events, announcer, _broken)
    db = FakeSession()
    _seed(db, task_status=status)
    with TestClient(_make_app(db)) as client:
        r = getattr(client, method)(f"/api/transcoder/tasks/txt_1/{path}", json=body, headers=_SERVICE_AUTH)
    assert r.status_code == 200, r.text
    assert job_log.lines(level="error")[-1]["msg"].startswith("could not log the transcode.")


_SETTLE_ORDER = ("commit", "transcode.completed", "transcode.failed", "session.completed")


@pytest.mark.parametrize(
    ("path", "body", "task_event"),
    [
        ("complete", {"output_path": "a.mkv"}, "transcode.completed"),
        ("fail", {"last_error": "HandBrakeCLI exited rc=1"}, "transcode.failed"),
    ],
)
def test_session_completed_follows_the_commit_and_the_task_line(
    job_log: LineCapture, path: str, body: dict[str, Any], task_event: str
) -> None:
    """The last task's line comes before the session's, and both only once the transition is committed."""
    db = FakeSession()
    _seed(db, task_status=TranscodeTaskStatus.IN_PROGRESS)
    log_commits(db)
    with TestClient(_make_app(db)) as client:
        r = client.patch(f"/api/transcoder/tasks/txt_1/{path}", json=body, headers=_SERVICE_AUTH)
    assert r.status_code == 200, r.text
    assert job_log.events(*_SETTLE_ORDER) == ["commit", task_event, "session.completed"]


@pytest.mark.parametrize(
    ("path", "body"), [("complete", {"output_path": "a.mkv"}), ("fail", {"last_error": "HandBrakeCLI exited rc=1"})]
)
def test_complete_and_fail_run_both_settle_hooks(
    monkeypatch: pytest.MonkeyPatch, path: str, body: dict[str, Any]
) -> None:
    calls = record_settle_hooks(monkeypatch, transcoder_router, transcoder_router)
    db = FakeSession()
    _seed(db, task_status=TranscodeTaskStatus.IN_PROGRESS)
    with TestClient(_make_app(db)) as client:
        r = client.patch(f"/api/transcoder/tasks/txt_1/{path}", json=body, headers=_SERVICE_AUTH)
    assert r.status_code == 200, r.text
    assert_both_hooks_ran(calls, "sap_x")


@pytest.mark.parametrize(
    ("path", "body"), [("complete", {"output_path": "a.mkv"}), ("fail", {"last_error": "HandBrakeCLI exited rc=1"})]
)
def test_a_failed_commit_logs_no_session_completed(job_log: LineCapture, path: str, body: dict[str, Any]) -> None:
    db = FakeSession()
    _seed(db, task_status=TranscodeTaskStatus.IN_PROGRESS)
    db.commit_raises = RuntimeError("db gone")
    with TestClient(_make_app(db)) as client, pytest.raises(RuntimeError, match="db gone"):
        client.patch(f"/api/transcoder/tasks/txt_1/{path}", json=body, headers=_SERVICE_AUTH)
    assert job_log.lines(event="session.completed") == []


# --- resolved transcode behaviours -------------------------------------------


def _seed_behaviours(
    db: FakeSession,
    *,
    disc_type: DiscType = DiscType.DVD,
    deinterlace: DeinterlaceBehaviour = DeinterlaceBehaviour.AUTO,
    hw_decode: HwDecodeBehaviour = HwDecodeBehaviour.AUTO,
    profile: dict[str, Any] | None = None,
) -> None:
    _seed(db)
    db.rows["jobs"][0].disc_type = disc_type
    db.rows["config"] = [Config(id=1, transcode_deinterlace=deinterlace, transcode_hw_decode=hw_decode)]
    db.rows["transcode_presets"][0].behaviours = profile


_NO_LISTS = {"eight_bit_only": False, "audio_languages": None, "subtitle_languages": None}


def test_register_resolves_behaviours_for_a_dvd_job() -> None:
    db = FakeSession()
    _seed_behaviours(db)
    r = _register(_make_app(db))
    assert r.status_code == 200, r.text
    assert r.json()["behaviours"] == {"deinterlace": True, "hw_decode": True, **_NO_LISTS}


def test_register_resolves_behaviours_for_a_bluray_job() -> None:
    db = FakeSession()
    _seed_behaviours(db, disc_type=DiscType.BLURAY)
    assert _register(_make_app(db)).json()["behaviours"] == {"deinterlace": False, "hw_decode": True, **_NO_LISTS}


def test_register_applies_the_global_behaviours() -> None:
    db = FakeSession()
    _seed_behaviours(
        db, disc_type=DiscType.BLURAY, deinterlace=DeinterlaceBehaviour.ALWAYS, hw_decode=HwDecodeBehaviour.OFF
    )
    assert _register(_make_app(db)).json()["behaviours"] == {"deinterlace": True, "hw_decode": False, **_NO_LISTS}


def test_register_lets_the_profile_override_the_global_behaviours() -> None:
    db = FakeSession()
    _seed_behaviours(db, deinterlace=DeinterlaceBehaviour.ALWAYS, profile={"deinterlace": "off", "hw_decode": "off"})
    assert _register(_make_app(db)).json()["behaviours"] == {"deinterlace": None, "hw_decode": False, **_NO_LISTS}


def test_register_without_a_config_row_resolves_the_defaults() -> None:
    db = FakeSession()
    _seed(db)
    assert _register(_make_app(db)).json()["behaviours"] == {"deinterlace": True, "hw_decode": True, **_NO_LISTS}


def test_register_without_a_preset_has_no_behaviours() -> None:
    db = FakeSession()
    _seed_behaviours(db)
    db.rows["sessions"][0].transcode_preset_id = None
    assert _register(_make_app(db)).json()["behaviours"] is None


def _seed_claimed_gpu(
    db: FakeSession, *, vendor: GpuVendor, kinds: list[str], encoder: str, claimed: bool = True
) -> None:
    _seed_behaviours(db)
    db.rows["transcode_presets"][0].encoder = encoder
    db.rows["gpus"] = [
        Gpu(
            id="gpu_0",
            vendor=vendor,
            device_path="dev://0",
            encoder_kinds=kinds,
            probed_at=datetime.now(UTC),
        )
    ]
    db.rows["transcode_tasks"][0].gpu_id = "gpu_0" if claimed else None


def test_register_sends_eight_bit_only_for_a_claimed_gpu_without_ten_bit() -> None:
    db = FakeSession()
    _seed_claimed_gpu(db, vendor=GpuVendor.NVENC, kinds=["h264", "h265"], encoder="any_h265")
    assert _register(_make_app(db)).json()["behaviours"]["eight_bit_only"] is True


def test_register_is_not_eight_bit_only_for_a_claimed_gpu_with_ten_bit() -> None:
    db = FakeSession()
    _seed_claimed_gpu(db, vendor=GpuVendor.NVENC, kinds=["h264", "h265", "h265_10"], encoder="any_h265")
    assert _register(_make_app(db)).json()["behaviours"]["eight_bit_only"] is False


def test_register_is_never_eight_bit_only_for_a_vaapi_claim() -> None:
    db = FakeSession()
    _seed_claimed_gpu(db, vendor=GpuVendor.VAAPI, kinds=["h264", "h265"], encoder="any_h265")
    assert _register(_make_app(db)).json()["behaviours"]["eight_bit_only"] is False


def test_register_cpu_run_is_never_eight_bit_only() -> None:
    db = FakeSession()
    _seed_claimed_gpu(db, vendor=GpuVendor.NVENC, kinds=["h264", "h265"], encoder="any_h265", claimed=False)
    assert _register(_make_app(db)).json()["behaviours"]["eight_bit_only"] is False


def test_register_sends_the_global_lists_for_a_builtin() -> None:
    db = FakeSession()
    _seed_behaviours(db)
    db.rows["config"][0].audio_languages = ["eng"]
    behaviours = _register(_make_app(db)).json()["behaviours"]
    assert behaviours["audio_languages"] == ["eng"]
    assert behaviours["subtitle_languages"] is None


def test_register_leaves_the_lists_for_an_import() -> None:
    db = FakeSession()
    _seed_behaviours(db, profile=IMPORT_START_BEHAVIOURS.model_dump(mode="json"))
    db.rows["config"][0].audio_languages = ["eng"]
    assert _register(_make_app(db)).json()["behaviours"]["audio_languages"] is None
