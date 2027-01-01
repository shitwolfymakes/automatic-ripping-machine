"""The background placement runner: scheduling (dedupe, rerun-once, holds, the concurrency cap), the snapshot and
locked apply phases, the profile's methods in order, the show-id lookup ahead of the episode matcher, the title-map
wait, the startup sweep, and the claims a placement result is stored as."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Any

import pytest

from arm_common import Config, DiscType, Job, JobStatus, Track, TrackKind, TrackRole
from arm_common.enums import MediaType
from arm_common.schemas import ScanResult, ScanTitle

from arm_backend.identify.decide import IdentifyDecision, IdentifyDecisionKind
from arm_backend.identify.facts.model import DiscFacts
from arm_backend.identify.orchestrator import IdentifySettler
from arm_backend.identify.place import runner as runner_module
from arm_backend.identify.place.disc_map import DiscMapPlacer
from arm_backend.identify.place.episode_runtime import EpisodeRuntimePlacer
from arm_backend.identify.place.feature_classes import FeatureClassesPlacer
from arm_backend.identify.place.model import (
    JobPlacement,
    PlacementContext,
    PlacementResult,
    TrackPlacement,
)
from arm_backend.identify.place.runner import (
    MAX_CONCURRENT_RUNS,
    PlacementRunner,
    default_placers,
    placement_claims,
    with_show_ids,
)
from arm_backend.identify.place.track_listing import TrackListingPlacer
from arm_backend.identify.profiles import IdentifyProfileId
from arm_backend.identify.resolve.claims import claims_of
from arm_backend.identify.resolve.precedence import ID_FILL_SOURCE
from arm_backend.identify.work.model import WorkMatchKind, WorkVerdict
from tests._episode_fakes import FakeProvider, episode_ctx, episode_facts, keyed
from tests._fakes import FakeSession
from tests._logs import LineCapture
from tests.bd_structure_scans import br3d_makemkv_titles, br3d_structure_scan

CFG = Config(id=1)
RUN_AT = datetime(2026, 12, 10, tzinfo=UTC)
DVD_SCAN = ScanResult(disc_type=DiscType.DVD, titles=[ScanTitle(index=i, duration_seconds=1500) for i in range(3)])


def _result(
    method: str,
    *,
    source: str | None = None,
    status: Any = "ok",
    tracks: dict[str, TrackPlacement] | None = None,
) -> PlacementResult:
    return PlacementResult(
        method=method,
        source=source or f"placement:{method}",
        round="scan",
        status=status,
        tracks=tracks or {},
        job=JobPlacement(),
        margin=None,
        hold_reasons=(),
        evidence={},
        alternatives=(),
    )


@dataclass
class _FakePlacer:
    """A placer double that records what it ran on."""

    id: str
    results: tuple[PlacementResult, ...] = ()
    skip: str | None = None
    error: Exception | None = None
    gate: asyncio.Event | None = None
    started: asyncio.Event = field(default_factory=asyncio.Event)
    calls: list[str] = field(default_factory=list)
    seen: list[PlacementContext] = field(default_factory=list)
    round: Any = "scan"

    def applies_to(self, facts: DiscFacts, work: WorkVerdict | None, ctx: PlacementContext) -> str | None:
        return self.skip

    async def run(
        self, facts: DiscFacts, work: WorkVerdict | None, ctx: PlacementContext
    ) -> tuple[PlacementResult, ...]:
        self.calls.append(ctx.job_id)
        self.seen.append(ctx)
        self.started.set()
        if self.gate is not None:
            await self.gate.wait()
        if self.error is not None:
            raise self.error
        return self.results or (_result(self.id),)


class _Settle:
    def __init__(self, error: Exception | None = None) -> None:
        self.calls: list[tuple[str, str, dict[str, Any]]] = []
        self.error = error

    async def __call__(self, session: Any, job: Job, trigger: str) -> IdentifyDecision:
        self.calls.append((job.id, trigger, dict(claims_of(job).sources)))
        if self.error is not None:
            raise self.error
        return IdentifyDecision(IdentifyDecisionKind.APPLY)


def _job(
    job_id: str = "job_1",
    *,
    status: JobStatus = JobStatus.IDENTIFIED,
    media_type: MediaType | None = MediaType.TV,
    scan: ScanResult | None = DVD_SCAN,
    claims: dict[str, Any] | None = None,
) -> Job:
    meta: dict[str, Any] = {"identity": {"external_ids": {"imdb": "tt1"}}}
    if scan is not None:
        meta["scan_result"] = scan.model_dump(mode="json")
    if claims is not None:
        meta["identity_claims"] = claims
    return Job(
        id=job_id,
        drive_id="d",
        disc_type=scan.disc_type if scan is not None else DiscType.DVD,
        status=status,
        title="Show",
        media_type=media_type,
        metadata_json=meta,
    )


def _tracks(job_id: str, n: int = 3) -> list[Track]:
    return [
        Track(
            id=f"{job_id}_t{i}",
            job_id=job_id,
            kind=TrackKind.VIDEO_TITLE,
            index=i,
            source_ref=str(i),
            duration_seconds=1500,
        )
        for i in range(n)
    ]


def _db(*jobs: Job, tracks: list[Track] | None = None) -> FakeSession:
    db = FakeSession()
    db.rows["jobs"] = list(jobs)
    db.rows["tracks"] = tracks if tracks is not None else [t for j in jobs for t in _tracks(j.id)]
    db.rows["config"] = [CFG]
    return db


def _runner(
    db: FakeSession,
    methods: list[_FakePlacer],
    *,
    settle: _Settle | None = None,
    verdict: WorkVerdict | None = None,
    providers: Any = None,
) -> PlacementRunner:
    return PlacementRunner(
        lambda: db,
        settle=settle or _Settle(),
        verdict_loader=lambda job: verdict,
        episode_providers=providers or (lambda cfg: {}),
        placers={m.id: m for m in methods},
    )


def _verdict(profile: IdentifyProfileId | None) -> WorkVerdict:
    return WorkVerdict(WorkMatchKind.NO_MATCH, None, profile, (), None, (), (), False)


# ---------------------------------------------------------------------------
# methods
# ---------------------------------------------------------------------------


async def test_runs_profile_placers_in_order() -> None:
    order: list[str] = []
    disc_map = _FakePlacer("disc_map", results=(_result("disc_map", status="miss"),))
    runtime = _FakePlacer(
        "episode_runtime", results=(_result("episode_runtime", source="placement:episode_runtime:tmdb"),)
    )
    feature = _FakePlacer("feature_classes")
    for m in (disc_map, runtime, feature):
        m.started = _Recorder(order, m.id)  # type: ignore[assignment]
    settle = _Settle()
    db = _db(_job())
    runner = _runner(db, [disc_map, runtime, feature], settle=settle)

    runner.schedule("job_1", reason="identify")
    await runner.drain()

    assert order == ["disc_map", "episode_runtime"]
    assert feature.calls == []
    [(job_id, trigger, sources)] = settle.calls
    assert (job_id, trigger) == ("job_1", "placement")
    assert set(sources) == {"placement:disc_map", "placement:episode_runtime:tmdb"}
    assert sources["placement:disc_map"].status == "miss"
    assert db.committed >= 1


class _Recorder(asyncio.Event):
    """An event that records, in a shared list, the method that set it."""

    def __init__(self, order: list[str], name: str) -> None:
        super().__init__()
        self._order = order
        self._name = name

    def set(self) -> None:
        self._order.append(self._name)
        super().set()


async def test_episode_auto_apply_off_holds_every_episode_result_for_the_operator() -> None:
    disc_map, runtime = _FakePlacer("disc_map"), _FakePlacer("episode_runtime")
    settle = _Settle()
    db = _db(_job())
    db.rows["config"] = [Config(id=1, episode_auto_apply=False)]
    runner = _runner(db, [disc_map, runtime], settle=settle)

    runner.schedule("job_1", reason="identify")
    await runner.drain()

    [(_, _, sources)] = settle.calls
    held = sources["placement:episode_runtime"]
    assert held.suggestion is True and held.extra["hold_reasons"] == ["auto_apply_off"]
    assert sources["placement:disc_map"].suggestion is False


def test_an_already_held_episode_result_is_held_once() -> None:
    off = Config(id=1, episode_auto_apply=False)
    held = replace(_result("episode_runtime"), hold_reasons=("auto_apply_off",))
    assert runner_module.held_for_operator(held, off) is held
    clean = _result("episode_runtime")
    assert runner_module.held_for_operator(clean, CFG) is clean


async def test_movie_profile_runs_disc_map_then_feature_classes() -> None:
    disc_map, feature, runtime = _FakePlacer("disc_map"), _FakePlacer("feature_classes"), _FakePlacer("episode_runtime")
    runner = _runner(_db(_job(media_type=MediaType.MOVIE)), [disc_map, feature, runtime])

    runner.schedule("job_1", reason="identify")
    await runner.drain()

    assert (disc_map.calls, feature.calls, runtime.calls) == (["job_1"], ["job_1"], [])


async def test_profile_falls_back_to_the_verdict_then_the_disc() -> None:
    listing, runtime = _FakePlacer("track_listing"), _FakePlacer("episode_runtime")
    runner = _runner(_db(_job(media_type=None)), [listing, runtime], verdict=_verdict(IdentifyProfileId.MUSIC))

    runner.schedule("job_1", reason="identify")
    await runner.drain()
    assert (listing.calls, runtime.calls) == (["job_1"], [])

    # No media type, no verdict profile: the disc's most likely profile (a DVD of three equal titles is TV-like).
    runner = _runner(_db(_job(media_type=None)), [listing, runtime], verdict=_verdict(None))
    runner.schedule("job_1", reason="identify")
    await runner.drain()
    assert runtime.calls == ["job_1"]


async def test_a_disc_with_no_profile_runs_nothing() -> None:
    data = ScanResult(disc_type=DiscType.DATA, titles=[])
    method = _FakePlacer("disc_map")
    settle = _Settle()
    runner = _runner(_db(_job(media_type=None, scan=data)), [method], settle=settle)

    runner.schedule("job_1", reason="identify")
    await runner.drain()

    assert method.calls == [] and settle.calls == []


async def test_disc_map_present_skips_other_episode_placers() -> None:
    episode = {"0": TrackPlacement(role=TrackRole.EPISODE, season=1, episode=1)}
    disc_map = _FakePlacer("disc_map", results=(_result("disc_map", tracks=episode),))
    runtime = _FakePlacer("episode_runtime")
    settle = _Settle()
    runner = _runner(_db(_job()), [disc_map, runtime], settle=settle)

    runner.schedule("job_1", reason="identify")
    await runner.drain()

    assert runtime.calls == []
    assert set(settle.calls[0][2]) == {"placement:disc_map"}


def _ranked_db(job: Job, episode_sources: list[str]) -> FakeSession:
    db = _db(job)
    db.rows["config"] = [Config(id=1, episode_sources=episode_sources)]
    return db


@pytest.mark.parametrize(
    ("episode_sources", "pin"),
    [
        (["tmdb", "thediscdb"], None),
        (["tmdb"], None),
        (["thediscdb", "tmdb"], "placement:episode_runtime:tmdb"),
    ],
    ids=["a-provider-outranks-the-disc-map", "the-disc-map-is-unchecked", "a-provider-is-pinned"],
)
async def test_the_episode_placers_run_beside_a_disc_map_that_does_not_settle_the_episodes(
    episode_sources: list[str], pin: str | None
) -> None:
    episode = {"0": TrackPlacement(role=TrackRole.EPISODE, season=1, episode=1)}
    disc_map = _FakePlacer("disc_map", results=(_result("disc_map", tracks=episode),))
    runtime = _FakePlacer("episode_runtime")
    claims = {"pin": {"episode": pin}} if pin is not None else None
    db = _ranked_db(_job(claims=claims), episode_sources)
    runner = _runner(db, [disc_map, runtime], providers=lambda cfg: {"tmdb": object()})

    runner.schedule("job_1", reason="identify")
    await runner.drain()

    assert runtime.calls == ["job_1"]


async def test_a_disc_map_ranked_above_every_asked_provider_settles_the_episodes() -> None:
    episode = {"0": TrackPlacement(role=TrackRole.EPISODE, season=1, episode=1)}
    disc_map = _FakePlacer("disc_map", results=(_result("disc_map", tracks=episode),))
    runtime = _FakePlacer("episode_runtime")
    db = _ranked_db(_job(), ["tvdb", "thediscdb", "tmdb"])
    runner = _runner(db, [disc_map, runtime], providers=lambda cfg: {"tmdb": object()})

    runner.schedule("job_1", reason="identify")
    await runner.drain()

    assert runtime.calls == []


def _show_job(pin: str | None) -> Job:
    """A TV job whose show and season the operator named, so a settle applies its placements."""
    job = _job(claims={"pin": {"episode": pin}} if pin is not None else None)
    work = {"title": "Show", "season": 1, "media_type": "tv", "external_ids": {"tmdb": "1"}}
    job.metadata_json.setdefault("identity_claims", {}).setdefault("sources", {})["manual"] = {"job": work}
    return job


def _disc_map_episode(number: int) -> TrackPlacement:
    return TrackPlacement(role=TrackRole.EPISODE, season=1, episode=number, episode_name=f"Map {number}", selected=True)


@pytest.mark.parametrize(
    ("episode_sources", "pin"),
    [(["tmdb", "thediscdb"], None), (["thediscdb", "tmdb"], "placement:episode_runtime:tmdb")],
    ids=["a-provider-outranks-the-disc-map", "a-provider-is-pinned"],
)
async def test_a_settle_keeps_one_answer_per_title_when_a_provider_beats_the_disc_map(
    episode_sources: list[str], pin: str | None
) -> None:
    """The provider places titles 0 and 1 and calls title 2 an extra; the disc map places all three another way.
    Mixed field by field, title 2 would be an extra numbered as an episode the disc map names."""
    matched = {
        "0": TrackPlacement(role=TrackRole.EPISODE, season=1, episode=1, episode_name="One"),
        "1": TrackPlacement(role=TrackRole.EPISODE, season=1, episode=2, episode_name="Two"),
        "2": TrackPlacement(role=TrackRole.EXTRA),
    }
    disc_map = _FakePlacer(
        "disc_map", results=(_result("disc_map", tracks={str(i): _disc_map_episode(i + 2) for i in range(3)}),)
    )
    runtime = _FakePlacer(
        "episode_runtime",
        results=(_result("episode_runtime", source="placement:episode_runtime:tmdb", tracks=matched),),
    )
    db = _ranked_db(_show_job(pin), episode_sources)
    settler = IdentifySettler(None)
    runner = PlacementRunner(
        lambda: db,
        settle=settler.settle,
        verdict_loader=lambda job: None,
        episode_providers=lambda cfg: {"tmdb": object()},
        placers={"disc_map": disc_map, "episode_runtime": runtime},
    )

    runner.schedule("job_1", reason="identify")
    await runner.drain()

    placed = [(t.role, t.season, t.episode_number, t.episode_name) for t in db.rows["tracks"]]
    assert placed == [
        (TrackRole.EPISODE, 1, 1, "One"),
        (TrackRole.EPISODE, 1, 2, "Two"),
        (TrackRole.EXTRA, None, None, None),
    ]


@pytest.mark.parametrize(
    "result",
    [
        _result("disc_map", tracks={"0": TrackPlacement(role=TrackRole.MAIN)}),
        _result("disc_map", status="miss"),
        _result("disc_map", source="placement:disc_map", status="error"),
    ],
)
async def test_disc_map_without_episodes_lets_episode_runtime_run(result: PlacementResult) -> None:
    disc_map, runtime = _FakePlacer("disc_map", results=(result,)), _FakePlacer("episode_runtime")
    runner = _runner(_db(_job()), [disc_map, runtime])

    runner.schedule("job_1", reason="identify")
    await runner.drain()

    assert runtime.calls == ["job_1"]


async def test_a_skipped_placer_does_not_run_and_writes_nothing() -> None:
    disc_map = _FakePlacer("disc_map", skip="no fingerprint")
    runtime = _FakePlacer(
        "episode_runtime", results=(_result("episode_runtime", source="placement:episode_runtime:tmdb"),)
    )
    settle = _Settle()
    runner = _runner(_db(_job()), [disc_map, runtime], settle=settle)

    runner.schedule("job_1", reason="identify")
    await runner.drain()

    assert disc_map.calls == []
    assert set(settle.calls[0][2]) == {"placement:episode_runtime:tmdb"}


async def test_a_failing_placer_does_not_stop_the_next(caplog: pytest.LogCaptureFixture) -> None:
    disc_map = _FakePlacer("disc_map", error=RuntimeError("boom"))
    runtime = _FakePlacer(
        "episode_runtime", results=(_result("episode_runtime", source="placement:episode_runtime:tmdb"),)
    )
    settle = _Settle()
    runner = _runner(_db(_job()), [disc_map, runtime], settle=settle)

    with caplog.at_level(logging.ERROR):
        runner.schedule("job_1", reason="identify")
        await runner.drain()

    assert runtime.calls == ["job_1"]
    assert set(settle.calls[0][2]) == {"placement:episode_runtime:tmdb"}
    assert "placer disc_map failed" in caplog.text


async def test_no_results_writes_and_settles_nothing() -> None:
    method = _FakePlacer("disc_map", skip="disabled")
    settle = _Settle()
    db = _db(_job())
    runner = _runner(db, [method], settle=settle)

    runner.schedule("job_1", reason="identify")
    await runner.drain()

    assert settle.calls == [] and db.committed == 0


async def test_context_comes_from_the_job_snapshot() -> None:
    method = _FakePlacer("episode_runtime")
    provider = object()
    runner = _runner(_db(_job()), [method], providers=lambda cfg: {"episodes_tmdb": provider})

    runner.schedule("job_1", reason="identify")
    await runner.drain()

    [ctx] = method.seen
    assert [v.ref for v in ctx.tracks] == ["0", "1", "2"]
    assert dict(ctx.episode_providers) == {"episodes_tmdb": provider}
    assert ctx.cfg is CFG


# ---------------------------------------------------------------------------
# show-id lookup
# ---------------------------------------------------------------------------


class _Lister(FakeProvider):
    """An episode provider double whose show-id lookup answers `found`, or raises `failure`."""

    def __init__(self, provider_id: str, found: str | None = None, failure: Exception | None = None) -> None:
        super().__init__(provider_id)
        self.found = found
        self.failure = failure
        self.asked: list[dict[str, str]] = []

    async def resolve_show_id(self, ids: Any) -> str | None:
        self.asked.append(dict(ids))
        if self.failure is not None:
            raise self.failure
        return self.found


IMDB_ONLY = {"imdb": "tt1"}


async def _looked_up(
    cfg: Config, listers: list[_Lister], placers: list[_FakePlacer] | None = None
) -> tuple[PlacementContext, PlacementContext]:
    """The context before and after the lookup, for a job that holds an IMDb id only."""
    ctx = episode_ctx(providers=listers, cfg=cfg, show_ids=IMDB_ONLY)  # type: ignore[arg-type]
    chosen = placers if placers is not None else [_FakePlacer("episode_runtime")]
    return ctx, await with_show_ids(_job(), chosen, episode_facts(), None, ctx)


async def test_each_asked_provider_is_asked_for_the_show_id_the_job_lacks() -> None:
    """In the matcher's order, each seeing the ids found before it."""
    tmdb, tvmaze = _Lister("tmdb", "100"), _Lister("tvmaze", "200")

    _, ctx = await _looked_up(keyed(episode_sources=["tvmaze", "tmdb"]), [tmdb, tvmaze])

    assert ctx.show_ids == {"imdb": "tt1", "tvmaze": "200", "tmdb": "100", "tmdb_kind": "tv"}
    assert tvmaze.asked == [IMDB_ONLY]
    assert tmdb.asked == [{"imdb": "tt1", "tvmaze": "200"}]


