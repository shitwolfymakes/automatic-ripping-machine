import pytest


from arm_backend.path_template import TemplateValidationError
from arm_backend.transcode_apply import _build_track_ctx, compute_outputs
from arm_common import (
    ContainerFormat,
    DiscType,
    Job,
    JobStatus,
    MediaType,
    Session,
    Track,
    TrackKind,
    TrackRole,
    TranscodePreset,
    TranscodeTool,
)


def _movie_session(template: str) -> Session:
    return Session(
        id="ses_x",
        name="My Plex 1080p",
        media_type=MediaType.MOVIE,
        rip_preset_id="rpr_x",
        transcode_preset_id="tpr_x",
        output_path_template=template,
    )


def _movie_preset() -> TranscodePreset:
    return TranscodePreset(
        id="tpr_x",
        name="Plex 1080p H.265",
        media_type=MediaType.MOVIE,
        tool=TranscodeTool.HANDBRAKE,
        container=ContainerFormat.MKV,
        encoder="preset",
    )


def _job(title: str | None = "Iron Man", year: int | None = 2008, status: JobStatus = JobStatus.RIPPED) -> Job:
    return Job(
        id="job_01JZXR7K3M5Q8N4VWA00000001",
        drive_id="drv_x",
        disc_type=DiscType.DVD,
        title=title,
        year=year,
        status=status,
    )


def _video_track(idx: int, duration: int = 8000) -> Track:
    return Track(
        id=f"trk_{idx}",
        job_id="job_01JZXR7K3M5Q8N4VWA00000001",
        kind=TrackKind.VIDEO_TITLE,
        index=idx,
        source_ref=str(idx),
        expected_duration_seconds=duration,
    )


def test_compute_outputs_movie_happy_path() -> None:
    job = _job()
    sess = _movie_session("{title} ({year})/{title} ({year}) - {transcode_slug}.{ext}")
    tp = _movie_preset()
    resolved = compute_outputs(job, [_video_track(1)], sess, tp)
    assert len(resolved) == 1
    assert resolved[0].track_id == "trk_1"
    assert resolved[0].output_path == "Iron Man (2008)/Iron Man (2008) - plex-1080p-h-265.mkv"


def test_compute_outputs_skips_non_relevant_track_kinds() -> None:
    job = _job()
    sess = _movie_session("{title} ({year})/{title} - {transcode_slug}.{ext}")
    tp = _movie_preset()
    audio = Track(
        id="trk_a", job_id="job_01JZXR7K3M5Q8N4VWA00000001", kind=TrackKind.AUDIO_TRACK, index=2, source_ref="2"
    )
    resolved = compute_outputs(job, [_video_track(1), audio], sess, tp)
    assert len(resolved) == 1
    assert resolved[0].track_id == "trk_1"


def test_compute_outputs_empty_token_raises() -> None:
    job = _job(title=None, year=None)
    sess = _movie_session("{title} ({year})/{title} - {transcode_slug}.{ext}")
    tp = _movie_preset()
    with pytest.raises(TemplateValidationError, match="resolved empty"):
        compute_outputs(job, [_video_track(1)], sess, tp)


def test_compute_outputs_drops_empty_optional_year() -> None:
    job = _job(year=None)
    sess = _movie_session("{title} ({year?})/{title} ({year?}).{ext}")
    [task] = compute_outputs(job, [_video_track(1)], sess, _movie_preset())
    assert task.output_path == "Iron Man/Iron Man.mkv"


def test_compute_outputs_token_used_required_and_optional_stays_required() -> None:
    job = _job(year=None)
    sess = _movie_session("{title} ({year?})/{title} {year}.{ext}")
    with pytest.raises(TemplateValidationError, match=r"token \{year\} resolved empty.*\{year\?\}"):
        compute_outputs(job, [_video_track(1)], sess, _movie_preset())


def test_compute_outputs_no_optional_hint_for_never_optional_token(monkeypatch: pytest.MonkeyPatch) -> None:
    from arm_backend import transcode_apply

    monkeypatch.setattr(transcode_apply, "_build_track_ctx", lambda *a, **k: {"title": "Iron Man", "ext": ""})
    sess = _movie_session("{title}.{ext}")
    with pytest.raises(TemplateValidationError, match=r"token \{ext\} resolved empty") as exc:
        compute_outputs(_job(), [_video_track(1)], sess, _movie_preset())
    assert "optional" not in str(exc.value)


