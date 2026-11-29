"""The titles of a rip the operator dropped mid-rip (D95), and the signal that stops the one being ripped."""

import asyncio

# The result a title's run reports when the operator cancelled it: its makemkvcon was stopped, not failed.
CANCELLED_ERROR = "cancelled by the operator"


class TitleCancels:
    """The track ids dropped from one rip. A per-title run waits on its track's event and stops its makemkvcon when
    it is set; the loop skips a queued title already dropped."""

    def __init__(self) -> None:
        self._events: dict[str, asyncio.Event] = {}

    def event(self, track_id: str) -> asyncio.Event:
        """The event set once `track_id` is dropped."""
        return self._events.setdefault(track_id, asyncio.Event())

    def cancel(self, track_id: str) -> None:
        """Drop `track_id` from the rip."""
        self.event(track_id).set()

    def cancelled(self, track_id: str) -> bool:
        """Whether `track_id` was dropped."""
        event = self._events.get(track_id)
        return event is not None and event.is_set()
