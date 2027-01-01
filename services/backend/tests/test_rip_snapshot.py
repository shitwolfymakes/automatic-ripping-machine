"""A rip is frozen at Start: the rip method and the ticks pick the invocation, and a per-title rip skips the unticked titles."""

from __future__ import annotations

import pytest

from arm_backend.rip_snapshot import (
    RipTitle,
    choose_invocation,
    effective_min_length,
    freeze_rip_plan,
    plan_rip,
    rip_plan_view,
    rip_titles,
    ticked_percent,
    tracks_to_skip,
)
from arm_common import (
    Config,
    DiscType,
    Job,
    JobStatus,
    RipInvocation,
    RipMethod,
    Track,
    TrackKind,
    TrackStatus,
)

from arm_common.schemas import BdPlaylist, ScanResult, ScanTitle
from tests._fakes import FakeSession

_JOB_ID = "job_01JZXR7K3M5Q8N4VWA00000001"


def _track(
    track_id: str,
    *,
    excluded: bool = True,
    index: int = 1,
    status: TrackStatus = TrackStatus.QUEUED,
    kind: TrackKind = TrackKind.VIDEO_TITLE,
) -> Track:
    return Track(
        id=track_id,
        job_id=_JOB_ID,
        kind=kind,
        index=index,
        source_ref=str(index),
        status=status,
        excluded=excluded,
    )


def _ids(tracks: list[Track]) -> list[str]:
    return [t.id for t in tracks]


def test_per_title_skips_an_unticked_queued_video_title() -> None:
    unticked = _track("t_unticked")
    assert tracks_to_skip([unticked, _track("t_ticked", excluded=False)], RipInvocation.PER_TITLE) == [unticked]


@pytest.mark.parametrize(
    "track",
    [
        _track("t_done", status=TrackStatus.DONE),
        _track("t_running", status=TrackStatus.IN_PROGRESS),
        _track("t_failed", status=TrackStatus.FAILED),
        _track("t_skipped", status=TrackStatus.SKIPPED),
        _track("t_audio", kind=TrackKind.AUDIO_TRACK),
        _track("t_backup", kind=TrackKind.DISC_BACKUP),
        _track("t_dump", kind=TrackKind.DATA_DUMP),
        _track("t_ticked", excluded=False),
    ],
    ids=lambda t: t.id,
)
def test_per_title_leaves_every_other_track_alone(track: Track) -> None:
    assert tracks_to_skip([track], RipInvocation.PER_TITLE) == []


def test_mkv_all_skips_nothing() -> None:
    assert tracks_to_skip([_track("t_unticked")], RipInvocation.MKV_ALL) == []


def _scan(*titles: tuple[int, int]) -> dict[str, object]:
    scan = ScanResult(
        disc_type=DiscType.BLURAY,
        titles=[ScanTitle(index=i, duration_seconds=d) for i, d in titles],
        min_title_length_seconds=120,
    )
    return scan.model_dump(mode="json")


def _job(method: RipMethod | None, *titles: tuple[int, int], invocation: RipInvocation | None = None) -> Job:
    return Job(
        id=_JOB_ID,
        drive_id="drv_x",
        disc_type=DiscType.BLURAY,
        title="X",
        year=2000,
        status=JobStatus.RIPPING,
        metadata_json={"scan_result": _scan(*titles)} if titles else {},
        resumed_from_crash=False,
        rip_method=method,
        rip_invocation=invocation,
    )


def _db(*tracks: Track) -> FakeSession:
    db = FakeSession()
    db.rows["tracks"] = list(tracks)
    return db


def _scan_of(*titles: tuple[int, int]) -> ScanResult:
    return ScanResult.model_validate(_scan(*titles))


def _title(ticked: bool, size: int | None = None, seconds: int | None = None, *, tracked: bool = True) -> RipTitle:
    return RipTitle(ticked=ticked, size_bytes=size, seconds=seconds, tracked=tracked)


def test_rip_titles_are_the_scan_titles_at_least_the_minimum() -> None:
    scan = _scan_of((0, 7200), (1, 120), (2, 119))
    tracks = [_track("a", excluded=False, index=0), _track("b", index=1), _track("c", index=2)]
    assert [t.ticked for t in rip_titles(scan, tracks, 120)] == [True, False]


