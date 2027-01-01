"""Backend-spawned per-device GPU encoder probe.

Each GPU row's usable encoders are verified by a real test encode: the
backend starts one short-lived transcode container per row, in
`python -m arm_transcode.main --probe-device` mode, with only that row's
device passed through. The worker prints one JSON line,
`{"verified": [<codec>...], "errors": {<encoder_id>: <str>}}`, and exits 0;
the runner writes `encoder_kinds = verified`, `probed_at = now` and a short
`probe_error` (None when anything verified) onto the row, then emits
`gpu.probed` on the `transcode.events` topic. A probe that verified a
codec then redrains rips parked because no GPU could run their pinned
encoder (`redrain_parked_applications`).

A failed probe is recorded with the worker's stderr tail, never as a silent
"verified nothing": exit 3 means the test clip could not be generated, exit 2
means the probe environment was rejected, and any other non-zero exit or
output without that JSON line (most often a transcode image that predates
`--probe-device`) tells the operator to rebuild or pull the image. The probe
container mounts the task's folders, so the entrypoint checks them under the
transcoder's identity first; a folder it cannot use is reported in plain terms
(`transcode_access_message`) and leaves the row's encoders as they were. Every
probe writes `probed_at`, so a failed row shows its error instead of looking
unprobed.

Mutual exclusion with the dispatcher's GPU claim: a row's id sits in
`dispatcher.probing_gpu_ids` for the whole probe (the claim skips those
rows), and a row that any live task holds (`gpu_id` set, see
`transcode_queue.live_slots`), or that this process has claimed but not yet
committed (`dispatcher.pending_gpu_claims`), is never probed.

Triggers: the boot pass (`start_boot_pass` -> `probe_unprobed`: removes
probe containers orphaned by a previous process, then probes, one at a time,
every enabled row that was never probed, has no verified encoder or last
reported a folder problem; a row a transcode holds is tried again every
`BUSY_RETRY_S` until the device is free) and
`start_probe` (the re-probe endpoints and enabling a never-probed row).
Neither runs without a docker client.

While a never-probed row waits for its probe (reserved by the boot pass in
`dispatcher.pending_probe_gpu_ids`, or running in `probing_gpu_ids`), the
claim queues work that row could serve instead of falling back to the CPU
or failing (`TranscodeDispatcher.awaiting_probe`).
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm.exc import StaleDataError
from sqlmodel import col, select

from arm_backend.config import Settings, effective_transcode_capable
from arm_backend.live_slots import claims_per_gpu
from arm_backend.session_drain import redrain_parked_applications
from arm_backend.tracked_tasks import TrackedTasks
from arm_backend.transcode_access_message import ACCESS_ERROR_PREFIX, access_failure_message, parse_access_failure
from arm_backend.transcode_container_spec import container_identity_env, gpu_run_kwargs, task_volumes
from arm_backend.transcode_dispatcher import TranscodeDispatcher
from arm_backend.transcode_images import image_for
from arm_backend.transcode_queue import live_slots
from arm_backend.ws import WSHub
from arm_common import Gpu
from arm_common.encoders import (
    ENCODERS,
    PROBE_ENCODE_TIMEOUT_S,
    PROBE_KINDS,
    max_probe_runs,
    ten_bit_engine_encoder,
    ten_bit_probe_key,
)
from arm_common.enums import VideoCodec

logger = logging.getLogger("arm_backend.gpu_probe_runner")

# Overall budget for one probe container: a startup margin (which also covers
# test-clip generation) plus the per-encode timeout for every test encode the
# busiest vendor runs. A probe that times out counts as never having run.
# Choosing the image can pull a missing per-vendor variant first; that pull
# happens before the container starts and is not counted against this timeout.
PROBE_STARTUP_MARGIN_S = 60
PROBE_TIMEOUT_S = PROBE_STARTUP_MARGIN_S + int(max_probe_runs() * PROBE_ENCODE_TIMEOUT_S)
PROBE_COMMAND = ["python", "-m", "arm_transcode.main", "--probe-device"]
# Distinct from the dispatcher's task label so the transcode orphan sweeps
# never mistake a probe container for a task's transcoder.
PROBE_LABEL_KEY = "arm.gpu_probe"
STALE_IMAGE_ERROR = "probe failed (exit {code}); the transcode image may predate --probe-device: rebuild or pull it"
MAX_ERROR_CHARS = 500
# How long shutdown waits for cancelled probes to remove their containers.
SHUTDOWN_GRACE_S = 5.0
# How often the boot pass tries again a row a transcode was holding.
BUSY_RETRY_S = 30.0
_STDERR_TAIL_LINES = 5

# (verified encoders, error, per-encoder errors). Verified is None when the
# probe never got to test the device (no container, a docker error, a timeout,
# or the entrypoint refusing a folder it cannot use): that says nothing about
# its encoders, so the row keeps the ones it had and its per-encoder errors.
# The per-encoder errors are None exactly when verified is None.
ProbeOutcome = tuple[list[str] | None, str | None, dict[str, str] | None]


def _known_probe_encoder_ids() -> frozenset[str]:
    """Catalog GPU encoder ids, plus the `<id>_10bit` key of each one the
    worker also probes at 10-bit."""
    ids: set[str] = set()
    for encoder_id, spec in ENCODERS.items():
        if spec.kind != "gpu":
            continue
        ids.add(encoder_id)
        if ten_bit_engine_encoder(spec) is not None:
            ids.add(ten_bit_probe_key(encoder_id))
    return frozenset(ids)


KNOWN_PROBE_ENCODER_IDS = _known_probe_encoder_ids()


def _needs_boot_probe(gpu: Gpu) -> bool:
    """An enabled row that was never probed, has no verified encoder, or last
    reported a folder problem (so a restart after fixing it clears the warning)."""
    folder_problem = (gpu.probe_error or "").startswith(ACCESS_ERROR_PREFIX)
    return gpu.enabled and (
        gpu.probed_at is None or not any(c in (gpu.encoder_kinds or []) for c in VideoCodec) or folder_problem
    )


def _truncate(text: str) -> str:
    return text[:MAX_ERROR_CHARS]


def is_timeout(exc: BaseException) -> bool:
    """docker-py surfaces a `wait(timeout=...)` expiry as a requests
    ReadTimeout or a ConnectionError wrapping urllib3's read timeout,
    depending on the transport; match on the shape rather than one class."""
    if isinstance(exc, TimeoutError):
        return True
    return "timeout" in type(exc).__name__.lower() or "timed out" in str(exc).lower()


def decode_output(raw: bytes | str) -> str:
    return raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else raw


def _stderr_tail(stderr: bytes | str) -> str:
    lines = [line.strip() for line in decode_output(stderr).splitlines() if line.strip()]
    return " | ".join(lines[-_STDERR_TAIL_LINES:])


def parse_probe_payload(status_code: int, stdout: bytes | str) -> dict[str, Any] | None:
    """The worker's result object, or None when the probe did not succeed.

    Only the LAST non-empty stdout line is parsed (the entrypoint may log
    before the worker runs). Anything other than exit 0 with a JSON object
    carrying a `verified` list is a failed probe.
    """
    lines = [line.strip() for line in decode_output(stdout).splitlines() if line.strip()]
    if status_code != 0 or not lines:
        return None
    try:
        payload = json.loads(lines[-1])
    except ValueError:
        return None
    if not isinstance(payload, dict) or not isinstance(payload.get("verified"), list):
        return None
    return payload


def probe_failure_error(status_code: int, stderr: bytes | str) -> str:
    """The row's `probe_error` for a probe that produced no result."""
    tail = _stderr_tail(stderr)
    if status_code == 3:
        message = "probe could not create its test clip" + (f": {tail}" if tail else "")
    elif status_code == 2:
        message = "probe misconfigured" + (f": {tail}" if tail else "")
    else:
        # An image that predates --probe-device exits 1: it starts as a
        # normal transcode worker and fails its config validation. (The
        # entrypoint's folder check also exits 1; the caller recognises that
        # case first.)
        message = STALE_IMAGE_ERROR.format(code=status_code) + (f"; stderr: {tail}" if tail else "")
    return _truncate(message)


