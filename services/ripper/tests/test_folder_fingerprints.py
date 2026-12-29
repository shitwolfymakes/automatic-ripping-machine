"""A disc folder fingerprints like an image of the same files: TheDiscDB's hash and matrix256 agree between a
folder and a UDF image pycdlib builds from that folder's tree."""

from __future__ import annotations

import io
from pathlib import Path

from pycdlib import PyCdlib

from arm_ripper.scan.matrix256_fp import probe_matrix256
from arm_ripper.scan.thediscdb_hash import probe_thediscdb_hash

FILES = {
    "BDMV/index.bdmv": 7,
    "BDMV/STREAM/00001.m2ts": 4096,
    "BDMV/STREAM/00002.m2ts": 2048,
    "BDMV/PLAYLIST/00000.mpls": 100,
    "CERTIFICATE/id.bdmv": 3,
}


def _folder(root: Path) -> Path:
    for relative, size in FILES.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"\0" * size)
    return root


def _udf_image(path: Path) -> Path:
    """A UDF 2.60 + Joliet image of FILES (ISO 9660 names are short placeholders)."""
    iso = PyCdlib()
    iso.new(udf="2.60", joliet=3, interchange_level=3)
    dirs = {"/".join(rel.split("/")[:i]) for rel in FILES for i in range(1, rel.count("/") + 1)}
    for directory in sorted(dirs, key=lambda d: d.count("/")):
        iso.add_directory("/" + directory.upper()[:8], joliet_path="/" + directory, udf_path="/" + directory)
    for n, (relative, size) in enumerate(FILES.items()):
        directory = relative.rpartition("/")[0]
        iso_name = f"/{directory.upper()[:8]}/F{n}.;1"
        iso.add_fp(io.BytesIO(b"\0" * size), size, iso_name, joliet_path="/" + relative, udf_path="/" + relative)
    iso.write(str(path))
    iso.close()
    return path


def test_a_folder_and_a_udf_image_of_its_files_fingerprint_alike(tmp_path: Path) -> None:
    folder = _folder(tmp_path / "folder")
    image = _udf_image(tmp_path / "disc.iso")
    assert probe_thediscdb_hash(str(folder)) == probe_thediscdb_hash(str(image)) is not None
    assert probe_matrix256(str(folder)) == probe_matrix256(str(image)) is not None


def test_a_lower_case_stream_directory_still_hashes(tmp_path: Path) -> None:
    folder = _folder(tmp_path / "folder")
    expected = probe_thediscdb_hash(str(folder))
    (folder / "BDMV" / "STREAM").rename(folder / "BDMV" / "stream")
    assert probe_thediscdb_hash(str(folder)) == expected
