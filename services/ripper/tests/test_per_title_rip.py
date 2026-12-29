"""The per-title DVD/BD rip: one makemkvcon invocation per selected title, behind the drive-readiness gate."""

import asyncio
import functools
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from arm_common.enums import TrackKind, TrackStatus
from arm_common.schemas import TrackView
from arm_ripper.drive_poll import DriveState
from arm_ripper.drive_ready import Probe, ReadyOutcome
from arm_ripper.rip import optical_rip as optical_rip_module
from arm_ripper.rip.makemkv_process import STOPPED_ERROR
from arm_ripper.rip.makemkv_rip import RipDiscResult
from arm_ripper.rip.options import RipOptions
from arm_ripper.rip.result import RipResult

_JOB = "job_01M4R7157QDCVQ3MX6M2VK0XX0"
_NOT_READY_ERROR = "makemkvcon failed: SCSI NOT READY, LOGICAL UNIT IS IN PROCESS OF BECOMING READY"


def _track(
    idx: int, *, expected: int | None = 10, duration: int = 1800, status: TrackStatus = TrackStatus.QUEUED
) -> TrackView:
    return TrackView(
        id=f"trk_{idx}",
        job_id=_JOB,
        kind=TrackKind.VIDEO_TITLE,
        index=idx,
        source_ref=str(idx),
        status=status,
        output_path=None,
        size_bytes=None,
        duration_seconds=duration,
        expected_size_bytes=expected,
        attempts=0,
        last_error=None,
    )


class _Rig:
    """Fakes rip_disc (scripted per title) and the gate; collects everything the rip reports."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, *, gates: list[ReadyOutcome] | None = None) -> None:
        self.calls: list[dict[str, Any]] = []
        self.events: list[str] = []
        self.done: list[tuple[str, bool, str | None]] = []
        self.started: list[str] = []
        self.progress: list[tuple[str, float]] = []
        self.transfers: list[Any] = []
        # Which title each run's PRGV lines name as saving (from the run's title); None sends no title figure.
        self.saving: Callable[[int], int | None] | None = None
        self.failures: dict[int, list[str]] = {}
        self.stop_after: int | None = None
        self.stop: asyncio.Event | None = None
        self._gates = gates

        async def fake_rip_disc(**kw: Any) -> RipDiscResult:
            return await self._rip_disc(**kw)

        async def fake_gate(_path: str) -> ReadyOutcome:
            self.events.append("gate")
            return self._gates.pop(0) if self._gates else ReadyOutcome.READY

        monkeypatch.setattr(optical_rip_module, "rip_disc", fake_rip_disc)
        monkeypatch.setattr(optical_rip_module, "wait_until_readable", fake_gate)
        monkeypatch.setattr(
            optical_rip_module,
            "rip_title_with_retry",
            functools.partial(
                optical_rip_module.rip_title_with_retry,
                probe=lambda _p: Probe(DriveState.DISC_OK, True),
                wait_ready=self._retry_gate,
            ),
        )

    async def _retry_gate(self, _path: str) -> ReadyOutcome:
        self.events.append("retry-gate")
        return ReadyOutcome.READY

    async def _rip_disc(self, **kw: Any) -> RipDiscResult:
        self.calls.append(kw)
        title = kw["title"]
        self.events.append(f"rip-{title}")
        for fraction in (0.0, 0.5, 1.0):
            if self.saving is not None:
                kw["on_title_progress"](self.saving(title), fraction)
            await kw["on_disc_progress"](fraction)
        if self.failures.get(title):
            return RipDiscResult(overall_error=self.failures[title].pop(0), titles={})
        out: Path = kw["output_dir"]
        out.mkdir(parents=True, exist_ok=True)
        path = out / f"Disc_t{0:02d}.mkv"
        path.write_bytes(b"x" * 4)
        if self.stop_after is not None and len(self.calls) == self.stop_after:
            kw["stop"].set()
        return RipDiscResult(overall_error=None, titles={title: RipResult(ok=True, output_path=path, size_bytes=4)})

    async def rip(
        self,
        tmp_path: Path,
        tracks: list[TrackView],
        skip: set[str] = frozenset(),
        *,
        with_progress: bool = True,
        options: RipOptions = RipOptions(per_title=True),
        title_numbers: dict[str, int] | None = None,
    ) -> None:
        """`title_numbers` defaults to the backend's answer for numeric refs: each ref is its own title number."""

        async def on_start(track: TrackView) -> None:
            self.started.append(track.id)

        async def on_done(track: TrackView, result: RipResult) -> None:
            self.done.append((track.id, result.ok, result.error))

        async def on_progress(track: TrackView, fraction: float, _stats: Any = None, transfer: Any = None, /) -> None:
            self.progress.append((track.id, fraction))
            self.transfers.append(transfer)

        await optical_rip_module.rip_optical(
            device_path="/dev/sr0",
            tracks=tracks,
            output_dir=tmp_path,
            on_track_start=on_start,
            on_track_done=on_done,
            on_track_progress=on_progress if with_progress else None,
            min_length_seconds=60,
            title_numbers={t.source_ref: int(t.source_ref) for t in tracks} if title_numbers is None else title_numbers,
            stop=self.stop,
            skip_track_ids=skip,
            options=options,
        )


