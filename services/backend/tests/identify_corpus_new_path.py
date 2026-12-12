"""The corpus runner for the identify path: `POST /api/ripper/identify` over a fake session, then placement run to
completion, then the job and its tracks read back as a `CorpusOutcome`."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from datetime import datetime
from typing import Any
from unittest.mock import patch

import httpx
from arm_common import DriveKind, Job, RipPreset, Track
from arm_common.enums import TrackRole
from arm_common.schemas import ScanResult, flag_is_set
from arm_common.schemas.identify import IdentifyReport, ReportCandidate
from fastapi.testclient import TestClient

from arm_backend.identify.resolve.claims import claims_of
from arm_backend.identify.resolve.precedence import PLACEMENT_PREFIX
from arm_backend.identify.stored import stored_report
from arm_backend.identify.work.retrieve import clear_cache
from arm_backend.identify.wiring import build_identification
from arm_backend.metadata.providers.registry import build_online_sources, build_sessions
from arm_backend.seeders import RIP_PRESETS
from tests._fakes import FakeSession
from tests._services import no_wait_services
from tests.identify_corpus_harness import CorpusOutcome
from tests.test_ripper_router import _SERVICE_AUTH, _config, _drive, _Hub, _make_app

# Stand-in API keys: every source counts as configured, and no key reaches a request key.
PLACEHOLDER_KEYS: dict[str, dict[str, str]] = {
    "tmdb": {"api_key": "corpus-tmdb"},
    "omdb": {"api_key": "corpus-omdb"},
    "tvdb": {"api_key": "corpus-tvdb"},
}
# The modules whose clock reads the disc (the newest year a disc can name).
_CLOCKED = ("arm_backend.identify.orchestrator", "arm_backend.identify.place.runner")


def _db(source_name: str | None, keys: dict[str, dict[str, str]]) -> FakeSession:
    db = FakeSession()
    drive = _drive()
    if source_name:
        drive.kind = DriveKind.VIRTUAL
        drive.source_path = source_name
    # The review gate keeps the titles as tracks at identify time, so placement has titles to place.
    config = _config(hold_for_review=True)
    config.provider_settings = {**config.provider_settings, **keys}
    db.rows["drives"] = [drive]
    db.rows["config"] = [config]
    db.rows["rip_presets"] = [RipPreset(**row, is_builtin=True) for row in RIP_PRESETS]
    return db


@contextmanager
def _clock_at(now: datetime) -> Iterator[None]:
    """The identify clock fixed at `now`."""

    class _Frozen(datetime):
        @classmethod
        def now(cls, tz: Any = None) -> datetime:  # type: ignore[override]
            return now

    with ExitStack() as stack:
        for module in _CLOCKED:
            stack.enter_context(patch(f"{module}.datetime", _Frozen))
        yield


def _work(job: Job) -> dict[str, Any]:
    return {"title": job.title, "year": job.year, "kind": str(job.media_type)}


def _row(candidate: ReportCandidate) -> dict[str, Any]:
    return {"title": candidate.title, "year": candidate.year, "kind": candidate.kind}


def _held_rows(report: IdentifyReport, held: ReportCandidate) -> list[ReportCandidate]:
    """The rows offered for a held work: a shortlist's rows as the report counts them, else the held candidate."""
    return report.candidates[: report.shortlist] if report.shortlist else [held]


def _decision(job: Job) -> tuple[str, dict[str, Any] | None, list[dict[str, Any]] | None]:
    report = stored_report(job)
    if report is not None and report.held is not None:
        return "hold", None, [_row(c) for c in _held_rows(report, report.held)]
    if report is not None and job.title and not flag_is_set(job.metadata_json, "unidentified"):
        return "apply", _work(job), None
    return "miss", None, None


def _episode_order(tracks: list[Track]) -> list[list[Any]] | None:
    placed = [
        [t.source_ref, t.season, t.episode_number]
        for t in tracks
        if t.role == TrackRole.EPISODE and t.episode_number is not None
    ]
    return sorted(placed, key=lambda row: (row[1] or 0, row[2], row[0])) or None


def _placement_holds(job: Job) -> dict[str, list[str]]:
    """Each placement claim source's hold reasons, as the placer stored them."""
    sources = claims_of(job).sources
    return {
        sid: list(source.extra.get("hold_reasons", []))
        for sid, source in sources.items()
        if sid.startswith(PLACEMENT_PREFIX)
    }


def read_outcome(db: FakeSession, job_id: str) -> CorpusOutcome:
    """The job's identity, season/disc and placed episodes as the corpus compares them."""
    job = next(j for j in db.rows["jobs"] if j.id == job_id)
    tracks = [t for t in db.rows.get("tracks", []) if t.job_id == job_id]
    decision, work, shortlist = _decision(job)
    return CorpusOutcome(
        decision=decision,
        work=work,
        season=job.season,
        disc=job.disc_number,
        episode_order=_episode_order(tracks),
        shortlist=shortlist,
        placement_holds=_placement_holds(job),
    )


def run_new_path(
    scan: ScanResult,
    source_name: str | None,
    now: datetime,
    transport: httpx.AsyncBaseTransport,
    *,
    keys: dict[str, dict[str, str]] = PLACEHOLDER_KEYS,
) -> CorpusOutcome:
    """Identify `scan` the way the ripper's identify call does, every provider call going to `transport`, then
    run every placement it scheduled to completion. Provider answers cached by an earlier run are dropped, so every
    call reaches `transport`."""
    clear_cache()
    db = _db(source_name, keys)
    http = httpx.AsyncClient(transport=transport)
    services = no_wait_services(http)
    sessions = build_sessions(services)
    hub = _Hub()
    app = _make_app(db, hub=hub)
    orchestrator, runner = build_identification(
        lambda: db,  # type: ignore[arg-type,return-value]
        hub,  # type: ignore[arg-type]
        services,
        sessions,
        build_online_sources(services, sessions),
    )
    app.state.identify, app.state.placement = orchestrator, runner
    with _clock_at(now), TestClient(app) as client:
        response = client.post(
            "/api/ripper/identify",
            json={"drive_id": "drv_x", "scan_result": scan.model_dump(mode="json")},
            headers=_SERVICE_AUTH,
        )
        response.raise_for_status()
        client.portal.call(runner.drain)  # type: ignore[union-attr]
    return read_outcome(db, response.json()["id"])