def test_a_title_no_track_names_is_untracked_and_unticked() -> None:
    titles = rip_titles(_scan_of((0, 7200), (1, 3000)), [_track("a", excluded=False, index=0)], 120)
    assert [(t.ticked, t.tracked) for t in titles] == [(True, True), (False, False)]


def test_a_title_weighs_what_makemkv_says_and_its_tracks_size_only_where_makemkv_gave_none() -> None:
    sizes = (5, None, None)
    scan = ScanResult(
        disc_type=DiscType.DVD,
        titles=[ScanTitle(index=i, duration_seconds=600, size_bytes=size) for i, size in enumerate(sizes)],
    )
    first, second = _track("a", index=0), _track("b", index=1)
    for track in (first, second):
        track.expected_size_bytes, track.expected_duration_seconds = 7, 601
    titles = rip_titles(scan, [first, second], 120)
    assert [(t.size_bytes, t.seconds) for t in titles] == [(5, 600), (7, 600), (None, 600)]


def _structure_scan(*listed: tuple[int, str, int]) -> ScanResult:
    """Playlists 1, 2 and 3 of 1000, 600 and 2000 seconds; `listed` is MakeMKV's (number, source, seconds)."""
    playlists = [
        BdPlaylist(
            name=f"0000{n}.mpls", duration_seconds=seconds, clips=[n], clip_seconds=[float(seconds)], chapter_count=1
        )
        for n, seconds in ((1, 1000), (2, 600), (3, 2000))
    ]
    return ScanResult(
        disc_type=DiscType.BLURAY,
        playlists=playlists,
        titles=[ScanTitle(index=i, source_file=source, duration_seconds=d) for i, source, d in listed],
    )


def _playlist_tracks(*ticked: int) -> list[Track]:
    """One track per playlist, numbered as ARM does: by its place on the disc, not by MakeMKV's number."""
    tracks = [_track(f"t{n}", index=n - 1, excluded=n not in ticked) for n in (1, 2, 3)]
    for n, track in enumerate(tracks, start=1):
        track.source_ref = f"0000{n}.mpls"
    return tracks


def test_rip_titles_match_a_playlist_not_a_number() -> None:
    """MakeMKV does not list the second playlist, so its numbers part from the tracks' after the first."""
    scan = _structure_scan((0, "00001.mpls", 1000), (1, "00003.mpls", 2000))
    assert [t.ticked for t in rip_titles(scan, _playlist_tracks(1, 3), 120)] == [True, True]
    assert [t.ticked for t in rip_titles(scan, _playlist_tracks(3), 120)] == [False, True]


@pytest.mark.asyncio
async def test_nothing_is_planned_from_the_disc_structure_until_makemkvs_list_is_in() -> None:
    """Start may come first: the plan is frozen at rip-start, from MakeMKV's titles."""
    tracks = _playlist_tracks(1)
    job = _job(RipMethod.AUTO)
    job.metadata_json = {"scan_result": _structure_scan().model_dump(mode="json")}
    await freeze_rip_plan(_db(*tracks), job, None)  # type: ignore[arg-type]
    assert job.rip_invocation is None
    assert {t.status for t in tracks} == {TrackStatus.QUEUED}
    listed = _structure_scan((0, "00001.mpls", 1000), (1, "00003.mpls", 2000))
    job.metadata_json = {"scan_result": listed.model_dump(mode="json")}
    await freeze_rip_plan(_db(*tracks), job, None)  # type: ignore[arg-type]
    assert job.rip_invocation is RipInvocation.PER_TITLE


@pytest.mark.parametrize(
    ("percent", "expected"),
    [(75, RipInvocation.PER_TITLE), (43, RipInvocation.PER_TITLE), (42, RipInvocation.MKV_ALL)],
)
def test_a_film_that_is_less_of_its_disc_than_its_extras_rips_alone(percent: int, expected: RipInvocation) -> None:
    """A 33.3 GB film ticked, 45.1 GB of extras not: 42% of what MakeMKV would write."""
    titles = [_title(True, 33_300), *(_title(False, size) for size in (33_300, 9_700, 2_100))]
    assert ticked_percent(titles) == 42
    assert choose_invocation(RipMethod.AUTO, titles, percent) is expected


# 47 GB of Kolchak: five episodes and a 9-minute extra.
_KOLCHAK = (9739, 9550, 9736, 8867, 8394, 969)