def test_compute_outputs_iso_no_transcode_preset() -> None:
    job = _job()
    sess = Session(
        id="ses_iso",
        name="ISO dump",
        media_type=MediaType.ISO,
        rip_preset_id="rpr_iso",
        transcode_preset_id=None,
        output_path_template="{title} ({year})/{title} ({year}).{ext}",
    )
    track = Track(
        id="trk_iso", job_id="job_01JZXR7K3M5Q8N4VWA00000001", kind=TrackKind.VIDEO_TITLE, index=1, source_ref="full"
    )
    # ISO ext is fixed by media_type, not by a transcode preset — but our context
    # populates `ext` from transcode_preset.container. So an ISO session with no
    # preset *will* fail on `{ext}` at apply time. The seeder template uses a
    # literal `.iso` extension instead, which is the right pattern; verify that.
    sess.output_path_template = "{title} ({year})/{title} ({year}).iso"
    resolved = compute_outputs(job, [track], sess, None)
    assert len(resolved) == 1
    assert resolved[0].output_path == "Iron Man (2008)/Iron Man (2008).iso"


def test_compute_outputs_archive_multiple_tracks() -> None:
    job = _job()
    sess = _movie_session(
        "{title} ({year})/{title} ({year}) - Track {track} ({duration_human}) - {transcode_slug}.{ext}"
    )
    tp = _movie_preset()
    tracks = [_video_track(1, 7800), _video_track(2, 1200), _video_track(3, 600)]
    resolved = compute_outputs(job, tracks, sess, tp)
    paths = [r.output_path for r in resolved]
    assert paths[0] == "Iron Man (2008)/Iron Man (2008) - Track 02 (02h10m) - plex-1080p-h-265.mkv"
    assert paths[1] == "Iron Man (2008)/Iron Man (2008) - Track 03 (00h20m) - plex-1080p-h-265.mkv"
    assert paths[2] == "Iron Man (2008)/Iron Man (2008) - Track 04 (00h10m) - plex-1080p-h-265.mkv"


def test_compute_outputs_tv_with_job_season_disc() -> None:
    job = Job(
        id="job_01JZXR7K3M5Q8N4VWA0000000E",
        drive_id="drv_x",
        disc_type=DiscType.DVD,
        title="Battlestar Galactica",
        year=2004,
        status=JobStatus.RIPPED,
        season=1,
        disc_number=2,
    )
    sess = Session(
        id="ses_tv",
        name="Plex TV 1080p H.265",
        media_type=MediaType.TV,
        rip_preset_id="rpr_x",
        transcode_preset_id="tpr_x",
        output_path_template="{show} ({year})/Season {season}/S{season}D{disc}T{track} - {transcode_slug}.{ext}",
    )
    tp = _movie_preset()
    tp.media_type = MediaType.TV
    tp.name = "Plex TV 1080p H.265"
    track = Track(
        id="trk_1",
        job_id="job_01JZXR7K3M5Q8N4VWA0000000E",
        kind=TrackKind.VIDEO_TITLE,
        index=1,
        source_ref="1",
        expected_duration_seconds=2700,
    )
    resolved = compute_outputs(job, [track], sess, tp)
    assert resolved[0].output_path == ("Battlestar Galactica (2004)/Season 01/S01D02T02 - plex-tv-1080p-h-265.mkv")


# ── helpers for per-track identity / episode / excluded / custom_filename tests ──


def _tv_session(template: str) -> Session:
    return Session(
        id="ses_tv2",
        name="TV 1080p",
        media_type=MediaType.TV,
        rip_preset_id="rpr_x",
        transcode_preset_id="tpr_x",
        output_path_template=template,
    )


def _tv_preset() -> TranscodePreset:
    tp = _movie_preset()
    tp.media_type = MediaType.TV
    tp.name = "TV 1080p H.265"
    return tp


def _tv_job(title: str = "My Show", year: int = 2020) -> Job:
    return Job(
        id="job_01JZXR7K3M5Q8N4VWA0000000T",
        drive_id="drv_x",
        disc_type=DiscType.DVD,
        title=title,
        year=year,
        status=JobStatus.RIPPED,
        media_type=MediaType.TV,
        season=1,
        disc_number=1,
    )


