"""Configurable transcode behaviours and their per-task resolution.

A global default comes from config and a profile may override it (None
inherits). The backend resolves both against the disc type; the transcoder
applies the result.
"""

from collections.abc import Sequence

from pydantic import BaseModel, ConfigDict

from arm_common.enums import (
    DeinterlaceBehaviour,
    DiscType,
    HwDecodeBehaviour,
    LanguageListsBehaviour,
    TenBitBehaviour,
)


class PresetBehaviours(BaseModel):
    model_config = ConfigDict(extra="forbid")

    deinterlace: DeinterlaceBehaviour | None = None
    hw_decode: HwDecodeBehaviour | None = None
    ten_bit: TenBitBehaviour | None = None
    language_lists: LanguageListsBehaviour | None = None


IMPORT_START_BEHAVIOURS = PresetBehaviours(
    deinterlace=DeinterlaceBehaviour.OFF,
    hw_decode=HwDecodeBehaviour.OFF,
    language_lists=LanguageListsBehaviour.LEAVE,
)


class GlobalBehaviours(BaseModel):
    """The global behaviour settings read from the config row in one go; the defaults match the config defaults."""

    deinterlace: DeinterlaceBehaviour = DeinterlaceBehaviour.AUTO
    hw_decode: HwDecodeBehaviour = HwDecodeBehaviour.AUTO
    ten_bit: TenBitBehaviour = TenBitBehaviour.ALLOW_8BIT
    language_lists: LanguageListsBehaviour = LanguageListsBehaviour.FILL
    audio_languages: list[str] = []
    subtitle_languages: list[str] = []


def effective[T](global_value: T, profile_value: T | None) -> T:
    """The profile's value when it sets one, else the global one."""
    return global_value if profile_value is None else profile_value


def effective_ten_bit(global_ten_bit: TenBitBehaviour, profile: PresetBehaviours | None) -> TenBitBehaviour:
    """The profile's 10-bit behaviour when it sets one, else the global one."""
    return effective(global_ten_bit, None if profile is None else profile.ten_bit)


# The GPU decoder bits of libhb's VideoHWDecode: QSV, NVDec, VideoToolbox, Media Foundation. Bit 0 is software.
_GPU_DECODER_BITS = 0x02 | 0x04 | 0x08 | 0x10


def import_start_behaviours(hw_decode: object) -> PresetBehaviours:
    """The overrides an import starts with: ARM's changes off, but hardware decoding as exported.

    `hw_decode` is the export's VideoHWDecode. HandBrakeCLI overwrites that key unless `--enable-hw-decoding`
    is given, so a preset that decodes on the GPU needs ARM's own setting on.
    """
    if isinstance(hw_decode, int) and hw_decode & _GPU_DECODER_BITS:
        return IMPORT_START_BEHAVIOURS.model_copy(update={"hw_decode": HwDecodeBehaviour.AUTO})
    return IMPORT_START_BEHAVIOURS


class ResolvedBehaviours(BaseModel):
    # True forces deinterlacing on, False forces it off, None leaves the
    # profile's own filters alone.
    deinterlace: bool | None
    hw_decode: bool
    # True caps the encode at 8-bit. The language lists are filled in only where the profile sets none;
    # None leaves the profile's own lists alone.
    eight_bit_only: bool = False
    audio_languages: list[str] | None = None
    subtitle_languages: list[str] | None = None


def resolve_behaviours(
    *,
    global_deinterlace: DeinterlaceBehaviour,
    global_hw_decode: HwDecodeBehaviour,
    profile: PresetBehaviours | None,
    disc_type: DiscType,
    global_ten_bit: TenBitBehaviour,
    global_language_lists: LanguageListsBehaviour,
    audio_languages: Sequence[str],
    subtitle_languages: Sequence[str],
    device_lacks_ten_bit: bool,
) -> ResolvedBehaviours:
    own = profile if profile is not None else PresetBehaviours()
    deinterlace = effective(global_deinterlace, own.deinterlace)
    hw_decode = effective(global_hw_decode, own.hw_decode)
    language_lists = effective(global_language_lists, own.language_lists)

    # Auto deinterlaces everything but Blu-ray: comb detection only touches combed frames, so a disc of
    # unknown type costs speed at worst, never picture.
    resolved_deinterlace: bool | None
    if deinterlace is DeinterlaceBehaviour.ALWAYS:
        resolved_deinterlace = True
    elif deinterlace is DeinterlaceBehaviour.AUTO:
        resolved_deinterlace = disc_type is not DiscType.BLURAY
    else:
        resolved_deinterlace = None
    fill = language_lists is LanguageListsBehaviour.FILL
    return ResolvedBehaviours(
        deinterlace=resolved_deinterlace,
        hw_decode=hw_decode is HwDecodeBehaviour.AUTO,
        eight_bit_only=device_lacks_ten_bit
        and effective_ten_bit(global_ten_bit, profile) is TenBitBehaviour.ALLOW_8BIT,
        audio_languages=list(audio_languages) if fill and audio_languages else None,
        subtitle_languages=list(subtitle_languages) if fill and subtitle_languages else None,
    )
