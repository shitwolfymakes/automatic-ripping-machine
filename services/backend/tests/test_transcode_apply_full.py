"""Pure-function coverage for transcode_apply: media→kind mapping, the
music token defaults, compute_outputs (no candidates +
empty-token raise), find_collisions (empty / existing-task / on-disk /
duplicate-in-request), and stat_exists.
"""

from __future__ import annotations


from pathlib import Path

import pytest

from arm_backend.path_template import TemplateValidationError
from arm_backend.transcode_apply import (
    _build_track_ctx,
    _track_kinds_for_media,
    compute_outputs,
    ResolvedTask,
    find_collisions,
    is_passthrough_preset,
    stat_exists,
    transcode_enabled_now,
    uses_default_music_identity,
)
from arm_common import (
    Config,
    ContainerFormat,
    DiscType,
    Job,
    JobStatus,
    MediaType,
    Session,
    TranscodePreset,
    TranscodeTaskStatus,
    TranscodeTool,
)
from arm_common.enums import TrackKind
from arm_common.models import Track, TranscodeTask

from tests._fakes import FakeSession


def _resolved(*paths: str) -> list[ResolvedTask]:
    """One resolved task per path, for tracks trk_0, trk_1, ..."""
    return [ResolvedTask(f"trk_{i}", path) for i, path in enumerate(paths)]


def _job(meta: dict | None = None) -> Job:
    return Job(
        id="job_01JZXR7K3M5Q8N4VWA00000001",
        drive_id="drv_x",
        disc_type=DiscType.CD,
        title="Greatest Hits",
        year=1999,
        status=JobStatus.RIPPED,
        metadata_json=meta or {},
        resumed_from_crash=False,
    )


def _track(kind: TrackKind = TrackKind.AUDIO_TRACK, index: int = 1) -> Track:
    return Track(
        id=f"trk_{index}", job_id="job_01JZXR7K3M5Q8N4VWA00000001", kind=kind, index=index, source_ref=str(index)
    )


def _session(template: str = "{track_title}.{ext}", mt: MediaType = MediaType.MUSIC) -> Session:
    return Session(
        id="ses_x",
        name="S",
        media_type=mt,
        is_builtin=False,
        rip_preset_id="rpr_x",
        output_path_template=template,
    )


def _tp() -> TranscodePreset:
    return TranscodePreset(
        id="tpr_x",
        name="Plex 1080p",
        media_type=MediaType.MUSIC,
        is_builtin=True,
        tool=TranscodeTool.ABCDE,
        container=ContainerFormat.FLAC,
    )


def test_track_kinds_for_media_all_types() -> None:
    assert _track_kinds_for_media(MediaType.MOVIE) == {TrackKind.VIDEO_TITLE}
    assert _track_kinds_for_media(MediaType.TV) == {TrackKind.VIDEO_TITLE}
    assert _track_kinds_for_media(MediaType.MUSIC) == {TrackKind.AUDIO_TRACK}
    assert _track_kinds_for_media(MediaType.DATA) == {TrackKind.DATA_DUMP, TrackKind.DISC_BACKUP, TrackKind.VIDEO_TITLE}
    assert _track_kinds_for_media(MediaType.ISO) == {TrackKind.DATA_DUMP, TrackKind.DISC_BACKUP, TrackKind.VIDEO_TITLE}


def test_build_track_ctx_reads_music_title_and_preset() -> None:
    job = _job({"music": {"tracks": [{"title": "Opening Theme"}], "artist": "Band", "album": "LP"}})
    ctx = _build_track_ctx(job, _track(index=1), _tp())
    assert ctx["track_title"] == "Opening Theme"
    assert ctx["artist"] == "Band"
    assert ctx["transcode_slug"] == "plex-1080p"
    assert ctx["ext"] == "flac"