def _tv_track(
    idx: int,
    *,
    episode_number: int | None = None,
    episode_number_end: int | None = None,
    episode_name: str | None = None,
    title: str | None = None,
    excluded: bool = False,
    custom_filename: str | None = None,
    role: TrackRole | None = None,
) -> Track:
    return Track(
        id=f"trk_{idx}",
        job_id="job_01JZXR7K3M5Q8N4VWA0000000T",
        kind=TrackKind.VIDEO_TITLE,
        index=idx,
        source_ref=str(idx),
        episode_number=episode_number,
        episode_number_end=episode_number_end,
        episode_name=episode_name,
        title=title,
        excluded=excluded,
        custom_filename=custom_filename,
        role=role,
    )


# ── 1. excluded skips transcode ──


def test_excluded_track_skipped() -> None:
    job = _tv_job()
    sess = _tv_session("{show} ({year})/S01E{track} - {transcode_slug}.{ext}")
    tp = _tv_preset()
    tracks = [_tv_track(1), _tv_track(2, excluded=True)]
    resolved = compute_outputs(job, tracks, sess, tp)
    assert len(resolved) == 1
    assert resolved[0].track_id == "trk_1"


# ── 2. per-track title overrides job ──


def test_per_track_title_overrides_job() -> None:
    job = _job()  # title="Iron Man"
    sess = _movie_session("{title} ({year?})/{title}.{ext}")
    tp = _movie_preset()
    track = Track(
        id="trk_1",
        job_id="job_01JZXR7K3M5Q8N4VWA00000001",
        kind=TrackKind.VIDEO_TITLE,
        index=1,
        source_ref="1",
        title="Episode A",
    )
    resolved = compute_outputs(job, [track], sess, tp)
    assert "Episode A" in resolved[0].output_path
    assert "Iron Man" not in resolved[0].output_path


# ── 3. null title inherits job ──


def test_null_track_title_inherits_job() -> None:
    job = _job()  # title="Iron Man"
    sess = _movie_session("{title} ({year})/{title}.{ext}")
    tp = _movie_preset()
    track = Track(
        id="trk_1",
        job_id="job_01JZXR7K3M5Q8N4VWA00000001",
        kind=TrackKind.VIDEO_TITLE,
        index=1,
        source_ref="1",
        title=None,
    )
    resolved = compute_outputs(job, [track], sess, tp)
    assert "Iron Man" in resolved[0].output_path


# ── 4. episode tokens render per-track ──


def test_episode_tokens_render_per_track() -> None:
    job = _tv_job()
    sess = _tv_session(
        "{show} ({year})/Season {season}/{show} S01E{episode} - {episode_title} - {transcode_slug}.{ext}"
    )
    tp = _tv_preset()
    tracks = [
        _tv_track(1, episode_number=1, episode_name="Pilot"),
        _tv_track(2, episode_number=2, episode_name="Part Two"),
    ]
    resolved = compute_outputs(job, tracks, sess, tp)
    assert len(resolved) == 2
    assert "01" in resolved[0].output_path and "Pilot" in resolved[0].output_path
    assert "02" in resolved[1].output_path and "Part Two" in resolved[1].output_path
    assert resolved[0].output_path != resolved[1].output_path


# ── 5. unedited episode (episode_number=None) fails loudly ──


def test_unedited_episode_token_raises() -> None:
    job = _tv_job()
    sess = _tv_session("{show} ({year})/S01E{episode} - {transcode_slug}.{ext}")
    tp = _tv_preset()
    # episode_number is None → episode token resolves to "" → TemplateValidationError
    tracks = [_tv_track(1, episode_number=None)]
    with pytest.raises(TemplateValidationError, match="resolved empty"):
        compute_outputs(job, tracks, sess, tp)


# ── 6. custom_filename overrides rendered name, preserves directory ──


def test_custom_filename_overrides_name_keeps_dir() -> None:
    job = _tv_job()
    sess = _tv_session("{show} ({year})/Season {season}/{show} S01E{track} - {transcode_slug}.{ext}")
    tp = _tv_preset()
    track = _tv_track(1, custom_filename="S01E01")
    resolved = compute_outputs(job, [track], sess, tp)
    path = resolved[0].output_path
    # Filename should be "S01E01.mkv"; directory should be template-rendered
    assert path.endswith("S01E01.mkv")
    assert "My Show (2020)/Season 01" in path