async def test_each_selected_title_is_ripped_alone_with_the_minlength_after_its_gate(monkeypatch, tmp_path) -> None:
    rig = _Rig(monkeypatch)
    await rig.rip(tmp_path, [_track(1), _track(3)])

    assert [(c["title"], c["minlength_seconds"], c["eligible_source_indexes"]) for c in rig.calls] == [
        (1, 60, [1]),
        (3, 60, [3]),
    ]
    assert [c["output_dir"] for c in rig.calls] == [tmp_path / "title-01", tmp_path / "title-03"]
    assert rig.events == ["gate", "rip-1", "gate", "rip-3"]
    assert sorted(rig.done) == [("trk_1", True, None), ("trk_3", True, None)]


async def test_each_title_run_passes_the_scans_minimum_not_the_sessions(monkeypatch, tmp_path) -> None:
    """Listed at a 45 s scan minimum and ripped at a 60 s session minimum, each `mkv … <title>` passes
    `--minlength=45`, so MakeMKV numbers the titles as the scan did; the 60 s minimum still picks the titles."""
    rig = _Rig(monkeypatch)
    await rig.rip(tmp_path, [_track(1), _track(3)], options=RipOptions(per_title=True, scan_min_length_seconds=45))
    assert [(c["title"], c["minlength_seconds"]) for c in rig.calls] == [(1, 45), (3, 45)]


async def test_a_title_that_was_not_selected_is_never_read(monkeypatch, tmp_path) -> None:
    # The disc has titles 0..3; only 1 and 3 are selected, so only they arrive.
    rig = _Rig(monkeypatch)
    await rig.rip(tmp_path, [_track(1), _track(3)])
    assert {c["title"] for c in rig.calls} == {1, 3}


async def test_a_settled_title_is_not_read_again(monkeypatch, tmp_path) -> None:
    rig = _Rig(monkeypatch)
    await rig.rip(tmp_path, [_track(0), _track(1), _track(3)], {"trk_0"})
    assert [c["title"] for c in rig.calls] == [1, 3]
    assert "trk_0" not in rig.started


async def test_a_selected_title_below_the_minimum_length_fails_without_being_read(monkeypatch, tmp_path) -> None:
    rig = _Rig(monkeypatch)
    await rig.rip(tmp_path, [_track(1), _track(2, duration=30)])
    assert [c["title"] for c in rig.calls] == [1]
    failed = {tid: err for tid, ok, err in rig.done if not ok}
    assert "below minlength=60s" in (failed["trk_2"] or "")
    assert "trk_2" in rig.started


