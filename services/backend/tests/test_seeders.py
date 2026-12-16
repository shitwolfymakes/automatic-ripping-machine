"""Direct seeders coverage: guest account seed (fixed, disabled) + admin role.

See also `test_seeders_full.py` (admin idempotency + first-boot banner,
config signing-key back-fill, `_insert_missing` idempotency) and
`test_seed_inapp_channel.py` (in-app notification channel seed).
"""

from __future__ import annotations


from arm_backend.constants import GUEST_USERNAME
from arm_backend.seeders import (
    _seed_admin_user,
    _seed_guest_user,
)
from arm_common import User
from arm_common.models.user import ADMIN_ROLE, GUEST_ROLE

from tests._fakes import FakeSession


async def test_seed_guest_creates_disabled_guest() -> None:
    db = FakeSession()
    await _seed_guest_user(db)

    created = [u for u in db.added if isinstance(u, User)]
    assert len(created) == 1
    guest = created[0]
    assert guest.username == GUEST_USERNAME
    assert guest.role == GUEST_ROLE
    assert guest.disabled is True
    assert guest.password_must_change is False


async def test_seed_guest_idempotent() -> None:
    db = FakeSession()
    await _seed_guest_user(db)
    assert len([u for u in db.added if isinstance(u, User)]) == 1

    # Second run: guest already present → early return, no second insert.
    await _seed_guest_user(db)
    assert len([u for u in db.added if isinstance(u, User)]) == 1


async def test_seed_admin_sets_admin_role() -> None:
    db = FakeSession()
    await _seed_admin_user(db)

    created = [u for u in db.added if isinstance(u, User)]
    assert len(created) == 1
    assert created[0].role == ADMIN_ROLE


def test_builtin_h265_presets_seed_gpu_bases_and_the_video_policy() -> None:
    from arm_backend.seeders import TRANSCODE_PRESETS
    from arm_common.handbrake_schema.family_bases import BUILTIN_VIDEO_POLICY
    from arm_common.handbrake_schema.family_bases import STOCK_GPU_BASES

    by_id = {p["id"]: p for p in TRANSCODE_PRESETS}
    gpu_based = (
        "tpr_builtin_plex_1080p_h265",
        "tpr_builtin_plex_1080p_h265_gpu",
        "tpr_builtin_plex_2160p_hevc",
        "tpr_builtin_tv_plex_1080p_h265",
    )
    for preset_id in gpu_based:
        preset = by_id[preset_id]
        assert preset["family_bases"] == STOCK_GPU_BASES[preset["preset_ref"]]
        assert preset["handbrake_settings"] == {"common": BUILTIN_VIDEO_POLICY, "encoders": {}}
    assert BUILTIN_VIDEO_POLICY["PictureDeinterlaceFilter"] == "off"
    for preset_id, preset in by_id.items():
        if preset_id not in gpu_based:
            assert "family_bases" not in preset
