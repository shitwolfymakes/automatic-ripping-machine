import os
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "install" / "update_key.sh"
PURCHASED = "M-" + "A" * 66
BETA = "T-" + "B" * 66


def _run(home, key):
    env = {**os.environ, "HOME": str(home), "MAKEMKV_KEY": key}
    return subprocess.run(["bash", str(SCRIPT)], capture_output=True, text=True, env=env)


def _settings(home):
    return (home / ".MakeMKV" / "settings.conf").read_text().splitlines()


def test_creates_settings_when_missing(tmp_path):
    out = _run(tmp_path, BETA)
    assert out.returncode == 0, out.stderr
    assert _settings(tmp_path) == [f'app_Key = "{BETA}"']


def test_replaces_a_beta_key(tmp_path):
    (tmp_path / ".MakeMKV").mkdir()
    (tmp_path / ".MakeMKV" / "settings.conf").write_text('app_Key = "T-old"\n')
    assert _run(tmp_path, BETA).returncode == 0
    assert _settings(tmp_path) == [f'app_Key = "{BETA}"']


def test_replaces_a_stored_purchased_key(tmp_path):
    (tmp_path / ".MakeMKV").mkdir()
    (tmp_path / ".MakeMKV" / "settings.conf").write_text(f'app_Key = "{PURCHASED}"\n')
    assert _run(tmp_path, BETA).returncode == 0
    assert _settings(tmp_path) == [f'app_Key = "{BETA}"']


def test_keeps_other_settings_and_leaves_one_app_key(tmp_path):
    (tmp_path / ".MakeMKV").mkdir()
    (tmp_path / ".MakeMKV" / "settings.conf").write_text(
        f'app_DefaultLanguage = "eng"\napp_Key = "{PURCHASED}"\napp_Key = "T-dup"\n'
    )
    assert _run(tmp_path, BETA).returncode == 0
    lines = _settings(tmp_path)
    assert lines.count(f'app_Key = "{BETA}"') == 1
    assert [x for x in lines if x.startswith("app_Key")] == [f'app_Key = "{BETA}"']
    assert 'app_DefaultLanguage = "eng"' in lines
    assert not list((tmp_path / ".MakeMKV").glob("settings.conf.*"))


def _run_scrape(home, tmp_path):
    """Run with no MAKEMKV_KEY, with a fake curl that serves a forum page holding BETA."""
    bindir = tmp_path / "bin"
    bindir.mkdir()
    curl = bindir / "curl"
    curl.write_text(f"#!/bin/sh\necho 'serial {BETA} here'\n")
    curl.chmod(0o755)
    env = {k: v for k, v in os.environ.items() if not k.startswith("MAKEMKV_")}
    env.update(HOME=str(home), PATH=f"{bindir}:{env['PATH']}")
    return subprocess.run(["bash", str(SCRIPT)], capture_output=True, text=True, env=env)


def test_scraped_beta_key_replaces_a_stored_beta_key(tmp_path):
    home = tmp_path / "home"
    (home / ".MakeMKV").mkdir(parents=True)
    (home / ".MakeMKV" / "settings.conf").write_text('app_DefaultLanguage = "eng"\napp_Key = "T-old"\n')
    out = _run_scrape(home, tmp_path)
    assert out.returncode == 0, out.stderr
    assert _settings(home) == ['app_DefaultLanguage = "eng"', f'app_Key = "{BETA}"']


def test_scraped_beta_key_keeps_a_registered_key(tmp_path):
    home = tmp_path / "home"
    (home / ".MakeMKV").mkdir(parents=True)
    original = f'app_DefaultLanguage = "eng"\napp_Key = "{PURCHASED}"\n'
    (home / ".MakeMKV" / "settings.conf").write_text(original)
    out = _run_scrape(home, tmp_path)
    assert out.returncode == 0, out.stderr
    assert (home / ".MakeMKV" / "settings.conf").read_text() == original


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads a mode-000 file")
def test_unreadable_settings_are_left_untouched(tmp_path):
    (tmp_path / ".MakeMKV").mkdir()
    settings = tmp_path / ".MakeMKV" / "settings.conf"
    original = f'app_DefaultLanguage = "eng"\napp_Key = "{PURCHASED}"\n'
    settings.write_text(original)
    settings.chmod(0o000)
    try:
        out = _run(tmp_path, BETA)
    finally:
        settings.chmod(0o644)
    assert out.returncode != 0
    assert settings.read_text() == original
    assert not list((tmp_path / ".MakeMKV").glob("settings.conf.*"))
