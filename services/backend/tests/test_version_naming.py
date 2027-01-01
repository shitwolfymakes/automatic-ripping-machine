"""`{edition?}` / `{plex_edition?}`: the names of the versions of one film a job keeps."""

from __future__ import annotations

import asyncio
import secrets
from pathlib import PurePosixPath

import pytest
from fastapi.testclient import TestClient

from arm_backend.identify.orchestrator import IdentifySettler
from arm_backend.path_template import TemplateValidationError, expand_template, validate_template
from arm_backend.seeders import SESSIONS
from arm_backend.title_map_service import job_stereo_3d_refs
from arm_backend.transcode_apply import compute_outputs
from arm_backend.version_naming import plex_edition, version_names
from arm_common import (
    Config,
    ContainerFormat,
    DiscType,
    Job,
    JobStatus,
    MediaType,
    Session,
    Track,
    TrackKind,
    TranscodePreset,
    TranscodeTool,
)
from arm_common.enums import TitleClass, TrackRole
from tests._fakes import FakeSession
from tests.test_naming_router import _auth, _make_app, _seed


@pytest.fixture
def signing_key() -> bytes:
    return secrets.token_bytes(32)


_TEMPLATE = "{title} ({year?})/{title} ({year?}) {plex_edition?} - Track {track} - {transcode_slug}.{ext}"
_EDITION_TEMPLATE = "{title} ({year?}) - {edition?} - Track {track}.{ext}"


def _track(
    index: int,
    ref: str,
    cls: TitleClass | None = TitleClass.PRIMARY,
    of: str | None = None,
    *,
    excluded: bool = False,
    edition: str | None = None,
) -> Track:
    return Track(
        id=f"trk_{index:026d}",
        job_id="job_00000000000000000000000001",
        kind=TrackKind.VIDEO_TITLE,
        index=index,
        source_ref=ref,
        title_class=cls,
        title_class_ref=of,
        excluded=excluded,
        edition=edition,
    )


def _job() -> Job:
    return Job(
        id="job_00000000000000000000000001",
        drive_id="drv_x",
        disc_type=DiscType.BLURAY,
        status=JobStatus.RIPPED,
        title="Blade Runner",
        year=1982,
        # The title and year are its disc text's claim, as identify stores them.
        metadata_json={
            "identity_claims": {
                "sources": {"hint:volume_label": {"status": "ok", "job": {"title": "Blade Runner", "year": 1982}}}
            }
        },
        identity_provenance={"title": "hint:volume_label", "year": "hint:volume_label"},
    )


def _session(template: str = _TEMPLATE) -> Session:
    return Session(
        id="ses_x",
        name="s",
        media_type=MediaType.MOVIE,
        rip_preset_id="rpr_x",
        transcode_preset_id="tpr_x",
        output_path_template=template,
    )


_PRESET = TranscodePreset(
    id="tpr_x",
    name="Plex 1080p H.265",
    media_type=MediaType.MOVIE,
    tool=TranscodeTool.HANDBRAKE,
    container=ContainerFormat.MKV,
    encoder="preset",
)


def _names(tracks: list[Track], stereo: tuple[str, ...] = ()) -> dict[int, str]:
    by_id = {t.id: t.index for t in tracks}
    return {by_id[k]: v for k, v in version_names(tracks, stereo).items()}


def _paths(tracks: list[Track], template: str = _TEMPLATE, stereo: tuple[str, ...] = ()) -> list[str]:
    return [r.output_path for r in compute_outputs(_job(), tracks, _session(template), _PRESET, stereo)]


def test_one_version_kept_has_no_edition_text() -> None:
    tracks = [
        _track(0, "00800.mpls"),
        _track(1, "00801.mpls", TitleClass.VIEW, "00800.mpls", excluded=True),
    ]
    assert version_names(tracks, ("00800.mpls",)) == {}
    (path,) = _paths(tracks)
    assert path == "Blade Runner (1982)/Blade Runner (1982) - Track 01 - plex-1080p-h-265.mkv"


def test_an_edition_typed_on_the_only_kept_track_reaches_the_file_name() -> None:
    tracks = [
        _track(0, "00800.mpls", edition="Director's Cut"),
        _track(1, "00801.mpls", TitleClass.VIEW, "00800.mpls", excluded=True),
    ]
    assert version_names(tracks, ("00800.mpls",)) == {}
    (path,) = _paths(tracks, _EDITION_TEMPLATE)
    assert path == "Blade Runner (1982) - Director's Cut - Track 01.mkv"


