"""Choosing the GPU a transcode task runs on (the claim decisions over a preset's encoder and the gpus rows)
and releasing it again."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Literal, NamedTuple

from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from arm_common import Gpu, TranscodePreset, TranscodeTask
from arm_common.enums import TranscodeTool
from arm_common.encoders import (
    VENDOR_RANK,
    EncoderSpec,
    cpu_encoder_for,
    get_encoder,
    gpu_could_serve,
    gpu_encoder_for,
    gpu_encoders_for_vendor,
    gpu_is_eligible,
    vendor_supports_container,
)
from arm_common.handbrake_schema.effective import UnknownBasePreset
from arm_common.handbrake_schema.family_bases import BUILTIN_VIDEO_POLICY, base_for_family, base_mismatch_issue
from arm_common.handbrake_schema.reach import reachable_families, unserved_families
from arm_common.handbrake_schema.types import HandbrakeSchema
from arm_common.handbrake_schema.validate import validate_family
from arm_common.schemas import HandbrakeSettings, SettingIssue

from arm_backend.preset_views import saved_mismatch


class GpuAssignment(NamedTuple):
    """Outcome of `TranscodeDispatcher._claim_gpu_for_task`.

    `gpu` is the claimed device, or None for a CPU spawn. `encoder` is the
    RESOLVED catalog encoder the worker runs: for an `any_<codec>` preset it
    is the claimed vendor's GPU encoder or the `cpu_<codec>` fallback; it is
    None for the `preset` encoder (HandBrake's own). `action="queue"` leaves
    the task queued for a later tick (every eligible device busy or being
    probed, or a device still awaiting its first probe); `action="fail"`
    means the task can never run as configured and `reason` says why.
    `fallback_reason` says why a GPU-capable (`any_<codec>`) preset spawns
    on its `cpu_<codec>` encoder; None for every other assignment. `skipped`
    holds the families the preset's settings ruled out for a spawning
    `any_<codec>` claim, with their issues; None when none were.
    """

    gpu: Gpu | None
    encoder: EncoderSpec | None
    action: Literal["spawn", "queue", "fail"]
    reason: str | None = None
    fallback_reason: str | None = None
    skipped: Mapping[str, list[SettingIssue]] | None = None


async def release_gpu_for_task(db: AsyncSession, task_id: str) -> None:
    """Clear the task's device claim and pool, so it holds no slot.

    Called from the transcoder router on complete/fail, the stale-claim
    sweep, and the dispatcher when a spawn never started
    (`_revert_failed_claim`) or a spawned task never claimed
    (`_recover_unclaimed_spawn`). Idempotent: a no-op if the task holds nothing.
    Caller is responsible for committing.
    """
    task = (await db.execute(select(TranscodeTask).where(col(TranscodeTask.id) == task_id))).scalar_one_or_none()
    if task is not None:
        task.gpu_id = None
        task.pool = None


WAITING_FOR_PROBE_REASON = "waiting for GPU probe"


def assignment_before_device_lookup(preset: TranscodePreset | None) -> GpuAssignment | EncoderSpec:
    """The final assignment when `preset` needs no device lookup (no preset,
    an unknown encoder, a `preset` or `cpu_*` encoder, or a container the
    encoder's vendor cannot write); otherwise the GPU-capable encoder spec
    to look a device up for."""
    if preset is None:
        return GpuAssignment(gpu=None, encoder=None, action="spawn")
    try:
        spec = get_encoder(preset.encoder)
    except ValueError:
        return GpuAssignment(
            gpu=None,
            encoder=None,
            action="fail",
            reason=f"preset {preset.id} has unknown encoder {preset.encoder!r}",
        )
    if spec.kind == "preset":
        return GpuAssignment(gpu=None, encoder=None, action="spawn")
    if spec.kind == "cpu":
        return GpuAssignment(gpu=None, encoder=spec, action="spawn")
    if spec.vendor is not None and not vendor_supports_container(spec.vendor, preset.container):
        # A preset saved before the API refused this pairing.
        return GpuAssignment(
            gpu=None,
            encoder=spec,
            action="fail",
            reason=f"encoder {spec.id} cannot write {preset.container.value}; edit the preset to use mkv or mp4",
        )
    return spec


def has_handbrake_settings(preset: TranscodePreset) -> bool:
    """Whether the preset carries any HandBrake setting (an empty dict or empty blocks count as none)."""
    if not preset.handbrake_settings:
        return False
    return not HandbrakeSettings.model_validate(preset.handbrake_settings).is_empty()


def invalid_families(schema: HandbrakeSchema | None, preset: TranscodePreset) -> dict[str, list[SettingIssue]]:
    """The preset's reachable families it cannot run on, in claim order, with their issues: a family with no
    base preset of its own encoder, or one its settings (checked against that family's base) make invalid.
    When no family has such a base, each carries the one issue about the whole profile.
    Empty with no schema loaded or for a preset that is not HandBrake. Raises UnknownBasePreset for a bad
    `preset_ref`."""
    if schema is None or preset.tool != TranscodeTool.HANDBRAKE:
        return {}
    families = reachable_families(schema, preset.encoder, preset.preset_ref, preset.family_bases)
    mismatch = base_mismatch_issue(schema, preset.encoder, preset.preset_ref, preset.family_bases)
    if mismatch is not None:
        return {family: [saved_mismatch(mismatch)] for family in families}
    has_settings = has_handbrake_settings(preset)
    settings = HandbrakeSettings.model_validate(preset.handbrake_settings) if has_settings else None
    unserved = set(unserved_families(schema, preset.encoder, preset.preset_ref, preset.family_bases))
    found: dict[str, list[SettingIssue]] = {}
    for family in families:
        if family in unserved:
            found[family] = [_no_base_issue(family)]
        elif settings is not None:
            base = base_for_family(schema, preset.preset_ref, preset.family_bases, family)
            issues = validate_family(schema, family=family, preset_ref=base, settings=settings)
            if issues:
                found[family] = issues
    return found


def _no_base_issue(family: str) -> SettingIssue:
    return SettingIssue(
        key=f"family_bases.{family}", code="no_base_for_family", message=f"no {family} base preset for this profile"
    )


def invalid_families_or_failure(
    schema: HandbrakeSchema | None, preset: TranscodePreset
) -> dict[str, list[SettingIssue]] | GpuAssignment:
    """`invalid_families`, or a failed assignment when the preset's base preset is unknown (no family
    can be valid then)."""
    try:
        return invalid_families(schema, preset)
    except UnknownBasePreset as error:
        return GpuAssignment(gpu=None, encoder=None, action="fail", reason=str(error))


def invalid_settings_reason(invalid: Mapping[str, list[SettingIssue]]) -> str:
    """The failure reason naming every invalid family and each of its issues, or the one issue they share."""
    shared = next(iter(invalid.values()))
    if shared[0].key == "preset_ref":
        return f"no valid encoder for this preset: {issue_messages(shared)}"
    return f"no valid encoder for this preset: {settings_issues(invalid)}"


def issue_messages(issues: list[SettingIssue]) -> str:
    return "; ".join(issue.message for issue in issues)


def assignment_when_only_family_invalid(
    decided: GpuAssignment | EncoderSpec, invalid: Mapping[str, list[SettingIssue]]
) -> GpuAssignment | None:
    """A failed assignment when a single-family preset (`preset`, `cpu_*` or a pinned GPU encoder) has
    that family invalid; None for `any_*` (the device lookup reroutes) or when nothing is invalid."""
    encoder = decided.encoder if isinstance(decided, GpuAssignment) else decided
    if not invalid or (encoder is not None and encoder.kind == "any"):
        return None
    return GpuAssignment(gpu=None, encoder=encoder, action="fail", reason=invalid_settings_reason(invalid))


def _runs_ffmpeg_engine(gpu: Gpu) -> bool:
    return any(spec.engine == "ffmpeg_vaapi" for spec in gpu_encoders_for_vendor(gpu.vendor))


def _carries_only_builtin_policy(preset: TranscodePreset) -> bool:
    """Whether the preset's settings are exactly the built-in video policy, as a clone of a built-in holds."""
    settings = HandbrakeSettings.model_validate(preset.handbrake_settings or {})
    return settings.common == BUILTIN_VIDEO_POLICY and not any(settings.encoders.values())


def exclude_ffmpeg_engine(gpus: list[Gpu], preset: TranscodePreset) -> list[Gpu]:
    """Drop devices whose encoder runs the ffmpeg VAAPI engine when a user preset has HandBrake settings,
    which that engine cannot apply. The built-in video policy only restates what the engine already does,
    so a built-in, or a preset carrying nothing but that policy, keeps them."""
    if preset.is_builtin or not has_handbrake_settings(preset) or _carries_only_builtin_policy(preset):
        return gpus
    return [g for g in gpus if not _runs_ffmpeg_engine(g)]


def exclude_invalid_families(gpus: list[Gpu], codec: str, invalid: Mapping[str, list[SettingIssue]]) -> list[Gpu]:
    """Drop devices whose encoder for `codec` is a family the claim-time check found invalid."""
    return [g for g in gpus if _family_for(g, codec) not in invalid]


def usable_gpus(
    gpus: Sequence[Gpu], preset: TranscodePreset, codec: str, invalid: Mapping[str, list[SettingIssue]]
) -> list[Gpu]:
    """The devices the preset does not rule out, for the apply gate and the claim alike: an engine that cannot
    write its container (VAAPI and WebM) or apply its settings (the ffmpeg VAAPI engine), and the families
    `invalid_families` found (none without a loaded schema)."""
    writable = [g for g in gpus if vendor_supports_container(g.vendor, preset.container)]
    return exclude_invalid_families(exclude_ffmpeg_engine(writable, preset), codec, invalid)


def eligible_gpus(gpus: Sequence[Gpu], spec: EncoderSpec) -> list[Gpu]:
    """The enabled, probed devices verified for the encoder's codec, of its vendor for a pinned one."""
    return [g for g in gpus if gpu_is_eligible(g, str(spec.codec)) and (spec.kind == "any" or g.vendor == spec.vendor)]


def exclude_without_ten_bit(gpus: list[Gpu], *, rule: Callable[[Gpu], bool]) -> list[Gpu]:
    """Drop the devices `rule` flags as lacking the 10-bit encode the profile requires on them."""
    return [g for g in gpus if not rule(g)]


def _family_for(gpu: Gpu, codec: str) -> str | None:
    spec = gpu_encoder_for(gpu.vendor, codec)
    return spec.engine_encoder if spec is not None else None


def cpu_fallback(codec: str, invalid: Mapping[str, list[SettingIssue]]) -> GpuAssignment:
    """Spawn on the codec's CPU encoder, or fail with every invalid family when that one is invalid too."""
    cpu = cpu_encoder_for(codec)
    if cpu.engine_encoder in invalid:
        return GpuAssignment(gpu=None, encoder=cpu, action="fail", reason=invalid_settings_reason(invalid))
    return GpuAssignment(gpu=None, encoder=cpu, action="spawn")


def assignment_with_no_candidate(
    spec: EncoderSpec,
    codec: str,
    eligible: list[Gpu],
    gpus: list[Gpu],
    awaiting_probe: Callable[[Gpu], bool],
    invalid: Mapping[str, list[SettingIssue]] | None = None,
) -> GpuAssignment:
    """What to do when no eligible device can be claimed right now: wait for
    a mid-probe device or a pending probe, fall back to CPU for `any_*`
    (unless the preset's settings make the CPU family invalid too), or
    fail."""
    if eligible:
        # Every eligible device is mid-probe; it is only absent for
        # this tick, so wait rather than fail or fall back to CPU.
        return GpuAssignment(gpu=None, encoder=spec, action="queue")
    if any(gpu_could_serve(g, spec) and awaiting_probe(g) for g in gpus):
        # A never-probed device that could serve this encoder has a
        # probe scheduled or running; its result decides the device.
        return GpuAssignment(gpu=None, encoder=spec, action="queue", reason=WAITING_FOR_PROBE_REASON)
    if spec.kind == "any":
        return cpu_fallback(codec, invalid or {})
    return GpuAssignment(
        gpu=None,
        encoder=spec,
        action="fail",
        reason=f"no enabled device has verified {spec.id}; re-probe or enable it in Settings > Transcoding > Transcode GPUs",
    )


def cpu_fallback_reason(
    gpus: Sequence[Gpu], codec: str, preset: TranscodePreset, invalid: Mapping[str, list[SettingIssue]]
) -> str:
    """Why no device could take an `any_<codec>` preset, so it runs on the CPU.

    `gpus` is every gpus row. Each rule the claim applies is checked in turn over the devices the
    earlier ones kept, and the first that leaves none is the reason."""
    enabled = [g for g in gpus if g.enabled]
    if not enabled:
        return "no GPU is enabled"
    verified = [g for g in enabled if gpu_is_eligible(g, codec)]
    if not verified:
        unprobed = sorted(g.device_path for g in enabled if g.probed_at is None)
        if unprobed:
            return f"no enabled GPU has verified {codec} (never probed: {', '.join(unprobed)})"
        return f"no enabled GPU has verified {codec}"
    writable = [g for g in verified if vendor_supports_container(g.vendor, preset.container)]
    if not writable:
        return f"no GPU that verified {codec} can write {preset.container.value}"
    if not exclude_ffmpeg_engine(writable, preset):
        return "the profile's HandBrake settings cannot run on AMD VAAPI (ffmpeg engine)"
    families = (_family_for(g, codec) for g in writable)
    skipped = {family: invalid[family] for family in families if family is not None and family in invalid}
    if skipped and all(issue.code == "no_base_for_family" for issues in skipped.values() for issue in issues):
        return f"the profile has no base preset for {', '.join(skipped)}"
    if skipped:
        return f"the profile's settings are invalid for {settings_issues(skipped)}"
    return "no GPU could run this profile"


def settings_issues(invalid: Mapping[str, list[SettingIssue]]) -> str:
    """`family: issue; issue` per family, families joined by `; `."""
    return "; ".join(f"{family}: {issue_messages(issues)}" for family, issues in invalid.items())


def record_assignment(task: TranscodeTask, preset: TranscodePreset | None, assignment: GpuAssignment) -> None:
    """Write the claim outcome of a spawning task onto it: the resolved encoder (`preset` for a
    HandBrake preset's own encoder; None for a preset that runs no video encoder, such as abcde),
    the device path, and any CPU fallback reason."""
    if assignment.encoder is not None:
        task.encoder = assignment.encoder.id
    elif preset is not None and preset.tool == TranscodeTool.HANDBRAKE:
        task.encoder = preset.encoder
    else:
        task.encoder = None
    task.encoder_device = assignment.gpu.device_path if assignment.gpu is not None else None
    task.cpu_fallback_reason = assignment.fallback_reason


def pick_free_gpu(candidates: list[Gpu], in_use: Mapping[str, int]) -> Gpu | None:
    """The best-ranked device among `candidates` with room, or None.

    `in_use` is the live claim count per device id; a device has room while its count is
    below its `max_concurrent_tasks`. A device already over a lowered limit takes nothing new."""
    # Deterministic pick instead of row order: vendor rank, then device
    # path, so a mixed-vendor host always prefers the same silicon.
    free = sorted(
        (g for g in candidates if in_use.get(g.id, 0) < g.max_concurrent_tasks),
        key=lambda g: (VENDOR_RANK.get(g.vendor, 99), g.device_path),
    )
    return free[0] if free else None