# Docker's wording when the device node it was asked to pass in is missing or
# unusable on the host (`--device` / device requests).
_DEVICE_REFUSED_MARKERS = ("error gathering device information",)


def _device_refused(exc: Exception, gpu: Gpu) -> bool:
    """Did the probe container fail to start because of the GPU's device
    itself (as opposed to the daemon, the transport or the image)?"""
    message = str(exc)
    if any(marker in message for marker in _DEVICE_REFUSED_MARKERS):
        return True
    return gpu.device_path.startswith("/dev/") and gpu.device_path in message


def _reported_errors(payload: dict[str, Any]) -> dict[str, str]:
    """The probe's per-encoder errors; none when the result carries no map of them."""
    errors = payload.get("errors")
    return {enc: str(msg) for enc, msg in errors.items()} if isinstance(errors, dict) else {}


def probe_outcome(payload: dict[str, Any]) -> ProbeOutcome:
    """`(verified codecs, probe_error, per-encoder errors)` from a successful
    probe's result. Codecs outside the catalog vocabulary are dropped and
    noted; per-encoder errors keep only catalog encoder ids, truncated."""
    verified: list[str] = []
    unknown: list[str] = []
    for codec in payload["verified"]:
        if isinstance(codec, str) and codec in PROBE_KINDS:
            if codec not in verified:
                verified.append(codec)
        elif str(codec) not in unknown:
            unknown.append(str(codec))
    errors = _reported_errors(payload)
    encoder_errors = {enc: _truncate(msg) for enc, msg in errors.items() if enc in KNOWN_PROBE_ENCODER_IDS}
    notes: list[str] = []
    if not verified:
        details = "; ".join(f"{enc}: {msg}" for enc, msg in errors.items())
        notes.append("no encoder verified" + (f": {details}" if details else ""))
    if unknown:
        notes.append("ignored unknown codec(s) from the probe: " + ", ".join(unknown))
    return verified, _truncate("; ".join(notes)) if notes else None, encoder_errors