def test_custom_filename_already_has_correct_ext_no_double() -> None:
    # custom_filename already carries the right extension — must not double it
    job = _tv_job()
    sess = _tv_session("{show} ({year})/Season {season}/{show} S01E{track} - {transcode_slug}.{ext}")
    tp = _tv_preset()
    track = _tv_track(1, custom_filename="S01E01.mkv")
    resolved = compute_outputs(job, [track], sess, tp)
    path = resolved[0].output_path
    assert path.endswith("S01E01.mkv")
    assert not path.endswith(".mkv.mkv")


def test_custom_filename_different_ext_stripped_and_resolved_ext_appended() -> None:
    # custom_filename carries a different extension — strip it, append the resolved one
    job = _tv_job()
    sess = _tv_session("{show} ({year})/Season {season}/{show} S01E{track} - {transcode_slug}.{ext}")
    tp = _tv_preset()
    track = _tv_track(1, custom_filename="S01E01.avi")
    resolved = compute_outputs(job, [track], sess, tp)
    path = resolved[0].output_path
    assert path.endswith("S01E01.mkv")
    assert not path.endswith(".avi.mkv")


def test_tv_tokens_prefer_job_columns_over_metadata(tmp_path) -> None:
    """{season}/{disc} read jobs.season / jobs.disc_number (zero-padded); a
    stale top-level metadata key is never read."""
    job = Job(
        id="job_tv2",
        drive_id="drv_x",
        disc_type=DiscType.DVD,
        title="Battlestar Galactica",
        year=2004,
        status=JobStatus.RIPPED,
        metadata_json={"season": "09", "disc": "09"},  # stale legacy keys are not read
    )
    job.season = 1
    job.disc_number = 2
    sess = Session(
        id="ses_tv",
        name="Plex TV 1080p H.265",
        media_type=MediaType.TV,
        rip_preset_id="rpr_x",
        transcode_preset_id="tpr_x",
        output_path_template="{show} ({year})/Season {season}/S{season}D{disc}T{track} - {transcode_slug}.{ext}",
    )
    tp = _movie_preset()
    tp.media_type = MediaType.TV
    tp.name = "Plex TV 1080p H.265"
    track = Track(
        id="trk_1",
        job_id="job_tv2",
        kind=TrackKind.VIDEO_TITLE,
        index=3,
        source_ref="3",
        expected_duration_seconds=2700,
    )
    resolved = compute_outputs(job, [track], sess, tp)
    assert resolved[0].output_path.startswith("Battlestar Galactica (2004)/Season 01/S01D02T04 - ")


def test_season_token_ignores_a_top_level_season_key() -> None:
    job = _tv_job()
    job.season = None
    job.metadata_json = {"season": "09"}
    track = _tv_track(1)

    assert _build_track_ctx(job, track, _tv_preset())["season"] == ""


def test_disc_token_ignores_a_top_level_disc_key() -> None:
    job = _tv_job()
    job.disc_number = None
    job.metadata_json = {"disc": "02"}
    track = _tv_track(1)

    assert _build_track_ctx(job, track, _tv_preset())["disc"] == ""


def test_artist_and_album_tokens_ignore_top_level_artist_album() -> None:
    job = _tv_job()
    job.metadata_json = {"artist": "Bjork", "album": "Homogenic"}
    ctx = _build_track_ctx(job, _tv_track(1), _tv_preset())

    assert ctx["artist"] == ""
    assert ctx["album"] == ""


def test_season_token_prefers_track_season() -> None:
    """Track's season (from disc map or episode match) overrides job.season."""
    job = Job(
        id="job_season_track",
        drive_id="drv_x",
        disc_type=DiscType.DVD,
        title="Show",
        year=2020,
        status=JobStatus.RIPPED,
        season=1,
    )
    sess = _tv_session("{show} ({year})/Season {season}/{show} S{season}E{track} - {transcode_slug}.{ext}")
    tp = _tv_preset()
    track = Track(
        id="trk_1",
        job_id="job_season_track",
        kind=TrackKind.VIDEO_TITLE,
        index=1,
        source_ref="1",
        season=3,
    )
    resolved = compute_outputs(job, [track], sess, tp)
    assert resolved[0].output_path.startswith("Show (2020)/Season 03/Show S03E02 - ")


