"""Tests for arm_backend.disc_dedupe: find_reusable_job_for_disc and find_previous_rips."""

from datetime import UTC, datetime

import pytest
from arm_backend.stored_scan import stored_scan
from arm_common.enums import DiscType, JobStatus
from arm_common.models.disc_fingerprint import DiscFingerprint
from arm_common.models.job import Job
from arm_common.schemas.ripper import ScanResult, ScanTitle
from arm_backend.disc_dedupe import (
    find_previous_rips,
    find_reusable_job_for_disc,
    same_disc_scan,
    stored_musicbrainz_disc_id,
    waiting_job_with_disc_id,
)

from tests._fakes import FakeSession


def _job(job_id: str, *, drive_id: str, status: JobStatus) -> Job:
    return Job(id=job_id, drive_id=drive_id, disc_type="dvd", status=status, metadata_json={})


def _fp(job_id: str, algo: str, value: str) -> DiscFingerprint:
    return DiscFingerprint(job_id=job_id, algo=algo, value=value)


# A scan with no titles never matches a stored scan, so only fingerprints decide.
_BARE_DVD_SCAN = ScanResult(disc_type=DiscType.DVD)


@pytest.mark.asyncio
async def test_pre_rip_match_returns_reuse():
    db = FakeSession()
    db.rows["jobs"] = [_job("job_a", drive_id="drv_1", status=JobStatus.AWAITING_USER_ID)]
    db.rows["disc_fingerprints"] = [_fp("job_a", "crc64", "abc")]
    decision = await find_reusable_job_for_disc(
        db, scan=_BARE_DVD_SCAN, drive_id="drv_1", fingerprints=[("crc64", "abc")]
    )
    assert decision is not None
    assert decision.action == "reuse"
    assert decision.job.id == "job_a"


@pytest.mark.asyncio
async def test_ripping_match_returns_in_flight():
    db = FakeSession()
    db.rows["jobs"] = [_job("job_a", drive_id="drv_1", status=JobStatus.RIPPING)]
    db.rows["disc_fingerprints"] = [_fp("job_a", "crc64", "abc")]
    decision = await find_reusable_job_for_disc(
        db, scan=_BARE_DVD_SCAN, drive_id="drv_1", fingerprints=[("crc64", "abc")]
    )
    assert decision is not None
    assert decision.action == "in_flight"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "st",
    [
        JobStatus.RIPPED,
        JobStatus.RIPPED_PARTIAL,
        JobStatus.ABANDONED,
        JobStatus.FAILED,
        JobStatus.RIPPED_AWAITING_IDENTIFY,
    ],
)
async def test_terminal_match_returns_none(st):
    db = FakeSession()
    db.rows["jobs"] = [_job("job_a", drive_id="drv_1", status=st)]
    db.rows["disc_fingerprints"] = [_fp("job_a", "crc64", "abc")]
    decision = await find_reusable_job_for_disc(
        db, scan=_BARE_DVD_SCAN, drive_id="drv_1", fingerprints=[("crc64", "abc")]
    )
    assert decision is None


@pytest.mark.asyncio
async def test_no_fingerprint_match_returns_none():
    db = FakeSession()
    db.rows["jobs"] = [_job("job_a", drive_id="drv_1", status=JobStatus.AWAITING_USER_ID)]
    db.rows["disc_fingerprints"] = [_fp("job_a", "crc64", "abc")]
    decision = await find_reusable_job_for_disc(
        db, scan=_BARE_DVD_SCAN, drive_id="drv_1", fingerprints=[("crc64", "different")]
    )
    assert decision is None


@pytest.mark.asyncio
async def test_other_drive_match_returns_none():
    db = FakeSession()
    db.rows["jobs"] = [_job("job_a", drive_id="drv_OTHER", status=JobStatus.AWAITING_USER_ID)]
    db.rows["disc_fingerprints"] = [_fp("job_a", "crc64", "abc")]
    decision = await find_reusable_job_for_disc(
        db, scan=_BARE_DVD_SCAN, drive_id="drv_1", fingerprints=[("crc64", "abc")]
    )
    assert decision is None


@pytest.mark.asyncio
async def test_multi_algo_any_match():
    db = FakeSession()
    db.rows["jobs"] = [_job("job_a", drive_id="drv_1", status=JobStatus.IDENTIFIED)]
    db.rows["disc_fingerprints"] = [_fp("job_a", "crc64", "abc"), _fp("job_a", "aacs", "xyz")]
    decision = await find_reusable_job_for_disc(
        db, drive_id="drv_1", scan=_BARE_DVD_SCAN, fingerprints=[("crc64", "nomatch"), ("aacs", "xyz")]
    )
    assert decision is not None and decision.action == "reuse"


