"""matrix256v1 disc fingerprint via the reference `matrix256` library.

The digest itself is computed by the reference implementation (`matrix256`
on PyPI) — this module never reimplements the algorithm. What the spec
deliberately leaves to the caller (SPEC.md §1: mounting and filesystem-view
selection are outside the normative algorithm) is handled here:

1. The disc's tree is enumerated with pycdlib straight off the device or an
   ISO file — the same no-mount pattern as disc_probe's CRC64 and
   thediscdb_hash; the ripper runs without CAP_SYS_ADMIN and never mounts.
   A disc folder is already a mounted view: its tree is walked as it is
   (view "folder"), symlinks skipped as the spec does.
2. The enumerated (path, size) records are materialized as a sparse-file
   skeleton in a temporary directory: every regular file is created at its
   relative path and truncated to its size, which costs no disk (sparse) yet
   reports the exact `st_size` the library hashes. matrix256v1 hashes only
   paths and sizes, never contents, so the skeleton is a faithful input.
3. `matrix256.v1.fingerprint(skeleton_root)` produces the digest.

Filesystem-view selection follows the spec's implementer guidance
(IMPLEMENTERS.md §2): prefer UDF when present — the view desktop kernels
mount for commercial DVD/BD and the one the published corpus was generated
under — then Rock Ridge, then Joliet (the extended views that surface
full-length names, in the Linux kernel's own preference order), then bare
ISO 9660 with `;1` version suffixes stripped as a last resort. The chosen
view is logged with the digest; per the guidance, digests from different
views of the same disc legitimately differ.

Soft-fail everywhere: any error returns None and the fingerprint is simply
absent (a matrix256 miss only ever degrades to today's behavior). Record
names come off the disc and are untrusted: one that is not a plain relative
path is refused with a WARNING, since a real disc never carries one.
"""

from __future__ import annotations

import logging
import os
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, Any

from arm_common.path_containment import safe_join

from arm_ripper.source import is_folder_source

if TYPE_CHECKING:
    from collections.abc import Iterable

logger = logging.getLogger(__name__)

# (view name, pycdlib path keyword, the image method that reports the view), in IMPLEMENTERS.md §2 preference order.
_OPTIONAL_VIEWS: tuple[tuple[str, str, str], ...] = (
    ("udf", "udf_path", "has_udf"),
    ("rock_ridge", "rr_path", "has_rock_ridge"),
    ("joliet", "joliet_path", "has_joliet"),
)
# Plain ISO 9660 is always present, so it is the view of last resort.
_ISO9660_VIEW = ("iso9660", "iso_path")


class UnsafeRecordError(ValueError):
    """A disc-supplied record path that is not a plain relative path inside the skeleton."""


def _skeleton_path(root: Path, relative: str) -> Path:
    """Where `relative` lives under `root`, refusing any name that is not plain.

    An empty, `.` or `..` component (which also covers absolute and
    root-naming paths) is refused outright rather than normalized: `A/../X`
    and `X` would otherwise collapse onto one skeleton file and hash as one
    where the disc listed two. `safe_join` then proves containment.
    """
    if any(part in ("", ".", "..") for part in relative.split("/")):
        raise UnsafeRecordError(f"matrix256 record is not a plain relative path: {relative!r}")
    try:
        return safe_join(root, relative)
    except ValueError as e:
        raise UnsafeRecordError(str(e)) from None


def fingerprint_records(records: Iterable[tuple[str, int]]) -> str:
    """matrix256v1 digest of (relative path, size) records, computed by the
    reference library against a sparse skeleton of the records.

    Every record becomes an empty file truncated to its size under a
    temporary root (sparse: no disk is consumed, `st_size` is exact), and
    the digest is `matrix256.v1.fingerprint` of that root. Path text
    (Unicode normalization, undecodable bytes) round-trips through the
    filesystem unaltered on Linux, so the library sees the same names
    pycdlib enumerated. Raises OSError on unmaterializable paths, and
    UnsafeRecordError on a name that is not a plain relative path (names
    come off the disc and are untrusted: a `..` or absolute name would
    otherwise truncate a file elsewhere), before that record touches the
    filesystem; the probe wrapper soft-fails.
    """
    from matrix256 import v1  # type: ignore[import-untyped]  # lazy: off the hot path

    with tempfile.TemporaryDirectory(prefix="arm-matrix256-") as tmp:
        root = Path(tmp).resolve()
        for relative, size in records:
            target = _skeleton_path(root, relative)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.touch()
            os.truncate(target, size)
        digest: str = v1.fingerprint(root)
    return digest