async def test_a_provider_the_operator_unchecked_is_not_asked_for_a_show_id() -> None:
    tmdb, tvmaze = _Lister("tmdb", "100"), _Lister("tvmaze", "200")

    _, ctx = await _looked_up(keyed(episode_sources=["tmdb"]), [tmdb, tvmaze])

    assert tvmaze.asked == []
    assert ctx.show_ids == {"imdb": "tt1", "tmdb": "100", "tmdb_kind": "tv"}


async def test_a_provider_with_no_key_is_not_asked_for_a_show_id() -> None:
    tmdb, tvmaze = _Lister("tmdb", "100"), _Lister("tvmaze", "200")

    _, ctx = await _looked_up(CFG, [tmdb, tvmaze])

    assert tmdb.asked == []
    assert ctx.show_ids == {"imdb": "tt1", "tvmaze": "200"}


@pytest.mark.parametrize(
    "placers",
    [
        pytest.param([_FakePlacer("feature_classes")], id="no episode placer"),
        pytest.param([_FakePlacer("episode_runtime", skip="not a tv disc")], id="the episode placer does not apply"),
    ],
)
async def test_no_show_id_is_looked_up_when_no_episode_placer_is_to_run(placers: list[_FakePlacer]) -> None:
    tvmaze = _Lister("tvmaze", "200")

    before, after = await _looked_up(CFG, [tvmaze], placers)

    assert after is before
    assert tvmaze.asked == []


