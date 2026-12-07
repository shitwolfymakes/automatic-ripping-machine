"""Message dispatcher core.

Single asyncio task started in the FastAPI lifespan, mirroring the shape
of `TranscodeDispatcher`. Each tick:

1. Selects every `Event` row whose `notified_at IS NULL` and whose
   `event_type` is in `NOTABLE_EVENT_TYPES` (the union of the
   apprise-notifiable types and the inbox-default types, so inbox-only
   events like `rip.needs_user_input` are still selected).
2. Loads the `Config` singleton and reads `notifications_enabled`.
3. If notifications are disabled, marks every selected event with
   `notified_at = now()` and returns. This is the "off out of the box"
   exit behaviour — without it, events would pile up indefinitely while
   disabled and turning notifications on later would dump the entire
   backlog.
4. Otherwise, for each event: load the `Job` (if any), format the default
   (title, body) into a `Message`, and feed that message to every
   registered `NotificationListener`. Each listener decides internally
   whether it cares and how it delivers (apprise fan-out, in-app inbox,
   …). A listener's exception is caught and logged per-listener so one
   listener's failure never blocks the others; `notified_at` is set on
   the event once all listeners have been attempted (the per-event
   watermark, set once). Delivery is best-effort.

At most once per `EVENT_PRUNE_INTERVAL_SECONDS` the loop also prunes settled
events older than `Config.event_retention_days` (see `prune_events`).
"""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, cast

from sqlalchemy import delete, or_
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlmodel import col, select

from arm_backend.config import Settings
from arm_backend.notification_format import format_event
from arm_backend.notifications.message import Message, NotificationListener
from arm_backend.constants import CONFIG_SINGLETON_ID
from arm_common import Config, Event, Job, with_log_context
from arm_common.models.config import DEFAULT_EVENT_RETENTION_DAYS

if TYPE_CHECKING:
    from collections.abc import Sequence

    from sqlalchemy import CursorResult

logger = logging.getLogger("arm_backend.notification_dispatcher")


NOTIFIABLE_EVENT_TYPES: frozenset[str] = frozenset(
    {
        "rip.completed",
        "rip.failed",
        "rip.partial",
        "session.completed",
        "session.failed",
        "session.partial",
    }
)


# Events the in-app inbox records by default (the seeded inapp channel
# starts subscribed to these). Broader than apprise — the bell is a good
# place for the actionable needs-user-input prompt. Keep in sync with the
# migrations that subscribe the existing ncl_inbox row (0016, 0044).
DEFAULT_INBOX_EVENT_TYPES: frozenset[str] = frozenset(
    {
        "rip.completed",
        "rip.duplicate_rejected",
        "rip.failed",
        "rip.needs_user_input",
        "session.completed",
        "session.failed",
    }
)

# The core's selection filter — any event a listener might care about.
NOTABLE_EVENT_TYPES: frozenset[str] = NOTIFIABLE_EVENT_TYPES | DEFAULT_INBOX_EVENT_TYPES


async def _unsent_events(db: AsyncSession) -> Sequence[Event]:
    """Every notable event not yet notified, oldest first."""
    return (
        (
            await db.execute(
                select(Event)
                .where(col(Event.event_type).in_(NOTABLE_EVENT_TYPES))
                .where(col(Event.notified_at).is_(None))
                .order_by(col(Event.emitted_at).asc())
            )
        )
        .scalars()
        .all()
    )


# How often the dispatcher loop prunes old events, and how many rows one
# DELETE removes (each batch commits on its own, keeping locks short).
EVENT_PRUNE_INTERVAL_SECONDS = 3600
EVENT_PRUNE_BATCH = 1000


async def prune_events(db: AsyncSession, *, now: datetime) -> int:
    """Delete settled events emitted more than `Config.event_retention_days`
    days before `now`, in batches of `EVENT_PRUNE_BATCH`; 0 days keeps every
    event. Returns how many were deleted.

    Settled means no notification still waits on the event: the dispatcher
    has stamped it `notified_at`, or its type is one the dispatcher never
    selects (progress and lifecycle events, never stamped). Inbox and
    dispatch-log rows copy what they show from the event and reference it
    ON DELETE SET NULL, so they outlive it."""
    cfg = (await db.execute(select(Config).where(col(Config.id) == CONFIG_SINGLETON_ID))).scalar_one_or_none()
    days = cfg.event_retention_days if cfg is not None else DEFAULT_EVENT_RETENTION_DAYS
    if days == 0:
        return 0
    settled = or_(col(Event.notified_at).is_not(None), col(Event.event_type).not_in(NOTABLE_EVENT_TYPES))
    batch = (
        select(col(Event.id))
        .where(col(Event.emitted_at) < now - timedelta(days=days))
        .where(settled)
        .limit(EVENT_PRUNE_BATCH)
    )
    pruned = 0
    while True:
        result = cast("CursorResult[Any]", await db.execute(delete(Event).where(col(Event.id).in_(batch))))
        deleted = result.rowcount
        await db.commit()
        pruned += deleted
        if deleted < EVENT_PRUNE_BATCH:
            break
    logger.log(logging.INFO if pruned else logging.DEBUG, "pruned %d events older than %d days", pruned, days)
    return pruned


