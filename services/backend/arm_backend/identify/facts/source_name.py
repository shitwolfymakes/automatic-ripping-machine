"""The ISO file name a disc's texts are read with: from the drive at identify, from the job on every re-read."""

from __future__ import annotations

from pathlib import PurePosixPath

from arm_common import Drive, DriveKind, Job

SOURCE_NAME_KEY = "identify_source_name"


def drive_source_name(drive: Drive) -> str | None:
    """An ISO rip's file name without `.iso` (or its disc folder's name), read from the virtual drive's
    library-relative `source_path`; None for any other drive."""
    if drive.kind != DriveKind.VIRTUAL or not drive.source_path:
        return None
    return PurePosixPath(drive.source_path).name.removesuffix(".iso") or None


def stored_source_name(job: Job) -> str | None:
    """The ISO file name identify read the job's disc texts with; None for a physical drive."""
    value = (job.metadata_json or {}).get(SOURCE_NAME_KEY)
    return value if isinstance(value, str) else None