@pytest.mark.asyncio
async def test_blank_algo_or_value_fingerprints_short_circuit() -> None:
    """Entries with an empty algo or value are discarded: they neither match nor
    conflict, so with nothing usable left only the stored scan could match."""
    db = FakeSession()
    db.rows["jobs"] = [_job("job_a", drive_id="drv_1", status=JobStatus.RIPPING)]
    db.rows["disc_fingerprints"] = [_fp("job_a", "crc64", "abc")]
    decision = await find_reusable_job_for_disc(
        db, scan=_BARE_DVD_SCAN, drive_id="drv_1", fingerprints=[("", "abc"), ("crc64", "")]
    )
    assert decision is None


# --- find_previous_rips --------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("st", [JobStatus.RIPPED, JobStatus.RIPPED_PARTIAL, JobStatus.RIPPED_AWAITING_IDENTIFY])
async def test_previous_rip_matches_a_ripped_job_on_any_drive(st):
    db = FakeSession()
    db.rows["jobs"] = [_job("job_a", drive_id="drv_OTHER", status=st)]
    db.rows["disc_fingerprints"] = [_fp("job_a", "matrix256", "79ee")]
    assert [j.id for j in await find_previous_rips(db, fingerprints=[("matrix256", "79ee")])] == ["job_a"]


@pytest.mark.asyncio
@pytest.mark.parametrize("st", [JobStatus.FAILED, JobStatus.ABANDONED, JobStatus.RIPPING, JobStatus.AWAITING_REVIEW])
async def test_previous_rip_ignores_jobs_that_did_not_rip(st):
    db = FakeSession()
    db.rows["jobs"] = [_job("job_a", drive_id="drv_1", status=st)]
    db.rows["disc_fingerprints"] = [_fp("job_a", "matrix256", "79ee")]
    assert await find_previous_rips(db, fingerprints=[("matrix256", "79ee")]) == []


@pytest.mark.asyncio
async def test_previous_rip_needs_the_same_algo_and_value():
    db = FakeSession()
    db.rows["jobs"] = [_job("job_a", drive_id="drv_1", status=JobStatus.RIPPED)]
    db.rows["disc_fingerprints"] = [_fp("job_a", "crc64", "79ee")]
    assert await find_previous_rips(db, fingerprints=[("matrix256", "79ee")]) == []
    assert await find_previous_rips(db, fingerprints=[("", ""), ("crc64", "")]) == []


@pytest.mark.asyncio
async def test_previous_rips_lists_every_match_newest_first():
    db = FakeSession()
    db.rows["jobs"] = [
        _job("job_01A", drive_id="drv_1", status=JobStatus.RIPPED),
        _job("job_01C", drive_id="drv_2", status=JobStatus.RIPPED_PARTIAL),
        _job("job_01B", drive_id="drv_1", status=JobStatus.RIPPED),
    ]
    db.rows["disc_fingerprints"] = [
        _fp("job_01A", "matrix256", "79ee"),
        _fp("job_01B", "matrix256", "79ee"),
        _fp("job_01C", "thediscdb", "beef"),
    ]
    previous = await find_previous_rips(db, fingerprints=[("matrix256", "79ee"), ("thediscdb", "beef")])
    assert [j.id for j in previous] == ["job_01C", "job_01B", "job_01A"]


@pytest.mark.asyncio
async def test_same_source_reuses_the_newest_parked_job_without_fingerprints():
    # A virtual drive (ISO or disc folder) has one source for life: a ripper
    # started again for its parked rip must land in that job, and ISO scans
    # carry no fingerprints to match on.
    db = FakeSession()
    older = _job("job_old", drive_id="drv_iso", status=JobStatus.AWAITING_REVIEW)
    newer = _job("job_new", drive_id="drv_iso", status=JobStatus.AWAITING_REVIEW)
    older.created_at = datetime(2026, 10, 24, tzinfo=UTC)
    newer.created_at = datetime(2026, 10, 25, tzinfo=UTC)
    db.rows["jobs"] = [older, newer, _job("job_other", drive_id="drv_1", status=JobStatus.AWAITING_REVIEW)]
    decision = await find_reusable_job_for_disc(
        db, scan=_BARE_DVD_SCAN, drive_id="drv_iso", fingerprints=[], same_source=True
    )
    assert decision is not None and decision.action == "reuse" and decision.job.id == "job_new"


