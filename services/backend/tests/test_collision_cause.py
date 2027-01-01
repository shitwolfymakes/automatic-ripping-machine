"""explain_duplicates: why tracks of one apply share an output path, and the track ids on every collision."""

from __future__ import annotations

from arm_backend.job_views import _parked_application_view
from arm_backend.collision_cause import explain_duplicates
from arm_backend.transcode_apply import OutputNaming, compute_outputs
from arm_common import (
    ContainerFormat,
    DiscType,
    Job,
    JobStatus,
    MediaType,
    ParkedReason,
    Session,
    SessionApplication,
    SessionApplicationStatus,
    Track,
    TrackKind,
    TrackRole,
    TranscodePreset,
    TranscodeTool,
)
from arm_common.schemas import CollisionInfo

JOB_ID = "job_01JZXR7K3M5Q8N4VWA0000000T"
NO_TRACK = "{show}/Season {season}/{show} - S{season}E{episode} - {episode_title}.{ext}"
WITH_TRACK = "{show}/Season {season}/{show} - S{season}E{episode} - T{track}.{ext}"
NO_EPISODE = "{show}/Season {season}/{show} - Disc.{ext}"


def _job(season: int | None = 4) -> Job:
    return Job(
        id=JOB_ID,
        drive_id="drv_x",
        disc_type=DiscType.BLURAY,
        title="Galactica",
        year=2004,
        status=JobStatus.RIPPED,
        media_type=MediaType.TV,
        season=season,
    )


def _session(template: str) -> Session:
    return Session(
        id="ses_tv",
        name="TV HEVC 1080p",
        media_type=MediaType.TV,
        rip_preset_id="rpr_x",
        transcode_preset_id="tpr_x",
        output_path_template=template,
    )


def _preset() -> TranscodePreset:
    return TranscodePreset(
        id="tpr_x",
        name="HEVC 1080p",
        media_type=MediaType.TV,
        tool=TranscodeTool.HANDBRAKE,
        container=ContainerFormat.MKV,
        encoder="preset",
    )


def _track(idx: int, *, provenance: dict[str, str] | None = None, **kw: object) -> Track:
    return Track(
        id=f"trk_{idx}",
        job_id=JOB_ID,
        kind=TrackKind.VIDEO_TITLE,
        index=idx,
        source_ref=str(idx),
        role=kw.pop("role", TrackRole.EPISODE),
        identity_provenance=provenance,
        **kw,
    )


def _explain(template: str, tracks: list[Track], job: Job | None = None) -> list[CollisionInfo]:
    """Resolve `tracks`, collect the paths two of them share, and explain them."""
    naming = OutputNaming(job or _job(), tracks, _session(template), _preset())
    by_path: dict[str, list[str]] = {}
    for task in compute_outputs(*naming):
        by_path.setdefault(task.output_path, []).append(task.track_id)
    collisions = [
        CollisionInfo(
            output_path=path,
            existing_task_id=None,
            on_filesystem=False,
            reason="duplicate_in_request",
            track_ids=ids,
        )
        for path, ids in by_path.items()
        if len(ids) > 1
    ]
    return explain_duplicates(collisions, naming)


def _episodes(n: int, **kw: object) -> list[Track]:
    return [_track(i, episode_number=i + 1, episode_name=f"Episode {i + 1}", **kw) for i in range(n)]


def test_a_shared_manual_override_is_the_cause() -> None:
    tracks = _episodes(3, custom_filename="Galactica Season 4 Disc 1", provenance={"custom_filename": "manual"})

    (collision,) = _explain(NO_TRACK, tracks)

    assert collision.output_path == "Galactica/Season 04/Galactica Season 4 Disc 1.mkv"
    assert collision.track_ids == ["trk_0", "trk_1", "trk_2"]
    cause = collision.cause
    assert cause is not None
    assert cause.field == "custom_filename"
    assert cause.source == "manual"
    assert cause.value == "Galactica Season 4 Disc 1"
    assert cause.template_has_track_token is False
    assert cause.cleared_example == "Galactica/Season 04/Galactica - S04E01 - Episode 1.mkv"


def test_the_override_source_is_reported_as_the_provenance_holds_it() -> None:
    tracks = _episodes(2, custom_filename="Disc", provenance={"custom_filename": "src_thediscdb"})

    (collision,) = _explain(NO_TRACK, tracks)

    assert collision.cause is not None
    assert collision.cause.source == "src_thediscdb"


