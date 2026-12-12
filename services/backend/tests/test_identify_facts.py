"""The disc facts read from a scan: texts, set position, structure, ids and the TV likelihood."""

from __future__ import annotations

from datetime import UTC, datetime

from arm_common.enums import DiscType
from arm_common.schemas import BdClip, BdDiscMeta, BdPlaylist, DiscFingerprintInput, ScanResult, ScanTitle

from arm_backend.identify.facts.model import DiscFacts, RipFacts, StructureTitle
from arm_backend.identify.facts.read import read_disc_facts
from tests._identify_work import disc

NOW = datetime(2026, 12, 10, tzinfo=UTC)
ALL_TEXTS = frozenset({"bd_title", "iso_name", "volume_label"})
MIN = 60


def title(index: int, minutes: float, **kw) -> ScanTitle:
    return ScanTitle(index=index, duration_seconds=round(minutes * MIN), **kw)


def scan(titles=(), *, disc_type=DiscType.DVD, **kw) -> ScanResult:
    return ScanResult(disc_type=disc_type, titles=list(titles), **kw)


def facts(s: ScanResult, *, source_name=None, enabled=ALL_TEXTS) -> DiscFacts:
    return read_disc_facts(s, source_name=source_name, enabled_texts=enabled, now=NOW)


def structure_title(**kw) -> StructureTitle:
    base = dict(
        ref="0", index=0, seconds=60, chapters=None, source_file=None, playlist=None, angle=None, segment_map=(),
        main_clip=None, title_class=None,
    )  # fmt: skip
    return StructureTitle(**{**base, **kw})


def test_set_position_prefers_bdmt():
    s = scan(volume_label="SHOW_DISC_2", bd_meta=BdDiscMeta(name="Show", set_number=3, num_sets=5))
    position = facts(s).set_position
    assert (position.disc, position.total, position.source) == (3, 5, "bd_title")


def test_set_position_from_mid_label_marker():
    s = scan(volume_label="KOLCHAK")
    position = facts(s, source_name="Kolchak The Night Stalker - Disc 1 of 4").set_position
    assert (position.disc, position.total, position.source) == (1, 4, "iso_name")


def test_set_position_none_without_marker():
    assert facts(scan(volume_label="THE_MATRIX")).set_position is None


def test_set_position_none_when_marker_has_no_disc_number():
    assert facts(scan(volume_label="SHOW 4 DISC SET")).set_position is None


def test_bdmt_without_set_number_falls_back_to_text():
    s = scan(volume_label="SHOW_DISC_2", bd_meta=BdDiscMeta(name="Show", num_sets=5))
    assert facts(s).set_position.source == "volume_label"


def test_p_tv_episodic_disc():
    f = facts(scan([title(i, 44) for i in range(6)], volume_label="SHOW"))
    assert f.structure.episodic
    assert f.structure.episode_seconds == 44 * MIN
    assert f.p_tv == 0.90


def test_p_tv_feature_disc():
    f = facts(scan([title(0, 118), title(1, 5)], volume_label="MOVIE"))
    assert not f.structure.episodic
    assert f.structure.episode_seconds is None
    assert f.structure.feature_seconds == (118 * MIN,)
    assert f.p_tv == 0.15


def test_p_tv_season_marker_without_structure():
    f = facts(scan(volume_label="SHOW_SEASON_2_DISC_1"))
    assert f.structure.titles == ()
    assert f.p_tv == 0.80


def test_p_tv_disc_marker_and_none():
    assert facts(scan([title(0, 30)], volume_label="SHOW_DISC_1")).p_tv == 0.60
    assert facts(scan([title(0, 30)], volume_label="SHOW")).p_tv == 0.40


def test_p_tv_studio_set_position_counts_as_disc_marker():
    s = scan([title(0, 30)], volume_label="SHOW", bd_meta=BdDiscMeta(name="Show", set_number=1, num_sets=2))
    assert facts(s).p_tv == 0.60


def test_p_tv_feature_outranks_disc_marker():
    assert facts(scan([title(0, 100)], volume_label="MOVIE_DISC_1")).p_tv == 0.15


def test_main_clip_is_the_longest_clip_of_a_structure_scan_title():
    """Kolchak BD disc 1: 00004.mpls plays an 11 s intro (clip 10), the episode (clip 4) and a 1 s clip 0."""
    playlists = [
        BdPlaylist(name="00004.mpls", clips=[10, 4, 0], clip_seconds=[11.0, 3078.6, 1.0], duration_seconds=3091, chapter_count=8),
        BdPlaylist(name="00000.mpls", clips=[8, 0], clip_seconds=[3070.9, 1.0], duration_seconds=3072, chapter_count=8),
    ]  # fmt: skip
    clips = [BdClip(number=n, seconds=sec) for n, sec in ((0, 1.0), (4, 3078.6), (8, 3070.9), (10, 11.0))]
    s = scan(disc_type=DiscType.BLURAY, playlists=playlists, clips=clips, min_title_length_seconds=120)
    assert {t.ref: t.main_clip for t in facts(s).structure.titles} == {"00000.mpls": 8, "00004.mpls": 4}