def test_season_token_falls_back_to_job_season() -> None:
    """Track's season=None → fall back to job.season."""
    job = Job(
        id="job_season_fallback",
        drive_id="drv_x",
        disc_type=DiscType.DVD,
        title="Show",
        year=2020,
        status=JobStatus.RIPPED,
        season=2,
    )
    sess = _tv_session("{show} ({year})/Season {season}/{show} S{season}E{track} - {transcode_slug}.{ext}")
    tp = _tv_preset()
    track = Track(
        id="trk_1",
        job_id="job_season_fallback",
        kind=TrackKind.VIDEO_TITLE,
        index=1,
        source_ref="1",
        season=None,
    )
    resolved = compute_outputs(job, [track], sess, tp)
    assert resolved[0].output_path.startswith("Show (2020)/Season 02/Show S02E02 - ")


# ── two-episode {episode} range + role-aware episode-token checks ──


def _ctx_for(**track_kwargs: object) -> dict[str, str]:
    job = _tv_job()
    track = _tv_track(1, **track_kwargs)
    tp = _tv_preset()
    return _build_track_ctx(job, track, tp)


def test_episode_token_renders_two_episode_range() -> None:
    ctx = _ctx_for(episode_number=1, episode_number_end=2)
    assert ctx["episode"] == "01-E02"


def test_episode_token_ignores_end_not_after_start() -> None:
    assert _ctx_for(episode_number=3, episode_number_end=3)["episode"] == "03"


def test_tv_template_skips_episode_tokens_for_non_episode_titles() -> None:
    template = "{show}/Season {season}/{show} - S{season}E{episode} - {episode_title}.{ext}"
    job = _tv_job(title="Show")
    tracks = [
        _tv_track(1, role=TrackRole.EPISODE, episode_number=1, episode_name="Pilot"),
        _tv_track(2, role=TrackRole.MAIN),  # bonus film, no episode
        _tv_track(3, role=TrackRole.EXTRA),
    ]
    sess = _tv_session(template)
    tp = _tv_preset()
    out = {r.track_id: r.output_path for r in compute_outputs(job, tracks, sess, tp)}
    assert out["trk_1"] == "Show/Season 01/Show - S01E01 - Pilot.mkv"
    # Distinct paths: the dangling "E" is dropped and the track number is
    # appended (the template has no {track}), so bonus titles never collide.
    assert out["trk_2"] == "Show/Season 01/Show - S01 - T03.mkv"
    assert out["trk_3"] == "Show/Season 01/Show - S01 - T04.mkv"


def test_bonus_title_gets_no_track_suffix_when_template_has_track() -> None:
    template = "{show}/Season {season}/{show} - S{season}E{episode} - T{track}.{ext}"
    job = _tv_job(title="Show")
    tracks = [_tv_track(2, role=TrackRole.EXTRA), _tv_track(3, role=TrackRole.EXTRA)]
    sess = _tv_session(template)
    tp = _tv_preset()
    out = {r.track_id: r.output_path for r in compute_outputs(job, tracks, sess, tp)}
    assert out == {
        "trk_2": "Show/Season 01/Show - S01 - T03.mkv",
        "trk_3": "Show/Season 01/Show - S01 - T04.mkv",
    }


def test_bonus_title_tidies_only_segments_with_an_empty_episode_token() -> None:
    # The show folder's double space is not near an episode token: it stays
    # byte-for-byte; only the filename segment is tidied.
    template = "{show}  -  Collection/Season {season}/{show} - S{season}E{episode}.{ext}"
    job = _tv_job(title="Show")
    sess = _tv_session(template)
    tp = _tv_preset()
    out = compute_outputs(job, [_tv_track(4, role=TrackRole.EXTRA)], sess, tp)
    assert out[0].output_path == "Show  -  Collection/Season 01/Show - S01 - T05.mkv"


def test_bonus_title_keeps_e_that_is_not_dangling() -> None:
    # "S01Extras" is not a dangling E (a letter follows); an extensionless
    # final segment gets the track suffix at its end.
    template = "{show}/S{season}Extras {episode_title}"
    job = _tv_job(title="Show")
    sess = _tv_session(template)
    tp = _tv_preset()
    out = compute_outputs(job, [_tv_track(5, role=TrackRole.EXTRA)], sess, tp)
    assert out[0].output_path == "Show/S01Extras - T06"