def test_an_override_with_no_provenance_has_no_source() -> None:
    (collision,) = _explain(NO_TRACK, _episodes(2, custom_filename="Disc"))

    assert collision.cause is not None
    assert collision.cause.field == "custom_filename"
    assert collision.cause.source is None


def test_overrides_that_write_the_same_name_count_as_shared() -> None:
    """`Disc.mkv` and `Disc` write the same file: the extension typed is dropped."""
    tracks = [
        _track(0, episode_number=1, episode_name="A", custom_filename="Disc.mkv"),
        _track(1, episode_number=2, episode_name="B", custom_filename="Disc"),
    ]

    (collision,) = _explain(NO_TRACK, tracks)

    assert collision.cause is not None
    assert collision.cause.field == "custom_filename"
    assert collision.cause.value == "Disc.mkv"


def test_the_token_check_holds_for_a_template_with_track() -> None:
    (collision,) = _explain(WITH_TRACK, _episodes(2, custom_filename="Disc"))

    assert collision.cause is not None
    assert collision.cause.template_has_track_token is True
    assert collision.cause.cleared_example == "Galactica/Season 04/Galactica - S04E01 - T01.mkv"


def test_the_cleared_example_keeps_the_overrides_of_tracks_outside_the_collision() -> None:
    """Only the colliding tracks are cleared; a track with its own name is neither listed nor changed."""
    tracks = [
        *_episodes(2, custom_filename="Disc"),
        _track(2, episode_number=3, episode_name="Episode 3", custom_filename="Finale"),
    ]

    (collision,) = _explain(NO_TRACK, tracks)

    assert collision.track_ids == ["trk_0", "trk_1"]
    assert collision.cause is not None
    assert collision.cause.cleared_example == "Galactica/Season 04/Galactica - S04E01 - Episode 1.mkv"
    assert [t.custom_filename for t in tracks] == ["Disc", "Disc", "Finale"]


def test_no_cleared_example_when_the_cleared_names_still_collide() -> None:
    """Clearing the overrides of tracks on one episode gives them one template name: nothing to offer."""
    tracks = [_track(i, episode_number=1, episode_name="Pilot", custom_filename="Disc") for i in range(2)]

    (collision,) = _explain(NO_TRACK, tracks)

    assert collision.cause is not None
    assert collision.cause.field == "custom_filename"
    assert collision.cause.cleared_example is None


def test_no_cleared_example_when_a_cleared_name_is_another_tracks() -> None:
    """The cleared name of a colliding track is the name a track outside the group already has."""
    tracks = [
        *_episodes(2, custom_filename="Disc"),
        _track(2, episode_number=1, episode_name="Episode 1"),
    ]

    (collision,) = _explain(NO_TRACK, tracks)

    assert collision.track_ids == ["trk_0", "trk_1"]
    assert collision.cause is not None
    assert collision.cause.cleared_example is None


def _named(tracks: list[Track], name: str, source: str | None = "manual") -> list[Track]:
    """`tracks` with the filename override `name`, set by `source`."""
    for track in tracks:
        track.custom_filename = name
        track.identity_provenance = {"custom_filename": source} if source else None
    return tracks


def _on(first: int, *episodes: int) -> list[Track]:
    """Tracks `first`, `first` + 1, ... placed on `episodes`."""
    return [_track(first + i, episode_number=n, episode_name=f"Episode {n}") for i, n in enumerate(episodes)]


def _cleared(collisions: list[CollisionInfo]) -> dict[str, str | None]:
    """Each collision's cleared example, by the file name the tracks share."""
    return {c.output_path.rsplit("/", 1)[-1]: c.cause.cleared_example for c in collisions if c.cause}


def test_no_cleared_example_when_clearing_every_hand_set_group_makes_them_collide() -> None:
    """Two pairs on E01 and E02, each pair named by hand: clearing one pair alone frees it, and the dialog clears
    both in one request, which puts the pairs on each other's names."""
    first = _named(_episodes(2), "First pair")
    second = _named(_on(2, 1, 2), "Second pair")

    collisions = _explain(NO_TRACK, first + second)

    assert _cleared(collisions) == {"First pair.mkv": None, "Second pair.mkv": None}


def test_hand_set_groups_that_stay_apart_once_all_are_cleared_each_get_a_cleared_example() -> None:
    first = _named(_episodes(2), "First pair")
    second = _named(_on(2, 3, 4), "Second pair")

    collisions = _explain(WITH_TRACK, first + second)

    assert _cleared(collisions) == {
        "First pair.mkv": "Galactica/Season 04/Galactica - S04E01 - T01.mkv",
        "Second pair.mkv": "Galactica/Season 04/Galactica - S04E03 - T03.mkv",
    }