async def test_a_title_below_the_minimum_is_failed_when_the_drive_drops_before_the_loop_ends(
    monkeypatch, tmp_path
) -> None:
    """A resume rips only the titles still queued, so a ticked title too short to rip must be reported failed
    however the loop ends, not left queued for the next resume to skip."""
    rig = _Rig(monkeypatch)
    rig.stop = asyncio.Event()
    rig.stop_after = 1
    await rig.rip(tmp_path, [_track(1), _track(2), _track(3, duration=30)])

    failed = {tid: err for tid, ok, err in rig.done if not ok}
    assert failed["trk_2"] == STOPPED_ERROR
    assert "below minlength=60s" in (failed["trk_3"] or "")


@pytest.mark.parametrize("gate", [ReadyOutcome.ABSENT, ReadyOutcome.TIMED_OUT])
async def test_a_title_below_the_minimum_is_failed_when_the_drive_gate_gives_up(
    monkeypatch, tmp_path, gate: ReadyOutcome
) -> None:
    rig = _Rig(monkeypatch, gates=[gate])
    await rig.rip(tmp_path, [_track(1), _track(2, duration=30)])

    assert rig.calls == []
    failed = {tid: err for tid, ok, err in rig.done if not ok}
    assert "below minlength=60s" in (failed["trk_2"] or "")


async def test_a_drive_transient_failure_is_retried_once_and_the_title_is_done(monkeypatch, tmp_path) -> None:
    rig = _Rig(monkeypatch)
    rig.failures = {1: [_NOT_READY_ERROR]}
    await rig.rip(tmp_path, [_track(1), _track(3)])

    assert [c["title"] for c in rig.calls] == [1, 1, 3]
    assert rig.events == ["gate", "rip-1", "retry-gate", "rip-1", "gate", "rip-3"]
    assert sorted(rig.done) == [("trk_1", True, None), ("trk_3", True, None)]


async def test_a_title_failing_twice_on_a_not_ready_drive_is_failed_and_the_rest_still_rip(
    monkeypatch, tmp_path
) -> None:
    rig = _Rig(monkeypatch)
    rig.failures = {1: [_NOT_READY_ERROR, _NOT_READY_ERROR]}
    await rig.rip(tmp_path, [_track(1), _track(3)])

    assert [c["title"] for c in rig.calls] == [1, 1, 3]
    assert ("trk_1", False, _NOT_READY_ERROR) in rig.done
    assert ("trk_3", True, None) in rig.done


async def test_a_real_failure_is_reported_without_a_retry(monkeypatch, tmp_path) -> None:
    rig = _Rig(monkeypatch)
    rig.failures = {1: ["makemkvcon failed: Failed to save title 1"]}
    await rig.rip(tmp_path, [_track(1)])
    assert [c["title"] for c in rig.calls] == [1]
    assert rig.done == [("trk_1", False, "makemkvcon failed: Failed to save title 1")]


async def test_a_drive_that_is_gone_before_a_title_leaves_the_rest_stopped_for_a_resume(monkeypatch, tmp_path) -> None:
    rig = _Rig(monkeypatch, gates=[ReadyOutcome.READY, ReadyOutcome.ABSENT])
    await rig.rip(tmp_path, [_track(1), _track(2), _track(3)])

    assert [c["title"] for c in rig.calls] == [1]
    assert sorted(rig.done) == [
        ("trk_1", True, None),
        ("trk_2", False, STOPPED_ERROR),
        ("trk_3", False, STOPPED_ERROR),
    ]
    assert "trk_2" not in rig.started


@pytest.mark.parametrize("gate", [ReadyOutcome.TIMED_OUT, ReadyOutcome.LEFT_DISC])
async def test_a_drive_that_is_not_ready_fails_the_remaining_titles_with_the_reason(
    monkeypatch, tmp_path, gate: ReadyOutcome
) -> None:
    rig = _Rig(monkeypatch, gates=[gate])
    await rig.rip(tmp_path, [_track(1), _track(2)])

    assert rig.calls == []
    reason = f"the drive was not ready to rip this title ({gate.value})"
    assert sorted(rig.done) == [("trk_1", False, reason), ("trk_2", False, reason)]
    assert sorted(rig.started) == ["trk_1", "trk_2"]


