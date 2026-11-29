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
from tests.bd_structure_scans import PICK, SUBSET, br3d_makemkv_titles, br3d_structure_scan

_JOB_ID = "job_01JZXR7K3M5Q8N4VWA00000001"


def _track(
    track_id: str,
    *,
    excluded: bool = True,
    ref: str = "1",
    status: TrackStatus = TrackStatus.QUEUED,
    kind: TrackKind = TrackKind.VIDEO_TITLE,
) -> Track:
    return Track(
        id=track_id,
        job_id=_JOB_ID,
        kind=kind,
        index=1,
        source_ref=ref,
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


def test_ticked_titles_are_the_numbers_the_map_gives_the_ticked_video_titles() -> None:
    tracks = [
        _track("a", excluded=False, ref="00800.mpls:1"),
        _track("b", excluded=True, ref="00801.mpls:1"),
        _track("c", excluded=False, ref="not-in-the-map"),
        _track("d", excluded=False, ref="00802.mpls:1", kind=TrackKind.AUDIO_TRACK),
    ]
    numbers = {"00800.mpls:1": 0, "00801.mpls:1": 1, "00802.mpls:1": 2}
    assert ticked_titles(tracks, numbers) == frozenset({0})


@pytest.mark.parametrize(
    ("method", "eligible", "ticked", "expected"),
    [
        (RipMethod.MKV_ALL, {0, 1}, {0}, RipInvocation.MKV_ALL),
        (RipMethod.PER_TITLE, {0, 1}, {0, 1}, RipInvocation.PER_TITLE),
        (RipMethod.AUTO, {0, 1}, {0, 1}, RipInvocation.MKV_ALL),
        (RipMethod.AUTO, {0, 1}, {0}, RipInvocation.PER_TITLE),
        (RipMethod.AUTO, {0}, {0, 5}, RipInvocation.MKV_ALL),
        (RipMethod.AUTO, {0, 7}, {0}, RipInvocation.PER_TITLE),
        (RipMethod.AUTO, set(), {0}, RipInvocation.MKV_ALL),
    ],
)
def test_choose_invocation(method: RipMethod, eligible: set[int], ticked: set[int], expected: RipInvocation) -> None:
    assert choose_invocation(method, frozenset(eligible), frozenset(ticked)) is expected


def test_the_effective_minimum_is_the_session_override_never_below_the_scan_floor() -> None:
    assert effective_min_length(None, 120) == 120
    assert effective_min_length(300, 120) == 300
    assert effective_min_length(60, 120) == 120


@pytest.mark.asyncio
async def test_auto_with_an_unticked_eligible_title_skips_it_and_records_per_title() -> None:
    unticked, ticked = _track("t_unticked", ref="1"), _track("t_ticked", excluded=False, ref="0")
    job = _job(RipMethod.AUTO, (0, 7200), (1, 3000), (2, 30))
    await freeze_rip_plan(_db(unticked, ticked), job, None)  # type: ignore[arg-type]
    assert job.rip_invocation is RipInvocation.PER_TITLE
    assert unticked.status == TrackStatus.SKIPPED
    assert ticked.status == TrackStatus.QUEUED


@pytest.mark.asyncio
async def test_auto_with_every_eligible_title_ticked_is_a_full_disc_rip() -> None:
    below_minimum = _track("t_short", ref="2")
    ticked = _track("t_ticked", excluded=False, ref="0")
    job = _job(RipMethod.AUTO, (0, 7200), (2, 30))
    await freeze_rip_plan(_db(below_minimum, ticked), job, None)  # type: ignore[arg-type]
    assert job.rip_invocation is RipInvocation.MKV_ALL
    assert below_minimum.status == TrackStatus.QUEUED


@pytest.mark.asyncio
async def test_auto_counts_an_eligible_title_no_track_has_as_unticked() -> None:
    ticked = _track("t_ticked", excluded=False, ref="0")
    job = _job(RipMethod.AUTO, (0, 7200), (1, 3000))
    await freeze_rip_plan(_db(ticked), job, None)  # type: ignore[arg-type]
    assert job.rip_invocation is RipInvocation.PER_TITLE


@pytest.mark.asyncio
async def test_always_full_disc_skips_nothing_whatever_is_unticked() -> None:
    unticked, ticked = _track("t_unticked", ref="1"), _track("t_ticked", excluded=False, ref="0")
    job = _job(RipMethod.MKV_ALL, (0, 7200), (1, 3000))
    await freeze_rip_plan(_db(unticked, ticked), job, None)  # type: ignore[arg-type]
    assert job.rip_invocation is RipInvocation.MKV_ALL
    assert unticked.status == TrackStatus.QUEUED


@pytest.mark.asyncio
async def test_always_per_title_skips_the_unticked_even_when_all_eligible_are_ticked() -> None:
    unticked, ticked = _track("t_unticked", ref="2"), _track("t_ticked", excluded=False, ref="0")
    job = _job(RipMethod.PER_TITLE, (0, 7200), (2, 30))
    await freeze_rip_plan(_db(unticked, ticked), job, None)  # type: ignore[arg-type]
    assert job.rip_invocation is RipInvocation.PER_TITLE
    assert unticked.status == TrackStatus.SKIPPED


@pytest.mark.asyncio
async def test_the_session_minimum_raises_what_counts_as_eligible() -> None:
    unticked, ticked = _track("t_unticked", ref="1"), _track("t_ticked", excluded=False, ref="0")
    job = _job(RipMethod.AUTO, (0, 7200), (1, 3000))
    await freeze_rip_plan(_db(unticked, ticked), job, 3600)  # type: ignore[arg-type]
    assert job.rip_invocation is RipInvocation.MKV_ALL


@pytest.mark.asyncio
async def test_the_plan_is_frozen_once_set() -> None:
    unticked, ticked = _track("t_unticked", ref="1"), _track("t_ticked", excluded=False, ref="0")
    job = _job(RipMethod.AUTO, (0, 7200), (1, 3000), invocation=RipInvocation.MKV_ALL)
    await freeze_rip_plan(_db(unticked, ticked), job, None)  # type: ignore[arg-type]
    assert job.rip_invocation is RipInvocation.MKV_ALL
    assert unticked.status == TrackStatus.QUEUED


@pytest.mark.asyncio
async def test_a_job_without_a_method_or_with_a_non_video_track_chooses_nothing() -> None:
    no_method = _job(None, (0, 7200))
    await freeze_rip_plan(_db(_track("t", excluded=False, ref="0")), no_method, None)  # type: ignore[arg-type]
    assert no_method.rip_invocation is None
    audio = _job(RipMethod.AUTO, (0, 7200))
    await freeze_rip_plan(_db(_track("t", excluded=False, ref="0", kind=TrackKind.AUDIO_TRACK)), audio, None)  # type: ignore[arg-type]
    assert audio.rip_invocation is None
    assert audio.rip_method is RipMethod.AUTO


@pytest.mark.asyncio
async def test_a_structure_scan_still_waiting_for_makemkv_chooses_nothing() -> None:
    job = _job(RipMethod.AUTO)
    job.metadata_json = {"scan_result": br3d_structure_scan().model_dump(mode="json")}
    unticked = _track("t_unticked", ref=SUBSET)
    await freeze_rip_plan(_db(unticked), job, None)  # type: ignore[arg-type]
    assert job.rip_invocation is None
    assert unticked.status == TrackStatus.QUEUED


@pytest.mark.asyncio
async def test_a_structure_scan_compares_makemkv_title_numbers_through_the_map() -> None:
    scan = br3d_structure_scan().model_copy(update={"titles": br3d_makemkv_titles()})
    job = _job(RipMethod.AUTO)
    job.metadata_json = {"scan_result": scan.model_dump(mode="json")}
    pick = _track("t_pick", excluded=False, ref=PICK)
    await freeze_rip_plan(_db(pick), job, None)  # type: ignore[arg-type]
    # The ticked version is one of MakeMKV's several eligible titles: the rest are unticked, so Auto reads per title.
    assert job.rip_invocation is RipInvocation.PER_TITLE


@pytest.mark.asyncio
async def test_the_floor_is_the_scans_recorded_minimum_else_the_config() -> None:
    scan_without_min = ScanResult(disc_type=DiscType.BLURAY, titles=[ScanTitle(index=0, duration_seconds=100)])
    job = _job(RipMethod.AUTO)
    job.metadata_json = {"scan_result": scan_without_min.model_dump(mode="json")}
    db = _db(_track("t", excluded=False, ref="0"))
    db.rows["config"] = [Config(id=1, min_title_length_seconds=90)]
    await freeze_rip_plan(db, job, None)  # type: ignore[arg-type]
    assert job.rip_invocation is RipInvocation.MKV_ALL