def test_a_film_with_no_version_set_has_no_edition_text() -> None:
    assert version_names([_track(0, "1")]) == {}


def test_3d_and_2d_kept_get_distinct_names() -> None:
    tracks = [_track(0, "00800.mpls"), _track(1, "00801.mpls", TitleClass.VIEW, "00800.mpls")]
    assert _names(tracks, ("00800.mpls",)) == {0: "3D", 1: "2D"}
    paths = _paths(tracks, stereo=("00800.mpls",))
    assert paths == [
        "Blade Runner (1982)/Blade Runner (1982) {edition-3D} - Track 01 - plex-1080p-h-265.mkv",
        "Blade Runner (1982)/Blade Runner (1982) {edition-2D} - Track 02 - plex-1080p-h-265.mkv",
    ]


def test_3d_pick_when_the_alternate_is_the_3d_twin() -> None:
    tracks = [_track(0, "00800.mpls"), _track(1, "00801.mpls", TitleClass.VIEW, "00800.mpls")]
    assert _names(tracks, ("00801.mpls",)) == {0: "2D", 1: "3D"}


def test_two_angles_kept_are_angle_1_and_angle_2() -> None:
    tracks = [_track(0, "00800.mpls"), _track(1, "00800.mpls:2", TitleClass.ANGLE, "00800.mpls")]
    assert _names(tracks) == {0: "Angle 1", 1: "Angle 2"}
    assert _paths(tracks, _EDITION_TEMPLATE) == [
        "Blade Runner (1982) - Angle 1 - Track 01.mkv",
        "Blade Runner (1982) - Angle 2 - Track 02.mkv",
    ]


def test_angle_not_kept_leaves_the_other_unnamed() -> None:
    tracks = [_track(0, "00800.mpls"), _track(1, "00800.mpls:2", TitleClass.ANGLE, "00800.mpls", excluded=True)]
    assert version_names(tracks) == {}


def test_named_edition_wins_over_the_generated_name() -> None:
    tracks = [
        _track(0, "00800.mpls", TitleClass.EDITION, edition="Theatrical"),
        _track(1, "00801.mpls", TitleClass.EDITION, edition="Director's Cut"),
    ]
    assert _names(tracks) == {0: "Theatrical", 1: "Director's Cut"}
    assert _paths(tracks)[1] == (
        "Blade Runner (1982)/Blade Runner (1982) {edition-Director's Cut} - Track 02 - plex-1080p-h-265.mkv"
    )


def test_shorter_cut_and_unnamed_editions() -> None:
    tracks = [_track(0, "a.mpls"), _track(1, "b.mpls", TitleClass.SUBSET, "a.mpls")]
    assert _names(tracks) == {0: "Main", 1: "Shorter Cut"}
    editions = [_track(0, "a.mpls", TitleClass.EDITION), _track(1, "b.mpls", TitleClass.EDITION)]
    assert _names(editions) == {0: "Edition 1", 1: "Edition 2"}  # numbered as `{track}` is, from 1


def test_a_variant_with_an_intro_is_named_so() -> None:
    tracks = [_track(0, "a.mpls"), _track(1, "b.mpls", TitleClass.VARIANT, "a.mpls")]
    assert _names(tracks) == {0: "Main", 1: "With Intro"}


def test_an_angle_with_a_malformed_ref_counts_as_the_base_angle() -> None:
    tracks = [_track(0, "a.mpls"), _track(1, "a.mpls:x", TitleClass.ANGLE, "a.mpls")]
    assert _names(tracks) == {0: "Angle 1", 1: "Angle 1 2"}


def test_view_and_angle_axes_combine() -> None:
    tracks = [
        _track(0, "a.mpls"),
        _track(1, "a.mpls:2", TitleClass.ANGLE, "a.mpls"),
        _track(2, "b.mpls", TitleClass.VIEW, "a.mpls"),
    ]
    assert _names(tracks, ("a.mpls", "a.mpls:2")) == {0: "3D Angle 1", 1: "3D Angle 2", 2: "2D Angle 1"}


