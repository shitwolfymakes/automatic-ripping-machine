import asyncio
import logging
from pathlib import Path

from arm_common import DiscType
from arm_common.schemas import ScanResult
from arm_ripper.scan.layout import probe_layout
from arm_ripper.source import is_folder_source

logger = logging.getLogger("arm_ripper.scan.data")


async def scan_data(device_path: str) -> ScanResult:
    """Last-resort fallback: read the volume label via blkid.

    The image or disc is also checked for a Blu-ray/DVD tree at its root, so a
    video disc MakeMKV found nothing on (or could not open) becomes a video job
    with no titles rather than a data disc.
    """
    if is_folder_source(device_path):
        return _classify_folder(device_path)
    stdout = await _blkid_stdout(device_path)
    if stdout is None:
        return ScanResult(disc_type=DiscType.UNKNOWN)

    label = stdout.decode(errors="replace").strip() or None
    kind = await probe_layout(device_path)
    return ScanResult(disc_type=kind or DiscType.DATA, volume_label=label)


def _classify_folder(device_path: str) -> ScanResult:
    """A disc folder MakeMKV listed nothing in: a Blu-ray when it holds BDMV, else a DVD, named after the folder.

    blkid has no volume to read in a folder, so the tree alone decides.
    """
    folder = Path(device_path)
    folder_type = DiscType.BLURAY if (folder / "BDMV").is_dir() else DiscType.DVD
    return ScanResult(disc_type=folder_type, volume_label=folder.name)


async def _blkid_stdout(device_path: str) -> bytes | None:
    """Run `blkid` for the device's volume label and return its stdout; None when it hangs past 15 s (killed and
    reaped).
    """
    proc = await asyncio.create_subprocess_exec(
        "blkid",
        "-o",
        "value",
        "-s",
        "LABEL",
        device_path,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=15.0)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return None
    return stdout