def test_episode_role_with_empty_episode_still_fails() -> None:
    template = "{show} - S{season}E{episode}.{ext}"
    job = _tv_job()
    track = _tv_track(1, role=TrackRole.EPISODE)
    sess = _tv_session(template)
    tp = _tv_preset()
    with pytest.raises(TemplateValidationError):
        compute_outputs(job, [track], sess, tp)


def test_unknown_role_on_tv_disc_keeps_strict_check() -> None:
    template = "{show} - S{season}E{episode}.{ext}"
    job = _tv_job()
    track = _tv_track(1, role=None)
    sess = _tv_session(template)
    tp = _tv_preset()
    with pytest.raises(TemplateValidationError):
        compute_outputs(job, [track], sess, tp)


def test_unidentified_job_on_tv_session_role_none_keeps_strict_check() -> None:
    """An unidentified job (media_type=None) can still be applied to a TV
    session (auto_session.py allows this); a role-None track must fall back
    to the session's media type, not silently go lenient."""
    template = "{show} - S{season}E{episode}.{ext}"
    job = _tv_job()
    job.media_type = None
    track = _tv_track(1, role=None)
    sess = _tv_session(template)
    tp = _tv_preset()
    with pytest.raises(TemplateValidationError):
        compute_outputs(job, [track], sess, tp)


def test_tidy_raises_when_a_path_segment_becomes_empty() -> None:
    """A leading segment made entirely of skipped episode tokens must not
    collapse to "" (which would escape MEDIA_ROOT via a leading "/" once
    joined downstream) — raise instead of returning it."""
    template = "{episode_title}/{show} S{season}E{episode}.{ext}"
    job = _tv_job()
    track = _tv_track(1, role=TrackRole.EXTRA)
    sess = _tv_session(template)
    tp = _tv_preset()
    with pytest.raises(TemplateValidationError):
        compute_outputs(job, [track], sess, tp)


def test_tidy_raises_when_the_final_segment_becomes_empty() -> None:
    """The track suffix must not rescue a filename made only of skipped
    episode tokens: the empty-segment rule still applies."""
    template = "{show}/{episode_title}"
    job = _tv_job()
    sess = _tv_session(template)
    tp = _tv_preset()
    with pytest.raises(TemplateValidationError):
        compute_outputs(job, [_tv_track(1, role=TrackRole.EXTRA)], sess, tp)


def test_bonus_title_with_only_an_extension_gets_a_bare_track_name() -> None:
    template = "{show}/{episode_title}.{ext}"
    job = _tv_job(title="Show")
    sess = _tv_session(template)
    tp = _tv_preset()
    out = compute_outputs(job, [_tv_track(6, role=TrackRole.EXTRA)], sess, tp)
    assert out[0].output_path == "Show/T07.mkv"


def test_paths_without_skipped_tokens_are_untouched() -> None:
    # A movie template with double spaces / dashes renders byte-for-byte as
    # before: no episode token was allowed to render empty, so nothing is tidied.
    template = "{title} ({year})/{title} ({year})  -  {transcode_slug}.{ext}"
    job = _job(title="Arrival", year=2016)
    sess = _movie_session(template)
    tp = _movie_preset()
    track = Track(
        id="trk_1",
        job_id=job.id,
        kind=TrackKind.VIDEO_TITLE,
        index=1,
        source_ref="1",
        role=TrackRole.MAIN,
    )
    resolved = compute_outputs(job, [track], sess, tp)
    assert resolved[0].output_path == "Arrival (2016)/Arrival (2016)  -  plex-1080p-h-265.mkv"


def test_bonus_title_with_an_empty_optional_year() -> None:
    # Both empty-token rules at once: the optional {year?} drops with its
    # brackets, and the bonus title's empty episode tokens are tidied away.
    template = "{show} ({year?})/Season {season}/{show} - S{season}E{episode} - {episode_title}.{ext}"
    job = _tv_job(title="Show", year=None)  # type: ignore[arg-type]
    tracks = [
        _tv_track(1, role=TrackRole.EPISODE, episode_number=1, episode_name="Pilot"),
        _tv_track(2, role=TrackRole.EXTRA),
    ]
    sess = _tv_session(template)
    tp = _tv_preset()
    out = {r.track_id: r.output_path for r in compute_outputs(job, tracks, sess, tp)}
    assert out == {
        "trk_1": "Show/Season 01/Show - S01E01 - Pilot.mkv",
        "trk_2": "Show/Season 01/Show - S01 - T03.mkv",
    }