def test_name_is_safe_in_a_path() -> None:
    tracks = [
        _track(0, "a.mpls", TitleClass.EDITION, edition="Final/Cut {x}"),
        _track(1, "b.mpls", TitleClass.EDITION, edition="Other"),
    ]
    assert _names(tracks)[0] == "Final - Cut x"


def test_plex_edition_form() -> None:
    assert plex_edition("Director's Cut") == "{edition-Director's Cut}"
    assert plex_edition("") == ""


def test_plain_edition_token_renders_the_name_only() -> None:
    assert expand_template("{title} {edition?}", {"title": "X", "edition": "3D"}) == "X 3D"
    assert expand_template("{title} {edition?}", {"title": "X", "edition": ""}) == "X"


def test_tokens_validate_for_movies_only() -> None:
    assert "{edition-Director's Cut}" in validate_template(_TEMPLATE, MediaType.MOVIE, True)
    with pytest.raises(TemplateValidationError):
        validate_template("{show} {plex_edition?} {track}.{ext}", MediaType.TV, True)


def test_built_in_movie_templates_carry_plex_edition() -> None:
    movie = [s for s in SESSIONS if s["media_type"] == MediaType.MOVIE]
    assert movie
    assert all("{plex_edition?}" in s["output_path_template"] for s in movie)


def test_job_without_a_scan_has_no_3d_refs() -> None:
    assert job_stereo_3d_refs(_job()) == frozenset()


def test_preview_names_the_3d_view_from_the_stored_scan(signing_key: bytes) -> None:
    from tests.test_rip_start_keep_3d import _scan

    tracks = [_track(0, "00101.mpls"), _track(1, "00100.mpls", TitleClass.VIEW, "00101.mpls")]
    job = _job()
    job.pending_session_id = "ses_x"
    job.metadata_json = {"scan_result": _scan().model_dump(mode="json")}
    session = _session("{title}/{title} {plex_edition?} - Track {track}.mkv")
    session.transcode_preset_id = None
    db = FakeSession()
    _seed(db)
    db.rows["sessions"] = [session]
    db.rows["jobs"] = [job]
    db.rows["tracks"] = tracks
    db.rows["transcode_presets"] = []
    assert job_stereo_3d_refs(job) == frozenset({"00101.mpls"})
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.get(f"/api/jobs/{job.id}/naming-preview", headers=_auth(token))
    assert r.status_code == 200, r.text
    assert [PurePosixPath(i["output_path"]).name for i in r.json()["items"]] == [
        "Blade Runner {edition-3D} - Track 01.mkv",
        "Blade Runner {edition-2D} - Track 02.mkv",
    ]


def test_preview_and_apply_agree(signing_key: bytes) -> None:
    tracks = [_track(0, "00800.mpls"), _track(1, "00800.mpls:2", TitleClass.ANGLE, "00800.mpls")]
    job = _job()
    job.pending_session_id = "ses_x"
    session = _session()
    session.transcode_preset_id = None
    session.output_path_template = "{title}/{title} {plex_edition?} - Track {track}.mkv"
    db = FakeSession()
    _seed(db)
    db.rows["sessions"] = [session]
    db.rows["jobs"] = [job]
    db.rows["tracks"] = tracks
    db.rows["transcode_presets"] = []
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.get("/api/jobs/job_00000000000000000000000001/naming-preview", headers=_auth(token))
    assert r.status_code == 200, r.text
    preview = [i["output_path"] for i in r.json()["items"]]
    applied = [x.output_path for x in compute_outputs(job, tracks, session, None, job_stereo_3d_refs(job))]
    assert preview == applied
    assert PurePosixPath(preview[1]).name == "Blade Runner {edition-Angle 2} - Track 02.mkv"


