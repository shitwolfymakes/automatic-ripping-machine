"""Encoder catalog: the single source of truth for what a transcode preset can
ask for. The worker, dispatcher, API and UI all read this module; nothing else
may hard-code encoder ids or HandBrake/ffmpeg encoder names."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from arm_common.enums import ContainerFormat, GpuVendor, TranscodeTool

if TYPE_CHECKING:
    from arm_common.models import Gpu

Engine = Literal["handbrake", "ffmpeg_vaapi"]
Kind = Literal["preset", "cpu", "any", "gpu"]

PRESET_ENCODER_ID = "preset"


@dataclass(frozen=True)
class EncoderSpec:
    id: str
    engine: Engine
    engine_encoder: str | None
    kind: Kind
    vendor: GpuVendor | None
    codec: str | None
    label: str


_CODECS = ("h264", "h265", "av1")
_CODEC_LABEL = {"h264": "H.264", "h265": "H.265", "av1": "AV1"}
_CPU_ENGINE_ENCODER = {"h264": "x264", "h265": "x265", "av1": "svt_av1"}
_VAAPI_ENGINE_ENCODER = {"h264": "h264_vaapi", "h265": "hevc_vaapi", "av1": "av1_vaapi"}
_VENDOR_LABEL = {GpuVendor.QSV: "Intel QSV", GpuVendor.NVENC: "NVIDIA NVENC", GpuVendor.VAAPI: "AMD VAAPI"}

_TEN_BIT_CODECS = frozenset({"h265", "av1"})
VENDOR_RANK: dict[GpuVendor, int] = {GpuVendor.NVENC: 0, GpuVendor.QSV: 1, GpuVendor.VAAPI: 2}


def _build() -> dict[str, EncoderSpec]:
    specs: list[EncoderSpec] = [
        EncoderSpec(PRESET_ENCODER_ID, "handbrake", None, "preset", None, None, "HandBrake preset's own encoder"),
    ]
    for c in _CODECS:
        specs.append(
            EncoderSpec(f"cpu_{c}", "handbrake", _CPU_ENGINE_ENCODER[c], "cpu", None, c, f"CPU {_CODEC_LABEL[c]}")
        )
    for c in _CODECS:
        specs.append(EncoderSpec(f"any_{c}", "handbrake", None, "any", None, c, f"Any GPU {_CODEC_LABEL[c]}"))
    for vendor, prefix in ((GpuVendor.QSV, "qsv"), (GpuVendor.NVENC, "nvenc")):
        for c in _CODECS:
            specs.append(
                EncoderSpec(
                    f"{prefix}_{c}",
                    "handbrake",
                    f"{prefix}_{c}",
                    "gpu",
                    vendor,
                    c,
                    f"{_VENDOR_LABEL[vendor]} {_CODEC_LABEL[c]}",
                )
            )
    for c in _CODECS:
        specs.append(
            EncoderSpec(
                f"vaapi_{c}",
                "ffmpeg_vaapi",
                _VAAPI_ENGINE_ENCODER[c],
                "gpu",
                GpuVendor.VAAPI,
                c,
                f"{_VENDOR_LABEL[GpuVendor.VAAPI]} {_CODEC_LABEL[c]}",
            )
        )
    return {s.id: s for s in specs}


ENCODERS: dict[str, EncoderSpec] = _build()


def get_encoder(encoder_id: str) -> EncoderSpec:
    try:
        return ENCODERS[encoder_id]
    except KeyError:
        raise ValueError(f"unknown encoder: {encoder_id!r}") from None


def encoder_allowed_for_tool(encoder_id: str, tool: TranscodeTool) -> bool:
    if encoder_id not in ENCODERS:
        return False
    if tool == TranscodeTool.HANDBRAKE:
        return True
    return encoder_id == PRESET_ENCODER_ID


# The ffmpeg VAAPI engine copies the source audio, and WebM carries only
# Opus/Vorbis, so it muxes MKV and MP4 only. HandBrake handles the rest.
FFMPEG_VAAPI_CONTAINERS = frozenset({ContainerFormat.MKV, ContainerFormat.MP4})


def vendor_supports_container(vendor: GpuVendor, container: ContainerFormat) -> bool:
    """Whether a task resolved onto this vendor's encoder can write `container`."""
    return vendor != GpuVendor.VAAPI or container in FFMPEG_VAAPI_CONTAINERS


