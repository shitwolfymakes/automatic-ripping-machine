"""`default_roots` names every storage root the backend creates and reports."""

from __future__ import annotations

import pytest

from arm_backend import utils
from arm_backend.config import settings


def test_default_roots_include_the_staging_root(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "RAW_ROOT", "/raw")
    monkeypatch.setattr(settings, "ARM_HOST_STAGING_PATH", "")
    roots = utils.default_roots()
    assert roots["STAGING_ROOT"] == "/raw/.staging"
    assert {"MEDIA_ROOT", "RAW_ROOT", "LOG_DIR"} <= set(roots)


def test_default_roots_use_staging_root_setting_outside_raw(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "ARM_HOST_RAW_PATH", "/h/raw")
    monkeypatch.setattr(settings, "ARM_HOST_STAGING_PATH", "/h/stage")
    monkeypatch.setattr(settings, "STAGING_ROOT", "/staging")
    assert utils.default_roots()["STAGING_ROOT"] == "/staging"