@pytest.mark.asyncio
async def test_same_source_in_flight_while_ripping_and_none_without_a_job():
    db = FakeSession()
    db.rows["jobs"] = [_job("job_a", drive_id="drv_iso", status=JobStatus.RIPPING)]
    decision = await find_reusable_job_for_disc(
        db, scan=_BARE_DVD_SCAN, drive_id="drv_iso", fingerprints=[], same_source=True
    )
    assert decision is not None and decision.action == "in_flight"
    assert (
        await find_reusable_job_for_disc(
            db, scan=_BARE_DVD_SCAN, drive_id="drv_none", fingerprints=[], same_source=True
        )
        is None
    )


@pytest.mark.asyncio
async def test_same_source_still_matches_fingerprints_when_the_scan_has_them():
    db = FakeSession()
    db.rows["jobs"] = [_job("job_a", drive_id="drv_iso", status=JobStatus.AWAITING_USER_ID)]
    db.rows["disc_fingerprints"] = [_fp("job_a", "crc64", "abc")]
    hit = await find_reusable_job_for_disc(
        db, scan=_BARE_DVD_SCAN, drive_id="drv_iso", fingerprints=[("crc64", "abc")], same_source=True
    )
    miss = await find_reusable_job_for_disc(
        db, scan=_BARE_DVD_SCAN, drive_id="drv_iso", fingerprints=[("crc64", "zzz")], same_source=True
    )
    assert hit is not None and hit.job.id == "job_a"
    assert miss is None  # a fingerprint that does not match is a different disc


_DISC_ID = "Wn8eRBtfLDfM0qjYPdxrz.Zjs_U-"


def _cd_job(job_id: str, *, drive_id: str = "drv_1", status: JobStatus, disc_id: str = _DISC_ID) -> Job:
    job = _job(job_id, drive_id=drive_id, status=status)
    job.metadata_json = {"scan_result": {"disc_type": "cd", "musicbrainz_disc_id": disc_id}}
    return job


def _cd_scan(disc_id: str = _DISC_ID) -> ScanResult:
    """An audio CD scan as the ripper sends it: no fingerprints, only a disc id."""
    return ScanResult(disc_type=DiscType.CD, musicbrainz_disc_id=disc_id)


@pytest.mark.parametrize(
    ("meta", "expected"),
    [
        ({"scan_result": {"musicbrainz_disc_id": _DISC_ID}}, _DISC_ID),
        ({"scan_result": {"musicbrainz_disc_id": None}}, ""),
        ({"scan_result": None}, ""),
        ({}, ""),
        (None, ""),
    ],
)
def test_stored_musicbrainz_disc_id_reads_the_stored_scan(meta, expected):
    job = _job("job_a", drive_id="drv_1", status=JobStatus.AWAITING_REVIEW)
    job.metadata_json = meta
    assert stored_musicbrainz_disc_id(job) == expected


def test_waiting_job_with_disc_id_picks_the_pre_rip_job_holding_that_disc():
    ripping = _cd_job("job_ripping", status=JobStatus.RIPPING)
    other = _cd_job("job_other", status=JobStatus.AWAITING_REVIEW, disc_id="another-disc")
    held = _cd_job("job_01JZXR7K3M5Q8N4VWA0000HD01", status=JobStatus.AWAITING_USER_ID)
    assert waiting_job_with_disc_id([ripping, other, held], _DISC_ID) is held
    assert waiting_job_with_disc_id([ripping, other], _DISC_ID) is None


@pytest.mark.asyncio
async def test_a_scan_without_fingerprints_reuses_the_waiting_job_with_its_disc_id():
    db = FakeSession()
    db.rows["jobs"] = [
        _cd_job("job_elsewhere", drive_id="drv_2", status=JobStatus.AWAITING_REVIEW),
        _cd_job("job_01JZXR7K3M5Q8N4VWA0000HD01", status=JobStatus.AWAITING_REVIEW),
    ]
    decision = await find_reusable_job_for_disc(db, drive_id="drv_1", fingerprints=[], scan=_cd_scan())
    assert decision is not None
    assert decision.action == "reuse"
    assert decision.job.id == "job_01JZXR7K3M5Q8N4VWA0000HD01"


@pytest.mark.asyncio
async def test_a_disc_id_matches_no_ripping_job_and_no_other_disc():
    db = FakeSession()
    db.rows["jobs"] = [
        _cd_job("job_ripping", status=JobStatus.RIPPING),
        _cd_job("job_other", status=JobStatus.AWAITING_REVIEW, disc_id="another-disc"),
    ]
    assert await find_reusable_job_for_disc(db, drive_id="drv_1", fingerprints=[], scan=_cd_scan()) is None


