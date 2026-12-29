"""Where the staging area sits relative to the raw folder.

Two binds of one disk cannot hard link (EXDEV), so a stage outside raw is a full copy unless
it lives on its own device. The pure decision is `staging_placement`; `root_placement` reads the
device ids the disk refresher cached for the two roots (never the mount itself) and applies it
to the staging root only."""

from arm_backend.config import Settings, stages_copy
from arm_backend.disk_usage_cache import get_disk_usage
from arm_common.schemas import StoragePlacement

STAGING_ROOT_NAME = "STAGING_ROOT"
RAW_ROOT_NAME = "RAW_ROOT"


def staging_placement(inside: bool, staging_dev: int | None, raw_dev: int | None) -> StoragePlacement | None:
    """Placement of staging relative to raw, or None when a device id is unknown."""
    if inside:
        return StoragePlacement.INSIDE_RAW
    if staging_dev is None or raw_dev is None:
        return None
    return StoragePlacement.SAME_DEVICE if staging_dev == raw_dev else StoragePlacement.SEPARATE_DEVICE


def _cached_device(path: str | None) -> int | None:
    """The st_dev the disk refresher cached for `path`; None when it has none yet."""
    usage = get_disk_usage(path) if path else None
    return None if usage is None else int(usage["dev"])


def root_placement(name: str, roots: dict[str, str], s: Settings) -> StoragePlacement | None:
    """The placement of the named root: set only for the staging root."""
    if name != STAGING_ROOT_NAME:
        return None
    return staging_placement(
        not stages_copy(s), _cached_device(roots.get(STAGING_ROOT_NAME)), _cached_device(roots.get(RAW_ROOT_NAME))
    )
