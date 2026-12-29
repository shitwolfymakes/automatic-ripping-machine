"""The title map and the TV preset on Kolchak: The Night Stalker BD disc 1, as MakeMKV listed it on a real drive.

MakeMKV names one episode `00004.mpls(1)` (it left out the playlist's 11 s and 1 s filler clips) and lists the
00008.mpls extra as its main clip's raw stream, `00014.m2ts`.
"""

from __future__ import annotations

import json
from pathlib import Path

from arm_backend.title_map_service import title_map_of
from arm_backend.track_selection import preset_ticks
from arm_common import MediaType, OutputMode, RipPreset, TrackSelection
from arm_common.schemas import ScanResult

EPISODES = {"00000.mpls", "00002.mpls", "00004.mpls", "00005.mpls", "00006.mpls"}


def _scan() -> ScanResult:
    path = Path(__file__).parent / "fixtures" / "kolchak_bd_d1_scan.json"
    return ScanResult.model_validate(json.loads(path.read_text()))


def test_every_episode_playlist_and_the_extra_map_to_a_makemkv_title() -> None:
    title_map = title_map_of(_scan())
    assert title_map is not None
    assert title_map.numbers == {
        "00000.mpls": 3,
        "00002.mpls": 0,
        "00004.mpls": 4,
        "00005.mpls": 2,
        "00006.mpls": 1,
        "00008.mpls": 5,
    }
    assert title_map.makemkv_only == []
    assert title_map.unexposed == ["00003.mpls"]


def test_the_tv_preset_ticks_all_five_episodes() -> None:
    scan = _scan()
    title_map = title_map_of(scan)
    assert title_map is not None
    preset = RipPreset(
        id="rpr_test",
        name="TV: All Tracks",
        media_type=MediaType.TV,
        is_builtin=True,
        track_selection=TrackSelection.ALL_TRACKS,
        output_mode=OutputMode.TRACKS,
    )
    ticks = preset_ticks(scan, preset, rippable=frozenset(title_map.numbers))
    assert ticks is not None
    assert EPISODES <= ticks
