"""Extras templates (D82-D84): routing by output category, the `{extra_title}` token, validation, defaults."""

from __future__ import annotations

import pytest

from arm_backend.path_template import (
    DEFAULT_EXTRAS_TEMPLATES,
    TemplateValidationError,
    default_extras_templates,
    tokens_for_media,
    validate_extras_templates,
    validate_template,
)
from arm_backend.transcode_apply import compute_outputs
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
from arm_common.enums import EXTRA_ROLES, TitleClass

MAIN_TEMPLATE = "{title} ({year?})/{title} ({year?}) [{edition?}] - Track {track} - {transcode_slug}.{ext}"
SUFFIX_TRAILER = "{title} ({year?})/{extra_title} - {transcode_slug}-trailer.{ext}"
FRIENDSHIP = "Friendship (2024)"


def _session(extras: dict[str, str] | None, media_type: MediaType = MediaType.MOVIE) -> Session:
    return Session(
        id="ses_x",
        name="Plex",
        media_type=media_type,
        rip_preset_id="rpr_x",
        transcode_preset_id="tpr_x",
        output_path_template=MAIN_TEMPLATE,
        extras_templates=extras,
    )


def _preset() -> TranscodePreset:
    return TranscodePreset(
        id="tpr_x",
        name="Plex 1080p H.265",
        media_type=MediaType.MOVIE,
        tool=TranscodeTool.HANDBRAKE,
        container=ContainerFormat.MKV,
        encoder="preset",
    )


def _job() -> Job:
    return Job(
        id="job_1", drive_id="drv_x", disc_type=DiscType.BLURAY, title="Friendship", year=2024, status=JobStatus.RIPPED
    )


def _track(
    idx: int, seconds: int, *, role: TrackRole | None = None, name: str | None = None, custom: str | None = None
) -> Track:
    return Track(
        id=f"trk_{idx}",
        job_id="job_1",
        kind=TrackKind.VIDEO_TITLE,
        index=idx,
        source_ref=str(idx),
        duration_seconds=seconds,
        role=role,
        episode_name=name,
        custom_filename=custom,
    )


def _paths(session: Session, tracks: list[Track]) -> dict[str, str]:
    return {r.track_id: r.output_path for r in compute_outputs(_job(), tracks, session, _preset())}


def test_friendship_short_title_without_a_role_goes_under_other() -> None:
    paths = _paths(_session(dict(DEFAULT_EXTRAS_TEMPLATES)), [_track(0, 6036), _track(1, 144)])
    assert paths["trk_0"] == f"{FRIENDSHIP}/{FRIENDSHIP} - Track 01 - plex-1080p-h-265.mkv"
    assert paths["trk_1"] == f"{FRIENDSHIP}/Other/Track 02 - plex-1080p-h-265.mkv"


def test_the_longest_title_of_a_disc_with_nothing_feature_length_is_named_as_the_film() -> None:
    """The main-feature picker selects it; naming agrees instead of filing a 40-minute feature under Other."""
    paths = _paths(_session(dict(DEFAULT_EXTRAS_TEMPLATES)), [_track(0, 2400), _track(1, 1200)])
    assert paths["trk_0"] == f"{FRIENDSHIP}/{FRIENDSHIP} - Track 01 - plex-1080p-h-265.mkv"
    assert paths["trk_1"] == f"{FRIENDSHIP}/Other/Track 02 - plex-1080p-h-265.mkv"


def test_a_short_title_ticked_without_the_film_is_still_an_extra() -> None:
    """The category is taken over every title of the job, as the job page shows it, not over the ticked ones."""
    film = _track(0, 6036)
    film.excluded = True
    paths = _paths(_session(dict(DEFAULT_EXTRAS_TEMPLATES)), [film, _track(1, 1200)])
    assert paths == {"trk_1": f"{FRIENDSHIP}/Other/Track 02 - plex-1080p-h-265.mkv"}


def test_a_ticked_copy_is_named_as_the_unticked_title_it_copies() -> None:
    featurette = _track(1, 300, role=TrackRole.FEATURETTE, name="Making Of")
    featurette.excluded = True
    copy = _track(2, 310, name="Making Of")
    copy.title_class, copy.title_class_ref = TitleClass.VARIANT, featurette.source_ref
    paths = _paths(_session(dict(DEFAULT_EXTRAS_TEMPLATES)), [_track(0, 6036), featurette, copy])
    assert paths["trk_2"] == f"{FRIENDSHIP}/Featurettes/Making Of - plex-1080p-h-265.mkv"


def test_the_extras_of_a_session_with_no_transcode_preset_keep_the_mkv_extension() -> None:
    session = _session(default_extras_templates(False))
    session.transcode_preset_id = None
    session.output_path_template = "{title} ({year?})/{title} ({year?}).mkv"
    tracks = [
        _track(0, 6036),
        _track(1, 144, role=TrackRole.TRAILER, name="Theatrical Trailer"),
        _track(2, 90, role=TrackRole.TRAILER, name="Vol. 2 teaser", custom="Teaser"),
    ]
    paths = {r.track_id: r.output_path for r in compute_outputs(_job(), tracks, session, None)}
    assert paths == {
        "trk_0": f"{FRIENDSHIP}/{FRIENDSHIP}.mkv",
        "trk_1": f"{FRIENDSHIP}/Trailers/Theatrical Trailer.mkv",
        "trk_2": f"{FRIENDSHIP}/Trailers/Teaser.mkv",
    }