async def test_a_failed_show_id_lookup_leaves_the_known_ids(caplog: pytest.LogCaptureFixture) -> None:
    tvmaze = _Lister("tvmaze", failure=RuntimeError("boom"))

    with caplog.at_level(logging.ERROR, logger=runner_module.__name__):
        before, after = await _looked_up(CFG, [tvmaze])

    assert after is before
    assert "show id lookup failed job_id=job_1" in caplog.text


async def test_the_run_matches_with_the_looked_up_show_id_and_claims_it() -> None:
    method = _FakePlacer("episode_runtime")
    tvmaze = _Lister("tvmaze", "200")
    db, settle = _db(_job()), _Settle()
    runner = _runner(db, [method], settle=settle, providers=lambda cfg: {"tvmaze": tvmaze})

    runner.schedule("job_1", reason="identify")
    await runner.drain()

    found = {"imdb": "tt1", "tvmaze": "200"}
    [ctx] = method.seen
    assert ctx.show_ids == found
    [(_, _, settled)] = settle.calls
    assert settled[ID_FILL_SOURCE].job.external_ids == found


async def test_a_lookup_that_finds_no_show_id_claims_nothing() -> None:
    tvmaze = _Lister("tvmaze")
    db, settle = _db(_job()), _Settle()
    runner = _runner(db, [_FakePlacer("episode_runtime")], settle=settle, providers=lambda cfg: {"tvmaze": tvmaze})

    runner.schedule("job_1", reason="identify")
    await runner.drain()

    [(_, _, settled)] = settle.calls
    assert tvmaze.asked == [IMDB_ONLY]
    assert set(settled) == {"placement:episode_runtime"}


