"""Engine seam: which encoder the dispatcher asked for."""

from __future__ import annotations

import pytest

from arm_transcode.engines import selected_encoder


def test_selected_encoder_from_new_env(monkeypatch):
    monkeypatch.setenv("ARM_TRANSCODE_ENCODER", "qsv_h265")
    assert selected_encoder().id == "qsv_h265"


def test_selected_encoder_legacy_env(monkeypatch):
    monkeypatch.delenv("ARM_TRANSCODE_ENCODER", raising=False)
    monkeypatch.setenv("ARM_GPU_VENDOR", "nvenc")
    monkeypatch.setenv("ARM_GPU_CODEC", "h264")
    assert selected_encoder().id == "nvenc_h264"


def test_selected_encoder_legacy_vaapi_has_no_handbrake_mapping(monkeypatch):
    monkeypatch.delenv("ARM_TRANSCODE_ENCODER", raising=False)
    monkeypatch.setenv("ARM_GPU_VENDOR", "vaapi")
    monkeypatch.setenv("ARM_GPU_CODEC", "h265")
    assert selected_encoder() is None


def test_selected_encoder_none(monkeypatch):
    for k in ("ARM_TRANSCODE_ENCODER", "ARM_GPU_VENDOR", "ARM_GPU_CODEC"):
        monkeypatch.delenv(k, raising=False)
    assert selected_encoder() is None


def test_selected_encoder_unknown_id_raises(monkeypatch):
    monkeypatch.setenv("ARM_TRANSCODE_ENCODER", "vce_h265")
    with pytest.raises(ValueError):
        selected_encoder()
