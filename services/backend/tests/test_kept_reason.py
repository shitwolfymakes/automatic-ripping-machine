"""Why a kept Blu-ray title won its group, derived from the rows and the job's claims."""

from arm_backend.identity.proposals import MANUAL
from arm_backend.job_views import kept_reason, kept_reasons, pointed_at_groups
from arm_common import Track, TrackKind
from arm_common.enums import KeptBy, TitleClass


def _t(
    index: int,
    cls: TitleClass,
    of: str | None = None,
    *,
    playlist: str | None = None,
    provenance: dict[str, str] | None = None,
) -> Track:
    return Track(
        id=f"trk_{index:026d}",
        job_id="job_00000000000000000000000001",
        kind=TrackKind.VIDEO_TITLE,
        index=index,
        source_ref=f"t{index}",
        title_class=cls,
        title_class_ref=of,
        playlist_name=playlist,
        identity_provenance=provenance,
    )


def _group(*, playlist: str | None = None, provenance: dict[str, str] | None = None) -> list[Track]:
    return [
        _t(1, TitleClass.PRIMARY, playlist=playlist, provenance=provenance),
        _t(2, TitleClass.DECOY, "t1"),
        _t(3, TitleClass.DUPLICATE, "t1"),
    ]


def test_kept_reason_first_listed() -> None:
    rows = _group()
    assert kept_reason(rows[0], pointed_at_groups(rows), frozenset()) == KeptBy.FIRST_LISTED


def test_kept_reason_playlist_name() -> None:
    rows = _group(playlist="00800.mpls")
    assert kept_reason(rows[0], pointed_at_groups(rows), frozenset({"t2"})) == KeptBy.PLAYLIST_NAME


def test_kept_reason_thediscdb() -> None:
    rows = _group()
    assert kept_reason(rows[0], pointed_at_groups(rows), frozenset({"t1"})) == KeptBy.THEDISCDB


def test_every_member_named_and_one_preferred_is_thediscdb() -> None:
    rows = _group(playlist="00800.mpls")
    rows[1].playlist_name = "00801.mpls"
    rows[2].playlist_name = "00802.mpls"
    assert kept_reason(rows[0], pointed_at_groups(rows), frozenset({"t1"})) == KeptBy.THEDISCDB


def test_every_member_named_and_none_preferred_is_first_listed() -> None:
    rows = _group(playlist="00800.mpls")
    rows[1].playlist_name = "00801.mpls"
    rows[2].playlist_name = "00802.mpls"
    assert kept_reason(rows[0], pointed_at_groups(rows), frozenset()) == KeptBy.FIRST_LISTED


def test_kept_reason_operator() -> None:
    rows = _group(playlist="00800.mpls", provenance={"title_class": MANUAL})
    assert kept_reason(rows[0], pointed_at_groups(rows), frozenset({"t1"})) == KeptBy.OPERATOR


def test_lone_kept_title_has_no_reason() -> None:
    rows = [_t(1, TitleClass.PRIMARY)]
    assert kept_reason(rows[0], pointed_at_groups(rows), frozenset()) is None


def test_discarded_row_has_no_reason() -> None:
    rows = _group()
    assert kept_reason(rows[1], pointed_at_groups(rows), frozenset()) is None


def test_kept_reasons_keyed_by_track_id() -> None:
    rows = _group()
    assert kept_reasons(rows, frozenset()) == {rows[0].id: KeptBy.FIRST_LISTED}