async def test_the_titles_not_reached_are_reported_stopped_once_the_drive_drops(monkeypatch, tmp_path) -> None:
    rig = _Rig(monkeypatch)
    rig.stop = asyncio.Event()
    rig.stop_after = 1
    await rig.rip(tmp_path, [_track(1), _track(2), _track(3)])

    assert [c["title"] for c in rig.calls] == [1]
    assert {("trk_2", False, STOPPED_ERROR), ("trk_3", False, STOPPED_ERROR)} <= set(rig.done)


async def test_progress_is_disc_wide_and_never_goes_back_across_three_titles(monkeypatch, tmp_path) -> None:
    rig = _Rig(monkeypatch)
    await rig.rip(tmp_path, [_track(1, expected=10), _track(2, expected=30), _track(3, expected=60)])

    fractions = [f for _tid, f in rig.progress]
    assert fractions == sorted(fractions)
    assert fractions[0] == 0.0
    assert fractions[-1] == pytest.approx(1.0)
    # Title 2 at half: title 1's 10 and half of 30, over 100.
    assert fractions[4] == pytest.approx(0.25)
    assert [tid for tid, _f in rig.progress[3:6]] == ["trk_2"] * 3


async def test_each_title_runs_own_fraction_is_its_tracks_progress_next_to_the_disc_wide_figure(
    monkeypatch, tmp_path
) -> None:
    rig = _Rig(monkeypatch)
    rig.saving = lambda title: title
    await rig.rip(tmp_path, [_track(1, expected=1000), _track(2, expected=3000)])

    # One report per PRGV line, and the disc-wide figure is the one a run without title figures gives.
    assert [tid for tid, _f in rig.progress] == ["trk_1"] * 3 + ["trk_2"] * 3
    assert [f for _tid, f in rig.progress] == pytest.approx([0.0, 0.125, 0.25, 0.25, 0.625, 1.0])
    assert [t["track_fraction"] for t in rig.transfers] == [0.0, 0.5, 1.0, 0.0, 0.5, 1.0]
    assert [t["track_bytes_done"] for t in rig.transfers] == [0, 500, 1000, 0, 1500, 3000]
    assert {t["track_bytes_total"] for t in rig.transfers[:3]} == {1000}
    assert {t["track_bytes_total"] for t in rig.transfers[3:]} == {3000}


async def test_a_title_run_credits_its_track_before_makemkv_names_the_saving_title(monkeypatch, tmp_path) -> None:
    rig = _Rig(monkeypatch)
    rig.saving = lambda _title: None
    await rig.rip(tmp_path, [_track(1, expected=1000)])

    assert [t["track_fraction"] for t in rig.transfers] == [0.0, 0.5, 1.0]


async def test_a_title_run_credits_no_track_figures_to_a_title_it_is_not_for(monkeypatch, tmp_path) -> None:
    rig = _Rig(monkeypatch)
    rig.saving = lambda title: title + 10
    await rig.rip(tmp_path, [_track(1, expected=1000)])

    assert [f for _tid, f in rig.progress] == [0.0, 0.5, 1.0]
    assert rig.transfers == [None, None, None]


async def test_unticked_titles_are_no_work_in_the_disc_wide_progress(monkeypatch, tmp_path) -> None:
    # Titles 2 and 3 were unticked at Start (SKIPPED, so in `skip`): only 0 and 1 are the denominator.
    rig = _Rig(monkeypatch)
    tracks = [
        _track(0, expected=60),
        _track(1, expected=1),
        _track(2, expected=60, status=TrackStatus.SKIPPED),
        _track(3, expected=1, status=TrackStatus.SKIPPED),
    ]
    await rig.rip(tmp_path, tracks, {"trk_2", "trk_3"})

    fractions = [f for _tid, f in rig.progress]
    assert fractions[0] == 0.0
    assert fractions[2] == pytest.approx(60 / 61)  # title 0 finished: 60 of 61
    assert fractions[-1] == pytest.approx(1.0)