@pytest.mark.asyncio
async def test_a_disc_id_on_an_empty_drive_matches_nothing():
    db = FakeSession()
    db.rows["jobs"] = [_cd_job("job_elsewhere", drive_id="drv_2", status=JobStatus.AWAITING_REVIEW)]
    assert await find_reusable_job_for_disc(db, drive_id="drv_1", fingerprints=[], scan=_cd_scan()) is None


@pytest.mark.asyncio
async def test_a_scan_with_fingerprints_ignores_the_disc_id():
    db = FakeSession()
    db.rows["jobs"] = [_cd_job("job_01JZXR7K3M5Q8N4VWA0000HD01", status=JobStatus.AWAITING_REVIEW)]
    db.rows["disc_fingerprints"] = [_fp("job_01JZXR7K3M5Q8N4VWA0000HD01", "crc64", "abc")]
    decision = await find_reusable_job_for_disc(db, drive_id="drv_1", fingerprints=[("crc64", "xyz")], scan=_cd_scan())
    assert decision is None


# --- the stored scan decides when fingerprints cannot ------------------------


def _titles(*durations: int, chapters: int = 12, size: int = 4_000_000_000) -> list[ScanTitle]:
    return [
        ScanTitle(index=i, duration_seconds=d, chapter_count=chapters, size_bytes=size) for i, d in enumerate(durations)
    ]


def _dvd_scan(
    *, label: str = "MY_DISC", titles: list[ScanTitle] | None = None, min_length: int | None = 120
) -> ScanResult:
    return ScanResult(
        disc_type=DiscType.DVD,
        volume_label=label,
        titles=_titles(5400, 1300, 600) if titles is None else titles,
        min_title_length_seconds=min_length,
    )


def _held(
    job_id: str = "job_held", *, scan: ScanResult | None = None, status: JobStatus = JobStatus.AWAITING_REVIEW
) -> Job:
    job = _job(job_id, drive_id="drv_1", status=status)
    job.metadata_json = {"scan_result": (scan or _dvd_scan()).model_dump(mode="json")}
    return job


@pytest.mark.asyncio
@pytest.mark.parametrize("stored_fps", [[], [("crc64", "abc")]], ids=["job-without-fingerprints", "job-with-crc64"])
async def test_a_scan_without_fingerprints_reuses_the_held_job_with_the_same_scan(stored_fps):
    """A probe that missed (slow spin-up) sends no fingerprints: the held job whose stored scan is the same disc is kept."""
    db = FakeSession()
    db.rows["jobs"] = [_held()]
    db.rows["disc_fingerprints"] = [_fp("job_held", a, v) for a, v in stored_fps]
    decision = await find_reusable_job_for_disc(db, drive_id="drv_1", scan=_dvd_scan(), fingerprints=[])
    assert decision is not None and (decision.job.id, decision.action) == ("job_held", "reuse")


@pytest.mark.asyncio
async def test_a_scan_with_fingerprints_reuses_a_held_job_that_stored_none():
    """A job whose first probe missed stored no fingerprints; the same disc fingerprinted now still lands in it."""
    db = FakeSession()
    db.rows["jobs"] = [_held()]
    decision = await find_reusable_job_for_disc(db, drive_id="drv_1", scan=_dvd_scan(), fingerprints=[("crc64", "abc")])
    assert decision is not None and (decision.job.id, decision.action) == ("job_held", "reuse")


@pytest.mark.asyncio
async def test_a_scan_match_on_a_ripping_job_is_in_flight():
    db = FakeSession()
    db.rows["jobs"] = [_held(status=JobStatus.RIPPING)]
    decision = await find_reusable_job_for_disc(db, drive_id="drv_1", scan=_dvd_scan(), fingerprints=[])
    assert decision is not None and decision.action == "in_flight"


@pytest.mark.asyncio
async def test_a_different_fingerprint_is_a_different_disc_even_with_the_same_scan():
    """Two pressings can share a label and title list; a crc64 the job stored under another value rules it out."""
    db = FakeSession()
    db.rows["jobs"] = [_held()]
    db.rows["disc_fingerprints"] = [_fp("job_held", "crc64", "abc")]
    decision = await find_reusable_job_for_disc(db, drive_id="drv_1", scan=_dvd_scan(), fingerprints=[("crc64", "xyz")])
    assert decision is None


