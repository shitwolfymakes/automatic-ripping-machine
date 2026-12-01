"""Boot-time GPU inventory: seed the `gpus` table from ARM_GPUS when it is
empty."""

import logging
from datetime import UTC, datetime

from sqlmodel import select

from arm_backend.config import settings
from arm_backend.db import SessionLocal
from arm_backend.gpu_probe import load_configured_gpus
from arm_backend.ws import WSHub
from arm_common import Gpu

logger = logging.getLogger(__name__)


async def refresh_gpu_inventory(hub: WSHub) -> None:
    """Seed the `gpus` table from `ARM_GPUS` - but only when it is empty.

    The table is DB-authoritative: operators manage devices from Settings >
    GPUs (enable/disable/delete), and those edits must survive restarts, so
    an already-populated table is left untouched. Deleting every row and
    restarting the backend is the deliberate re-seed path (the GPUs card
    documents it). The env descriptor comes from host-side detection at
    install time (or is hand-written for remote transcode hosts). Its
    `encoder_kinds` are hints only: seeded rows start with no verified
    encoders and `probed_at` NULL, and the boot probe pass
    (`GpuProbeRunner.probe_unprobed`) verifies each device. `load_configured_gpus`
    degrades to `[]` on malformed input. Emits `transcode.hw_unavailable` when
    the inventory ends up empty.
    """
    now = datetime.now(UTC)
    async with SessionLocal() as session:
        existing = (await session.execute(select(Gpu))).scalars().all()
        if existing:
            logger.info("gpu inventory: %d device(s) in DB (authoritative); ARM_GPUS not consulted", len(existing))
            return
        probed = load_configured_gpus(settings.ARM_GPUS)
        for g in probed:
            session.add(
                Gpu(
                    vendor=g.vendor,
                    device_path=g.device_path,
                    encoder_kinds=[],
                    last_seen_at=now,
                    probed_at=None,
                )
            )
        if probed:
            logger.info("gpu inventory: seeded %d device(s) from ARM_GPUS into an empty table", len(probed))
        else:
            await hub.emit(
                topic="transcode.events",
                event_type="transcode.hw_unavailable",
                payload={},
                session=session,
            )
        await session.commit()
