import pytest
from arm_common.enums import DiscType
from arm_common.schemas.jobs import waits_for_identity_after_rip


@pytest.mark.parametrize(
    ("disc_type", "metadata", "expected"),
    [
        (DiscType.DATA, {"flags": {"unidentified": True}}, True),
        (DiscType.UNKNOWN, {"unidentified": True}, True),
        (DiscType.DATA, {"flags": {}}, False),
        (DiscType.DATA, None, False),
        (DiscType.DVD, {"flags": {"unidentified": True}}, False),
        (DiscType.BLURAY, {"flags": {"unidentified": True}}, False),
        (DiscType.CD, {"flags": {"unidentified": True}}, False),
    ],
)
def test_only_an_unidentified_non_video_non_cd_disc_waits(
    disc_type: DiscType, metadata: dict[str, object] | None, expected: bool
) -> None:
    assert waits_for_identity_after_rip(disc_type, metadata) is expected
