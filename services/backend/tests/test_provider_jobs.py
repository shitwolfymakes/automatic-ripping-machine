"""Provider background jobs: every spec's scheduled job runs at startup and on its interval until shutdown."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator

import httpx
import pytest

from arm_backend import provider_jobs
from arm_backend.external_http import ServicePolicy
from arm_backend.metadata.providers import registry
from arm_backend.metadata.providers.registry import ProviderSpec, ScheduledJob

HTTP = httpx.AsyncClient()


async def test_a_failed_run_is_logged_and_the_job_runs_again(caplog: pytest.LogCaptureFixture) -> None:
    runs: list[object] = []

    async def _run(http: httpx.AsyncClient) -> None:
        runs.append(http)
        if len(runs) == 1:
            raise RuntimeError("db down")
        raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        await provider_jobs.run_every(ScheduledJob("flaky job", _run, 0.0), HTTP)
    assert runs == [HTTP, HTTP]
    assert "flaky job: scheduled run failed: db down" in caplog.text


@pytest.fixture
def fake_job() -> Iterator[list[object]]:
    """A provider of its own whose only job records the client it runs over, once a minute."""
    runs: list[object] = []

    async def _run(http: httpx.AsyncClient) -> None:
        runs.append(http)

    spec = ProviderSpec(
        id="fakejob",
        label="Fake job",
        service="fakejob",
        http_policy=ServicePolicy(min_interval_s=0.0),
        scheduled=(ScheduledJob("fake refresh", _run, 60.0),),
    )
    registry.register(spec)
    yield runs
    registry.unregister(spec.id)


async def test_startup_runs_every_providers_jobs_and_shutdown_stops_them(fake_job: list[object]) -> None:
    tasks = provider_jobs.start_scheduled_jobs(HTTP)
    assert [t.get_name() for t in tasks] == ["thediscdb refresh", "fake refresh"]
    tasks[0].cancel()  # the real snapshot check is not under test
    for _ in range(3):
        await asyncio.sleep(0)
    assert fake_job == [HTTP]
    await provider_jobs.stop_scheduled_jobs(tasks)
    assert all(t.done() for t in tasks)
