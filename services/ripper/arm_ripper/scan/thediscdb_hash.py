"""TheDiscDB ContentHash: MD5 over stream-file sizes, read via pycdlib (or
7-Zip for a UDF-only disc), or off a disc folder's files.

Mirrors ImportBuddy's DiskContentHash.cs + HashingExtensions.cs exactly:
Blu-ray/UHD hashes `BDMV/STREAM/*.m2ts`; DVD hashes ALL files under
`VIDEO_TS/`; files are sorted by name ascending; each file's size is fed to
MD5 as 8 little-endian bytes. Reads the UDF/ISO tree straight from the block
device (or an ISO file) — same no-mount pattern as disc_probe's CRC64 — or
lists a disc folder's BDMV/STREAM (or VIDEO_TS) directory.

Soft-fail everywhere: any error returns None and the fingerprint is simply
absent (a TheDiscDB miss can only ever degrade to today's behavior).
"""

from __future__ import annotations

import hashlib
import logging
import struct
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from arm_ripper.source import is_folder_source

logger = logging.getLogger(__name__)


def compute_content_hash(sizes: Sequence[int]) -> str | None:
    """MD5 over each size as 8-byte little-endian, uppercase hex.

    Sizes must already be in filename order. Returns None for an empty list
    (never emit MD5-of-nothing — it would collide across all empty discs).
    """
    if not sizes:
        return None
    md5 = hashlib.md5()
    for size in sizes:
        md5.update(struct.pack("<q", size))
    return md5.hexdigest().upper()


def _clean_iso_name(name: str) -> str:
    """Strip ISO9660 `;1` version suffixes; UDF names pass through."""
    return name.split(";", 1)[0]


def _file_entry(child: Any) -> tuple[str, int]:
    """(name, size) of one pycdlib directory entry, its name decoded and stripped of any ISO `;1` version suffix."""
    return _clean_iso_name(child.file_identifier().decode("utf-8", "replace")), child.get_data_length()


def _hash_from_listing(files: list[tuple[str, int]]) -> str | None:
    """Hash a (name, size) listing: sort by name, hash sizes. No filtering —
    the caller decides the file set."""
    ordered = sorted(files, key=lambda item: item[0])
    return compute_content_hash([size for _, size in ordered])


def _files_in(listing: list[tuple[str, int]], directory: str) -> list[tuple[str, int]]:
    """(basename, size) for the files directly inside `directory` of a 7z
    listing of relative paths; the directory match ignores case."""
    prefix = directory.lower().rstrip("/") + "/"
    out: list[tuple[str, int]] = []
    for path, size in listing:
        if path.lower().startswith(prefix) and "/" not in path[len(prefix) :]:
            out.append((path[len(prefix) :], size))
    return out


def collect_hash_files_udf(source_path: str) -> list[tuple[str, int]] | None:
    """The same file set as `collect_hash_files`, from a 7-Zip listing: the
    fallback for a UDF-only disc that pycdlib refuses (no ISO 9660 PVD)."""
    from arm_ripper.scan import udf_image

    listing = udf_image.list_files(source_path)
    if not listing:
        return None
    m2ts = [(n, s) for n, s in _files_in(listing, "BDMV/STREAM") if n.lower().endswith(".m2ts")]
    if m2ts:
        return m2ts
    return _files_in(listing, "VIDEO_TS") or None


def _bd_stream_files(iso: Any) -> list[tuple[str, int]]:
    """(name, size) of the `.m2ts` files in the UDF `/BDMV/STREAM` directory; empty when the disc has no UDF tree,
    no STREAM directory, or no `.m2ts` in it.
    """
    try:
        listing = [
            _file_entry(child)
            for child in iso.list_children(udf_path="/BDMV/STREAM")
            if child is not None and not child.is_dir()
        ]
        return [(n, s) for n, s in listing if n.lower().endswith(".m2ts")]
    except Exception:  # noqa: BLE001 — no UDF / no BDMV: fall through to DVD
        return []


def _dvd_files(iso: Any) -> list[tuple[str, int]] | None:
    """(name, size) of every file in `/VIDEO_TS`, read from the ISO 9660 tree and else the UDF one; None when
    neither namespace has the directory (CD, data disc).
    """
    for kwargs in ({"iso_path": "/VIDEO_TS"}, {"udf_path": "/VIDEO_TS"}):
        try:
            return [
                _file_entry(child)
                for child in iso.list_children(**kwargs)
                if child is not None and not child.is_dir() and not child.is_dot() and not child.is_dotdot()
            ]
        except Exception:  # noqa: BLE001 — try next namespace
            continue
    return None


def collect_hash_files(source_path: str) -> list[tuple[str, int]] | None:
    """Read the hashable file set from a device or ISO path via pycdlib.

    Blu-ray/UHD: `/BDMV/STREAM/*.m2ts` (UDF). DVD: every file in `/VIDEO_TS`
    (ISO9660/UDF). Returns None when neither directory exists (CD, data disc).
    """
    from pycdlib import PyCdlib  # lazy: keep import cost off the hot path

    iso = PyCdlib()
    iso.open(source_path)
    try:
        # Blu-ray first: UDF filesystem, STREAM directory.
        m2ts = _bd_stream_files(iso)
        if m2ts:
            return m2ts
        return _dvd_files(iso)
    finally:
        iso.close()


def _folder_files(directory: Path) -> list[tuple[str, int]]:
    """(name, size) of the regular files directly inside `directory`; empty when it does not exist."""
    if not directory.is_dir():
        return []
    return [(entry.name, entry.stat().st_size) for entry in directory.iterdir() if entry.is_file()]


def _subdir(parent: Path, *names: str) -> Path:
    """`parent` / `names`, each name matched ignoring case (the 7-Zip listing ignores it too); the exact path when a
    level has no such directory."""
    path = parent
    for name in names:
        found = (
            next((d for d in path.iterdir() if d.is_dir() and d.name.lower() == name.lower()), None)
            if path.is_dir()
            else None
        )
        path = found if found is not None else path / name
    return path


def collect_hash_files_folder(folder: str) -> list[tuple[str, int]] | None:
    """The same file set as `collect_hash_files`, from a disc folder: `BDMV/STREAM/*.m2ts`, else every file in
    `VIDEO_TS`; None when neither has a file. Directory names match ignoring case."""
    root = Path(folder)
    m2ts = [(n, s) for n, s in _folder_files(_subdir(root, "BDMV", "STREAM")) if n.lower().endswith(".m2ts")]
    if m2ts:
        return m2ts
    return _folder_files(_subdir(root, "VIDEO_TS")) or None


def _image_hash_files(source_path: str) -> list[tuple[str, int]] | None:
    """The hashable file set of a device or ISO: the pycdlib walk, or a 7-Zip listing when pycdlib refuses it."""
    try:
        return collect_hash_files(source_path)
    except Exception as e:  # noqa: BLE001 — pycdlib refuses UDF-only images (no ISO 9660 PVD)
        logger.debug("thediscdb pycdlib walk failed for %s: %s; trying 7z", source_path, e)
        return collect_hash_files_udf(source_path)


def probe_thediscdb_hash(source_path: str) -> str | None:
    """Compute the ContentHash for a device, ISO or disc folder path. Never raises."""
    try:
        if is_folder_source(source_path):
            files = collect_hash_files_folder(source_path)
        else:
            files = _image_hash_files(source_path)
        if not files:
            return None
        return _hash_from_listing(files)
    except Exception as e:  # noqa: BLE001 — struct.error on out-of-range sizes, 7z surprises
        logger.info("thediscdb hash probe failed for %s: %s", source_path, e)
        return None