def test_build_track_ctx_no_preset_blank_slug() -> None:
    ctx = _build_track_ctx(_job(), _track(), None)
    assert ctx["transcode_slug"] == ""
    assert ctx["ext"] == ""
    assert ctx["track_title"] == "Track 01"  # no metadata tracks list


@pytest.mark.parametrize(
    "tracks",
    [[], ["nope"], [{"title": 123}], [{"title": ""}], [{"title": "   "}]],
    ids=["out-of-range", "not-a-dict", "not-a-str", "blank", "whitespace"],
)
def test_build_track_ctx_untitled_audio_track_falls_back_to_its_number(tracks: list[object]) -> None:
    # A CD may be identified with tracks left untitled: the title is then
    # "Track NN", padded like {track}, so a required {track_title} still renders.
    job = _job({"music": {"tracks": tracks}})
    assert _build_track_ctx(job, _track(index=1), None)["track_title"] == "Track 01"
    assert _build_track_ctx(job, _track(index=12), None)["track_title"] == "Track 12"


def test_build_track_ctx_ignores_the_old_top_level_music_keys() -> None:
    """The identity and the listing live under `music`; the keys migrations 0031 to 0033 moved are not read."""
    job = _job({"artist": "Band", "album": "LP", "tracks": [{"title": "Song"}], "music": {}})
    ctx = _build_track_ctx(job, _track(index=1), None)
    assert (ctx["artist"], ctx["album"], ctx["track_title"]) == ("Unknown Artist", "Unknown Album", "Track 01")


def test_build_track_ctx_untitled_video_track_stays_blank() -> None:
    ctx = _build_track_ctx(_job({"music": {"tracks": []}}), _track(kind=TrackKind.VIDEO_TITLE), None)
    assert (ctx["artist"], ctx["album"], ctx["track_title"]) == ("", "", "")


@pytest.mark.parametrize(
    "meta",
    [{}, {"music": {"artist": "", "album": "   "}}, {"artist": " / ", "album": None}],
    ids=["absent", "blank", "sanitised-away"],
)
def test_build_track_ctx_blank_music_identity_falls_back_to_defaults(meta: dict) -> None:
    ctx = _build_track_ctx(_job(meta), _track(index=3), None)
    assert (ctx["artist"], ctx["album"], ctx["track_title"]) == ("Unknown Artist", "Unknown Album", "Track 03")


def test_compute_outputs_cd_with_no_identity_uses_the_defaults() -> None:
    from arm_backend.seeders import SESSIONS

    template = next(s["output_path_template"] for s in SESSIONS if s["id"] == "ses_builtin_music_flac")
    out = compute_outputs(_job(), [_track(index=1)], _session(template), _tp(), ())
    assert [o.output_path for o in out] == ["Unknown Artist/Unknown Album/01 - Track 01 - plex-1080p.flac"]


@pytest.mark.parametrize(
    ("disc_type", "music", "expected"),
    [
        (DiscType.CD, {"artist": "Band", "album": "LP"}, False),
        (DiscType.CD, {"artist": "", "album": "LP"}, True),
        (DiscType.CD, {"artist": "Band", "album": " "}, True),
        (DiscType.CD, None, True),
        (DiscType.DVD, None, False),
    ],
)
def test_uses_default_music_identity(disc_type: DiscType, music: dict | None, expected: bool) -> None:
    job = _job({"music": music} if music is not None else None)
    job.disc_type = disc_type
    assert uses_default_music_identity(job) is expected


def test_compute_outputs_no_relevant_tracks() -> None:
    # Music session but only a VIDEO_TITLE track → no candidates → [].
    out = compute_outputs(_job(), [_track(kind=TrackKind.VIDEO_TITLE)], _session(), _tp(), ())
    assert out == []


def test_compute_outputs_resolves_path() -> None:
    job = _job({"music": {"tracks": [{"title": "Song One"}]}})
    out = compute_outputs(job, [_track(index=1)], _session(), _tp(), ())
    assert len(out) == 1
    assert out[0].output_path == "Song One.flac"


