"""A world for orchestrator tests: a job and drive over a fake session, the real orchestrator with every provider
call answered from the corpus catalogs, and the scans the corpus holds."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx
from arm_backend.identify.orchestrator import IdentifyOrchestrator
from arm_backend.identify.work.identify import identify_work
from arm_backend.identify.work.provider_calls import ProviderCalls
from arm_backend.metadata.providers.registry import build_online_sources, build_sessions
from arm_backend.seeders import RIP_PRESETS
from arm_common import Config, DiscType, Drive, DriveKind, Job, JobStatus, RipPreset
from arm_common.schemas import ScanResult
from tests._fakes import FakeSession
from tests._services import no_wait_services
from tests.identify_corpus_harness import CASES_DIR, PROVIDERS_DIR, load_case, providers_transport
from tests.identify_corpus_new_path import PLACEHOLDER_KEYS
from tests.test_ripper_router import _config, _drive, _Hub

BR2049_ISO = "movies/Blade_Runner_2049_(2017)_[3D].iso"


class Placement:
    """Records what the orchestrator asks of the placement runner."""

    def __init__(self) -> None:
        self.scheduled: list[tuple[str, str]] = []
        self.calls: list[str] = []

    def schedule(self, job_id: str, *, reason: str) -> None:
        self.scheduled.append((job_id, reason))
        self.calls.append(f"schedule:{reason}")

    def invalidate(self, job_id: str) -> None:
        self.calls.append("invalidate")

    def release(self, job_id: str, rerun: bool = True) -> None:
        self.calls.append("release")


@dataclass
class World:
    db: FakeSession
    job: Job
    drive: Drive
    hub: _Hub
    placement: Placement
    orchestrator: IdentifyOrchestrator

    @property
    def events(self) -> list[str]:
        return [e["event_type"] for e in self.hub.events]

    async def identify(self, scan: ScanResult, **kw: Any) -> Any:
        return await self.orchestrator.identify(self.db, self.job, scan, self.drive, **kw)


def registry(providers_file: str) -> Any:
    http = httpx.AsyncClient(transport=providers_transport(PROVIDERS_DIR / providers_file))
    services = no_wait_services(http)
    return build_online_sources(services, build_sessions(services))


def make_config(**kw: Any) -> Config:
    config = _config(**{"block_on_miss": False, **kw})
    config.provider_settings = {**config.provider_settings, **PLACEHOLDER_KEYS}
    return config


def world(
    providers_file: str = "movie_1917.json",
    *,
    disc_type: DiscType = DiscType.DVD,
    status: JobStatus = JobStatus.CREATED,
    source_path: str | None = None,
    sources: dict[str, Any] | None = None,
    identifier: Any = identify_work,
    **cfg: Any,
) -> World:
    drive = _drive()
    if source_path is not None:
        drive.kind, drive.source_path = DriveKind.VIRTUAL, source_path
    job = Job(id="job_1", drive_id=drive.id, disc_type=disc_type, status=status, tick_one_version=True)
    db = FakeSession()
    db.rows.update(
        config=[make_config(**cfg)],
        drives=[drive],
        jobs=[job],
        tracks=[],
        rip_presets=[RipPreset(**row, is_builtin=True) for row in RIP_PRESETS],
    )
    hub, placement = _Hub(), Placement()
    online = sources if sources is not None else registry(providers_file)
    orchestrator = IdentifyOrchestrator(
        hub, placement, lambda c: ProviderCalls.for_config(c, online), identifier=identifier
    )  # type: ignore[arg-type]
    return World(db, job, drive, hub, placement, orchestrator)


def scan(case: str) -> ScanResult:
    return load_case(CASES_DIR / f"{case}.json").scan