# ---------------------------------------------------------------------------
# title-map wait
# ---------------------------------------------------------------------------


async def test_not_scheduled_while_waiting_for_title_map(caplog: pytest.LogCaptureFixture) -> None:
    scan = br3d_structure_scan()
    job = _job(scan=scan)
    method = _FakePlacer("disc_map")
    settle = _Settle()
    runner = _runner(_db(job, tracks=[]), [method], settle=settle)

    with caplog.at_level(logging.DEBUG, logger="arm_backend.identify.place.runner"):
        runner.schedule(job.id, reason="identify")
        await runner.drain()

    assert method.calls == [] and settle.calls == []
    assert "waiting for the title map" in caplog.text

    # The title map lands: the next run places.
    landed = scan.model_copy(update={"titles": br3d_makemkv_titles()})
    job.metadata_json = {**(job.metadata_json or {}), "scan_result": landed.model_dump(mode="json")}
    runner.schedule(job.id, reason="title_map")
    await runner.drain()
    assert method.calls == [job.id]


# ---------------------------------------------------------------------------
# scheduling
# ---------------------------------------------------------------------------


async def test_schedule_dedupes_a_pending_job() -> None:
    method = _FakePlacer("disc_map")
    runner = _runner(_db(_job()), [method])

    runner.schedule("job_1", reason="a")
    runner.schedule("job_1", reason="b")

    assert len(runner._pending) == 1 and "job_1" not in runner._rerun
    await runner.drain()
    assert method.calls == ["job_1"]