@pytest.mark.parametrize(
    ("ticked", "percent", "expected"),
    [
        ({5}, 50, RipInvocation.PER_TITLE),
        ({0}, 50, RipInvocation.PER_TITLE),
        ({0, 1, 2, 3, 4}, 50, RipInvocation.MKV_ALL),
        ({0, 1, 2, 3, 4}, 100, RipInvocation.PER_TITLE),
        ({0, 1, 2, 3, 4}, None, RipInvocation.PER_TITLE),
        ({0, 1, 2, 3, 4, 5}, 50, RipInvocation.MKV_ALL),
        ({0, 1, 2, 3, 4, 5}, 100, RipInvocation.MKV_ALL),
        ({5}, 0, RipInvocation.MKV_ALL),
    ],
)
def test_auto_rips_the_whole_disc_once_the_ticked_share_reaches_the_threshold(
    ticked: set[int], percent: int | None, expected: RipInvocation
) -> None:
    titles = [_title(i in ticked, size) for i, size in enumerate(_KOLCHAK)]
    assert choose_invocation(RipMethod.AUTO, titles, percent) is expected


@pytest.mark.parametrize(("percent", "expected"), [(75, RipInvocation.MKV_ALL), (76, RipInvocation.PER_TITLE)])
def test_the_threshold_itself_rips_the_whole_disc(percent: int, expected: RipInvocation) -> None:
    assert choose_invocation(RipMethod.AUTO, [_title(True, 75), _title(False, 25)], percent) is expected


def test_the_share_is_by_running_time_when_a_size_is_missing() -> None:
    titles = [_title(True, 90, seconds=10), _title(False, None, seconds=90)]
    assert choose_invocation(RipMethod.AUTO, titles, 50) is RipInvocation.PER_TITLE


def test_the_share_is_by_size_when_every_size_is_known_whatever_the_running_times() -> None:
    titles = [_title(True, 90, seconds=10), _title(False, 10, seconds=90)]
    assert choose_invocation(RipMethod.AUTO, titles, 50) is RipInvocation.MKV_ALL


def test_the_share_is_by_running_time_when_every_size_is_zero() -> None:
    titles = [_title(True, 0, seconds=10), _title(False, 0, seconds=90)]
    assert choose_invocation(RipMethod.AUTO, titles, 50) is RipInvocation.PER_TITLE


def test_the_share_is_by_title_count_when_neither_is_known() -> None:
    titles = [_title(True), _title(True), _title(True), _title(False)]
    assert choose_invocation(RipMethod.AUTO, titles, 75) is RipInvocation.MKV_ALL
    assert choose_invocation(RipMethod.AUTO, titles, 76) is RipInvocation.PER_TITLE


def test_the_fixed_methods_ignore_the_ticks_and_the_threshold() -> None:
    titles = [_title(True, 1), _title(False, 99)]
    assert choose_invocation(RipMethod.MKV_ALL, titles, 0) is RipInvocation.MKV_ALL
    assert choose_invocation(RipMethod.PER_TITLE, [_title(True, 1)], 100) is RipInvocation.PER_TITLE


@pytest.mark.parametrize("method", [RipMethod.MKV_ALL, RipMethod.AUTO])
def test_a_title_no_track_names_forces_a_per_title_rip_whatever_the_method(method: RipMethod) -> None:
    # A MakeMKV-only title (one the structure gave no track) would be written by `mkv all` and shift the pairing.
    titles = [_title(True, 99), _title(False, 1, tracked=False)]
    assert choose_invocation(method, titles, 0) is RipInvocation.PER_TITLE


def test_auto_with_no_title_to_weigh_reads_the_whole_disc() -> None:
    assert choose_invocation(RipMethod.AUTO, [], 0) is RipInvocation.MKV_ALL


@pytest.mark.asyncio
async def test_start_uses_the_threshold_the_job_recorded() -> None:
    for percent, expected in ((90, RipInvocation.PER_TITLE), (50, RipInvocation.MKV_ALL)):
        unticked, ticked = _track("t_unticked", index=1), _track("t_ticked", excluded=False, index=0)
        job = _job(RipMethod.AUTO, (0, 8000), (1, 2000))
        job.rip_auto_full_disc_percent = percent
        await freeze_rip_plan(_db(unticked, ticked), job, None)  # type: ignore[arg-type]
        assert job.rip_invocation is expected
        assert (unticked.status is TrackStatus.SKIPPED) is (expected is RipInvocation.PER_TITLE)