def test_compute_outputs_empty_token_raises() -> None:
    # A video title gets no music defaults: {artist} resolves empty.
    track = _track(kind=TrackKind.VIDEO_TITLE, index=1)
    with pytest.raises(TemplateValidationError, match="resolved empty"):
        compute_outputs(_job(), [track], _session("{artist}.{ext}", MediaType.MOVIE), _tp(), ())


def test_compute_outputs_cd_with_untitled_tracks_applies_with_track_numbers() -> None:
    from arm_backend.seeders import SESSIONS

    template = next(s["output_path_template"] for s in SESSIONS if s["id"] == "ses_builtin_music_flac")
    job = _job({"music": {"artist": "Band", "album": "LP", "tracks": [{"title": "Song One"}, {"title": ""}]}})
    out = compute_outputs(job, [_track(index=1), _track(index=2), _track(index=3)], _session(template), _tp(), ())
    assert [o.output_path for o in out] == [
        "Band/LP/01 - Song One - plex-1080p.flac",
        "Band/LP/02 - Track 02 - plex-1080p.flac",
        "Band/LP/03 - Track 03 - plex-1080p.flac",
    ]


async def test_find_collisions_empty_paths() -> None:
    assert await find_collisions(FakeSession(), _resolved(), Path("/media"), job_id="job_applying") == []  # type: ignore[arg-type]


async def test_find_collisions_existing_task(tmp_path: Path) -> None:
    db = FakeSession()
    db.rows["transcode_tasks"] = [
        TranscodeTask(
            id="txt_live",
            session_application_id="sap_1",
            source_track_id="trk_1",
            status=TranscodeTaskStatus.IN_PROGRESS,
            output_path="a.flac",
            progress_pct=0,
            attempts=0,
        )
    ]
    cols = await find_collisions(db, _resolved("a.flac"), tmp_path, job_id="job_applying")  # type: ignore[arg-type]
    assert cols[0].reason == "existing_task"
    assert cols[0].existing_task_id == "txt_live"
    assert cols[0].track_ids == ["trk_0"]
    # No session_applications row seeded for sap_1 — defensive: leaves None
    # rather than raising.
    assert cols[0].existing_job_id is None


async def test_find_collisions_existing_task_populates_job_id(tmp_path: Path) -> None:
    """`existing_job_id` is resolved via task -> session_application -> job_id,
    batched (one extra query, not one per collision)."""
    from arm_common import SessionApplication, SessionApplicationStatus

    db = FakeSession()
    db.rows["transcode_tasks"] = [
        TranscodeTask(
            id="txt_live",
            session_application_id="sap_owner",
            source_track_id="trk_1",
            status=TranscodeTaskStatus.IN_PROGRESS,
            output_path="a.flac",
            progress_pct=0,
            attempts=0,
        )
    ]
    db.rows["session_applications"] = [
        SessionApplication(
            id="sap_owner",
            session_id="ses_owner",
            job_id="job_owner",
            status=SessionApplicationStatus.RUNNING,
            overwrite=False,
        )
    ]
    cols = await find_collisions(db, _resolved("a.flac"), tmp_path, job_id="job_applying")  # type: ignore[arg-type]
    assert cols[0].existing_job_id == "job_owner"


async def test_find_collisions_existing_task_without_application_id(tmp_path: Path) -> None:
    """An empty application id is never looked up, so the job id stays None."""
    db = FakeSession()
    db.rows["transcode_tasks"] = [
        TranscodeTask(
            id="txt_live",
            session_application_id="",
            source_track_id="trk_1",
            status=TranscodeTaskStatus.IN_PROGRESS,
            output_path="a.flac",
            progress_pct=0,
            attempts=0,
        )
    ]
    cols = await find_collisions(db, _resolved("a.flac"), tmp_path, job_id="job_applying")  # type: ignore[arg-type]
    assert len(cols) == 1
    assert cols[0].reason == "existing_task"
    assert cols[0].existing_task_id == "txt_live"
    assert cols[0].existing_job_id is None


