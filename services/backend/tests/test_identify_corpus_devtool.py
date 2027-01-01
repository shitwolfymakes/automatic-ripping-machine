"""devtools/identify-corpus.py: `run` over a corpus directory and `record` of a job, driven through `main`."""

from __future__ import annotations

import importlib.util
import json
import shutil
from pathlib import Path
from types import ModuleType
from typing import Any

import httpx
import pytest
from arm_common import Config, DiscType, Drive, DriveKind, Job, JobStatus
from arm_common.schemas import ScanResult
from sqlalchemy.ext.asyncio import AsyncSession

from tests._fakes import FakeSession
from tests.identify_corpus_harness import CORPUS_DIR, CorpusOutcome, load_cases

DEVTOOL = Path(__file__).resolve().parents[3] / "devtools" / "identify-corpus.py"
CASE = "movie_1917"


def _devtool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("identify_corpus_devtool", DEVTOOL)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def fixed_runner(*_args: Any) -> CorpusOutcome:
    return CorpusOutcome(decision="miss")


def _corpus(tmp_path: Path) -> Path:
    case = load_cases()[0].path.parent / f"{CASE}.json"
    (tmp_path / "cases").mkdir()
    shutil.copy(case, tmp_path / "cases" / case.name)
    shutil.copytree(CORPUS_DIR / "providers", tmp_path / "providers")
    return tmp_path


def test_run_prints_the_table_and_leaves_the_case_alone(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    devtool = _devtool()
    corpus = _corpus(tmp_path)
    before = (corpus / "cases" / f"{CASE}.json").read_text()
    devtool.main(["run", "--corpus", str(corpus)])
    out = capsys.readouterr().out
    assert out.splitlines()[0] == f"✓ {CASE}" and out.strip().endswith("1/1 match expected")
    assert (corpus / "cases" / f"{CASE}.json").read_text() == before


def test_run_one_case_with_another_runner(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    devtool = _devtool()
    corpus = _corpus(tmp_path)
    monkeypatch.setitem(devtool.RUNNERS, "new", "tests.test_identify_corpus_devtool:fixed_runner")
    devtool.main(["run", "--corpus", str(corpus), "--path", "new"])
    devtool.main(["run", "--corpus", str(corpus), "--case", "nothing"])
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == f"✗ {CASE}" and lines[3] == "    new:      miss"
    assert lines[-1] == "0/0 match expected"


@pytest.mark.parametrize("runner", ["tests.no_such_module:run", "tests.test_identify_corpus_devtool:missing"])
def test_a_path_with_no_runner_exits(monkeypatch: pytest.MonkeyPatch, runner: str) -> None:
    devtool = _devtool()
    monkeypatch.setitem(devtool.RUNNERS, "new", runner)
    with pytest.raises(SystemExit, match="no runner for --path new yet"):
        devtool.main(["run", "--path", "new"])


def _job_db(drive: Drive | None) -> FakeSession:
    scan = ScanResult(disc_type=DiscType.DVD, volume_label="FRIENDS_S1_DISC2")
    db = FakeSession()
    db.rows["jobs"] = [
        Job(
            id="job_1",
            drive_id="drv_x",
            disc_type=DiscType.DVD,
            status=JobStatus.RIPPED,
            metadata_json={"scan_result": scan.model_dump(mode="json")},
        )
    ]
    db.rows["drives"] = [drive] if drive else []
    db.rows["config"] = [Config(id=1, provider_settings={"tmdb": {"api_key": "real-tmdb"}, "tvdb": {"api_key": None}})]
    return db


@pytest.mark.parametrize(
    ("drive", "source_name"),
    [
        (
            Drive(id="drv_x", hostname="h", device_path="", kind=DriveKind.VIRTUAL, source_path="tv/Friends.iso"),
            "tv/Friends.iso",
        ),
        (Drive(id="drv_x", hostname="h", device_path="/dev/sr0"), None),
        (None, None),
    ],
)
def test_record_writes_the_scan_responses_and_old_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, drive: Drive | None, source_name: str | None
) -> None:
    devtool = _devtool()
    seen: list[httpx.Request] = []

    def provider(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"results": [], "data": {"token": "eyJ"}})

    monkeypatch.setattr(devtool, "open_session", lambda: _job_db(drive))
    monkeypatch.setattr(devtool, "live_transport", lambda: httpx.MockTransport(provider))
    devtool.main(["record", "--job", "job_1", "--out", str(tmp_path)])
    case = json.loads((tmp_path / "cases" / "job_1.json").read_text())
    assert (case["source_name"], case["expected"], case["old"]["decision"]) == (source_name, None, "miss")
    providers = json.loads((tmp_path / "providers" / "job_1.json").read_text())
    assert providers["mode"] == "replay" and providers["responses"]
    assert "eyJ" not in json.dumps(providers)
    # The job's own keys reach the providers (TMDb takes its key as a query parameter or a bearer token).
    assert any("real-tmdb" in str(r.url) + r.headers.get("authorization", "") for r in seen)


async def test_the_database_session_is_the_backends() -> None:
    session = _devtool().open_session()
    assert isinstance(session, AsyncSession)
    await session.close()
    assert isinstance(_devtool().live_transport(), httpx.AsyncHTTPTransport)