def test_the_effective_minimum_is_the_session_override_never_below_the_scan_floor() -> None:
    assert effective_min_length(None, 120) == 120
    assert effective_min_length(300, 120) == 300
    assert effective_min_length(60, 120) == 120


@pytest.mark.asyncio
async def test_auto_with_an_unticked_eligible_title_skips_it_and_records_per_title() -> None:
    unticked, ticked = _track("t_unticked", index=1), _track("t_ticked", excluded=False, index=0)
    job = _job(RipMethod.AUTO, (0, 7200), (1, 3000), (2, 30))
    await freeze_rip_plan(_db(unticked, ticked), job, None)  # type: ignore[arg-type]
    assert job.rip_invocation is RipInvocation.PER_TITLE
    assert unticked.status == TrackStatus.SKIPPED
    assert ticked.status == TrackStatus.QUEUED


@pytest.mark.asyncio
async def test_auto_with_every_eligible_title_ticked_is_a_full_disc_rip() -> None:
    below_minimum = _track("t_short", index=2)
    ticked = _track("t_ticked", excluded=False, index=0)
    job = _job(RipMethod.AUTO, (0, 7200), (2, 30))
    await freeze_rip_plan(_db(below_minimum, ticked), job, None)  # type: ignore[arg-type]
    assert job.rip_invocation is RipInvocation.MKV_ALL
    assert below_minimum.status == TrackStatus.QUEUED


@pytest.mark.asyncio
async def test_auto_counts_an_eligible_title_no_track_has_as_unticked() -> None:
    ticked = _track("t_ticked", excluded=False, index=0)
    job = _job(RipMethod.AUTO, (0, 7200), (1, 3000))
    await freeze_rip_plan(_db(ticked), job, None)  # type: ignore[arg-type]
    assert job.rip_invocation is RipInvocation.PER_TITLE


@pytest.mark.asyncio
async def test_always_full_disc_skips_nothing_whatever_is_unticked() -> None:
    unticked, ticked = _track("t_unticked", index=1), _track("t_ticked", excluded=False, index=0)
    job = _job(RipMethod.MKV_ALL, (0, 7200), (1, 3000))
    await freeze_rip_plan(_db(unticked, ticked), job, None)  # type: ignore[arg-type]
    assert job.rip_invocation is RipInvocation.MKV_ALL
    assert unticked.status == TrackStatus.QUEUED


@pytest.mark.asyncio
async def test_always_full_disc_still_reads_per_title_when_an_eligible_title_has_no_track() -> None:
    # A MakeMKV-only title (one the structure gave no track) would be written by `mkv all` and shift the pairing.
    ticked = _track("t_ticked", excluded=False, index=0)
    job = _job(RipMethod.MKV_ALL, (0, 7200), (1, 3000))
    await freeze_rip_plan(_db(ticked), job, None)  # type: ignore[arg-type]
    assert job.rip_invocation is RipInvocation.PER_TITLE


@pytest.mark.asyncio
async def test_always_per_title_skips_the_unticked_even_when_all_eligible_are_ticked() -> None:
    unticked, ticked = _track("t_unticked", index=2), _track("t_ticked", excluded=False, index=0)
    job = _job(RipMethod.PER_TITLE, (0, 7200), (2, 30))
    await freeze_rip_plan(_db(unticked, ticked), job, None)  # type: ignore[arg-type]
    assert job.rip_invocation is RipInvocation.PER_TITLE
    assert unticked.status == TrackStatus.SKIPPED


@pytest.mark.asyncio
async def test_the_session_minimum_raises_what_counts_as_eligible() -> None:
    unticked, ticked = _track("t_unticked", index=1), _track("t_ticked", excluded=False, index=0)
    job = _job(RipMethod.AUTO, (0, 7200), (1, 3000))
    await freeze_rip_plan(_db(unticked, ticked), job, 3600)  # type: ignore[arg-type]
    assert job.rip_invocation is RipInvocation.MKV_ALL


@pytest.mark.asyncio
async def test_the_plan_is_frozen_once_set() -> None:
    unticked, ticked = _track("t_unticked", index=1), _track("t_ticked", excluded=False, index=0)
    job = _job(RipMethod.AUTO, (0, 7200), (1, 3000), invocation=RipInvocation.MKV_ALL)
    await freeze_rip_plan(_db(unticked, ticked), job, None)  # type: ignore[arg-type]
    assert job.rip_invocation is RipInvocation.MKV_ALL
    assert unticked.status == TrackStatus.QUEUED