def test_a_hand_set_group_clearing_cannot_free_keeps_its_overrides_and_the_other_is_still_offered() -> None:
    """The second pair sits on one episode, so clearing it frees nothing: it keeps its overrides, and the first
    pair's cleared names are checked beside them."""
    first = _named(_episodes(2), "First pair")
    second = _named(_on(2, 3, 3), "Second pair")

    collisions = _explain(NO_TRACK, first + second)

    assert _cleared(collisions) == {
        "First pair.mkv": "Galactica/Season 04/Galactica - S04E01 - Episode 1.mkv",
        "Second pair.mkv": None,
    }


def test_no_cleared_example_when_a_cleared_name_is_the_override_another_group_keeps() -> None:
    """The second pair sits on one episode and keeps its overrides, which write the first pair's cleared name."""
    first = _named(_episodes(2), "First pair")
    second = _named(_on(2, 3, 3), "Galactica - S04E01 - Episode 1")

    collisions = _explain(NO_TRACK, first + second)

    assert _cleared(collisions) == {"First pair.mkv": None, "Galactica - S04E01 - Episode 1.mkv": None}


def test_overrides_no_hand_set_are_cleared_alone() -> None:
    """Clear overrides reverts only what the operator typed: a pair named by a source is tried by itself, with the
    hand-set pair's overrides in place, so each is offered though clearing both would make them collide."""
    by_hand = _named(_episodes(2), "By hand")
    by_source = _named(_on(2, 1, 2), "By source", "placement:disc_map")
    unsourced = _named(_on(4, 1, 2), "Unsourced", None)

    collisions = _explain(NO_TRACK, by_hand + by_source + unsourced)

    assert _cleared(collisions) == {
        "By hand.mkv": "Galactica/Season 04/Galactica - S04E01 - Episode 1.mkv",
        "By source.mkv": "Galactica/Season 04/Galactica - S04E01 - Episode 1.mkv",
        "Unsourced.mkv": "Galactica/Season 04/Galactica - S04E01 - Episode 1.mkv",
    }


def test_the_cleared_example_never_touches_the_tracks() -> None:
    tracks = _episodes(2, custom_filename="Disc", provenance={"custom_filename": "manual"})

    _explain(NO_TRACK, tracks)

    assert [t.custom_filename for t in tracks] == ["Disc", "Disc"]


def test_the_same_episode_placement_is_the_cause() -> None:
    tracks = [
        _track(0, episode_number=1, episode_name="Pilot", provenance={"episode_number": "manual"}),
        _track(1, episode_number=1, episode_name="Pilot", provenance={"episode_number": "src_tvdb"}),
    ]

    (collision,) = _explain(NO_TRACK, tracks)

    assert collision.track_ids == ["trk_0", "trk_1"]
    cause = collision.cause
    assert cause is not None
    assert cause.field == "placement"
    assert cause.value == "S04E01"
    # The first track's source names it.
    assert cause.source == "manual"
    assert cause.template_has_track_token is False
    assert cause.cleared_example is None


def test_a_shared_override_is_reported_before_a_shared_placement() -> None:
    """Tracks on one episode that also carry one override: the override is the cause, since clearing it is the
    fix the dialog can offer; the placement would only be named."""
    tracks = [
        _track(
            i, episode_number=1, episode_name="Pilot", custom_filename="Disc", provenance={"custom_filename": "manual"}
        )
        for i in range(2)
    ]

    (collision,) = _explain(WITH_TRACK, tracks)

    assert collision.cause is not None
    assert collision.cause.field == "custom_filename"
    assert collision.cause.value == "Disc"


def test_an_override_two_of_three_tracks_share_is_not_the_groups() -> None:
    """Every track of the group must carry the override: the third track's own name writes the same file, so the
    group is named alike by chance, and no override is reported."""
    tracks = [
        _track(0, episode_number=1, custom_filename="Galactica - Disc"),
        _track(1, episode_number=2, custom_filename="Galactica - Disc"),
        _track(2, episode_number=3, custom_filename="Galactica - Disc.mkv"),
        _track(3, episode_number=4),
    ]

    (collision,) = _explain(NO_EPISODE, tracks)

    assert collision.track_ids == ["trk_0", "trk_1", "trk_2", "trk_3"]
    assert collision.cause is not None
    assert collision.cause.field == "template"


