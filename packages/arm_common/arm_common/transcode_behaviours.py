"""Configurable transcode behaviours and their per-task resolution.

A global default comes from config and a profile may override it (None
inherits). The backend resolves both against the disc type; the transcoder
applies the result.
"""

from pydantic import BaseModel, ConfigDict

from arm_common.enums import DeinterlaceBehaviour, DiscType, HwDecodeBehaviour


class PresetBehaviours(BaseModel):
    model_config = ConfigDict(extra="forbid")

    deinterlace: DeinterlaceBehaviour | None = None
    hw_decode: HwDecodeBehaviour | None = None


IMPORT_START_BEHAVIOURS = PresetBehaviours(deinterlace=DeinterlaceBehaviour.OFF, hw_decode=HwDecodeBehaviour.OFF)


class ResolvedBehaviours(BaseModel):
    # True forces deinterlacing on, False forces it off, None leaves the
    # profile's own filters alone.
    deinterlace: bool | None
    hw_decode: bool


def resolve_behaviours(
    *,
    global_deinterlace: DeinterlaceBehaviour,
    global_hw_decode: HwDecodeBehaviour,
    profile: PresetBehaviours | None,
    disc_type: DiscType,
) -> ResolvedBehaviours:
    deinterlace = global_deinterlace
    hw_decode = global_hw_decode
    if profile is not None:
        if profile.deinterlace is not None:
            deinterlace = profile.deinterlace
        if profile.hw_decode is not None:
            hw_decode = profile.hw_decode

    # Auto deinterlaces everything but Blu-ray: comb detection only touches combed frames, so a disc of
    # unknown type costs speed at worst, never picture.
    resolved_deinterlace: bool | None
    if deinterlace is DeinterlaceBehaviour.ALWAYS:
        resolved_deinterlace = True
    elif deinterlace is DeinterlaceBehaviour.AUTO:
        resolved_deinterlace = disc_type is not DiscType.BLURAY
    else:
        resolved_deinterlace = None
    return ResolvedBehaviours(
        deinterlace=resolved_deinterlace,
        hw_decode=hw_decode is HwDecodeBehaviour.AUTO,
    )