async def test_find_collisions_on_disk(tmp_path: Path) -> None:
    (tmp_path / "b.flac").write_text("x")
    cols = await find_collisions(FakeSession(), _resolved("b.flac"), tmp_path, job_id="job_applying")  # type: ignore[arg-type]
    assert cols[0].reason == "on_disk"
    assert cols[0].track_ids == ["trk_0"]
    assert cols[0].on_filesystem is True
    assert cols[0].existing_job_id is None


async def test_find_collisions_duplicate_in_request(tmp_path: Path) -> None:
    cols = await find_collisions(
        FakeSession(), _resolved("dup.flac", "x.flac", "dup.flac"), tmp_path, job_id="job_applying"
    )  # type: ignore[arg-type]
    assert [c.reason for c in cols] == ["duplicate_in_request"]
    assert cols[0].existing_job_id is None
    assert cols[0].track_ids == ["trk_0", "trk_2"]
    assert cols[0].cause is None


async def test_find_collisions_existing_task_then_duplicate(tmp_path: Path) -> None:
    """Same path is an existing-task collision AND repeated in the request:
    both are reported, because evicting the task leaves two tracks on one path."""
    db = FakeSession()
    db.rows["transcode_tasks"] = [
        TranscodeTask(
            id="txt_live",
            session_application_id="sap_1",
            source_track_id="trk_1",
            status=TranscodeTaskStatus.IN_PROGRESS,
            output_path="c.flac",
            progress_pct=0,
            attempts=0,
        )
    ]
    cols = await find_collisions(db, _resolved("c.flac", "c.flac"), tmp_path, job_id="job_applying")  # type: ignore[arg-type]
    assert [c.reason for c in cols] == ["existing_task"]
    assert cols[0].track_ids == ["trk_0", "trk_1"]


async def test_find_collisions_on_disk_path_shared_by_tracks(tmp_path: Path) -> None:
    """A path several tracks resolve to that is also on disk is reported once, as on disk, with its tracks."""
    (tmp_path / "d.flac").write_text("x")
    resolved = _resolved("d.flac", "d.flac", "d.flac", "e.flac")
    cols = await find_collisions(FakeSession(), resolved, tmp_path, job_id="job_applying")  # type: ignore[arg-type]
    assert [(c.output_path, c.reason, c.track_ids) for c in cols] == [
        ("d.flac", "on_disk", ["trk_0", "trk_1", "trk_2"])
    ]