@pytest.mark.parametrize("has_transcode_preset", [True, False])
def test_the_default_extras_templates_are_valid_for_their_session(has_transcode_preset: bool) -> None:
    validate_extras_templates(default_extras_templates(has_transcode_preset), MediaType.MOVIE, has_transcode_preset)


@pytest.mark.parametrize("blank", ["", "  "])
def test_a_blank_extras_template_is_refused(blank: str) -> None:
    templates = {**DEFAULT_EXTRAS_TEMPLATES, "short": blank}
    with pytest.raises(TemplateValidationError, match=r"extras_templates\[short\]: the template is empty"):
        validate_extras_templates(templates, MediaType.MOVIE, True)


def test_trailer_role_goes_under_trailers_named_by_its_title() -> None:
    tracks = [_track(0, 6036), _track(1, 144, role=TrackRole.TRAILER, name="Theatrical Trailer")]
    paths = _paths(_session(dict(DEFAULT_EXTRAS_TEMPLATES)), tracks)
    assert paths["trk_1"] == f"{FRIENDSHIP}/Trailers/Theatrical Trailer - plex-1080p-h-265.mkv"


def test_a_stored_map_missing_the_extras_kind_is_refused() -> None:
    extras = {k: v for k, v in DEFAULT_EXTRAS_TEMPLATES.items() if k != TrackRole.TRAILER.value}
    tracks = [_track(1, 144, role=TrackRole.TRAILER, name="Theatrical Trailer")]
    with pytest.raises(TemplateValidationError, match="no extras template for role trailer"):
        _paths(_session(extras), tracks)


@pytest.mark.parametrize(
    ("role", "folder"),
    [
        (TrackRole.TRAILER, "Trailers"),
        (TrackRole.FEATURETTE, "Featurettes"),
        (TrackRole.DELETED_SCENE, "Deleted Scenes"),
        (TrackRole.BEHIND_THE_SCENES, "Behind The Scenes"),
        (TrackRole.INTERVIEW, "Interviews"),
        (TrackRole.SHORT, "Shorts"),
        (TrackRole.EXTRA, "Other"),
    ],
)
def test_every_extra_role_has_its_folder(role: TrackRole, folder: str) -> None:
    paths = _paths(_session(dict(DEFAULT_EXTRAS_TEMPLATES)), [_track(0, 6036), _track(1, 300, role=role)])
    assert paths["trk_1"].startswith(f"{FRIENDSHIP}/{folder}/")


def test_a_suffix_template_names_the_extra_beside_the_film() -> None:
    extras = {**DEFAULT_EXTRAS_TEMPLATES, "trailer": SUFFIX_TRAILER}
    tracks = [_track(0, 6036), _track(1, 144, role=TrackRole.TRAILER, name="Theatrical Trailer")]
    assert (
        _paths(_session(extras), tracks)["trk_1"] == f"{FRIENDSHIP}/Theatrical Trailer - plex-1080p-h-265-trailer.mkv"
    )


def test_two_extras_with_one_title_are_told_apart_by_track() -> None:
    tracks = [
        _track(0, 6036),
        _track(1, 90, role=TrackRole.TRAILER, name="Trailer"),
        _track(2, 95, role=TrackRole.TRAILER, name="Trailer"),
        _track(3, 120, role=TrackRole.FEATURETTE, name="Trailer"),
    ]
    paths = _paths(_session(dict(DEFAULT_EXTRAS_TEMPLATES)), tracks)
    assert paths["trk_1"] == f"{FRIENDSHIP}/Trailers/Trailer (Track 02) - plex-1080p-h-265.mkv"
    assert paths["trk_2"] == f"{FRIENDSHIP}/Trailers/Trailer (Track 03) - plex-1080p-h-265.mkv"
    # Same title in another folder is not a clash.
    assert paths["trk_3"] == f"{FRIENDSHIP}/Featurettes/Trailer - plex-1080p-h-265.mkv"


def test_same_title_disambiguation_keeps_a_suffix_style_name_ending_in_its_suffix() -> None:
    extras = {**DEFAULT_EXTRAS_TEMPLATES, "trailer": SUFFIX_TRAILER}
    tracks = [
        _track(0, 6036),
        _track(1, 90, role=TrackRole.TRAILER, name="Trailer"),
        _track(2, 95, role=TrackRole.TRAILER, name="Trailer"),
    ]
    paths = _paths(_session(extras), tracks)
    assert paths["trk_1"].endswith("Trailer (Track 02) - plex-1080p-h-265-trailer.mkv")
    assert paths["trk_2"].endswith("Trailer (Track 03) - plex-1080p-h-265-trailer.mkv")