async def test_reschedule_while_in_flight_reruns_once() -> None:
    gate = asyncio.Event()
    method = _FakePlacer("disc_map", gate=gate)
    runner = _runner(_db(_job()), [method])

    runner.schedule("job_1", reason="a")
    await asyncio.wait_for(method.started.wait(), timeout=1)
    runner.schedule("job_1", reason="b")
    runner.schedule("job_1", reason="c")
    assert "job_1" in runner._rerun

    gate.set()
    await runner.drain()
    assert method.calls == ["job_1", "job_1"]


async def test_stale_snapshot_discarded() -> None:
    """A schedule that arrives while a run is computing means the job changed: that run writes, settles and
    commits nothing, and the rerun applies results from the current state."""
    gate = asyncio.Event()
    method = _FakePlacer("disc_map", gate=gate)
    settle = _Settle()
    db = _db(_job())
    runner = _runner(db, [method], settle=settle)

    runner.schedule("job_1", reason="identify")
    await asyncio.wait_for(method.started.wait(), timeout=1)
    runner.schedule("job_1", reason="operator edit")
    gate.set()
    await runner.drain()

    assert method.calls == ["job_1", "job_1"]
    assert len(settle.calls) == 1


async def test_vanished_job_is_a_silent_noop() -> None:
    method = _FakePlacer("disc_map")
    runner = _runner(_db(), [method])

    runner.schedule("gone", reason="identify")
    await runner.drain()

    assert method.calls == []


