"""Unit tests for arm_transcode.device_probe (fake runner only; no real ffmpeg/HandBrake)."""

from __future__ import annotations

from pathlib import Path

import pytest

from arm_common import GpuVendor
from arm_common.encoders import get_encoder
from arm_transcode import device_probe
from arm_transcode.device_probe import ProbeSetupError, probe_command, probe_device
from arm_transcode.tool_run import ToolResult


class FakeRunner:
    def __init__(self, fail_for: set[str] = frozenset(), clip_rc: int = 0):
        self.fail_for, self.clip_rc, self.calls = fail_for, clip_rc, []

    def __call__(self, argv, timeout):
        self.calls.append(argv)
        out = Path(argv[-1])
        if argv[0] == "ffmpeg" and "lavfi" in argv:
            if self.clip_rc == 0:
                out.write_bytes(b"clip")
            return self.clip_rc, "clip"
        token = next((a for a in argv if a in self.fail_for), None)
        if token:
            return 1, f"{token} failed: no device"
        out.write_bytes(b"encoded")
        return 0, ""


def test_qsv_all_verified(tmp_path):
    r = probe_device(GpuVendor.QSV, "/dev/dri/renderD129", run=FakeRunner(), workdir=tmp_path)
    assert r == {"verified": ["h264", "h265", "h265_10", "av1", "av1_10"], "errors": {}}


def test_partial_verification(tmp_path):
    r = probe_device(GpuVendor.QSV, "/dev/dri/renderD129", run=FakeRunner(fail_for={"qsv_av1"}), workdir=tmp_path)
    assert r["verified"] == ["h264", "h265", "h265_10"]
    assert "qsv_av1" in r["errors"]


def test_vaapi_uses_ffmpeg(tmp_path):
    runner = FakeRunner()
    r = probe_device(GpuVendor.VAAPI, "/dev/dri/renderD128", run=runner, workdir=tmp_path)
    encode_calls = [c for c in runner.calls if "lavfi" not in c]
    assert all(c[0] == "ffmpeg" for c in encode_calls)
    assert any("hevc_vaapi" in c for c in encode_calls)
    assert r["verified"] == ["h264", "h265", "av1"]


def test_empty_output_is_not_verified(tmp_path):
    class EmptyOut(FakeRunner):
        def __call__(self, argv, timeout):
            if "lavfi" in argv:
                return super().__call__(argv, timeout)
            return 0, ""  # exit 0 but no file written

    r = probe_device(GpuVendor.NVENC, "nvidia://0", run=EmptyOut(), workdir=tmp_path)
    assert r["verified"] == [] and set(r["errors"]) == {"nvenc_h264", "nvenc_h265", "nvenc_av1"}


def test_clip_failure_raises(tmp_path):
    with pytest.raises(ProbeSetupError):
        probe_device(GpuVendor.QSV, "/dev/dri/renderD129", run=FakeRunner(clip_rc=1), workdir=tmp_path)


def test_handbrake_test_command_shape(tmp_path):
    cmd = probe_command(
        get_encoder("nvenc_h265"), tmp_path / "c.mkv", tmp_path / "o.mkv", "nvidia://0", encoder="nvenc_h265"
    )
    assert cmd[0] == "HandBrakeCLI" and cmd[cmd.index("--encoder") + 1] == "nvenc_h265"


def test_permission_denied_encoder_lands_in_errors(tmp_path):
    class DeniedRunner(FakeRunner):
        def __call__(self, argv, timeout):
            if "lavfi" in argv:
                return super().__call__(argv, timeout)
            if "qsv_h265" in argv:
                return 126, "permission denied: HandBrakeCLI"
            return super().__call__(argv, timeout)

    r = probe_device(GpuVendor.QSV, "/dev/dri/renderD129", run=DeniedRunner(), workdir=tmp_path)
    assert r["verified"] == ["h264", "av1", "av1_10"]
    assert r["errors"]["qsv_h265"] == "permission denied: HandBrakeCLI"


def test_clip_is_large_enough_for_every_encoder(tmp_path):
    """Some encoders refuse small pictures (an RX 9070 needs 384x128 for H.265),
    which would read as the codec being unsupported."""
    runner = FakeRunner()
    probe_device(GpuVendor.VAAPI, "/dev/dri/renderD128", run=runner, workdir=tmp_path)
    source = next(arg for arg in runner.calls[0] if arg.startswith("testsrc2"))
    assert "size=640x480" in source


def test_default_runner_reports_the_summarised_output(monkeypatch, tmp_path):
    def fake_run_tool(argv, timeout):
        if "lavfi" in argv:
            Path(argv[-1]).write_bytes(b"clip")
            return ToolResult(0, "", "")
        return ToolResult(1, "", "\n".join(f"l{n}" for n in range(1, 13)))

    monkeypatch.setattr(device_probe, "run_tool", fake_run_tool)
    r = probe_device(GpuVendor.VAAPI, "/dev/dri/renderD128", workdir=tmp_path)
    assert r["errors"]["vaapi_h265"] == "l1 | l2 | l3 | l4 | l5 | … | l8 | l9 | l10 | l11 | l12"


def test_nvenc_probe_records_ten_bit_kinds(tmp_path):
    r = probe_device(GpuVendor.NVENC, "nvidia://0", run=FakeRunner(), workdir=tmp_path)
    assert r["verified"] == ["h264", "h265", "h265_10", "av1", "av1_10"]


def test_a_failed_ten_bit_encode_keeps_the_codec(tmp_path):
    runner = FakeRunner(fail_for={"qsv_h265_10bit"})
    r = probe_device(GpuVendor.QSV, "/dev/dri/renderD129", run=runner, workdir=tmp_path)
    assert "h265" in r["verified"] and "h265_10" not in r["verified"]
    assert "qsv_h265_10bit" in r["errors"]


def test_failed_eight_bit_encode_skips_its_ten_bit_run(tmp_path):
    runner = FakeRunner(fail_for={"qsv_av1"})
    r = probe_device(GpuVendor.QSV, "/dev/dri/renderD129", run=runner, workdir=tmp_path)
    assert "av1_10" not in r["verified"]
    assert "qsv_av1_10bit" not in r["errors"]
    assert not any("qsv_av1_10bit" in c for c in runner.calls)