def test_an_edited_edition_reaches_apply_and_preview(signing_key: bytes) -> None:
    from arm_backend.identify.resolve.manual_edits import _apply_track_edit
    from arm_common.schemas import TrackEditRequest

    tracks = [_track(0, "00800.mpls"), _track(1, "00800.mpls:2", TitleClass.ANGLE, "00800.mpls")]
    job = _job()
    job.pending_session_id = "ses_x"
    session = _session()
    session.transcode_preset_id = None
    session.output_path_template = "{title}/{title} {plex_edition?} - {edition?} - Track {track}.mkv"
    db = FakeSession()
    _seed(db)
    db.rows["sessions"] = [session]
    db.rows["jobs"] = [job]
    db.rows["tracks"] = tracks
    db.rows["transcode_presets"] = []
    db.rows["config"] = [Config(id=1)]
    # The edition is a manual identity proposal: the PATCH route settles the job after recording it.
    _apply_track_edit(job, tracks[1], TrackEditRequest(track_id=tracks[1].id, edition="Director's Cut"))
    asyncio.run(IdentifySettler(None).settle(db, job, "settings"))
    app, token = _make_app(signing_key, db)
    with TestClient(app) as client:
        r = client.get(f"/api/jobs/{job.id}/naming-preview", headers=_auth(token))
    preview = [i["output_path"] for i in r.json()["items"]]
    applied = [x.output_path for x in compute_outputs(job, tracks, session, None, ())]
    assert preview == applied
    assert applied[1] == "Blade Runner/Blade Runner {edition-Director's Cut} - Director's Cut - Track 02.mkv"
    _apply_track_edit(job, tracks[1], TrackEditRequest(track_id=tracks[1].id, revert_fields=["edition"]))
    asyncio.run(IdentifySettler(None).settle(db, job, "settings"))
    assert compute_outputs(job, tracks, session, None, ())[1].output_path.endswith(
        "{edition-Angle 2} - Angle 2 - Track 02.mkv"
    )


def _theatrical_dc_3d(**typed: str | None) -> list[Track]:
    return [
        _track(0, "00800.mpls", TitleClass.EDITION, edition=typed.get("t")),
        _track(1, "00801.mpls", TitleClass.EDITION, edition=typed.get("dc")),
        _track(2, "00802.mpls", TitleClass.VIEW, "00800.mpls"),
    ]


def test_editions_and_a_3d_view_get_three_distinct_names() -> None:
    tracks = _theatrical_dc_3d(t="Theatrical", dc="Director's Cut")
    assert _names(tracks, ("00802.mpls",)) == {0: "Theatrical", 1: "Director's Cut", 2: "Theatrical 3D"}
    paths = _paths(tracks, stereo=("00802.mpls",))
    assert len(set(paths)) == 3
    assert "{edition-Theatrical 3D}" in paths[2]


def test_untyped_editions_and_a_3d_view_keep_distinct_names() -> None:
    assert _names(_theatrical_dc_3d(), ("00802.mpls",)) == {0: "Edition 1", 1: "Edition 2", 2: "Edition 1 3D"}


def test_a_3d_cut_of_a_view_only_set_stays_2d_and_3d() -> None:
    tracks = [_track(0, "00800.mpls"), _track(1, "00801.mpls", TitleClass.VIEW, "00800.mpls")]
    assert _names(tracks, ("00800.mpls",)) == {0: "3D", 1: "2D"}


def test_editions_with_angles_name_the_angle_only_when_the_set_has_one() -> None:
    tracks = [
        _track(0, "a.mpls", TitleClass.EDITION, edition="Theatrical"),
        _track(1, "b.mpls", TitleClass.EDITION, edition="Director's Cut"),
        _track(2, "b.mpls:2", TitleClass.ANGLE, "b.mpls"),
    ]
    assert _names(tracks) == {0: "Theatrical Angle 1", 1: "Director's Cut Angle 1", 2: "Director's Cut Angle 2"}
    assert _names(tracks[:2]) == {0: "Theatrical", 1: "Director's Cut"}


def test_names_in_a_set_are_unique() -> None:
    tracks = [
        _track(0, "a.mpls", TitleClass.EDITION, edition="Cut"),
        _track(1, "b.mpls", TitleClass.EDITION, edition="Cut"),
    ]
    assert _names(tracks) == {0: "Cut", 1: "Cut 2"}


def test_repeated_name_takes_the_tracks_file_name_number() -> None:
    tracks = [
        _track(0, "a.mpls", TitleClass.EDITION, edition="Main"),
        _track(5, "b.mpls", TitleClass.EDITION, edition="Main"),
    ]
    assert _names(tracks) == {0: "Main", 5: "Main 6"}