async def test_job_deleted_between_phases_writes_nothing() -> None:
    gate = asyncio.Event()
    method = _FakePlacer("disc_map", gate=gate)
    settle = _Settle()
    db = _db(_job())
    runner = _runner(db, [method], settle=settle)

    runner.schedule("job_1", reason="identify")
    await asyncio.wait_for(method.started.wait(), timeout=1)
    db.rows["jobs"] = []
    gate.set()
    await runner.drain()

    assert settle.calls == []


async def test_job_without_a_scan_runs_nothing() -> None:
    method = _FakePlacer("disc_map")
    runner = _runner(_db(_job(scan=None)), [method])

    runner.schedule("job_1", reason="identify")
    await runner.drain()

    assert method.calls == []


async def test_concurrency_cap() -> None:
    gate = asyncio.Event()
    running = 0
    peak = 0

    class _Counting(_FakePlacer):
        async def run(self, facts: DiscFacts, work: WorkVerdict | None, ctx: PlacementContext) -> Any:
            nonlocal running, peak
            running += 1
            peak = max(peak, running)
            await gate.wait()
            running -= 1
            return (_result(self.id),)

    jobs = [_job(f"job_{i}") for i in range(4)]
    runner = _runner(_db(*jobs), [_Counting("disc_map")])

    for job in jobs:
        runner.schedule(job.id, reason="sweep")
    for _ in range(10):
        await asyncio.sleep(0)
    assert running == MAX_CONCURRENT_RUNS == 2

    gate.set()
    await runner.drain()
    assert peak == 2


async def test_settle_failure_is_logged_and_swallowed(job_log: LineCapture) -> None:
    runner = _runner(_db(_job()), [_FakePlacer("disc_map")], settle=_Settle(error=RuntimeError("db down")))

    runner.schedule("job_1", reason="identify")
    await runner.drain()

    [failure] = job_log.lines(level="error")
    assert failure["job_id"] == "job_1"
    assert "placement: background run failed" in failure["msg"]


async def test_shutdown_cancels_in_flight_and_disables_schedule() -> None:
    gate = asyncio.Event()
    method = _FakePlacer("disc_map", gate=gate)
    runner = _runner(_db(_job()), [method])

    runner.schedule("job_1", reason="identify")
    await asyncio.wait_for(method.started.wait(), timeout=1)
    await runner.shutdown()

    assert runner._pending == {}
    runner.schedule("job_1", reason="again")
    runner.invalidate("job_1")
    assert runner._pending == {} and runner._held == {}


async def test_shutdown_with_nothing_pending_is_a_noop() -> None:
    runner = _runner(_db(), [])
    await runner.shutdown()
    assert runner._pending == {}


# ---------------------------------------------------------------------------
# invalidate / release
# ---------------------------------------------------------------------------


async def test_invalidate_holds_the_job_until_release() -> None:
    gate = asyncio.Event()
    method = _FakePlacer("disc_map", gate=gate)
    settle = _Settle()
    runner = _runner(_db(_job()), [method], settle=settle)

    runner.schedule("job_1", reason="identify")
    await asyncio.wait_for(method.started.wait(), timeout=1)
    runner.invalidate("job_1")
    runner.schedule("job_1", reason="while held")  # waits for the release
    gate.set()
    await runner.drain()

    # The invalidated run applied nothing and no rerun started while held.
    assert settle.calls == [] and method.calls == ["job_1"]

    runner.release("job_1")
    await runner.drain()
    assert method.calls == ["job_1", "job_1"] and len(settle.calls) == 1


async def test_invalidate_with_nothing_pending_only_holds() -> None:
    runner = _runner(_db(_job()), [_FakePlacer("disc_map")])

    runner.invalidate("job_1")
    assert runner._held == {"job_1": 1} and runner._rerun == set()

    runner.release("job_1")
    assert runner._held == {} and runner._pending == {}


async def test_overlapping_holds_wait_for_the_last_release() -> None:
    method = _FakePlacer("disc_map")
    runner = _runner(_db(_job()), [method])

    runner.invalidate("job_1")
    runner.invalidate("job_1")
    runner.schedule("job_1", reason="edit")
    runner.release("job_1")
    await runner.drain()
    assert method.calls == []

    runner.release("job_1")
    await runner.drain()
    assert method.calls == ["job_1"]


