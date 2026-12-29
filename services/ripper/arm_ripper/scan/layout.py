"""Whether an image or disc carries a Blu-ray or DVD folder tree at its root.

The scan falls back here when MakeMKV lists no titles or cannot open the
source: a video disc must not be filed as a data disc, which hides the title
search and sends it to the data-copy rip. Only the tree at the root counts,
with the file a player starts from (`BDMV/index.bdmv`, `VIDEO_TS/VIDEO_TS.IFO`),
so a data disc holding a copied Blu-ray folder stays a data disc. The tree is
read without mounting: through pycdlib (ISO 9660 and UDF), else 7-Zip's
listing for a UDF-only image. AACS and CSS encrypt the streams, not the file
system, so a protected disc reads too.

`probe_layout` runs the check in a child process: a scratched disc can stall
each read for a SCSI timeout, and a child can be killed where a thread cannot.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import signal
import sys
from typing import Any

from arm_common import DiscType

logger = logging.getLogger("arm_ripper.scan.layout")

LAYOUT_TIMEOUT_SECONDS = 30.0

# (root folder, start file, disc type), names compared case-insensitively.
_LAYOUTS: tuple[tuple[str, str, DiscType], ...] = (
    ("bdmv", "index.bdmv", DiscType.BLURAY),
    ("video_ts", "video_ts.ifo", DiscType.DVD),
)


def _name(child: Any) -> str:
    """A pycdlib entry's name, lower-cased and without an ISO 9660 `;1` version."""
    return str(child.file_identifier().decode("utf-8", "replace")).split(";", 1)[0].lower()


def _entries(iso: Any, namespace: str, path: str) -> dict[str, str]:
    """The entries directly under `path` in one namespace (`udf_path` or `iso_path`), lower-cased name to stored
    name; empty when the namespace or folder is missing."""
    try:
        children = iso.list_children(**{namespace: path})
        return {_name(c): c.file_identifier().decode("utf-8", "replace") for c in children if c is not None}
    except Exception:  # noqa: BLE001 — no such namespace or folder
        return {}


def _layout_in(iso: Any, namespace: str) -> DiscType | None:
    """The video layout at the root of one namespace of an open image, or None."""
    root = _entries(iso, namespace, "/")
    for folder, start_file, kind in _LAYOUTS:
        stored = root.get(folder)
        if stored is not None and start_file in _entries(iso, namespace, f"/{stored}"):
            return kind
    return None


def _layout_from_pycdlib(path: str) -> DiscType | None:
    """The layout read through pycdlib, UDF first; raises when pycdlib cannot open the source."""
    from pycdlib import PyCdlib  # lazy: keep import cost off the hot path

    iso = PyCdlib()
    iso.open(path)
    try:
        return _layout_in(iso, "udf_path") or _layout_in(iso, "iso_path")
    finally:
        iso.close()


def _layout_from_listing(path: str) -> DiscType | None:
    """The layout read from 7-Zip's listing: a UDF-only image pycdlib refuses (no ISO 9660 descriptor)."""
    from arm_ripper.scan import udf_image

    listing = udf_image.list_files(path)
    if not listing:
        return None
    files = {name.lower() for name, _size in listing}
    for folder, start_file, kind in _LAYOUTS:
        if f"{folder}/{start_file}" in files:
            return kind
    return None


def read_layout(path: str) -> DiscType | None:
    """BLURAY or DVD when the image or disc at `path` carries that tree at its root; None otherwise, including
    when it cannot be read."""
    try:
        return _layout_from_pycdlib(path)
    except Exception as e:  # noqa: BLE001 — pycdlib refuses UDF-only images and unreadable sources
        logger.debug("layout check: pycdlib could not read %s: %s; trying 7z", path, e)
    return _layout_from_listing(path)


async def probe_layout(path: str) -> DiscType | None:
    """`read_layout` in a child process, killed when it outlives `LAYOUT_TIMEOUT_SECONDS` or the caller is
    cancelled; None when it fails or times out. Logs a layout it finds."""
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "arm_ripper.scan.layout",
        path,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        # Its own process group, so a kill also reaches a 7z it started.
        start_new_session=True,
    )
    try:
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=LAYOUT_TIMEOUT_SECONDS)
    except asyncio.TimeoutError:
        logger.warning(
            "layout check of %s took longer than %ss; treating it as having no video layout",
            path,
            LAYOUT_TIMEOUT_SECONDS,
        )
        await _kill(proc)
        return None
    except asyncio.CancelledError:
        await _kill(proc)
        raise
    with contextlib.suppress(ValueError):
        kind = DiscType(stdout.decode().strip())
        if kind in (DiscType.BLURAY, DiscType.DVD):
            logger.info("%s carries a %s layout; classifying as %s with no titles", path, kind.value, kind.value)
            return kind
    return None


async def _kill(proc: asyncio.subprocess.Process) -> None:
    """Kill the child's process group (the child and any 7z it started) and reap the child."""
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(proc.pid, signal.SIGKILL)
    with contextlib.suppress(ProcessLookupError):
        proc.kill()
    await proc.wait()


def main(argv: list[str]) -> int:
    """Print the layout of the source named in `argv` (`bluray`, `dvd`, or nothing)."""
    kind = read_layout(argv[0])
    print(kind.value if kind is not None else "")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
