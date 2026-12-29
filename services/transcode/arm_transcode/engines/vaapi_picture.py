"""The picture a VAAPI encode writes: its size, the padding H.265 needs, and its bit depth.

An AMD driver pads an H.265 picture to whole blocks and describes the padded
size in the stream, while ffmpeg 7.1 describes the unpadded size in the file
header, so 1080p plays as 1088 lines. Padding the picture before the encoder
makes the two agree, and `trim_args` then marks the padding as not shown.
"""

from __future__ import annotations

from dataclasses import dataclass

from arm_common.encoders import EncoderSpec

from arm_transcode.picture_limit import Size
from arm_transcode.tool_run import run_tool

# Every H.265 driver alignment seen divides this, so padding to it leaves the driver nothing to add.
H265_BLOCK = Size(64, 16)
TEN_BIT_TRIAL_TIMEOUT_S = 30.0


@dataclass(frozen=True)
class Picture:
    scale: Size | None
    """The size to shrink to; None keeps the source's."""
    pad: Size | None
    """The size to pad to; None when the encoder needs no padding."""
    trim: Size | None
    """The padding to hide again at the right and bottom edge; set with `pad`."""
    pixel_format: str


def _even(value: float) -> int:
    return round(value) // 2 * 2


def fit_within(size: Size, limit: Size) -> Size:
    """`size` shrunk to fit `limit` (a side of 0 is unlimited) with its shape kept; never enlarged."""
    ratio = min(
        (allowed / actual for actual, allowed in zip(size, limit, strict=True) if allowed),
        default=1.0,
    )
    if ratio >= 1:
        return size
    return Size(_even(size.width * ratio), _even(size.height * ratio))


def _padded(size: Size) -> Size:
    """`size` rounded up to whole H.265 blocks."""
    return Size(*(-(-side // block) * block for side, block in zip(size, H265_BLOCK, strict=True)))


def plan_picture(source: Size, limit: Size, spec: EncoderSpec, *, ten_bit: bool) -> Picture:
    """Decide the scaling, padding and pixel format for encoding `source` with `spec`."""
    size = fit_within(source, limit)
    padded = _padded(size) if spec.codec == "h265" else size
    needs_padding = padded != size
    return Picture(
        scale=size if size != source else None,
        pad=padded if needs_padding else None,
        # H.265 counts the trim in pairs of pixels, hence the even size.
        trim=Size(padded.width - _even(size.width), padded.height - _even(size.height)) if needs_padding else None,
        pixel_format="p010" if ten_bit else "nv12",
    )


def filter_chain(picture: Picture) -> str:
    """The `-vf` value that shapes the picture and hands it to the GPU."""
    filters = []
    if picture.scale is not None:
        filters.append(f"scale={picture.scale.width}:{picture.scale.height}:flags=lanczos")
    if picture.pad is not None:
        filters.append(f"pad={picture.pad.width}:{picture.pad.height}:0:0")
    return ",".join([*filters, f"format={picture.pixel_format}", "hwupload"])


def trim_args(picture: Picture) -> list[str]:
    """The arguments that hide the padding; none without padding."""
    if picture.trim is None:
        return []
    return ["-bsf:v", f"hevc_metadata=crop_right={picture.trim.width}:crop_bottom={picture.trim.height}"]


def supports_ten_bit(spec: EncoderSpec, device: str) -> bool:
    """Whether `device` can run `spec` in 10-bit, found out with a few-frame encode.

    Older cards (RX 400/500) encode H.265 in 8-bit only, and none encodes 10-bit H.264.
    """
    if spec.codec == "h264":
        return False
    argv = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-vaapi_device", device]
    argv += ["-f", "lavfi", "-i", "testsrc2=size=640x480:rate=24", "-frames:v", "5"]
    argv += ["-vf", "format=p010,hwupload", "-c:v", str(spec.engine_encoder), "-f", "null", "-"]
    return run_tool(argv, TEN_BIT_TRIAL_TIMEOUT_S).returncode == 0