def test_the_main_feature_still_uses_the_main_template_when_the_role_is_main() -> None:
    paths = _paths(_session(dict(DEFAULT_EXTRAS_TEMPLATES)), [_track(0, 300, role=TrackRole.MAIN)])
    assert paths["trk_0"] == f"{FRIENDSHIP}/{FRIENDSHIP} - Track 01 - plex-1080p-h-265.mkv"


def test_a_custom_filename_replaces_an_extras_stem() -> None:
    tracks = [_track(0, 6036), _track(1, 144, role=TrackRole.TRAILER, name="Trailer", custom="Teaser")]
    assert _paths(_session(dict(DEFAULT_EXTRAS_TEMPLATES)), tracks)["trk_1"] == f"{FRIENDSHIP}/Trailers/Teaser.mkv"


def test_a_session_without_extras_templates_names_every_track_with_the_main_template() -> None:
    tv = _session(None, MediaType.TV)
    tv.output_path_template = (
        "{show} ({year?})/Season {season}/{show} - S{season}D{disc}T{track} - {transcode_slug}.{ext}"
    )
    job = _job()
    job.season = 1
    job.disc_number = 1
    tracks = [_track(0, 2400, role=TrackRole.EPISODE), _track(1, 300, role=TrackRole.TRAILER)]
    tracks[0].episode_number = 1
    tv_paths = {r.track_id: r.output_path for r in compute_outputs(job, tracks, tv, _preset())}
    assert tv_paths["trk_1"].startswith("Friendship (2024)/Season 01/")
    assert "Trailers" not in tv_paths["trk_1"]


def test_default_templates_cover_every_extra_role_and_validate() -> None:
    assert set(DEFAULT_EXTRAS_TEMPLATES) == {r.value for r in EXTRA_ROLES}
    validate_extras_templates(DEFAULT_EXTRAS_TEMPLATES, MediaType.MOVIE, True)


def test_extra_title_is_for_extras_templates_only() -> None:
    template = "{title}/Other/{extra_title} - {transcode_slug}.{ext}"
    assert validate_template(template, MediaType.MOVIE, True, "extra").endswith(
        "Theatrical Trailer - plex-1080p-h265.mkv"
    )
    with pytest.raises(TemplateValidationError, match="extra_title"):
        validate_template(template, MediaType.MOVIE, True)
    assert "extra_title" not in {t["token"] for t in tokens_for_media(MediaType.MOVIE)}
    assert "extra_title" in {t["token"] for t in tokens_for_media(MediaType.MOVIE, "extra")}


def test_extra_title_cannot_be_optional() -> None:
    with pytest.raises(TemplateValidationError):
        validate_template("{title}/{extra_title?}.{ext}", MediaType.MOVIE, True, "extra")


def test_a_bad_extras_template_is_rejected_naming_its_role() -> None:
    bad = {**DEFAULT_EXTRAS_TEMPLATES, "short": "{title}/Shorts/{nope}.{ext}"}
    with pytest.raises(TemplateValidationError, match=r"extras_templates\[short\].*nope"):
        validate_extras_templates(bad, MediaType.MOVIE, True)


def test_an_incomplete_extras_map_is_rejected() -> None:
    partial = {k: v for k, v in DEFAULT_EXTRAS_TEMPLATES.items() if k != "trailer"}
    with pytest.raises(TemplateValidationError, match="exactly these roles"):
        validate_extras_templates(partial, MediaType.MOVIE, True)


def test_a_movie_session_must_have_extras_templates_and_others_must_not() -> None:
    with pytest.raises(TemplateValidationError, match="required"):
        validate_extras_templates(None, MediaType.MOVIE, True)
    with pytest.raises(TemplateValidationError, match="only for movie"):
        validate_extras_templates(DEFAULT_EXTRAS_TEMPLATES, MediaType.TV, True)
    validate_extras_templates(None, MediaType.TV, True)


def test_extras_scope_is_movie_only() -> None:
    with pytest.raises(TemplateValidationError, match="not supported"):
        validate_template("{show}.{ext}", MediaType.TV, True, "extra")


def test_built_in_movie_sessions_ship_the_folder_defaults_and_others_none() -> None:
    from arm_backend.seeders import SESSIONS

    for row in SESSIONS:
        if row["media_type"] is MediaType.MOVIE:
            assert row["extras_templates"] == DEFAULT_EXTRAS_TEMPLATES, row["id"]
        else:
            assert "extras_templates" not in row, row["id"]


def test_switching_to_the_same_variant_keeps_every_template() -> None:
    from arm_backend.path_template import switch_extras_presets

    templates = {**DEFAULT_EXTRAS_TEMPLATES, "trailer": "{title}/Mine/{extra_title} - {transcode_slug}.{ext}"}
    switched = switch_extras_presets(templates, had_transcode_preset=True, has_transcode_preset=True)
    assert switched == templates
    assert switched is not templates