def test_a_repeat_whose_numbered_name_is_taken_counts_on() -> None:
    tracks = [
        _track(0, "a.mpls", TitleClass.EDITION, edition="Cut"),
        _track(1, "b.mpls", TitleClass.EDITION, edition="Cut 3"),
        _track(2, "c.mpls", TitleClass.EDITION, edition="Cut"),
    ]
    assert _names(tracks) == {0: "Cut", 1: "Cut 3", 2: "Cut 4"}


def test_an_edition_typed_on_the_pick_stays_in_every_name_of_the_set() -> None:
    """A pick typed "Director's Cut" with its 2D twin or an angle kept: the edition reaches both files."""
    twin = [
        _track(0, "00800.mpls", edition="Director's Cut"),
        _track(1, "00801.mpls", TitleClass.VIEW, "00800.mpls"),
    ]
    assert _names(twin, ("00800.mpls",)) == {0: "Director's Cut 3D", 1: "Director's Cut"}
    angles = [
        _track(0, "00800.mpls", edition="Director's Cut"),
        _track(1, "00800.mpls:2", TitleClass.ANGLE, "00800.mpls"),
    ]
    assert _names(angles) == {0: "Director's Cut Angle 1", 1: "Director's Cut Angle 2"}
    # The set's name, not the track's raw edition, is what the file carries.
    assert _paths(twin, stereo=("00800.mpls",))[0].endswith(
        "{edition-Director's Cut 3D} - Track 01 - plex-1080p-h-265.mkv"
    )


@pytest.mark.parametrize("typed_on", [0, 1])
def test_an_edition_typed_on_either_title_of_a_2d_3d_pair_names_both(typed_on: int) -> None:
    """Which of the pair is the pick follows the session, so the names do not depend on it."""
    pair = [_track(0, "00800.mpls"), _track(1, "00801.mpls", TitleClass.VIEW, "00800.mpls")]
    pair[typed_on].edition = "Director's Cut"
    assert _names(pair, ("00800.mpls",)) == {0: "Director's Cut 3D", 1: "Director's Cut"}
    assert _names(pair, ("00801.mpls",)) == {0: "Director's Cut", 1: "Director's Cut 3D"}


def test_a_2d_3d_pair_typed_apart_keeps_both_editions() -> None:
    pair = [
        _track(0, "00800.mpls", edition="Theatrical"),
        _track(1, "00801.mpls", TitleClass.VIEW, "00800.mpls", edition="Director's Cut"),
    ]
    assert _names(pair, ("00801.mpls",)) == {0: "Theatrical", 1: "Director's Cut 3D"}


def test_an_edition_on_an_unticked_view_still_names_its_kept_twin() -> None:
    tracks = [
        _track(0, "a.mpls"),
        _track(1, "b.mpls", TitleClass.VIEW, "a.mpls", excluded=True, edition="Director's Cut"),
        _track(2, "c.mpls", TitleClass.SUBSET, "a.mpls"),
        _track(3, "a.mpls:2", TitleClass.ANGLE, "a.mpls"),
    ]
    assert _names(tracks) == {0: "Director's Cut Angle 1", 2: "Shorter Cut Angle 1", 3: "Director's Cut Angle 2"}
    assert _names([tracks[0], tracks[1], tracks[3]]) == {0: "Director's Cut Angle 1", 3: "Director's Cut Angle 2"}


def test_an_edition_typed_on_an_angle_names_that_angle_only() -> None:
    tracks = [_track(0, "a.mpls"), _track(1, "a.mpls:2", TitleClass.ANGLE, "a.mpls", edition="Storyboard")]
    assert _names(tracks) == {0: "Main Angle 1", 1: "Storyboard"}


def test_a_shorter_cut_or_intro_copy_keeps_its_name_beside_a_view_or_an_angle() -> None:
    views = [
        _track(0, "a.mpls"),
        _track(1, "b.mpls", TitleClass.VIEW, "a.mpls"),
        _track(2, "c.mpls", TitleClass.SUBSET, "a.mpls"),
    ]
    assert _names(views, ("a.mpls",)) == {0: "Main 3D", 1: "Main", 2: "Shorter Cut"}
    angles = [
        _track(0, "a.mpls"),
        _track(1, "a.mpls:2", TitleClass.ANGLE, "a.mpls"),
        _track(2, "c.mpls", TitleClass.VARIANT, "a.mpls"),
    ]
    assert _names(angles) == {0: "Main Angle 1", 1: "Main Angle 2", 2: "With Intro Angle 1"}