def test_main_clip_without_clip_lengths_is_the_first_clip_or_the_raw_stream():
    multi = ScanTitle(index=0, duration_seconds=3000, segment_map=[10, 11])
    raw = ScanTitle(index=1, duration_seconds=3000, source_file="00012.m2ts")
    named = ScanTitle(index=2, duration_seconds=3000, source_file="1")
    titles = facts(scan([multi, raw, named])).structure.titles
    assert [t.main_clip for t in titles] == [10, 12, None]


def test_disabled_text_not_read():
    s = scan(volume_label="SHOW", bd_meta=BdDiscMeta(name="Show Studio"))
    f = facts(s, source_name="Show Iso", enabled=frozenset({"bd_title", "volume_label"}))
    assert f.text("iso_name") is None
    assert [t.source for t in f.texts] == ["bd_title", "volume_label"]
    assert f.source_name == "Show Iso"
    assert f.scan_at == NOW


def test_blank_text_skipped():
    f = facts(scan(volume_label="  "), source_name="")
    assert f.texts == ()
    assert f.best_title == ""


def test_best_title_order():
    s = scan(volume_label="LABEL_NAME", bd_meta=BdDiscMeta(name="Studio Name"))
    f = facts(s, source_name="Iso Name")
    assert f.best_title == "studio name"
    assert facts(s, source_name="Iso Name", enabled=frozenset({"iso_name", "volume_label"})).best_title == "iso name"
    assert facts(s, enabled=frozenset({"volume_label"})).best_title == "label name"
    # A text with nothing left after cleaning is passed over.
    assert facts(scan(volume_label="Movie"), source_name="DVD_VIDEO").best_title == "movie"


def test_ids_and_disc_type():
    s = scan(
        disc_type=DiscType.CD,
        musicbrainz_disc_id="mb",
        cd_toc="1 2 3",
        fingerprints=[DiscFingerprintInput(algo="crc64", value="abc")],
    )
    f = facts(s)
    assert f.disc_type == DiscType.CD
    assert (f.ids.musicbrainz_disc_id, f.ids.cd_toc, dict(f.ids.fingerprints)) == ("mb", "1 2 3", {"crc64": "abc"})


def test_structure_title_fields_for_a_dvd():
    f = facts(scan([title(3, 90, chapter_count=12, source_file="3", playlist_name="Main", angle=None)]))
    t = f.structure.titles[0]
    assert (t.ref, t.index, t.seconds, t.chapters, t.playlist, t.title_class) == ("3", 3, 90 * MIN, 12, "Main", None)
    assert not f.structure.structured
    assert f.structure.feature_seconds == (90 * MIN,)


def test_short_longest_title_is_no_feature():
    assert facts(scan([title(0, 30)])).structure.feature_seconds == ()


def test_play_all_refs_pair_and_run():
    f = facts(scan([title(0, 90), title(1, 45), title(2, 45)]))
    assert f.structure.play_all_refs == ("0",)
    near = facts(scan([title(0, 30), title(1, 10), title(2, 10), title(3, 20), title(4, 5)]))
    assert near.structure.play_all_refs == ("0", "3")
    assert facts(scan([title(0, 30), title(1, 10)])).structure.play_all_refs == ()


def test_structure_scan_refs_classes_and_feature_versions():
    playlists = [
        BdPlaylist(name="00001.mpls", clips=[10, 11], clip_seconds=[3000.0, 3000.0], duration_seconds=6000, chapter_count=20),
        BdPlaylist(name="00002.mpls", clips=[20], clip_seconds=[300.0], duration_seconds=300, chapter_count=1),
        BdPlaylist(name="00003.mpls", clips=[30], clip_seconds=[60.0], duration_seconds=60, chapter_count=1),
    ]  # fmt: skip
    clips = [BdClip(number=n, seconds=sec) for n, sec in ((10, 3000.0), (11, 3000.0), (20, 300.0), (30, 60.0))]
    s = scan(disc_type=DiscType.BLURAY, playlists=playlists, clips=clips, min_title_length_seconds=120)
    f = facts(s)
    assert [t.ref for t in f.structure.titles] == ["00001.mpls", "00002.mpls"]
    assert f.structure.structured
    assert f.structure.titles[0].segment_map == (10, 11)
    assert f.structure.titles[0].main_clip == 10
    assert f.structure.titles[0].title_class == "primary"
    assert f.structure.feature_seconds == (6000,)


def test_structured_feature_versions_exclude_long_extras():
    playlists = [
        BdPlaylist(name="00001.mpls", clips=[1], clip_seconds=[7200.0], duration_seconds=7200, chapter_count=20),
        BdPlaylist(name="00002.mpls", clips=[2], clip_seconds=[3000.0], duration_seconds=3000, chapter_count=3),
    ]
    clips = [BdClip(number=1, seconds=7200.0), BdClip(number=2, seconds=3000.0)]
    f = facts(scan(disc_type=DiscType.BLURAY, playlists=playlists, clips=clips))
    assert f.structure.feature_seconds == (7200,)


def test_rip_facts_is_empty_and_frozen():
    assert RipFacts() == RipFacts()


def test_structure_runtime_is_the_episode_length_or_the_feature() -> None:
    assert disc(episodic=True, episode_seconds=1800, feature_seconds=(6780,)).structure.runtime_minutes == 30.0
    assert disc(feature_seconds=(6780, 7200)).structure.runtime_minutes == 113.0
    assert disc(episodic=True).structure.runtime_minutes is None
    assert disc().structure.runtime_minutes is None
