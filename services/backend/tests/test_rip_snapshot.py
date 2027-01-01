"""A rip is frozen at Start: the rip method and the ticks pick the invocation, and a per-title rip skips the unticked titles."""

from __future__ import annotations

import pytest

from arm_backend.rip_snapshot import (
    choose_invocation,
    effective_min_length,
    eligible_titles,
    freeze_rip_plan,
    ticked_titles,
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

from arm_common.schemas import ScanResult, ScanTitle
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


def test_eligible_titles_are_the_scan_titles_at_least_the_minimum() -> None:
    scan = _scan_of((0, 7200), (1, 120), (2, 119), (3, 30))
    assert eligible_titles(scan, 120) == frozenset({0, 1})


def test_ticked_titles_are_the_title_numbers_of_the_ticked_video_titles() -> None:
    tracks = [
        _track("a", excluded=False, index=0),
        _track("b", excluded=True, index=1),
        _track("d", excluded=False, index=2, kind=TrackKind.AUDIO_TRACK),
    ]
    assert ticked_titles(tracks, {"0": 0, "1": 1, "2": 2}) == frozenset({0})


def test_ticked_titles_of_a_structure_scan_are_the_maps_numbers_not_the_track_indexes() -> None:
    pick = _track("a", excluded=False, index=0)
    pick.source_ref = "00800.mpls"
    unmapped = _track("b", excluded=False, index=1)
    unmapped.source_ref = "00801.mpls"
    assert ticked_titles([pick, unmapped], {"00800.mpls": 7}) == frozenset({7})


@pytest.mark.parametrize(
    ("method", "eligible", "ticked", "tracked", "expected"),
    [
        (RipMethod.MKV_ALL, {0, 1}, {0}, {0, 1}, RipInvocation.MKV_ALL),
        (RipMethod.PER_TITLE, {0, 1}, {0, 1}, {0, 1}, RipInvocation.PER_TITLE),
        (RipMethod.AUTO, {0, 1}, {0, 1}, {0, 1}, RipInvocation.MKV_ALL),
        (RipMethod.AUTO, {0, 1}, {0}, {0, 1}, RipInvocation.PER_TITLE),
        (RipMethod.AUTO, {0}, {0, 5}, {0, 5}, RipInvocation.MKV_ALL),
        (RipMethod.AUTO, {0, 7}, {0}, {0}, RipInvocation.PER_TITLE),
        (RipMethod.AUTO, set(), {0}, {0}, RipInvocation.MKV_ALL),
        # An eligible title no track names (MakeMKV-only on a structure scan) forces per-title, whatever the method.
        (RipMethod.MKV_ALL, {0, 1}, {0}, {0}, RipInvocation.PER_TITLE),
        (RipMethod.MKV_ALL, {0, 1}, {0, 1}, {0, 1}, RipInvocation.MKV_ALL),
    ],
)
def test_choose_invocation(
    method: RipMethod, eligible: set[int], ticked: set[int], tracked: set[int], expected: RipInvocation
) -> None:
    assert choose_invocation(method, frozenset(eligible), frozenset(ticked), frozenset(tracked)) is expected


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