async def test_a_title_settled_by_an_earlier_pass_still_counts_as_done_work(monkeypatch, tmp_path) -> None:
    rig = _Rig(monkeypatch)
    tracks = [
        _track(0, expected=60, status=TrackStatus.DONE),
        _track(1, expected=40),
        _track(2, expected=60, status=TrackStatus.SKIPPED),
    ]
    await rig.rip(tmp_path, tracks, {"trk_0", "trk_2"})

    fractions = [f for _tid, f in rig.progress]
    assert fractions[0] == pytest.approx(0.6)
    assert fractions[-1] == pytest.approx(1.0)


async def test_progress_stays_monotonic_when_a_title_is_retried(monkeypatch, tmp_path) -> None:
    rig = _Rig(monkeypatch)
    rig.failures = {1: [_NOT_READY_ERROR]}
    await rig.rip(tmp_path, [_track(1, expected=50), _track(2, expected=50)])
    fractions = [f for _tid, f in rig.progress]
    assert fractions == sorted(fractions)


async def test_a_rip_with_no_progress_listener_still_rips(monkeypatch, tmp_path) -> None:
    rig = _Rig(monkeypatch)
    await rig.rip(tmp_path, [_track(1)], with_progress=False)
    assert rig.done == [("trk_1", True, None)]


async def test_each_title_run_is_told_to_end_on_completion_and_the_next_starts_after_it(monkeypatch, tmp_path) -> None:
    rig = _Rig(monkeypatch)
    await rig.rip(tmp_path, [_track(1), _track(3)], options=RipOptions(per_title=True, end_on_completion=True))

    assert [c["end_on_completion"] for c in rig.calls] == [True, True]
    assert rig.events == ["gate", "rip-1", "gate", "rip-3"]
    assert sorted(rig.done) == [("trk_1", True, None), ("trk_3", True, None)]


async def test_a_full_pass_is_told_to_end_on_completion_too(monkeypatch, tmp_path) -> None:
    rig = _Rig(monkeypatch)
    await rig.rip(tmp_path, [_track(1)], options=RipOptions(end_on_completion=True))

    assert [(c["title"], c["end_on_completion"]) for c in rig.calls] == [(None, True)]


async def test_the_toggle_defaults_off_for_every_pass(monkeypatch, tmp_path) -> None:
    rig = _Rig(monkeypatch)
    await rig.rip(tmp_path, [_track(1)])

    assert [c["end_on_completion"] for c in rig.calls] == [False]


async def test_each_title_run_rips_the_title_number_the_backend_gave_a_structure_keyed_track(
    monkeypatch, tmp_path
) -> None:
    """Tracks keyed by playlist ref are ripped per title as the MakeMKV numbers the backend mapped them to, into
    folders named after those numbers; a ref with no number fails up front and is never read."""
    rig = _Rig(monkeypatch)
    pick = _track(1).model_copy(update={"source_ref": "00334.mpls:1"})
    other = _track(2).model_copy(update={"source_ref": "00334.mpls:2"})
    unlisted = _track(3).model_copy(update={"source_ref": "00102.mpls"})
    await rig.rip(tmp_path, [pick, other, unlisted], title_numbers={"00334.mpls:1": 4, "00334.mpls:2": 7})

    assert [(c["title"], c["output_dir"]) for c in rig.calls] == [
        (4, tmp_path / "title-04"),
        (7, tmp_path / "title-07"),
    ]
    assert rig.done == [
        ("trk_3", False, "MakeMKV has no title number for source_ref '00102.mpls'"),
        ("trk_1", True, None),
        ("trk_2", True, None),
    ]
