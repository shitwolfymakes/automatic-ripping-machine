"""`MetadataResult.raw` is the provider's own answer: only the clients that build it
and the two places that store it may read it. Everyone else reads typed fields."""

import ast
import dataclasses
from collections.abc import Iterator
from pathlib import Path

import arm_backend
from arm_backend.metadata.base import MetadataResult

ARM_BACKEND = Path(arm_backend.__file__).parent

ALLOWED = {  # files that may read MetadataResult.raw: the clients, and the two that store it
    "metadata/tmdb.py",
    "metadata/omdb.py",
    "metadata/tvdb.py",
    "metadata/tvmaze.py",
    "metadata/musicbrainz.py",
    "metadata/arm_server.py",
    "identity/sources/thediscdb.py",
    "metadata/identity_payload.py",
    "identity/apply.py",
    "handbrake_schema_store.py",  # record.raw: a schema record, not a MetadataResult
}


def _attribute_nodes(root: Path, name: str) -> Iterator[tuple[str, ast.Attribute]]:
    for path in sorted(root.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and node.attr == name:
                yield path.relative_to(root).as_posix(), node


def test_raw_is_read_only_by_clients_and_storage():
    offenders = [f"{p}:{n.lineno}" for p, n in _attribute_nodes(ARM_BACKEND, "raw") if p not in ALLOWED]
    assert offenders == []


def test_guard_finds_attribute_reads(tmp_path):
    (tmp_path / "mod.py").write_text("x = result.raw\ny = result.other\n", encoding="utf-8")
    assert [(p, n.lineno) for p, n in _attribute_nodes(tmp_path, "raw")] == [("mod.py", 1)]


def test_no_metadata_result_payload_attribute_remains():
    names = {f.name for f in dataclasses.fields(MetadataResult)}
    assert "payload" not in names
    assert "raw" in names