async def test_release_without_rerun_drops_the_in_flight_outcome() -> None:
    gate = asyncio.Event()
    method = _FakePlacer("disc_map", gate=gate)
    settle = _Settle()
    runner = _runner(_db(_job()), [method], settle=settle)

    runner.schedule("job_1", reason="identify")
    await asyncio.wait_for(method.started.wait(), timeout=1)
    runner.invalidate("job_1")
    runner.release("job_1", rerun=False)
    gate.set()
    await runner.drain()

    assert settle.calls == [] and method.calls == ["job_1"]


# ---------------------------------------------------------------------------
# startup sweep
# ---------------------------------------------------------------------------


async def test_startup_sweep() -> None:
    due = [
        _job("identified"),
        _job("review", status=JobStatus.AWAITING_REVIEW),
        _job("user_id", status=JobStatus.AWAITING_USER_ID),
        _job("ripping", status=JobStatus.RIPPING),
        _job("movie", media_type=MediaType.MOVIE),
    ]
    not_due = [
        _job("placed", claims={"sources": {"placement:disc_map": {}}}),
        _job("cleared", claims={"episodes_cleared": True}),
        _job("ripped", status=JobStatus.RIPPED),
        _job("no_scan", scan=None),
        _job("waiting", scan=br3d_structure_scan()),
    ]
    runner = _runner(_db(*due, *not_due), [_FakePlacer("disc_map")])

    count = await runner.sweep_startup()

    assert count == len(due)
    assert set(runner._pending) == {j.id for j in due}
    await runner.drain()


async def test_startup_sweep_with_nothing_due() -> None:
    runner = _runner(_db(), [])
    assert await runner.sweep_startup() == 0


# ---------------------------------------------------------------------------
# providers
# ---------------------------------------------------------------------------


async def test_providers_are_cached_until_the_api_keys_change() -> None:
    built: list[Config] = []

    def factory(cfg: Config) -> dict[str, Any]:
        built.append(cfg)
        return {}

    db = _db(_job())
    runner = _runner(db, [_FakePlacer("disc_map")], providers=factory)
    for reason in ("a", "b"):
        runner.schedule("job_1", reason=reason)
        await runner.drain()
    assert len(built) == 1

    db.rows["config"] = [Config(id=1, provider_settings={"tmdb": {"api_key": "new"}})]
    runner.schedule("job_1", reason="c")
    await runner.drain()
    assert len(built) == 2


def test_default_placers_cover_every_profile_placement() -> None:
    placers = default_placers()

    assert set(placers) == {"disc_map", "episode_runtime", "feature_classes", "track_listing"}
    assert isinstance(placers["disc_map"], DiscMapPlacer)
    assert isinstance(placers["episode_runtime"], EpisodeRuntimePlacer)
    assert isinstance(placers["feature_classes"], FeatureClassesPlacer)
    assert isinstance(placers["track_listing"], TrackListingPlacer)


def test_runner_uses_default_placers_when_none_given() -> None:
    runner = PlacementRunner(
        lambda: FakeSession(),
        settle=_Settle(),
        verdict_loader=lambda job: None,
        episode_providers=lambda cfg: {},
    )
    assert set(runner._placers) == set(default_placers())


# ---------------------------------------------------------------------------
# placement_claims
# ---------------------------------------------------------------------------


def test_placement_claims_maps_tracks_job_and_hold() -> None:
    result = PlacementResult(
        method="episode_runtime",
        source="placement:episode_runtime:tmdb",
        round="scan",
        status="ok",
        tracks={
            "1": TrackPlacement(
                role=TrackRole.EPISODE, season=2, episode=3, episode_end=4, episode_name="Pilot", confidence=0.9
            ),
            "2": TrackPlacement(role=TrackRole.EXTRA),
        },  # fmt: skip
        job=JobPlacement(season=2),
        margin=12.5,
        hold_reasons=("near_tie", "thin_win"),
        evidence={"show_id": "100", "season": None, "disc_number": 1, "tolerance": 90, "coverage": 0.75},
        alternatives=({"season": 3, "coverage": 0.5, "matches": 2},),
        inputs={"show_id": "100", "season": None, "disc_number": 1, "tolerance": 90},
    )

    claims = placement_claims(result, run_at=RUN_AT)

    assert claims.run_at == RUN_AT
    assert (claims.status, claims.round, claims.margin, claims.suggestion) == ("ok", "scan", 12.5, True)
    assert claims.tracks["1"].model_dump(exclude_unset=True) == {
        "role": TrackRole.EPISODE,
        "season": 2,
        "episode": 3,
        "episode_end": 4,
        "episode_name": "Pilot",
        "confidence": 0.9,
    }
    assert claims.tracks["2"].model_dump(exclude_unset=True) == {"role": TrackRole.EXTRA}
    assert claims.job.model_dump(exclude_unset=True) == {"season": 2}
    assert claims.inputs == {"show_id": "100", "season": None, "disc_number": 1, "tolerance": 90}
    assert claims.extra == {"coverage": 0.75, "hold_reasons": ["near_tie", "thin_win"]}
    assert claims.alternatives == [{"season": 3, "coverage": 0.5, "matches": 2}]
    assert claims.detail is None