@pytest.mark.asyncio
async def test_a_job_without_a_method_or_with_a_non_video_track_chooses_nothing() -> None:
    no_method = _job(None, (0, 7200))
    await freeze_rip_plan(_db(_track("t", excluded=False, index=0)), no_method, None)  # type: ignore[arg-type]
    assert no_method.rip_invocation is None
    audio = _job(RipMethod.AUTO, (0, 7200))
    await freeze_rip_plan(_db(_track("t", excluded=False, index=0, kind=TrackKind.AUDIO_TRACK)), audio, None)  # type: ignore[arg-type]
    assert audio.rip_invocation is None
    assert audio.rip_method is RipMethod.AUTO


@pytest.mark.asyncio
async def test_a_job_without_a_stored_scan_chooses_nothing_and_skips_nothing() -> None:
    unticked, ticked = _track("t_unticked", index=1), _track("t_ticked", excluded=False, index=0)
    job = _job(RipMethod.PER_TITLE)
    await freeze_rip_plan(_db(unticked, ticked), job, None)  # type: ignore[arg-type]
    assert job.rip_invocation is None
    assert unticked.status == TrackStatus.QUEUED
    assert ticked.status == TrackStatus.QUEUED


@pytest.mark.asyncio
async def test_the_floor_is_the_scans_recorded_minimum_else_the_config() -> None:
    scan_without_min = ScanResult(disc_type=DiscType.BLURAY, titles=[ScanTitle(index=0, duration_seconds=100)])
    job = _job(RipMethod.AUTO)
    job.metadata_json = {"scan_result": scan_without_min.model_dump(mode="json")}
    db = _db(_track("t", excluded=False, index=0))
    db.rows["config"] = [Config(id=1, min_title_length_seconds=90)]
    await freeze_rip_plan(db, job, None)  # type: ignore[arg-type]
    assert job.rip_invocation is RipInvocation.MKV_ALL


@pytest.mark.parametrize(
    ("override", "expected"),
    [(None, 120), (300, 300), (60, 120), (120, 120)],
    ids=["no-override-uses-scan-floor", "override-above-floor", "override-below-floor", "override-at-floor"],
)
@pytest.mark.asyncio
async def test_start_records_the_shortest_title_the_rip_writes(override: int | None, expected: int) -> None:
    job = _job(RipMethod.AUTO, (0, 7200), (1, 3000))
    await freeze_rip_plan(_db(_track("t", excluded=False, index=0)), job, override)  # type: ignore[arg-type]
    assert job.metadata_json["rip_min_length_seconds"] == expected


@pytest.mark.asyncio
async def test_the_recorded_minimum_falls_back_to_the_configured_floor_for_an_older_scan() -> None:
    scan_without_min = ScanResult(disc_type=DiscType.BLURAY, titles=[ScanTitle(index=0, duration_seconds=100)])
    job = _job(RipMethod.AUTO)
    job.metadata_json = {"scan_result": scan_without_min.model_dump(mode="json")}
    db = _db(_track("t", excluded=False, index=0))
    db.rows["config"] = [Config(id=1, min_title_length_seconds=90)]
    await freeze_rip_plan(db, job, None)  # type: ignore[arg-type]
    assert job.metadata_json["rip_min_length_seconds"] == 90
    raised = _job(RipMethod.AUTO)
    raised.metadata_json = {"scan_result": scan_without_min.model_dump(mode="json")}
    await freeze_rip_plan(db, raised, 200)  # type: ignore[arg-type]
    assert raised.metadata_json["rip_min_length_seconds"] == 200


@pytest.mark.asyncio
async def test_recording_the_minimum_keeps_the_other_metadata() -> None:
    job = _job(RipMethod.AUTO, (0, 7200))
    job.metadata_json = {**job.metadata_json, "flags": {"rerip_allowed": True}, "identify_source_name": "DISC"}
    before = dict(job.metadata_json)
    await freeze_rip_plan(_db(_track("t", excluded=False, index=0)), job, None)  # type: ignore[arg-type]
    assert job.metadata_json == {**before, "rip_min_length_seconds": 120}


