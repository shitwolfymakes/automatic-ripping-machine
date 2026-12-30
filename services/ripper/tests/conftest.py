"""Opt-in fixtures for scan tests that fake makemkvcon's spawn.

The scan dispatcher reads the Blu-ray structure in 7-Zip children before
makemkvcon, and a failed scan checks the disc's folder tree in another child.
A test that fakes the spawn asks for these so neither child runs:
`pytestmark = pytest.mark.usefixtures("no_disc_structure", "no_video_layout")`.
"""

from __future__ import annotations

import pytest

import arm_ripper.scan.dispatcher as dispatcher_mod
import arm_ripper.scan.makemkv as makemkv_mod
from arm_ripper.scan.bd_structure import BdStructure


@pytest.fixture
def no_disc_structure(monkeypatch: pytest.MonkeyPatch) -> None:
    """The structure read finds no playlists and no clips."""

    async def _none(_source: str) -> BdStructure:
        return BdStructure()

    monkeypatch.setattr(dispatcher_mod, "scan_structure", _none)


@pytest.fixture
def no_video_layout(monkeypatch: pytest.MonkeyPatch) -> None:
    """The folder-tree check reports no layout."""

    async def _none(_path: str) -> None:
        return None

    monkeypatch.setattr(makemkv_mod, "probe_layout", _none)
