"""What a transcode-family container is run with (its environment, mounts and GPU run options).

Shared by task spawns and GPU probes. Also how a task's container is named and
found again (its label) once it runs.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from arm_backend.config import Settings, effective_staging_host_path
from arm_backend.stack_identity import stack_identity_env
from arm_common import Gpu, TranscodeTask
from arm_common.encoders import EncoderSpec
from arm_common.enums import GpuVendor

logger = logging.getLogger(__name__)

# Every task container carries its task id under this label.
DOCKER_LABEL_KEY = "arm.task_id"


def task_container_name(task_id: str) -> str:
    """The container name (and hostname) of `task_id`'s transcoder: the last 12
    chars of the ULID, short enough for `docker ps` and unique per task."""
    return f"arm-transcode-{task_id[-12:]}"


def running_task_containers(docker: Any, task_id: str) -> list[Any]:
    """The running containers labelled with `task_id`. Blocking; raises what docker raises."""
    return list(docker.containers.list(filters={"label": f"{DOCKER_LABEL_KEY}={task_id}"}))


def stop_task_containers(docker: Any, task_id: str) -> list[str]:
    """Stop every running container labelled with `task_id` and return their ids.
    A stopped one stays behind until the dispatcher's reaper removes it.
    Blocking; raises what docker raises."""
    stopped: list[str] = []
    for container in running_task_containers(docker, task_id):
        container.stop(timeout=5)
        stopped.append(container.id)
    return stopped


def container_identity_env(settings: Settings, gpu_vendor: GpuVendor | None) -> dict[str, str]:
    env: dict[str, str] = {}
    # The transcoder uses the same raw/media dirs as every other
    # service, so it drops to the stack's PUID/PGID. ARM_TRANSCODE_PUID/PGID
    # override that, e.g. for a remote media export owned by a NAS user.
    # Nothing set at all leaves the entrypoint's default in place.
    env.update(
        stack_identity_env(
            settings,
            overrides={"PUID": settings.ARM_TRANSCODE_PUID, "PGID": settings.ARM_TRANSCODE_PGID},
        )
    )
    # VAAPI/QSV: the entrypoint self-derives the render gid from the
    # mounted node; an explicit ARM_RENDER_GID is a forced OVERRIDE
    # (passed through as RENDER_GID, which wins in the entrypoint).
    if gpu_vendor in (GpuVendor.VAAPI, GpuVendor.QSV) and settings.ARM_RENDER_GID:
        env["RENDER_GID"] = settings.ARM_RENDER_GID
    return env


def gpu_run_kwargs(gpu: Gpu) -> dict[str, Any]:
    """Vendor-specific docker-py kwargs.

    VAAPI/QSV: pass the `/dev/dri/renderD*` node via `devices=`.
    NVENC: ask for the NVIDIA runtime + a single GPU via `device_requests`.
    """
    kwargs: dict[str, Any] = {}
    if gpu.vendor in (GpuVendor.VAAPI, GpuVendor.QSV):
        # Grant cgroup access to the render node. File-level access (the node
        # is root:render 0660) is handled by the container entrypoint adding
        # `arm` to RENDER_GID — see TranscodeDispatcher._spawn_container; a
        # docker group_add here wouldn't survive the entrypoint's gosu group
        # reset.
        kwargs["devices"] = [f"{gpu.device_path}:{gpu.device_path}:rwm"]
        return kwargs
    if gpu.vendor == GpuVendor.NVENC:
        # device_path is "nvidia://N"; pass the index as a string ID so
        # `--gpus device=N` semantics select that single GPU.
        #
        # `count` and `device_ids` are mutually exclusive on the docker
        # daemon side ("cannot set both Count and DeviceIDs on device
        # request"). Pin to a specific GPU when we have an index;
        # otherwise fall back to "count: 1 (any free GPU)".
        idx = gpu.device_path.removeprefix("nvidia://")
        base_kwargs: dict[str, Any] = {
            "driver": "nvidia",
            "capabilities": [["gpu", "video"]],
        }
        if idx:
            base_kwargs["device_ids"] = [idx]
        else:
            base_kwargs["count"] = 1
        try:
            import docker  # type: ignore[import-untyped]

            kwargs["runtime"] = "nvidia"
            kwargs["device_requests"] = [docker.types.DeviceRequest(**base_kwargs)]
        # docker-py is a hard dependency (pyproject), so this fallback never runs;
        # it only keeps the kwarg shape correct should the import ever fail.
        except ImportError:  # pragma: no cover
            kwargs["runtime"] = "nvidia"
            fallback = {
                "Driver": base_kwargs["driver"],
                "Capabilities": base_kwargs["capabilities"],
            }
            if "device_ids" in base_kwargs:
                fallback["DeviceIDs"] = base_kwargs["device_ids"]
            else:
                fallback["Count"] = base_kwargs["count"]
            kwargs["device_requests"] = [fallback]
    return kwargs


def backend_url_for_spawn(settings: Settings) -> str:
    remote = bool(settings.ARM_TRANSCODE_DOCKER_HOST)
    if remote and not settings.ARM_TRANSCODE_BACKEND_URL:
        logger.warning(
            "ARM_TRANSCODE_DOCKER_HOST set but ARM_TRANSCODE_BACKEND_URL empty — "
            "remote transcoder will use the unroutable in-network https://arm-backend:8443; "
            "set ARM_TRANSCODE_BACKEND_URL to a host-routable backend URL"
        )
    return (
        settings.ARM_TRANSCODE_BACKEND_URL
        if remote and settings.ARM_TRANSCODE_BACKEND_URL
        else "https://arm-backend:8443"
    )


def spawn_network(settings: Settings) -> str | None:
    """The docker network a transcoder joins: the backend's own for a local
    spawn, none on a remote docker host (it dials home on its backend URL)."""
    return None if settings.ARM_TRANSCODE_DOCKER_HOST else settings.ARM_DOCKER_NETWORK


def task_env(settings: Settings, task: TranscodeTask, backend_url: str) -> dict[str, str]:
    return {
        "ARM_TRANSCODE_TASK_ID": task.id,
        "ARM_BACKEND_URL": backend_url,
        "ARM_SERVICE_TOKEN": settings.ARM_SERVICE_TOKEN,
        "ARM_LOG_LEVEL": settings.ARM_LOG_LEVEL,
        # Per-task service name: the transcoder ships its records to the
        # backend, which appends them to `arm-transcode-<id[-12:]>.log`
        # under its LOG_DIR.
        "ARM_SERVICE_NAME": task_container_name(task.id),
    }


def ca_mount(settings: Settings) -> tuple[str, str, str]:
    """(host, bind, mode) of the CA file a transcoder mounts: the one spec the spawn and the CA probe share,
    so what the probe reads is what a transcoder would trust."""
    return (str(Path(settings.ARM_HOST_CERTS_PATH) / "arm-ca.crt"), "/etc/ssl/arm/arm-ca.crt", "ro")


def task_volume_pairs(settings: Settings) -> list[tuple[str, str, str]]:
    """(host, bind, mode) per mount. A list, not a dict: unset host paths are
    all "" and would collapse as dict keys."""
    return [
        (effective_staging_host_path(settings), "/staging", "ro"),
        (settings.ARM_HOST_MEDIA_PATH, "/media", "rw"),
        ca_mount(settings),
    ]


def task_volumes(settings: Settings) -> dict[str, dict[str, str]]:
    return {host: {"bind": bind, "mode": mode} for host, bind, mode in task_volume_pairs(settings)}


def gpu_env(gpu: Gpu | None, encoder: EncoderSpec | None) -> dict[str, str]:
    env: dict[str, str] = {}
    if encoder is not None:
        # The worker resolves everything from the catalog id. The
        # ARM_GPU_* vars below are a harmless fallback only: an image that
        # predates --probe-device can never verify a row, so it is never
        # handed a GPU; the upgrade path is rebuilding or pulling it.
        env["ARM_TRANSCODE_ENCODER"] = encoder.id
    if gpu is not None:
        env["ARM_GPU_VENDOR"] = gpu.vendor.value
        env["ARM_GPU_DEVICE"] = gpu.device_path
        if encoder is not None:
            env["ARM_GPU_CODEC"] = str(encoder.codec)
    return env
