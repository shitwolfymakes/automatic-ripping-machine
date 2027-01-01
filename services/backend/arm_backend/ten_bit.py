"""Rules that hold a HandBrake profile back until it can run as configured, shared by the apply gate and the
GPU claim: the wait for a loaded HandBrake schema, and Require 10-bit. The caller passes the loaded schema
and its awaiting-probe check in."""

from __future__ import annotations

from collections.abc import Callable

from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from arm_backend.gpu_claim import (
    WAITING_FOR_PROBE_REASON,
    GpuAssignment,
    eligible_gpus,
    invalid_families_or_failure,
    usable_gpus,
)
from arm_backend.preset_views import has_handbrake_settings
from arm_backend.transcode_globals import load_global_behaviours
from arm_common import Gpu, TranscodePreset, TranscodeTool
from arm_common.encoders import (
    EncoderSpec,
    get_encoder,
    gpu_could_serve,
    gpu_encoder_for,
    gpu_has_ten_bit,
    ten_bit_engine_encoder,
)
from arm_common.enums import TenBitBehaviour
from arm_common.handbrake_schema.effective import UnknownBasePreset
from arm_common.handbrake_schema.materialise import needs_ten_bit
from arm_common.handbrake_schema.reach import base_for_family
from arm_common.handbrake_schema.types import HandbrakeSchema
from arm_common.schemas import HandbrakeSettings
from arm_common.transcode_behaviours import GlobalBehaviours, PresetBehaviours, effective_ten_bit

SCHEMA_WAIT_DETAIL = "waiting for the HandBrake schema"
TEN_BIT_REQUIRED_DETAIL = (
    "Require 10-bit: no enabled device has verified 10-bit {codec} for {encoder}; re-probe or enable one in "
    "Settings > GPUs, or allow 8-bit"
)


def schema_wait_refusal(preset: TranscodePreset, schema: HandbrakeSchema | None) -> str | None:
    """`SCHEMA_WAIT_DETAIL` while no schema is loaded for a HandBrake profile with settings (they cannot be
    checked or applied without one); else None."""
    if preset.tool == TranscodeTool.HANDBRAKE and has_handbrake_settings(preset) and schema is None:
        return SCHEMA_WAIT_DETAIL
    return None


def preset_needs_ten_bit(schema: HandbrakeSchema, preset: TranscodePreset, family: str) -> bool:
    """Whether a HandBrake profile would encode `family` at 10 bits (its block's depth, else its base's).
    False for other tools, and for an unknown base preset, which the invalid-family check reports."""
    if preset.tool != TranscodeTool.HANDBRAKE:
        return False
    settings = HandbrakeSettings.model_validate(preset.handbrake_settings or {})
    base = base_for_family(preset.preset_ref, preset.family_bases, family)
    try:
        return needs_ten_bit(schema, family, base, settings.encoders.get(family, {}))
    except UnknownBasePreset:
        return False


def _requires_ten_bit(defaults: GlobalBehaviours, preset: TranscodePreset) -> bool:
    profile = PresetBehaviours.model_validate(preset.behaviours) if preset.behaviours is not None else None
    return effective_ten_bit(defaults.ten_bit, profile) == TenBitBehaviour.REQUIRE_10BIT


def requires_ten_bit_on(
    schema: HandbrakeSchema | None, preset: TranscodePreset, defaults: GlobalBehaviours, codec: str, gpu: Gpu
) -> bool:
    """Whether Require 10-bit rules `gpu` out for this profile: the profile requires 10-bit, would encode
    the device's family at 10 bits, and the device has not verified 10-bit `codec`. Never without a schema
    (a profile with settings waits for one before this runs)."""
    if schema is None or not _requires_ten_bit(defaults, preset):
        return False
    spec = gpu_encoder_for(gpu.vendor, codec)
    family = spec.engine_encoder if spec is not None else None
    if family is None or gpu_has_ten_bit(gpu, codec):
        return False
    return preset_needs_ten_bit(schema, preset, family)