async def _apprise_enabled(db: AsyncSession) -> bool:
    """Whether the global notifications toggle allows external (apprise)
    delivery."""
    cfg = (await db.execute(select(Config).where(col(Config.id) == CONFIG_SINGLETON_ID))).scalar_one_or_none()
    # The global toggle gates EXTERNAL (apprise) delivery only — the
    # in-app inbox must keep working out of the box, and inbox-only
    # events (rip.needs_user_input) must never be consumed unseen.
    # Listeners receive the flag on the message and decide themselves.
    return cfg is not None and cfg.notifications_enabled


class MessageDispatcher:
    def __init__(
        self,
        settings: Settings,
        db_factory: async_sessionmaker[AsyncSession],
        listeners: "list[NotificationListener]",
    ) -> None:
        self._settings = settings
        self._db_factory = db_factory
        self._listeners = listeners
        self._stop = asyncio.Event()
        self._tick_interval = settings.ARM_NOTIFICATION_DISPATCH_INTERVAL_SECONDS
        # Monotonic time of the next event prune; the first tick prunes.
        self._next_prune_at = 0.0

    def stop(self) -> None:
        self._stop.set()

    async def run(self) -> None:
        logger.info("message dispatcher starting: tick=%ds", self._tick_interval)
        while not self._stop.is_set():
            try:
                await self._tick()
            except Exception as exc:  # never crash the loop
                logger.exception("message dispatcher tick failed: %s", exc)
            try:
                await self._maybe_prune()
            except Exception as exc:
                logger.exception("event prune failed: %s", exc)
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=self._tick_interval)
            except asyncio.TimeoutError:
                pass
        logger.info("message dispatcher stopped")

    async def _tick(self) -> None:
        async with self._db_factory() as db:
            unsent = await _unsent_events(db)
            if not unsent:
                return

            enabled = await _apprise_enabled(db)

            for event in unsent:
                with with_log_context(
                    job_id=event.job_id,
                    session_application_id=event.session_application_id,
                ):
                    message = await self._build_message(db, event, enabled)
                    await self._fan_out(db, message)
                    event.notified_at = datetime.now(UTC)
                    # Commit per event: apprise sends are external side effects
                    # that already happened — a batch-wide commit would re-send
                    # the ENTIRE batch if a later event's bookkeeping fails
                    # (e.g. a channel deleted mid-tick) or shutdown lands
                    # between send and commit.
                    await db.commit()

    async def _maybe_prune(self) -> None:
        """Prune old events when the prune interval has passed. The next
        prune is scheduled first, so a failing prune is not retried every
        tick."""
        if time.monotonic() < self._next_prune_at:
            return
        self._next_prune_at = time.monotonic() + EVENT_PRUNE_INTERVAL_SECONDS
        async with self._db_factory() as db:
            await prune_events(db, now=datetime.now(UTC))

    async def _build_message(self, db: AsyncSession, event: Event, apprise_enabled: bool) -> Message:
        """The event's message: its job, default title and body, and payload."""
        job = await self._load_job(db, event.job_id)
        default_title, default_body = format_event(event, job)
        return Message(
            event_id=event.id,
            event_type=event.event_type,
            job_id=event.job_id,
            default_title=default_title,
            default_body=default_body,
            job=job,
            payload=event.payload_json or {},
            apprise_enabled=apprise_enabled,
        )

    async def _fan_out(self, db: AsyncSession, message: Message) -> None:
        """Hand `message` to every listener; one listener's failure is logged
        and never stops the rest."""
        for listener in self._listeners:
            try:
                await listener.handle(db, message)
            except Exception as exc:
                logger.exception(
                    "listener %s failed for event_id=%s: %s",
                    type(listener).__name__,
                    message.event_id,
                    exc,
                )

    async def _load_job(self, db: AsyncSession, job_id: str | None) -> Job | None:
        if job_id is None:
            return None
        return (await db.execute(select(Job).where(col(Job.id) == job_id))).scalar_one_or_none()
