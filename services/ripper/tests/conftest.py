"""Opt-in fixtures for scan tests that fake makemkvcon's spawn.

`scan_disc` reads the Blu-ray playlists in a 7-Zip child before makemkvcon,
and a failed scan checks the disc's folder tree in another child. A test
that fakes the spawn asks for these so neither child runs:
`pytestmark = pytest.mark.usefixtures("no_playlist_read", "no_video_layout")`.
"""

from __future__ import annotations

import pytest

import arm_ripper.scan.makemkv as makemkv_mod


@pytest.fixture
def no_playlist_read(monkeypatch: pytest.MonkeyPatch) -> None:
    """The playlist read finds no playlists."""

    async def _none(_source: str) -> list:
        return []

    monkeypatch.setattr(makemkv_mod, "scan_playlists", _none)


@pytest.fixture
def no_video_layout(monkeypatch: pytest.MonkeyPatch) -> None:
    """The folder-tree check reports no layout."""

    async def _none(_path: str) -> None:
        return None

    monkeypatch.setattr(makemkv_mod, "probe_layout", _none)