def _choose_view(iso: Any) -> tuple[str, str]:
    """Pick the filesystem view to walk, per IMPLEMENTERS.md §2 preference; plain ISO 9660 is the fallback."""
    for view, key, has_view in _OPTIONAL_VIEWS:
        try:
            if getattr(iso, has_view)():
                return view, key
        except Exception:  # noqa: BLE001 — a broken descriptor: try the next view
            continue
    return _ISO9660_VIEW


def _is_symlink(record: Any) -> bool:
    """True when the view's record marks a symbolic link (spec §2.1 skips
    them). Not every namespace can answer (plain ISO 9660 has no symlinks);
    an inconclusive record counts as a regular entry."""
    try:
        return bool(record.is_symlink())
    except Exception:  # noqa: BLE001 — namespace without symlink metadata
        return False


def _hashed_path(full: str, view: str) -> str:
    """The path matrix256 hashes for a file at pycdlib path `full`: relative to the root, and stripped of its
    `;1` version suffix on the plain ISO 9660 view.
    """
    relative = full.lstrip("/")
    if view == "iso9660":
        # Bare ISO 9660 names carry `;1` version suffixes the kernel
        # never shows on a mount; strip them from the hashed path
        # (the pycdlib lookup still needs the raw name).
        relative = relative.split(";", 1)[0]
    return relative


def _collect_from_iso(iso: Any) -> tuple[list[tuple[str, int]], str]:
    """Walk the opened pycdlib image's preferred view into (relative path,
    size) records for every regular file. Returns (records, view name)."""
    view, key = _choose_view(iso)
    records: list[tuple[str, int]] = []
    for dirpath, _dirnames, filenames in iso.walk(**{key: "/"}):
        prefix = dirpath if dirpath.endswith("/") else dirpath + "/"
        for name in filenames:
            full = prefix + name
            record = iso.get_record(**{key: full})
            if _is_symlink(record):
                continue
            records.append((_hashed_path(full, view), record.get_data_length()))
    return records, view


def collect_tree_records(source_path: str) -> tuple[list[tuple[str, int]], str]:
    """Read the full-tree (path, size) records from a device or ISO path."""
    from pycdlib import PyCdlib  # lazy: keep import cost off the hot path

    iso = PyCdlib()
    iso.open(source_path)
    try:
        return _collect_from_iso(iso)
    finally:
        iso.close()


def collect_folder_records(folder: str) -> list[tuple[str, int]]:
    """(path relative to `folder`, size) of every regular file in a disc folder's tree; symlinks are skipped."""
    root = Path(folder)
    records: list[tuple[str, int]] = []
    for dirpath, _dirnames, filenames in os.walk(root):
        for name in filenames:
            path = Path(dirpath) / name
            if path.is_file() and not path.is_symlink():
                records.append((path.relative_to(root).as_posix(), path.stat().st_size))
    return records


def _collect_records(source_path: str) -> tuple[list[tuple[str, int]], str] | None:
    """(records, view name) for the source's file tree: a disc folder's own tree (view "folder"), the pycdlib walk,
    or a 7-Zip listing (view "udf-7z") when pycdlib refuses the image; None when 7-Zip lists nothing either.
    """
    if is_folder_source(source_path):
        return collect_folder_records(source_path), "folder"
    try:
        return collect_tree_records(source_path)
    except Exception as e:  # noqa: BLE001 — pycdlib refuses UDF-only images (no ISO 9660 PVD)
        logger.debug("matrix256 pycdlib walk failed for %s: %s; trying 7z", source_path, e)
        from arm_ripper.scan import udf_image

        udf_records = udf_image.list_files(source_path)
        return (udf_records, "udf-7z") if udf_records else None


def probe_matrix256(source_path: str) -> str | None:
    """Compute the matrix256v1 fingerprint for a device, ISO or disc folder path. Never raises.

    Returns None when the source has no readable filesystem or no regular
    files — an empty tree technically has a spec digest (SHA-256 of nothing),
    but emitting it would make every unreadable disc "match" every other, so
    like thediscdb we never fingerprint nothing.
    """
    try:
        collected = _collect_records(source_path)
        if collected is None:
            return None
        records, view = collected
        if not records:
            return None
        digest = fingerprint_records(records)
        logger.info("matrix256 view=%s files=%d source=%s", view, len(records), source_path)
    except UnsafeRecordError as e:
        # Not an unreadable disc: the tree tried to name a path outside the skeleton.
        logger.warning("matrix256 refused a hostile disc tree on %s: %s", source_path, e)
        return None
    except Exception as e:  # noqa: BLE001 — pycdlib / OS errors, a few flavors
        logger.debug("matrix256 probe failed for %s: %s", source_path, e)
        return None
    return digest