def test_two_shorter_cuts_kept_without_the_film_are_told_apart_by_number() -> None:
    tracks = [
        _track(0, "a.mpls", excluded=True),
        _track(1, "b.mpls", TitleClass.SUBSET, "a.mpls"),
        _track(2, "c.mpls", TitleClass.SUBSET, "a.mpls"),
    ]
    assert _names(tracks) == {1: "Shorter Cut", 2: "Shorter Cut 3"}


_EXTRAS = {"extra": "{title} ({year?})/Other/{extra_title} {plex_edition?}.{ext}"}


def _extras_paths(tracks: list[Track]) -> list[str]:
    session = _session()
    session.extras_templates = _EXTRAS
    return [r.output_path for r in compute_outputs(_job(), tracks, session, _PRESET, ())]


def test_a_film_kept_once_takes_no_name_from_a_version_filed_as_an_extra() -> None:
    intro = _track(1, "b.mpls", TitleClass.VARIANT, "a.mpls")
    intro.role, intro.episode_name = TrackRole.EXTRA, "Intro"
    assert _extras_paths([_track(0, "a.mpls"), intro]) == [
        "Blade Runner (1982)/Blade Runner (1982) - Track 01 - plex-1080p-h-265.mkv",
        "Blade Runner (1982)/Other/Intro.mkv",
    ]


def test_the_versions_of_an_extra_are_named_among_themselves() -> None:
    angles = [_track(1, "b.mpls"), _track(2, "b.mpls:2", TitleClass.ANGLE, "b.mpls")]
    for t in angles:
        t.role, t.episode_name = TrackRole.EXTRA, "Storyboards"
    assert _extras_paths([_track(0, "a.mpls"), *angles]) == [
        "Blade Runner (1982)/Blade Runner (1982) - Track 01 - plex-1080p-h-265.mkv",
        "Blade Runner (1982)/Other/Storyboards {edition-Angle 1}.mkv",
        "Blade Runner (1982)/Other/Storyboards {edition-Angle 2}.mkv",
    ]


def test_the_view_and_angle_parts_follow_the_kept_members_only() -> None:
    """An unticked angle is no reason to call the kept views "Angle 1"."""
    tracks = [
        _track(0, "a.mpls"),
        _track(1, "a.mpls:2", TitleClass.ANGLE, "a.mpls", excluded=True),
        _track(2, "b.mpls", TitleClass.VIEW, "a.mpls"),
    ]
    assert _names(tracks, ("a.mpls",)) == {0: "3D", 2: "2D"}


def test_braces_leave_an_edition_kept_alone_too() -> None:
    tracks = [
        _track(0, "00800.mpls", edition="Dir {x}"),
        _track(1, "00801.mpls", TitleClass.VIEW, "00800.mpls", excluded=True),
    ]
    (path,) = _paths(tracks, "{title} {plex_edition?} - Track {track}.{ext}")
    assert path == "Blade Runner {edition-Dir x} - Track 01.mkv"


@pytest.mark.anyio
async def test_the_apply_paths_name_the_views_from_the_stored_scan() -> None:
    """The one resolver behind the collision check and the fan-out reads the job's 3D refs."""
    from arm_backend.auto_session import _resolve_outputs
    from arm_backend.transcode_apply import OutputNaming, claim_default_album_dir
    from tests.test_rip_start_keep_3d import _scan

    tracks = [_track(0, "00101.mpls"), _track(1, "00100.mpls", TitleClass.VIEW, "00101.mpls")]
    job = _job()
    job.metadata_json = {"scan_result": _scan().model_dump(mode="json")}
    session = _session("{title}/{title} {plex_edition?} - Track {track}.mkv")
    naming = OutputNaming(job, tracks, session, None, job_stereo_3d_refs(job))
    resolved = await _resolve_outputs(FakeSession(), naming, claim_default_album_dir)  # type: ignore[arg-type]
    assert [PurePosixPath(r.output_path).name for r in resolved] == [
        "Blade Runner {edition-3D} - Track 01.mkv",
        "Blade Runner {edition-2D} - Track 02.mkv",
    ]