def test_bonus_title_drops_a_segment_made_only_of_an_empty_optional_token() -> None:
    # The per-segment render must collapse a lone `{year?}` segment
    # like the whole-template render does, not raise "output path is empty".
    template = "{show}/{year?}/Season {season}/{show} - S{season}E{episode} - {episode_title?}.{ext}"
    job = _tv_job(title="Show", year=None)  # type: ignore[arg-type]
    tracks = [
        _tv_track(1, role=TrackRole.EPISODE, episode_number=1, episode_name="Pilot"),
        _tv_track(2, role=TrackRole.EXTRA),
    ]
    sess = _tv_session(template)
    tp = _tv_preset()
    out = {r.track_id: r.output_path for r in compute_outputs(job, tracks, sess, tp)}
    assert out == {
        "trk_1": "Show/Season 01/Show - S01E01 - Pilot.mkv",
        "trk_2": "Show/Season 01/Show - S01 - T03.mkv",
    }


def _backup_session() -> Session:
    return Session(
        id="ses_builtin_bd_backup",
        name="Blu-ray: Decrypted backup",
        media_type=MediaType.ISO,
        rip_preset_id="rpr_builtin_bd_backup",
        transcode_preset_id=None,
        output_path_template="{title} ({year?})",
    )


def _backup_track() -> Track:
    return Track(
        id="trk_bk", job_id="job_01JZXR7K3M5Q8N4VWA00000001", kind=TrackKind.DISC_BACKUP, index=0, source_ref="full"
    )


def test_compute_outputs_files_a_disc_backup_as_the_title_folder() -> None:
    resolved = compute_outputs(_job(), [_backup_track()], _backup_session(), None)
    assert [r.output_path for r in resolved] == ["Iron Man (2008)"]


def test_compute_outputs_disc_backup_without_a_year_drops_the_parentheses() -> None:
    resolved = compute_outputs(_job(title="IRON_MAN", year=None), [_backup_track()], _backup_session(), None)
    assert [r.output_path for r in resolved] == ["IRON_MAN"]


_PLEX = "{title} ({year?}) [{edition?}]/{title} ({year?}) [{edition?}] ({track_label?}) - {transcode_slug}.{ext}"


def _plex_preset() -> TranscodePreset:
    tp = _movie_preset()
    tp.name = "plex-1080p-h265"
    return tp


def test_per_track_movie_drops_the_track_label() -> None:
    job = _job(title="Sci Fi Creature Classics", year=None)
    track = _video_track(1)
    track.title, track.year = "The Mole People", 1956
    path = compute_outputs(job, [track], _movie_session(_PLEX), _plex_preset())[0].output_path
    assert path == "The Mole People (1956)/The Mole People (1956) - plex-1080p-h265.mkv"


def test_a_track_named_without_a_year_takes_no_year_from_the_disc() -> None:
    """A track with its own title names itself: the disc's year belongs to
    the disc, so a track named by hand with no year has none."""
    job = _job(title="Box Set", year=2006)
    track = _video_track(1)
    track.title, track.year = "The Mole People", None
    path = compute_outputs(job, [track], _movie_session(_PLEX), _plex_preset())[0].output_path
    assert path == "The Mole People/The Mole People - plex-1080p-h265.mkv"


def test_an_untitled_track_keeps_the_disc_year() -> None:
    job = _job(title="Box Set", year=2006)
    path = compute_outputs(job, [_video_track(1)], _movie_session(_PLEX), _plex_preset())[0].output_path
    assert path == "Box Set (2006)/Box Set (2006) (Track 02) - plex-1080p-h265.mkv"


def test_untitled_track_is_numbered_from_one_after_the_disc_title() -> None:
    job = _job(title="SCI FI CREATURE CLASSICS", year=None)
    path = compute_outputs(job, [_video_track(2)], _movie_session(_PLEX), _plex_preset())[0].output_path
    assert path == "SCI FI CREATURE CLASSICS/SCI FI CREATURE CLASSICS (Track 03) - plex-1080p-h265.mkv"


def test_edition_names_the_cut() -> None:
    job = _job(title="Blade Runner", year=1982)
    track = _video_track(0)
    track.title, track.year, track.edition = "Blade Runner", 1955, "Director's Cut"
    path = compute_outputs(job, [track], _movie_session(_PLEX), _plex_preset())[0].output_path
    assert path == "Blade Runner (1955) [Director's Cut]/Blade Runner (1955) [Director's Cut] - plex-1080p-h265.mkv"


