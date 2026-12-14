"""Per-device encoder probe: a real 2-second test encode per catalog
encoder of the vendor, plus one for its 10-bit variant where the catalog
has one (run only when the 8-bit encode verified). Verified = exit 0 AND a non-empty output file."""

from __future__ import annotations

import subprocess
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
)

Runner = Callable[[list[str], float], tuple[int, str]]

CLIP_ARGS = ["-f", "lavfi", "-i", "testsrc2=duration=2:size=320x240:rate=24"]
CLIP_TIMEOUT_S = 30.0


class ProbeSetupError(Exception):
    pass


def _default_run(argv: list[str], timeout: float) -> tuple[int, str]:
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, check=False)
    except subprocess.TimeoutExpired:
        return 124, f"timed out after {timeout:.0f}s"
    except FileNotFoundError as exc:
        # The binary itself is missing from PATH.
        return 127, str(exc)
    except OSError as exc:
        # Anything else exec() can raise (permission denied on a non-executable
        # binary under the PUID-dropped user, ENOMEM, etc): surface it as a
        # per-encoder error rather than an uncaught traceback that would break
        # the --probe-device exit-code contract.
        return 126, str(exc)
    lines = [line.strip() for line in (proc.stdout + "\n" + proc.stderr).splitlines()]
    return proc.returncode, " | ".join([line for line in lines if line][-5:])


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
            runs = [(spec.id, str(spec.engine_encoder), str(spec.codec))]
            ten_bit = ten_bit_engine_encoder(spec)
            if ten_bit:
                runs.append((f"{spec.id}_10bit", ten_bit, ten_bit_kind(str(spec.codec))))
            for key, encoder, kind in runs:
                if kind != str(spec.codec) and str(spec.codec) not in verified:
                    break
                target = tmpdir / f"{key}.mkv"
                rc, out = runner(probe_command(spec, clip, target, device, encoder=encoder), PROBE_ENCODE_TIMEOUT_S)
                if rc == 0 and target.exists() and target.stat().st_size > 0:
                    verified.append(kind)
                else:
                    errors[key] = out or f"exit {rc}, no output"
        return {"verified": verified, "errors": errors}
