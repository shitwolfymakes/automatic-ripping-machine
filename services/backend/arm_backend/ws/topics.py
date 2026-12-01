"""Topic names and naming rules shared by the WS router, the hub and the emitters: the transcode topics,
which topics are progress streams, and the ids a progress topic carries."""

from __future__ import annotations

from typing import Any


# The bare topic every transcode task and session lifecycle event goes out on.
TRANSCODE_EVENTS_TOPIC = "transcode.events"
# A task's live progress stream is this prefix plus the task id.
TRANSCODE_PROGRESS_PREFIX = "transcode.progress."

_PROGRESS_PREFIXES = ("ripper.progress.", TRANSCODE_PROGRESS_PREFIX, "staging.progress.")


def transcode_progress_topic(task_id: str) -> str:
    """`transcode.progress.{task_id}`: the task's live progress stream."""
    return f"{TRANSCODE_PROGRESS_PREFIX}{task_id}"


def is_progress_topic(topic: str) -> bool:
    """Whether the topic is a ripper, transcode or staging progress stream, which is
    never persisted."""
    return topic.startswith(_PROGRESS_PREFIXES)


def progress_scope(topic: str, payload: dict[str, Any]) -> tuple[str | None, str | None]:
    """The job id a published topic carries, and its throttle scope: the
    payload's track id, else the transcode task id."""
    job_id = _extract_id(topic, "ripper.progress.")
    # transcode.progress.{task_id} → use the task_id as the throttle scope (same role as track_id).
    track_id: str | None = None
    if isinstance(payload, dict):  # pragma: no branch — WSPublishRequest.payload is schema-constrained to dict
        track_id = payload.get("track_id")
    if track_id is None:
        track_id = _extract_id(topic, TRANSCODE_PROGRESS_PREFIX)
    return job_id, track_id


def _extract_id(topic: str, prefix: str) -> str | None:
    if topic.startswith(prefix):
        return topic[len(prefix) :] or None
    return None