async def ten_bit_rule(
    db: AsyncSession, schema: HandbrakeSchema | None, preset: TranscodePreset, codec: str
) -> Callable[[Gpu], bool]:
    """`requires_ten_bit_on` for this profile and codec, reading the global behaviours once; a rule that
    flags nothing without a schema or for other tools (no config read then)."""
    if schema is None or preset.tool != TranscodeTool.HANDBRAKE:
        return lambda _gpu: False
    defaults = await load_global_behaviours(db)
    return lambda gpu: requires_ten_bit_on(schema, preset, defaults, codec, gpu)


def _awaiting_a_probe(spec: EncoderSpec, gpus: list[Gpu], awaiting_probe: Callable[[Gpu], bool]) -> bool:
    return any(gpu_could_serve(g, spec) and awaiting_probe(g) for g in gpus)


def ten_bit_wait(spec: EncoderSpec, gpus: list[Gpu], awaiting_probe: Callable[[Gpu], bool]) -> GpuAssignment:
    """The claim's answer when the codec has eligible devices but Require 10-bit rules them all out: queue,
    for a device still awaiting its probe or else until a 10-bit device shows up."""
    if _awaiting_a_probe(spec, gpus, awaiting_probe):
        return GpuAssignment(gpu=None, encoder=spec, action="queue", reason=WAITING_FOR_PROBE_REASON)
    reason = TEN_BIT_REQUIRED_DETAIL.format(codec=str(spec.codec), encoder=spec.id)
    return GpuAssignment(gpu=None, encoder=spec, action="queue", reason=reason)


async def ten_bit_refusal(
    db: AsyncSession,
    preset: TranscodePreset,
    schema: HandbrakeSchema | None,
    awaiting_probe: Callable[[Gpu], bool],
) -> str | None:
    """`TEN_BIT_REQUIRED_DETAIL` when a `gpu`/`any` encoder's codec has enabled, probed devices (of its vendor
    for a pinned one) and Require 10-bit rules every one out, unless a device that could serve the encoder
    is awaiting its probe. Counts only the devices the claim would consider (`usable_gpus`). None otherwise:
    with no device for the codec `any_` falls back to the CPU at claim time, and a pinned encoder is refused by
    the encoder check before this."""
    try:
        spec = get_encoder(preset.encoder)
    except ValueError:
        return None
    if spec.kind not in ("gpu", "any") or spec.codec is None:
        return None
    codec = str(spec.codec)
    invalid = invalid_families_or_failure(schema, preset)
    if isinstance(invalid, GpuAssignment):
        return None  # an unknown base preset: the claim fails the task with the reason
    gpus = usable_gpus((await db.execute(select(Gpu))).scalars().all(), preset, codec, invalid)
    candidates = eligible_gpus(gpus, spec)
    if not candidates:
        return None
    rule = await ten_bit_rule(db, schema, preset, codec)
    if not all(rule(g) for g in candidates) or _awaiting_a_probe(spec, gpus, awaiting_probe):
        return None
    return TEN_BIT_REQUIRED_DETAIL.format(codec=codec, encoder=spec.id)


def claimed_device_lacks_ten_bit(preset: TranscodePreset, gpus: list[Gpu], gpu_id: str | None) -> bool:
    """Whether the claimed device `gpu_id` runs the profile's codec through a 10-bit encoder it has not
    verified. A CPU run (no claimed device), an encoder without a codec and a device whose encoder has no
    10-bit variant are never flagged."""
    try:
        spec = get_encoder(preset.encoder)
    except ValueError:
        return False
    if spec.codec is None:
        return False
    codec = str(spec.codec)
    for gpu in gpus:
        if gpu.id != gpu_id:
            continue
        device_spec = gpu_encoder_for(gpu.vendor, codec)
        return (
            device_spec is not None
            and ten_bit_engine_encoder(device_spec) is not None
            and not gpu_has_ten_bit(gpu, codec)
        )
    return False