def test_placement_claims_keeps_role_less_music_tracks_and_disc_number() -> None:
    result = PlacementResult(
        method="track_listing",
        source="placement:track_listing",
        round="scan",
        status="ok",
        tracks={"1": TrackPlacement(title="Song", selected=True)},
        job=JobPlacement(disc_number=2),
        margin=None,
        hold_reasons=(),
        evidence={"tracks": 1},
        alternatives=(),
    )

    claims = placement_claims(result, run_at=RUN_AT)

    assert claims.tracks["1"].model_dump(exclude_unset=True) == {"title": "Song", "selected": True}
    assert claims.job.model_dump(exclude_unset=True) == {"disc_number": 2}
    assert claims.suggestion is False
    assert claims.extra == {"tracks": 1, "hold_reasons": []}


def test_placement_claims_carries_a_miss_detail() -> None:
    result = PlacementResult(
        method="episode_runtime",
        source="placement:episode_runtime:tvdb",
        round="scan",
        status="miss",
        tracks={},
        job=JobPlacement(),
        margin=None,
        hold_reasons=(),
        evidence={"detail": "show not found", "tolerance": 90},
        alternatives=(),
        inputs={"show_id": "9", "tolerance": 90},
    )

    claims = placement_claims(result, run_at=RUN_AT)

    assert (claims.status, claims.detail) == ("miss", "show not found")
    assert claims.inputs == {"show_id": "9", "tolerance": 90}
    assert claims.extra == {"hold_reasons": []}
    assert claims.tracks == {} and claims.job.model_dump(exclude_unset=True) == {}


def test_module_exposes_the_settle_trigger() -> None:
    assert runner_module.SETTLE_TRIGGER == "placement"


async def test_release_without_rerun_and_nothing_pending_just_ends_the_hold() -> None:
    runner = _runner(_db(_job()), [_FakePlacer("disc_map")])

    runner.invalidate("job_1")
    runner.schedule("job_1", reason="edit")
    runner.release("job_1", rerun=False)

    assert runner._held == {} and runner._rerun == set() and runner._discarded == set()
    assert runner._pending == {}


REQUEST = {"show_id": "100", "season": None, "disc_number": None, "tolerance": 90}


def _episodes_ok() -> PlacementResult:
    return PlacementResult(
        method="episode_runtime",
        source="placement:episode_runtime:tmdb",
        round="scan",
        status="ok",
        tracks={"0": TrackPlacement(role=TrackRole.EPISODE, season=1, episode=1)},
        job=JobPlacement(season=1),
        margin=None,
        hold_reasons=(),
        evidence={"coverage": 1.0},
        alternatives=(),
        inputs=REQUEST,
    )


def _episodes_error(**request: Any) -> PlacementResult:
    return PlacementResult(
        method="episode_runtime",
        source="placement:episode_runtime:tmdb",
        round="scan",
        status="error",
        tracks={},
        job=JobPlacement(),
        margin=None,
        hold_reasons=(),
        evidence={"detail": "LookupError: 503"},
        alternatives=(),
        inputs={**REQUEST, **request},
    )


async def test_an_error_after_ok_keeps_the_episodes_and_records_the_error() -> None:
    method = _FakePlacer("episode_runtime", results=(_episodes_ok(),))
    job = _job()
    runner = _runner(_db(job), [method])
    runner.schedule("job_1", reason="identify")
    await runner.drain()

    method.results = (_episodes_error(),)
    runner.schedule("job_1", reason="rerun")
    await runner.drain()

    stored = claims_of(job).sources["placement:episode_runtime:tmdb"]
    assert stored.status == "ok"
    assert stored.tracks["0"].episode == 1
    assert stored.extra["last_error"]["detail"] == "LookupError: 503"
    assert stored.extra["last_error"]["at"] is not None


async def test_a_profile_placer_that_is_not_registered_is_logged(caplog: pytest.LogCaptureFixture) -> None:
    runtime = _FakePlacer("episode_runtime")
    runner = _runner(_db(_job()), [runtime])

    with caplog.at_level(logging.WARNING):
        runner.schedule("job_1", reason="identify")
        await runner.drain()

    assert runtime.calls == ["job_1"]
    assert "unregistered placers ['disc_map']" in caplog.text


@pytest.mark.parametrize("change", [{"season": 2}, {"show_id": "200"}])
async def test_an_error_for_another_request_replaces_the_episodes(change: dict[str, Any]) -> None:
    method = _FakePlacer("episode_runtime", results=(_episodes_ok(),))
    job = _job()
    runner = _runner(_db(job), [method])
    runner.schedule("job_1", reason="identify")
    await runner.drain()

    method.results = (_episodes_error(**change),)
    runner.schedule("job_1", reason="season changed")
    await runner.drain()

    stored = claims_of(job).sources["placement:episode_runtime:tmdb"]
    assert stored.status == "error" and stored.tracks == {}
    assert stored.detail == "LookupError: 503"