def test_no_year_and_no_edition_leave_a_clean_name() -> None:
    job = _job(title="The Mole People", year=None)
    track = _video_track(0)
    track.title = "The Mole People"
    path = compute_outputs(job, [track], _movie_session(_PLEX), _plex_preset())[0].output_path
    assert path == "The Mole People/The Mole People - plex-1080p-h265.mkv"


def test_a_reincluded_track_gets_an_output() -> None:
    job = _job()
    track = _video_track(1)
    track.excluded = True
    sess, tp = _movie_session(_PLEX), _plex_preset()
    assert compute_outputs(job, [track], sess, tp) == []
    track.excluded = False
    assert [r.track_id for r in compute_outputs(job, [track], sess, tp)] == ["trk_1"]


def test_tv_track_token_is_numbered_from_one() -> None:
    job = _job(title="Show", year=None)
    track = _video_track(0)
    sess = _tv_session("{show}/T{track} - {transcode_slug}.{ext}")
    assert compute_outputs(job, [track], sess, _plex_preset())[0].output_path == "Show/T01 - plex-1080p-h265.mkv"


@pytest.mark.parametrize("title", ["../../etc", "/etc/passwd", "..", "a/../../b", "x\x00y"])
def test_compute_outputs_keeps_hostile_titles_inside_the_media_root(title: str) -> None:
    sess = _movie_session("{title}/{title} - {transcode_slug}.{ext}")
    try:
        [task] = compute_outputs(_job(title=title), [_video_track(1)], sess, _movie_preset())
    except TemplateValidationError:
        return
    parts = task.output_path.split("/")
    assert not task.output_path.startswith("/")
    assert ".." not in parts
    assert "\x00" not in task.output_path


def test_bonus_title_tidied_into_a_parent_segment_raises() -> None:
    """Tidying runs after the per-segment check, so `..-{episode}` becomes `..` for a bonus
    title; the joined path is checked again and refused."""
    template = "..-{episode}/{show} - S{season}E{episode}.{ext}"
    sess = _tv_session(template)
    with pytest.raises(TemplateValidationError, match="media root"):
        compute_outputs(_tv_job(title="Show"), [_tv_track(2, role=TrackRole.EXTRA)], sess, _tv_preset())


def _version_track(idx: int, source_ref: str) -> Track:
    return Track(
        id=f"trk_{idx}",
        job_id="job_01JZXR7K3M5Q8N4VWA00000001",
        kind=TrackKind.VIDEO_TITLE,
        index=idx,
        source_ref=source_ref,
        expected_duration_seconds=9800,
    )


def test_every_built_in_movie_template_gives_a_disc_of_versions_distinct_paths() -> None:
    """A main feature, its other angle, a shorter copy and an extra, all ticked: no two share a path."""
    from arm_backend.seeders import SESSIONS

    tracks = [
        _version_track(2, "00102.mpls"),
        _version_track(3, "00334.mpls:1"),
        _version_track(4, "00334.mpls:2"),
        _version_track(5, "00342.mpls"),
    ]
    templates = [s["output_path_template"] for s in SESSIONS if s["media_type"] == MediaType.MOVIE]
    assert templates
    for template in templates:
        paths = [r.output_path for r in compute_outputs(_job(), tracks, _movie_session(template), _movie_preset())]
        assert len(paths) == 4 and len(set(paths)) == 4, (template, paths)


def test_a_custom_movie_template_without_a_per_title_token_resolves_ticked_titles_to_one_path() -> None:
    """Not told apart here on purpose: apply refuses the job as `duplicate_in_request` so the operator fixes
    the template (test_apply_duplicate_in_request_collision_for_multi_track_no_track_token)."""
    sess = _movie_session("{title} ({year?})/{title} ({year?}).{ext}")
    tracks = [_version_track(3, "00334.mpls:1"), _version_track(4, "00334.mpls:2")]
    paths = [r.output_path for r in compute_outputs(_job(), tracks, sess, _movie_preset())]
    assert paths[0] == paths[1]


def test_season_token_ignores_a_top_level_season_key() -> None:
    job = _tv_job()
    job.season = None
    job.metadata_json = {"season": "09"}
    track = _tv_track(1)

    assert _build_track_ctx(job, track, _tv_preset())["season"] == ""