def test_a_placement_range_reads_as_one_episode_code() -> None:
    tracks = [_track(i, episode_number=1, episode_number_end=2, episode_name="Pilot") for i in range(2)]

    (collision,) = _explain(NO_TRACK, tracks)

    assert collision.cause is not None
    assert collision.cause.value == "S04E01-E02"
    assert collision.cause.source is None


def test_a_placement_with_no_season_reads_as_the_episode_alone() -> None:
    template = "{show}/{show} - E{episode}.{ext}"
    tracks = [_track(i, episode_number=3) for i in range(2)]

    (collision,) = _explain(template, tracks, _job(season=None))

    assert collision.cause is not None
    assert collision.cause.field == "placement"
    assert collision.cause.value == "E03"


def test_a_template_that_names_tracks_alike_is_the_cause() -> None:
    tracks = _episodes(2)

    (collision,) = _explain(NO_EPISODE, tracks)

    cause = collision.cause
    assert cause is not None
    assert cause.field == "template"
    assert cause.source is None
    assert cause.value == "Galactica - Disc.mkv"
    assert cause.template_has_track_token is False
    assert cause.cleared_example is None


def test_an_override_on_only_some_tracks_is_not_the_cause() -> None:
    """One track's override writes the name another track's template gives: the override is not shared."""
    tracks = [
        _track(0, episode_number=1, custom_filename="Galactica - Disc"),
        _track(1, episode_number=2),
    ]

    (collision,) = _explain(NO_EPISODE, tracks)

    assert collision.cause is not None
    assert collision.cause.field == "template"


def test_an_override_that_writes_another_tracks_template_name_is_the_cause() -> None:
    """The template names the two episodes apart; the override typed on the first is the second's name."""
    tracks = _episodes(2)
    tracks[0].custom_filename = "Galactica - S04E02 - Episode 2"
    tracks[0].identity_provenance = {"custom_filename": "manual"}

    (collision,) = _explain(NO_TRACK, tracks)

    cause = collision.cause
    assert cause is not None
    assert cause.field == "override_and_template"
    assert cause.source == "manual"
    assert cause.value == "Galactica - S04E02 - Episode 2.mkv"
    assert cause.template_has_track_token is False
    assert cause.cleared_example is None


def test_an_override_two_tracks_share_that_is_a_thirds_template_name_is_the_cause() -> None:
    tracks = _episodes(3)
    for track in tracks[1:]:
        track.custom_filename = "Galactica - S04E01 - Episode 1.mkv"
        track.identity_provenance = {"custom_filename": "placement:disc_map"}

    (collision,) = _explain(NO_TRACK, tracks)

    assert collision.track_ids == ["trk_0", "trk_1", "trk_2"]
    assert collision.cause is not None
    assert (collision.cause.field, collision.cause.source) == ("override_and_template", "placement:disc_map")


def test_an_override_on_some_tracks_of_one_episode_reads_as_the_placement() -> None:
    """Both tracks sit on E01 and one carries the name the template gives it anyway: the placement is why."""
    tracks = [_track(i, episode_number=1, episode_name="Episode 1") for i in range(2)]
    tracks[0].custom_filename = "Galactica - S04E01 - Episode 1"

    (collision,) = _explain(NO_TRACK, tracks)

    assert collision.cause is not None
    assert collision.cause.field == "placement"


def test_an_override_is_told_from_the_template_by_file_name_whatever_folder_the_apply_files_in() -> None:
    """A CD named with defaults is filed in a numbered album folder the naming alone does not give: an override
    that writes the template's own name there is still not the cause."""
    tracks = [_track(0, episode_number=1, custom_filename="Galactica - Disc"), _track(1, episode_number=2)]
    collision = CollisionInfo(
        output_path="Galactica/Season 04 (1)/Galactica - Disc.mkv",
        existing_task_id=None,
        on_filesystem=False,
        reason="duplicate_in_request",
        track_ids=["trk_0", "trk_1"],
    )

    (explained,) = explain_duplicates([collision], OutputNaming(_job(), tracks, _session(NO_EPISODE), _preset()))

    assert explained.cause is not None
    assert explained.cause.field == "template"