@pytest.mark.asyncio
async def test_a_fingerprint_of_another_algorithm_does_not_conflict():
    """The job stored only crc64; a scan with only an aacs id has nothing to contradict it, so the scan decides."""
    db = FakeSession()
    db.rows["jobs"] = [_held()]
    db.rows["disc_fingerprints"] = [_fp("job_held", "crc64", "abc")]
    decision = await find_reusable_job_for_disc(db, drive_id="drv_1", scan=_dvd_scan(), fingerprints=[("aacs", "xyz")])
    assert decision is not None and decision.job.id == "job_held"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "rescan",
    [
        _dvd_scan(label="OTHER_DISC"),
        _dvd_scan(titles=_titles(5400, 1300, 601)),
        _dvd_scan(titles=_titles(5400, 1300, 600, chapters=13)),
        _dvd_scan(titles=_titles(5400, 1300, 600, size=4_000_000_001)),
        _dvd_scan(titles=_titles(5400, 1300)),
        ScanResult(
            disc_type=DiscType.BLURAY,
            volume_label="MY_DISC",
            titles=_titles(5400, 1300, 600),
            min_title_length_seconds=120,
        ),
    ],
    ids=["label", "duration", "chapters", "size", "title-count", "disc-type"],
)
async def test_a_scan_without_fingerprints_that_differs_matches_no_job(rescan):
    db = FakeSession()
    db.rows["jobs"] = [_held()]
    assert await find_reusable_job_for_disc(db, drive_id="drv_1", scan=rescan, fingerprints=[]) is None


@pytest.mark.asyncio
async def test_a_job_without_a_stored_scan_matches_no_scan():
    db = FakeSession()
    db.rows["jobs"] = [_job("job_a", drive_id="drv_1", status=JobStatus.AWAITING_REVIEW)]
    assert await find_reusable_job_for_disc(db, drive_id="drv_1", scan=_dvd_scan(), fingerprints=[]) is None


def test_scans_with_different_minimum_title_lengths_compare_above_the_larger():
    """The rescan listed a 60 s and a 120 s title the held scan (min 120 s) did not
    or might not list; both are left out and the rest match."""
    held = _dvd_scan(min_length=120)
    rescan = _dvd_scan(titles=_titles(5400, 1300, 600, 120, 60), min_length=30)
    assert same_disc_scan(held, rescan)
    assert same_disc_scan(rescan, held)


def test_scans_without_titles_above_the_minimum_never_match():
    """Nothing to compare is no evidence of the same disc."""
    empty = _dvd_scan(titles=_titles(90))
    assert not same_disc_scan(empty, empty)


def test_a_missing_and_an_empty_volume_label_are_the_same():
    assert same_disc_scan(_dvd_scan(label=""), _dvd_scan().model_copy(update={"volume_label": None}))


@pytest.mark.parametrize(
    ("meta", "expected"),
    [({}, None), ({"scan_result": None}, None), ({"scan_result": _dvd_scan().model_dump(mode="json")}, _dvd_scan())],
)
def test_stored_scan_reads_the_scan_identify_stored(meta, expected):
    job = _job("job_a", drive_id="drv_1", status=JobStatus.AWAITING_REVIEW)
    job.metadata_json = meta
    assert stored_scan(job) == expected


@pytest.mark.asyncio
async def test_a_stored_scan_that_no_longer_validates_matches_nothing(caplog: pytest.LogCaptureFixture):
    """A held job whose stored scan predates a schema change must not fail every identify on its drive."""
    db = FakeSession()
    job = _job("job_old", drive_id="drv_1", status=JobStatus.AWAITING_REVIEW)
    job.metadata_json = {"scan_result": {"disc_type": "laserdisc", "titles": "not a list"}}
    db.rows["jobs"] = [job]
    assert stored_scan(job) is None
    assert await find_reusable_job_for_disc(db, drive_id="drv_1", scan=_dvd_scan(), fingerprints=[]) is None
    assert "job_old: stored scan no longer validates" in caplog.text


@pytest.mark.parametrize("side", ["held", "rescan"])
def test_a_scan_without_a_minimum_title_length_takes_the_floor_from_the_other(side):
    """A scan stored before the minimum title length was recorded has None; the
    other scan's minimum is the floor, so its shorter titles are left out of both."""
    without = _dvd_scan(titles=_titles(5400, 1300, 600, 60), min_length=None)
    with_min = _dvd_scan(min_length=120)
    held, rescan = (without, with_min) if side == "held" else (with_min, without)
    assert same_disc_scan(held, rescan)
    assert not same_disc_scan(without, with_min.model_copy(update={"min_title_length_seconds": None}))
