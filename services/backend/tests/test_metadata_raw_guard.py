"""`ProviderRecord.ref.raw` is the provider's own answer: only the modules that read it
back out may touch it. Everyone else reads typed fields."""

import ast
import dataclasses
from collections.abc import Iterator
from pathlib import Path

import arm_backend
from arm_backend.metadata.base import ProviderRecord, ProviderRef

ARM_BACKEND = Path(arm_backend.__file__).parent

ALLOWED = {  # files that may read ProviderRecord.ref.raw
    "metadata/providers/tmdb/client.py",
    "metadata/identity_payload.py",
    "identity/apply.py",
    "handbrake_schema_store.py",  # record.raw: a schema record, not a ProviderRecord
}


def _is_getattr_read(node: ast.AST, name: str) -> bool:
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "getattr"
        and len(node.args) >= 2
        and isinstance(node.args[1], ast.Constant)
        and node.args[1].value == name
    )


def _attribute_nodes(root: Path, name: str) -> Iterator[tuple[str, ast.Attribute | ast.Call]]:
    for path in sorted(root.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and node.attr == name:
                yield path.relative_to(root).as_posix(), node
            elif _is_getattr_read(node, name):
                yield path.relative_to(root).as_posix(), node


def test_raw_is_read_only_by_the_allowed_modules():
    offenders = [f"{p}:{n.lineno}" for p, n in _attribute_nodes(ARM_BACKEND, "raw") if p not in ALLOWED]
    assert offenders == []


def test_guard_finds_attribute_reads(tmp_path):
    (tmp_path / "mod.py").write_text(
        'x = result.raw\ny = result.other\nz = getattr(result, "raw", None)\n', encoding="utf-8"
    )
    assert [(p, n.lineno) for p, n in _attribute_nodes(tmp_path, "raw")] == [("mod.py", 1), ("mod.py", 3)]


def test_the_raw_payload_lives_on_the_provider_ref():
    names = {f.name for f in dataclasses.fields(ProviderRecord)}
    assert not {"payload", "raw"} & names
    assert "raw" in {f.name for f in dataclasses.fields(ProviderRef)}