def test_the_token_check_reads_the_template_the_disc_names_the_track_with() -> None:
    """Two equally long short titles of a film are both the feature, so the main template names them, not the
    extras template a short title alone would get."""
    session = Session(
        id="ses_movie",
        name="Movie",
        media_type=MediaType.MOVIE,
        rip_preset_id="rpr_x",
        transcode_preset_id="tpr_x",
        output_path_template="{title}/{title}.{ext}",
        extras_templates={role.value: "{title}/Extras/{title} - T{track}.{ext}" for role in TrackRole},
    )
    job = _job()
    job.media_type = MediaType.MOVIE
    tracks = [_track(i, role=None, duration_seconds=300) for i in range(2)]
    naming = OutputNaming(job, tracks, session, _preset())
    paths = [r.output_path for r in compute_outputs(*naming)]
    assert paths == ["Galactica/Galactica.mkv"] * 2
    collision = CollisionInfo(
        output_path=paths[0],
        existing_task_id=None,
        on_filesystem=False,
        reason="duplicate_in_request",
        track_ids=["trk_0", "trk_1"],
    )

    (explained,) = explain_duplicates([collision], naming)

    assert explained.cause is not None
    assert (explained.cause.field, explained.cause.template_has_track_token) == ("template", False)


def test_tracks_the_naming_does_not_hold_get_no_cause() -> None:
    collision = CollisionInfo(
        output_path="a.mkv",
        existing_task_id=None,
        on_filesystem=False,
        reason="duplicate_in_request",
        track_ids=["trk_gone", "trk_other"],
    )
    naming = OutputNaming(_job(), _episodes(2), _session(NO_TRACK), _preset())

    (explained,) = explain_duplicates([collision], naming)

    assert explained.cause is None


def test_a_path_one_track_resolves_to_keeps_no_cause_whatever_holds_it() -> None:
    on_disk = CollisionInfo(
        output_path="a.mkv", existing_task_id=None, on_filesystem=True, reason="on_disk", track_ids=["trk_0"]
    )
    naming = OutputNaming(_job(), _episodes(1), _session(NO_TRACK), _preset())

    assert explain_duplicates([on_disk], naming) == [on_disk]


def test_a_shared_path_that_is_also_on_disk_is_explained() -> None:
    """A path two tracks share is explained whatever else holds it: the tracks would still write one file."""
    tracks = _episodes(2, custom_filename="Disc", provenance={"custom_filename": "manual"})
    on_disk = CollisionInfo(
        output_path="Galactica/Season 04/Disc.mkv",
        existing_task_id=None,
        on_filesystem=True,
        reason="on_disk",
        track_ids=["trk_0", "trk_1"],
    )

    (explained,) = explain_duplicates([on_disk], OutputNaming(_job(), tracks, _session(NO_TRACK), _preset()))

    assert explained.reason == "on_disk"
    assert explained.cause is not None
    assert (explained.cause.field, explained.cause.source) == ("custom_filename", "manual")


def test_a_category_with_no_extras_template_has_no_track_token() -> None:
    """An extra on a session whose extras templates leave its role out: no template, so no token."""
    session = Session(
        id="ses_movie",
        name="Movie",
        media_type=MediaType.MOVIE,
        rip_preset_id="rpr_x",
        transcode_preset_id="tpr_x",
        output_path_template="{title}/{title} - T{track}.{ext}",
        extras_templates={},
    )
    job = _job()
    job.media_type = MediaType.MOVIE
    tracks = [_track(i, role=TrackRole.BEHIND_THE_SCENES) for i in range(2)]
    collision = CollisionInfo(
        output_path="a.mkv",
        existing_task_id=None,
        on_filesystem=False,
        reason="duplicate_in_request",
        track_ids=["trk_0", "trk_1"],
    )

    (explained,) = explain_duplicates([collision], OutputNaming(job, tracks, session, _preset()))

    assert explained.cause is not None
    assert explained.cause.field == "template"
    assert explained.cause.template_has_track_token is False


def test_a_stored_parked_detail_without_track_ids_or_cause_still_loads() -> None:
    stored = {
        "encoder": None,
        "collisions": [
            {
                "output_path": "TV/Show/Show.mkv",
                "existing_task_id": None,
                "on_filesystem": False,
                "reason": "duplicate_in_request",
                "existing_job_id": None,
            }
        ],
    }

    application = SessionApplication(
        id="sap_1",
        session_id="ses_1",
        job_id=JOB_ID,
        status=SessionApplicationStatus.WAITING_IDENTIFY,
        overwrite=False,
        parked_reason=ParkedReason.COLLISIONS,
        parked_detail=stored,
    )

    view = _parked_application_view(application)

    (collision,) = view.collisions
    assert collision.reason == "duplicate_in_request"
    assert collision.track_ids == []
    assert collision.cause is None
