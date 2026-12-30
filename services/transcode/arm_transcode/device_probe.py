"""Per-device encoder probe: a real 2-second test encode per catalog
encoder of the vendor, plus one for its 10-bit variant where the catalog
has one (run only when the 8-bit encode verified). Verified = exit 0 AND a non-empty output file."""

from __future__ import annotations

import tempfile
from collections.abc import Callable
from pathlib import Path

from arm_common import GpuVendor
from arm_common.encoders import (
    PROBE_ENCODE_TIMEOUT_S,
    EncoderSpec,
    gpu_encoders_for_vendor,
    ten_bit_engine_encoder,
    ten_bit_kind,
    ten_bit_probe_key,
)

from arm_transcode.tool_run import run_tool

Runner = Callable[[list[str], float], tuple[int, str]]

# Encoders have a minimum picture size (384x128 for H.265 on an RX 9070); a
# clip below it fails as if the device lacked the codec.
CLIP_ARGS = ["-f", "lavfi", "-i", "testsrc2=duration=2:size=640x480:rate=24"]
CLIP_TIMEOUT_S = 30.0


class ProbeSetupError(Exception):
    pass


def _default_run(argv: list[str], timeout: float) -> tuple[int, str]:
    result = run_tool(argv, timeout)
    return result.returncode, result.summary()


def probe_command(spec: EncoderSpec, clip: Path, out: Path, device: str, *, encoder: str) -> list[str]:
    if spec.engine == "ffmpeg_vaapi":
        return [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-vaapi_device",
            device,
            "-i",
            str(clip),
            "-vf",
            "format=nv12,hwupload",
            "-c:v",
            encoder,
            "-f",
            "matroska",
            str(out),
        ]
    return ["HandBrakeCLI", "-i", str(clip), "--encoder", encoder, "-o", str(out)]


def _probe_runs(spec: EncoderSpec) -> list[tuple[str, str, str]]:
    """`(error key, engine encoder, verified kind)` per test encode: the 8-bit variant, then the 10-bit one if any."""
    codec = str(spec.codec)
    runs = [(spec.id, str(spec.engine_encoder), codec)]
    ten_bit = ten_bit_engine_encoder(spec)
    if ten_bit:
        runs.append((ten_bit_probe_key(spec.id), ten_bit, ten_bit_kind(codec)))
    return runs


def _encode_error(runner: Runner, command: list[str], target: Path) -> str | None:
    """Run one test encode; why it failed, or None when it wrote `target`."""
    rc, out = runner(command, PROBE_ENCODE_TIMEOUT_S)
    if rc == 0 and target.exists() and target.stat().st_size > 0:
        return None
    return out or f"exit {rc}, no output"


def probe_device(
    vendor: GpuVendor, device: str, *, run: Runner | None = None, workdir: Path | None = None
) -> dict[str, list[str] | dict[str, str]]:
    runner = run or _default_run
    with tempfile.TemporaryDirectory(dir=workdir) as tmp:
        tmpdir = Path(tmp)
        clip = tmpdir / "probe-clip.mkv"
        rc, out = runner(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *CLIP_ARGS, str(clip)], CLIP_TIMEOUT_S)
        if rc != 0 or not clip.exists() or clip.stat().st_size == 0:
            raise ProbeSetupError(f"could not generate the test clip: {out}")
        verified: list[str] = []
        errors: dict[str, str] = {}
        for spec in gpu_encoders_for_vendor(vendor):
            for key, encoder, kind in _probe_runs(spec):
                target = tmpdir / f"{key}.mkv"
                command = probe_command(spec, clip, target, device, encoder=encoder)
                error = _encode_error(runner, command, target)
                if error is not None:
                    # A device that fails the 8-bit encode is not asked for 10-bit.
                    errors[key] = error
                    break
                verified.append(kind)
        return {"verified": verified, "errors": errors}
