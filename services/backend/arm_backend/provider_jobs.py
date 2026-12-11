"""The providers' background jobs: each spec's `scheduled` jobs run from app startup until shutdown."""

import asyncio
import logging

import httpx

from arm_backend.metadata.providers.registry import ScheduledJob, scheduled_jobs

logger = logging.getLogger(__name__)

STOP_TIMEOUT_S = 10.0


async def run_every(job: ScheduledJob, http: httpx.AsyncClient) -> None:
    """Run `job` now and then every `job.interval_s` seconds; a failed run is logged and never ends the loop."""
    while True:
        try:
            await job.run(http)
        except Exception as e:  # noqa: BLE001 — never kill the loop
            logger.warning("%s: scheduled run failed: %s", job.name, e)
        await asyncio.sleep(job.interval_s)


def start_scheduled_jobs(http: httpx.AsyncClient) -> list[asyncio.Task[None]]:
    """Start every registered provider's background jobs over the shared HTTP client."""
    return [asyncio.create_task(run_every(job, http), name=job.name) for job in scheduled_jobs()]


async def stop_scheduled_jobs(tasks: list[asyncio.Task[None]]) -> None:
    """Cancel the jobs and wait briefly for each to finish."""
    for task in tasks:
        task.cancel()
    for task in tasks:
        try:
            await asyncio.wait_for(task, timeout=STOP_TIMEOUT_S)
        except TimeoutError, asyncio.CancelledError:  # cancellation is the expected path
            pass