def test_stat_exists(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert stat_exists(tmp_path, "") is False
    (tmp_path / "f").write_text("x")
    assert stat_exists(tmp_path, "f") is True
    assert stat_exists(tmp_path, "missing") is False

    def _boom(self: object) -> bool:
        raise OSError("stat failed")

    monkeypatch.setattr(Path, "exists", _boom)
    assert stat_exists(tmp_path, "whatever") is False


def test_is_passthrough_preset() -> None:
    assert is_passthrough_preset(None) is True
    assert (
        is_passthrough_preset(
            TranscodePreset(
                id="tpr_pass",
                name="Passthrough",
                media_type=MediaType.MOVIE,
                tool=TranscodeTool.NONE,
                container=ContainerFormat.MKV,
            )
        )
        is True
    )
    assert (
        is_passthrough_preset(
            TranscodePreset(
                id="tpr_x",
                name="Plex 1080p H.265",
                media_type=MediaType.MOVIE,
                tool=TranscodeTool.HANDBRAKE,
                container=ContainerFormat.MKV,
            )
        )
        is False
    )


async def test_transcode_enabled_now_not_capable_short_circuits_before_db(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A not-transcode-capable deployment refuses encode work regardless of
    the DB toggle — and never needs to query it."""
    from arm_backend import config as bcfg

    monkeypatch.setattr(bcfg.settings, "ARM_TRANSCODE_CAPABLE", False)
    monkeypatch.setattr(bcfg.settings, "ARM_TRANSCODE_DOCKER_HOST", "")
    db = FakeSession()
    db.rows["config"] = [Config(id=1, transcode_enabled=True)]
    assert await transcode_enabled_now(db) is False  # type: ignore[arg-type]


async def test_transcode_enabled_now_capable_via_remote_docker_host(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ARM_TRANSCODE_CAPABLE=false but a remote docker host is configured:
    still capable, so the DB toggle decides."""
    from arm_backend import config as bcfg

    monkeypatch.setattr(bcfg.settings, "ARM_TRANSCODE_CAPABLE", False)
    monkeypatch.setattr(bcfg.settings, "ARM_TRANSCODE_DOCKER_HOST", "ssh://sam@transcoder-server")
    db = FakeSession()
    db.rows["config"] = [Config(id=1, transcode_enabled=True)]
    assert await transcode_enabled_now(db) is True  # type: ignore[arg-type]


async def test_transcode_enabled_now_reads_db_toggle(monkeypatch: pytest.MonkeyPatch) -> None:
    from arm_backend import config as bcfg

    monkeypatch.setattr(bcfg.settings, "ARM_TRANSCODE_CAPABLE", True)
    monkeypatch.setattr(bcfg.settings, "ARM_TRANSCODE_DOCKER_HOST", "")

    db = FakeSession()
    db.rows["config"] = [Config(id=1, transcode_enabled=False)]
    assert await transcode_enabled_now(db) is False  # type: ignore[arg-type]

    db.rows["config"][0].transcode_enabled = True
    assert await transcode_enabled_now(db) is True  # type: ignore[arg-type]


async def test_transcode_enabled_now_null_column_and_missing_row_mean_enabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from arm_backend import config as bcfg

    monkeypatch.setattr(bcfg.settings, "ARM_TRANSCODE_CAPABLE", True)
    monkeypatch.setattr(bcfg.settings, "ARM_TRANSCODE_DOCKER_HOST", "")

    db = FakeSession()
    db.rows["config"] = [Config(id=1, transcode_enabled=None)]
    assert await transcode_enabled_now(db) is True  # type: ignore[arg-type]

    db.rows["config"] = []
    assert await transcode_enabled_now(db) is True  # type: ignore[arg-type]


async def test_find_collisions_skips_live_rows_without_output_path(tmp_path: Path) -> None:
    """A live task with a blank output_path can never be an existing-task
    collision (the column is only filled once a path is resolved)."""
    db = FakeSession()
    db.rows["transcode_tasks"] = [
        TranscodeTask(
            id="txt_blank",
            session_application_id="sap_1",
            source_track_id="trk_1",
            status=TranscodeTaskStatus.IN_PROGRESS,
            output_path="",
            progress_pct=0,
            attempts=0,
        )
    ]
    cols = await find_collisions(db, _resolved("", "a.flac"), tmp_path, job_id="job_applying")  # type: ignore[arg-type]
    assert not any(c.reason == "existing_task" for c in cols)


def test_stat_exists_refuses_a_path_resolving_outside_media_root(tmp_path: Path) -> None:
    media_root = tmp_path / "media"
    media_root.mkdir()
    (media_root / "out").symlink_to(tmp_path)
    with pytest.raises(TemplateValidationError, match="media root"):
        stat_exists(media_root, "out/x.mkv")
    with pytest.raises(TemplateValidationError, match="media root"):
        stat_exists(media_root, "../x.mkv")


async def test_find_collisions_refuses_a_path_outside_media_root(tmp_path: Path) -> None:
    with pytest.raises(TemplateValidationError, match="media root"):
        await find_collisions(FakeSession(), _resolved("../x.mkv"), tmp_path / "media", job_id="job_applying")  # type: ignore[arg-type]