def encoder_supports_container(encoder_id: str, container: ContainerFormat) -> bool:
    """Whether a preset may pair this encoder with `container`. An `any_*`
    encoder is always allowed: the claim skips devices that cannot write it."""
    spec = ENCODERS.get(encoder_id)
    if spec is None or spec.engine != "ffmpeg_vaapi":
        return True
    return container in FFMPEG_VAAPI_CONTAINERS


def gpu_encoders_for_vendor(vendor: GpuVendor) -> list[EncoderSpec]:
    return [s for s in ENCODERS.values() if s.kind == "gpu" and s.vendor == vendor]


def cpu_encoder_for(codec: str) -> EncoderSpec:
    return get_encoder(f"cpu_{codec}")


def encoder_id_for_family(family: str) -> str | None:
    """The catalog id HandBrake runs for ``family``; none for families the catalog does not list."""
    for encoder_id, spec in ENCODERS.items():
        if spec.engine == "handbrake" and spec.engine_encoder == family:
            return encoder_id
    return None


def gpu_encoder_for(vendor: GpuVendor, codec: str) -> EncoderSpec | None:
    for s in gpu_encoders_for_vendor(vendor):
        if s.codec == codec:
            return s
    return None


def ten_bit_kind(codec: str) -> str:
    """The probe kind recording that a GPU verified ``codec`` at 10-bit."""
    return f"{codec}_10"


PROBE_KINDS: frozenset[str] = frozenset({*_CODECS, *(ten_bit_kind(c) for c in _TEN_BIT_CODECS)})


# Time allowed for one test encode in a device probe.
PROBE_ENCODE_TIMEOUT_S = 30.0


def max_probe_runs() -> int:
    """The most test encodes a device probe runs for any one vendor: each
    catalog encoder, plus its 10-bit variant where the catalog has one."""
    return max(
        (
            sum(2 if ten_bit_engine_encoder(spec) else 1 for spec in gpu_encoders_for_vendor(vendor))
            for vendor in GpuVendor
        ),
        default=0,
    )


def ten_bit_probe_key(encoder_id: str) -> str:
    """The key a device probe records a catalog encoder's 10-bit test encode under."""
    return f"{encoder_id}_10bit"


def ten_bit_engine_encoder(spec: EncoderSpec) -> str | None:
    """The HandBrake 10-bit encoder name for a GPU spec, or None where the
    catalog has no 10-bit variant (h264, VAAPI, cpu, any, preset)."""
    if spec.engine == "handbrake" and spec.kind == "gpu" and spec.codec in _TEN_BIT_CODECS:
        return f"{spec.engine_encoder}_10bit"
    return None


def gpu_has_ten_bit(gpu: Gpu, codec: str) -> bool:
    return ten_bit_kind(codec) in (gpu.encoder_kinds or [])


def gpu_is_eligible(gpu: Gpu, codec: str) -> bool:
    """The one eligibility rule: enabled, probed, and the probe
    verified this codec."""
    return bool(gpu.enabled) and gpu.probed_at is not None and codec in _CODECS and codec in (gpu.encoder_kinds or [])


def gpu_is_usable(gpu: Gpu) -> bool:
    """Whether `gpu_is_eligible` holds for at least one codec, so the
    dispatcher can hand this row some task."""
    return any(gpu_is_eligible(gpu, codec) for codec in _CODECS)


def gpu_could_serve(gpu: Gpu, spec: EncoderSpec) -> bool:
    """Whether an enabled row's vendor has a GPU encoder for `spec`, whatever
    its probe has verified so far: any vendor for `any_<codec>`, the matching
    vendor for a vendor-pinned encoder, never for `preset`/`cpu_*`."""
    if not gpu.enabled or spec.codec is None:
        return False
    if spec.kind == "any":
        return gpu_encoder_for(gpu.vendor, spec.codec) is not None
    return spec.kind == "gpu" and gpu.vendor == spec.vendor
