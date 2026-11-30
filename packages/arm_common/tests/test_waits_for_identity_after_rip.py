import pytest
from arm_common.enums import DiscType
from arm_common.schemas.jobs import waits_for_identity_after_rip


@pytest.mark.parametrize(
    ("disc_type", "metadata", "expected"),
    [
        (DiscType.DVD, {"flags": {"unidentified": True}}, True),
        (DiscType.BLURAY, {"unidentified": True}, True),
        (DiscType.DVD, {"flags": {}}, False),
        (DiscType.DVD, None, False),
        (DiscType.CD, {"flags": {"unidentified": True}}, False),
    ],
)
def test_only_an_unidentified_video_disc_waits(
    disc_type: DiscType, metadata: dict[str, object] | None, expected: bool
) -> None:
    assert waits_for_identity_after_rip(disc_type, metadata) is expected
