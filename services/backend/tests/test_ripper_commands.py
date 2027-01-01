"""The ripper command helper publishes on the drive's own topic, inside the caller's session."""

from __future__ import annotations

import pytest

from arm_backend.ripper_commands import emit_ripper_command, ripper_command_topic
from tests._fakes import FakeSession


class _Hub:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    async def emit(self, **kwargs) -> None:
        self.calls.append(kwargs)


def test_the_topic_is_the_drives_own() -> None:
    assert ripper_command_topic("drv_1") == "ripper.commands.drv_1"


@pytest.mark.parametrize(("job_id", "track_id"), [(None, None), ("job_1", None), ("job_1", "trk_1")])
async def test_the_command_goes_out_on_the_drives_topic_in_the_callers_session(
    job_id: str | None, track_id: str | None
) -> None:
    hub, db = _Hub(), FakeSession()
    await emit_ripper_command(hub, db, "drv_1", "scan.cancel", {"a": 1}, job_id=job_id, track_id=track_id)  # type: ignore[arg-type]
    assert hub.calls == [
        {
            "topic": "ripper.commands.drv_1",
            "event_type": "scan.cancel",
            "payload": {"a": 1},
            "job_id": job_id,
            "track_id": track_id,
            "session": db,
        }
    ]
    assert db.committed == 0