@pytest.mark.asyncio
async def test_a_frozen_plan_keeps_the_minimum_it_recorded() -> None:
    job = _job(RipMethod.AUTO, (0, 7200), (1, 3000))
    db = _db(_track("t", excluded=False, index=0))
    await freeze_rip_plan(db, job, 300)  # type: ignore[arg-type]
    await freeze_rip_plan(db, job, 900)  # type: ignore[arg-type]
    assert job.metadata_json["rip_min_length_seconds"] == 300


@pytest.mark.asyncio
async def test_a_plan_frozen_before_the_minimum_was_recorded_stays_without_one() -> None:
    job = _job(RipMethod.AUTO, (0, 7200), invocation=RipInvocation.MKV_ALL)
    await freeze_rip_plan(_db(_track("t", excluded=False, index=0)), job, 300)  # type: ignore[arg-type]
    assert "rip_min_length_seconds" not in job.metadata_json


@pytest.mark.asyncio
async def test_no_minimum_is_recorded_when_no_plan_is_chosen() -> None:
    no_method = _job(None, (0, 7200))
    await freeze_rip_plan(_db(_track("t", excluded=False, index=0)), no_method, 300)  # type: ignore[arg-type]
    no_scan = _job(RipMethod.AUTO)
    await freeze_rip_plan(_db(_track("t", excluded=False, index=0)), no_scan, 300)  # type: ignore[arg-type]
    audio = _job(RipMethod.AUTO, (0, 7200))
    await freeze_rip_plan(_db(_track("t", index=0, kind=TrackKind.AUDIO_TRACK)), audio, 300)  # type: ignore[arg-type]
    for job in (no_method, no_scan, audio):
        assert "rip_min_length_seconds" not in (job.metadata_json or {})


async def _planned(job: Job, *tracks: Track, override: int | None = None) -> tuple[RipInvocation, int, int | None]:
    plan = await plan_rip(_db(*tracks), job, tracks, override)  # type: ignore[arg-type]
    assert plan is not None
    view = rip_plan_view(plan)
    return view.invocation, view.titles, view.size_bytes


def _sized(track: Track, size: int | None) -> Track:
    track.expected_size_bytes = size
    return track


@pytest.mark.asyncio
async def test_the_plan_is_what_start_would_do_with_the_ticks_now() -> None:
    """Casino Royale: the film is 77% of the disc."""
    film = _sized(_track("film", excluded=False, index=0), 333)
    extra = _sized(_track("extra", index=1), 97)
    job = _job(RipMethod.AUTO, (0, 8651), (1, 1500))
    job.rip_auto_full_disc_percent = 75
    assert await _planned(job, film, extra) == (RipInvocation.MKV_ALL, 2, 430)
    job.rip_auto_full_disc_percent = 78
    assert await _planned(job, film, extra) == (RipInvocation.PER_TITLE, 1, 333)
    assert job.rip_invocation is None
    assert extra.status is TrackStatus.QUEUED


@pytest.mark.asyncio
async def test_the_plan_counts_every_title_a_whole_disc_rip_writes_down_to_the_session_minimum() -> None:
    film, extra, short = _track("film", excluded=False, index=0), _track("extra", index=1), _track("short", index=2)
    job = _job(RipMethod.MKV_ALL, (0, 8651), (1, 1500), (2, 300))
    assert (await _planned(job, film, extra, short))[1] == 3
    assert (await _planned(job, film, extra, short, override=600))[1] == 2


@pytest.mark.asyncio
async def test_the_plan_reads_per_title_and_counts_the_ticked_when_a_title_has_no_track() -> None:
    # A MakeMKV-only title would shift the pairing of a whole-disc rip, so Start reads per title whatever the method.
    film = _track("film", excluded=False, index=0)
    planned = await _planned(_job(RipMethod.MKV_ALL, (0, 8651), (1, 1500)), film)
    assert (planned[0], planned[1]) == ("per_title", 1)


@pytest.mark.asyncio
async def test_the_plan_has_no_size_when_a_title_it_rips_has_none() -> None:
    film, extra = _sized(_track("film", excluded=False, index=0), 333), _track("extra", index=1)
    titles = ((0, 8651), (1, 1500))
    assert (await _planned(_job(RipMethod.MKV_ALL, *titles), film, extra))[2] is None
    assert (await _planned(_job(RipMethod.PER_TITLE, *titles), film, extra))[2] == 333