class GpuProbeRunner:
    def __init__(
        self,
        settings: Settings,
        db_factory: async_sessionmaker[AsyncSession],
        dispatcher: TranscodeDispatcher,
        hub: WSHub,
    ) -> None:
        self._settings = settings
        self._db_factory = db_factory
        self._dispatcher = dispatcher
        self._hub = hub
        self._tasks = TrackedTasks()

    def gpu_in_use(self, gpu: Gpu, live_claims: Mapping[str, int]) -> bool:
        """Held by a live task (`live_claims`: `claims_per_gpu` over the live
        slots), or claimed by this process for a spawn whose claim is not yet
        committed (other sessions cannot see it yet)."""
        return live_claims.get(gpu.id, 0) > 0 or self._dispatcher.pending_gpu_claims[gpu.id] > 0

    def capable(self) -> bool:
        """Whether probes can run at all: a transcode-capable deployment with
        a docker client (local socket or ARM_TRANSCODE_DOCKER_HOST)."""
        return effective_transcode_capable(self._settings) and self._dispatcher.docker_client is not None

    # --- triggers ----------------------------------------------------------

    def start_probe(self, gpu_id: str) -> bool:
        """Schedule a background probe of one row. Returns False when that row
        is already being probed or holds an uncommitted claim. The row is
        reserved immediately, so a second request for it is refused even
        before the task starts."""
        probing = self._dispatcher.probing_gpu_ids
        if gpu_id in probing or self._dispatcher.pending_gpu_claims[gpu_id] > 0:
            return False
        probing.add(gpu_id)

        def _release(_task: asyncio.Task[None]) -> None:
            probing.discard(gpu_id)

        self._tasks.spawn(self._probe_reserved(gpu_id), on_done=_release)
        return True

    def start_boot_pass(self) -> asyncio.Task[None]:
        """Run `probe_unprobed` in the background; `shutdown` cancels it.

        When probes can run, `boot_probe_listing` is raised before this
        returns, so a dispatcher tick that runs before the pass has listed
        its rows already treats every never-probed row as awaiting a probe."""
        dispatcher = self._dispatcher
        if self.capable():
            dispatcher.boot_probe_listing = True

        def _done(_task: asyncio.Task[None]) -> None:
            dispatcher.boot_probe_listing = False

        return self._tasks.spawn(self.probe_unprobed(), on_done=_done)

    def pending_tasks(self) -> list[asyncio.Task[None]]:
        return self._tasks.pending()

    async def shutdown(self, grace_s: float = SHUTDOWN_GRACE_S) -> None:
        """Cancel the boot pass and every scheduled probe, then wait briefly
        so each cancelled probe's `finally` removes its container (a probe
        container has no lifetime limit of its own beyond the runner's
        `wait`)."""
        await self._tasks.cancel_all(grace_s)

    async def remove_orphans(self) -> int:
        """Remove probe containers a previous backend process left behind
        (killed mid-probe). Containers of probes running now are kept. Never
        raises; returns how many were removed."""
        docker = self._dispatcher.docker_client
        if docker is None:
            return 0
        try:
            containers = await asyncio.to_thread(
                lambda: docker.containers.list(all=True, filters={"label": PROBE_LABEL_KEY})
            )
        except Exception as exc:  # noqa: BLE001 - cleanup is best-effort
            logger.warning("gpu probe: could not list orphaned probe containers: %s", exc)
            return 0
        removed = 0
        for container in containers:
            labels = getattr(container, "labels", None) or {}
            if labels.get(PROBE_LABEL_KEY) in self._dispatcher.probing_gpu_ids:
                continue
            try:
                await asyncio.to_thread(container.remove, force=True)
                removed += 1
            except Exception as exc:  # noqa: BLE001 - cleanup is best-effort
                logger.warning("gpu probe: could not remove orphaned probe container: %s", exc)
        if removed:
            logger.info("gpu probe: removed %d orphaned probe container(s)", removed)
        return removed

    async def probe_unprobed(self) -> None:
        """Boot pass: list the targets, remove orphaned probe containers, then
        probe, one at a time, every enabled row that was never probed or has
        no verified encoder (a failed or verified-nothing row is retried every
        boot). A row a transcode holds keeps its place and is tried again
        every `BUSY_RETRY_S` until the device is free: a never-probed row is
        no candidate for the claim, so skipping it for good would fail the
        work pinned to it once that transcode ends. A no-op when probes can't
        run. Never raises.

        Every target id goes into `pending_probe_gpu_ids` in the same step
        that ends `boot_probe_listing` (no await in between), and leaves it
        when its own probe ends or the pass ends, however it ends."""
        dispatcher = self._dispatcher
        pending = dispatcher.pending_probe_gpu_ids
        reserved: list[str] = []
        try:
            if not self.capable():
                logger.info("gpu probe: boot pass skipped (no docker client for transcodes)")
                return
            try:
                async with self._db_factory() as db:
                    stmt = select(Gpu).order_by(col(Gpu.vendor), col(Gpu.device_path))
                    rows = (await db.execute(stmt)).scalars().all()
                    gpu_ids = [g.id for g in rows if _needs_boot_probe(g)]
            except Exception as exc:  # noqa: BLE001 - a boot-time background pass must never crash
                logger.exception("gpu probe: boot pass could not list GPUs: %s", exc)
                return
            reserved = gpu_ids
            pending.update(reserved)
            dispatcher.boot_probe_listing = False
            await self.remove_orphans()
            if gpu_ids:
                logger.info("gpu probe: boot pass probing %d unprobed or unverified GPU(s)", len(gpu_ids))
            busy = [gpu_id for gpu_id in gpu_ids if await self._boot_probe(gpu_id)]
            while busy:
                await asyncio.sleep(BUSY_RETRY_S)
                busy = [gpu_id for gpu_id in busy if await self._boot_probe(gpu_id)]
        finally:
            dispatcher.boot_probe_listing = False
            pending.difference_update(reserved)

    async def _boot_probe(self, gpu_id: str) -> bool:
        """Probe one row of the boot pass. Returns whether a transcode held the
        device, so the probe is still owed; any other row leaves
        `pending_probe_gpu_ids`."""
        busy = await self.probe_gpu(gpu_id)
        if not busy:
            self._dispatcher.pending_probe_gpu_ids.discard(gpu_id)
        return busy

    async def probe_gpu(self, gpu_id: str) -> bool:
        """Probe one row now and write the result. Skips a row another probe
        already holds, and one a transcode holds or is claiming: for that one
        it returns True, the probe being still owed. Never raises."""
        probing = self._dispatcher.probing_gpu_ids
        if gpu_id in probing:
            logger.info("gpu probe: %s already being probed; skipping", gpu_id)
            return False
        if self._dispatcher.pending_gpu_claims[gpu_id] > 0:
            logger.info("gpu probe: %s is being claimed by a transcode; skipping", gpu_id)
            return True
        probing.add(gpu_id)
        try:
            return await self._probe_unless_busy(gpu_id)
        finally:
            probing.discard(gpu_id)

    # --- one probe ---------------------------------------------------------

    async def _probe_reserved(self, gpu_id: str) -> None:
        """Probe a row whose id the caller already put in `probing_gpu_ids`."""
        await self._probe_unless_busy(gpu_id)

    async def _probe_unless_busy(self, gpu_id: str) -> bool:
        """The probe behind `_probe_reserved`. Returns True when a transcode
        holds the device, so nothing was probed."""
        try:
            async with self._db_factory() as db:
                gpu = (await db.execute(select(Gpu).where(col(Gpu.id) == gpu_id))).scalar_one_or_none()
                live_claims = claims_per_gpu(await live_slots(db))
            if gpu is None:
                logger.info("gpu probe: %s no longer exists; nothing to probe", gpu_id)
                return False
            if self.gpu_in_use(gpu, live_claims):
                logger.info("gpu probe: %s is in use by a running transcode; not probing", gpu_id)
                return True
            docker = self._dispatcher.docker_client
            if docker is None:
                logger.info("gpu probe: no docker client; not probing %s", gpu_id)
                return False
            verified, error, encoder_errors = await self._run_container(docker, gpu)
            await self._write(gpu_id, verified, error, encoder_errors)
        except Exception as exc:  # noqa: BLE001 - a probe failure must never escape its task
            logger.exception("gpu probe: %s failed unexpectedly: %s", gpu_id, exc)
        return False

    def _run_kwargs(self, gpu: Gpu, image: str) -> dict[str, Any]:
        env = {
            "ARM_GPU_VENDOR": gpu.vendor.value,
            "ARM_GPU_DEVICE": gpu.device_path,
            "ARM_LOG_LEVEL": self._settings.ARM_LOG_LEVEL,
        }
        # Same uid/gid/render-group handling as a real transcode spawn, so the
        # probe runs under exactly the permissions the encode will.
        env.update(container_identity_env(self._settings, gpu.vendor))
        kwargs: dict[str, Any] = {
            "image": image,
            "command": list(PROBE_COMMAND),
            "labels": {PROBE_LABEL_KEY: gpu.id},
            "environment": env,
            "network": None,
            "detach": True,
            # Kept until `logs` is read after `wait`; removed in `finally`.
            "auto_remove": False,
        }
        kwargs.update(gpu_run_kwargs(gpu))
        # The task's own folders, so the entrypoint checks they are usable under
        # the transcoder's identity before the probe runs. The probe itself
        # still encodes a generated clip in its own scratch space, writes
        # nothing into them and has no backend access. Without every host path
        # there are no real folders to check, so the probe runs without mounts.
        if self._dispatcher.host_paths_set():
            kwargs["volumes"] = task_volumes(self._settings)
        return kwargs

    async def _run_container(self, docker: Any, gpu: Gpu) -> ProbeOutcome:
        # variant_available may ping the docker host or pull a variant image,
        # so it runs off the loop too.
        image = await asyncio.to_thread(
            image_for, self._settings, gpu.vendor, exists=self._dispatcher.images.variant_available
        )
        kwargs = self._run_kwargs(gpu, image)
        logger.info("gpu probe: probing %s (%s %s) with %s", gpu.id, gpu.vendor.value, gpu.device_path, image)
        try:
            container = await asyncio.to_thread(lambda: docker.containers.run(**kwargs))
        except Exception as exc:  # noqa: BLE001 - reported on the row
            # `run` creates the container before starting it, so a start
            # failure leaves a Created container behind with no handle to it.
            await self._remove_probe_containers(docker, gpu.id)
            detail = _truncate(f"probe container could not start: {exc}")
            # Docker refusing the device itself says the device is gone or
            # broken: that verifies nothing, unlike a daemon or transport fault.
            if _device_refused(exc, gpu):
                return [], detail, {}
            return None, detail, None
        try:
            try:
                result = await asyncio.to_thread(container.wait, timeout=PROBE_TIMEOUT_S)
            except Exception as exc:  # noqa: BLE001 - reported on the row
                if is_timeout(exc):
                    return None, f"probe timed out after {PROBE_TIMEOUT_S} s; the probe container was removed", None
                return None, _truncate(f"probe failed while waiting for the container: {exc}"), None
            raw_code = result.get("StatusCode")
            status_code = raw_code if isinstance(raw_code, int) else -1
            stdout = await asyncio.to_thread(container.logs, stdout=True, stderr=False)
            payload = parse_probe_payload(status_code, stdout)
            if payload is not None:
                return probe_outcome(payload)
            stderr = await asyncio.to_thread(container.logs, stdout=False, stderr=True)
            return self._no_result_outcome(status_code, stderr)
        finally:
            try:
                await asyncio.to_thread(container.remove, force=True)
            except Exception as exc:  # noqa: BLE001 - best-effort cleanup
                logger.warning("gpu probe: could not remove the probe container for %s: %s", gpu.id, exc)

    def _no_result_outcome(self, status_code: int, stderr: bytes | str) -> ProbeOutcome:
        """A probe that printed no result: a folder the transcoder cannot use
        verifies nothing either way (the row keeps its encoders); anything
        else is a failed probe that verified nothing."""
        failure = parse_access_failure(stderr)
        if failure is not None:
            return None, _truncate(access_failure_message(failure, self._settings)), None
        return [], probe_failure_error(status_code, stderr), {}

    async def _remove_probe_containers(self, docker: Any, gpu_id: str) -> None:
        """Remove every container labelled as this row's probe. Only called
        while this probe holds the row's reservation. Never raises; one
        container failing to go does not stop the rest."""
        try:
            containers = await asyncio.to_thread(
                lambda: docker.containers.list(all=True, filters={"label": f"{PROBE_LABEL_KEY}={gpu_id}"})
            )
        except Exception as exc:  # noqa: BLE001 - best-effort cleanup
            logger.warning("gpu probe: could not list the unstarted probe containers for %s: %s", gpu_id, exc)
            return
        for container in containers:
            try:
                await asyncio.to_thread(container.remove, force=True)
            except Exception as exc:  # noqa: BLE001 - best-effort cleanup
                logger.warning("gpu probe: could not remove the unstarted probe container for %s: %s", gpu_id, exc)

    async def _write(
        self,
        gpu_id: str,
        verified: list[str] | None,
        error: str | None,
        encoder_errors: dict[str, str] | None,
    ) -> None:
        async with self._db_factory() as db:
            gpu = (await db.execute(select(Gpu).where(col(Gpu.id) == gpu_id))).scalar_one_or_none()
            if gpu is None:
                logger.info("gpu probe: %s was deleted while probing; result discarded", gpu_id)
                return
            # A row disabled mid-probe still records what it verified; the
            # eligibility rule already excludes disabled rows. A probe that
            # never ran records only its error: wiping a verified list over
            # a transient docker fault would fail every pinned task queued
            # for the device. Its per-encoder errors are kept for the same reason.
            if verified is not None:
                gpu.encoder_kinds = verified
                gpu.probe_encoder_errors = encoder_errors or {}
            first_result = gpu.probed_at is None
            gpu.probed_at = datetime.now(UTC)
            gpu.probe_error = error
            db.add(gpu)
            try:
                await db.commit()
            except StaleDataError:
                await db.rollback()
                logger.info("gpu probe: %s was deleted while probing; result discarded", gpu_id)
                return
            # After the commit, so a client refetching on the event sees the row.
            await self._hub.emit(
                topic="transcode.events", event_type="gpu.probed", payload={"gpu_id": gpu_id}, session=db
            )
            await db.commit()
            if verified is not None or first_result:
                # A verified codec may be what a parked rip was waiting for, and
                # a row that lost its codecs may free an `any_*` apply held for
                # 10-bit to run on the CPU; the drain re-checks the gate per job.
                # A probe that did not run still ends a never-probed row's wait:
                # the encoders it kept from before count again.
                await redrain_parked_applications(db, self._hub, trigger="gpu probe")
        if verified is None:
            logger.warning("gpu probe: %s did not run (%s); kept its previous encoders", gpu_id, error)
        else:
            logger.info("gpu probe: %s verified %s%s", gpu_id, verified or "nothing", f" ({error})" if error else "")
