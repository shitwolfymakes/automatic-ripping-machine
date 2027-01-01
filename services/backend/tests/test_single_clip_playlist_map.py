"""A playlist that plays one clip, which MakeMKV lists as that clip's raw stream (Friendship, 2024): the title map
pairs them, so the short title stays rippable and ticked and the ripper gets MakeMKV's title number for it."""

from __future__ import annotations

from fastapi.testclient import TestClient

from arm_backend.stored_scan import stored_scan
from arm_backend.title_map_service import title_numbers
from arm_common import DiscType
from arm_common.schemas import BdClip, BdPlaylist, ScanResult, ScanTitle
from tests._fakes import FakeSession
from tests.test_playlist_first_identify import _by_ref, _post_titles, _structure_job
from tests.test_ripper_router import _make_app

FILM = "00002.mpls"
TRAILER = "00058.mpls"


def _friendship_scan() -> ScanResult:
    return ScanResult(
        disc_type=DiscType.BLURAY,
        volume_label="FRIENDSHIP",
        playlists=[
            BdPlaylist(
                name=FILM,
                clips=[1, 2],
                clip_seconds=[3000.0, 3036.0],
                duration_seconds=6036,
                chapter_count=20,
            ),
            BdPlaylist(name=TRAILER, clips=[6], clip_seconds=[143.98], duration_seconds=144, chapter_count=1),
        ],
        clips=[
            BdClip(number=1, seconds=3000.0, size_bytes=20_000_000_000),
            BdClip(number=2, seconds=3036.0, size_bytes=20_000_000_000),
            BdClip(number=6, seconds=143.98, size_bytes=494_155_776),
        ],
    )


def _makemkv_titles() -> list[dict]:
    titles = [
        ScanTitle(index=0, duration_seconds=6036, source_file=FILM, segment_count=2, segment_map=[1, 2]),
        ScanTitle(index=1, duration_seconds=143, source_file="00006.m2ts", segment_count=1, segment_map=[6]),
    ]
    return [t.model_dump(mode="json") for t in titles]


def test_the_single_clip_extra_stays_rippable_ticked_and_numbered_for_the_ripper() -> None:
    db = FakeSession()
    job = _structure_job(_friendship_scan(), db=db)
    with TestClient(_make_app(db)) as client:
        r = _post_titles(client, {"titles": _makemkv_titles()})
    assert r.status_code == 204, r.text
    scan = stored_scan(job)
    assert scan is not None
    assert title_numbers(scan, list(db.rows["tracks"])) == {FILM: 0, TRAILER: 1}
    trailer = _by_ref(db)[TRAILER]
    assert trailer.excluded is False
    assert _by_ref(db)[FILM].excluded is False
