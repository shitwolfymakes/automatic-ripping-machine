#!/usr/bin/env python3
"""Run the labelled identify corpus (services/backend/tests/identify_corpus) or record a new case.

Run from services/backend:

    uv run python ../../devtools/identify-corpus.py run [--path new] [--case NAME]
    uv run python ../../devtools/identify-corpus.py record --job <job id> --out <dir>

`run` runs every case through the chosen identify path, its provider calls answered from its providers file
(catalog or replay), and prints each case's expected, recorded old and new outcomes with ✓/✗ for the path that ran.

`record` re-identifies a job's stored scan against the live providers, with the backend's database settings and
API keys, and writes the scan, the redacted responses and the result to `<dir>/cases` and `<dir>/providers`; its
`expected` is left for a person to fill in.
"""

from __future__ import annotations

import argparse
import asyncio
import importlib
import os
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

BACKEND = Path(__file__).resolve().parents[1] / "services" / "backend"
sys.path.insert(0, str(BACKEND))

# The identify call goes through the backend's test client, which signs with this service token.
SERVICE_TOKEN = "tok-service"
# Where each path's runner lives, as "module:function".
RUNNERS = {
    "new": "tests.identify_corpus_new_path:run_new_path",
}


def _runner(path: str) -> Any:
    module_name, function = RUNNERS[path].split(":")
    try:
        return getattr(importlib.import_module(module_name), function)
    except ImportError, AttributeError:
        sys.exit(f"no runner for --path {path} yet ({RUNNERS[path]})")


def run(args: argparse.Namespace) -> None:
    os.environ["DATABASE_URL"] = "postgresql://x:x@localhost/x"
    os.environ["ARM_SERVICE_TOKEN"] = SERVICE_TOKEN
    from tests.identify_corpus_harness import TableRow, format_table, load_cases, run_case

    runner = _runner(args.path)
    corpus = Path(args.corpus)
    rows: list[TableRow] = []
    for case in load_cases(corpus / "cases"):
        if args.case and case.name != args.case:
            continue
        outcome = run_case(case, runner, providers_dir=corpus / "providers")
        rows.append((case, case.old, outcome, outcome))
    print(format_table(rows))


def open_session() -> Any:
    """A session on the backend's database (DATABASE_URL)."""
    from arm_backend.db import engine
    from sqlalchemy.ext.asyncio import AsyncSession

    return AsyncSession(engine)


def live_transport() -> Any:
    """The transport the recorder sends provider calls through: the real network."""
    import httpx

    return httpx.AsyncHTTPTransport()


async def _load_job(job_id: str, session: Any) -> tuple[Any, Any, Any]:
    """The job, its drive (None when gone) and the config row."""
    from arm_common import Config, Drive, Job
    from sqlmodel import col, select

    async with session:
        job = (await session.execute(select(Job).where(col(Job.id) == job_id))).scalar_one()
        drive = (await session.execute(select(Drive).where(col(Drive.id) == job.drive_id))).scalar_one_or_none()
        cfg = (await session.execute(select(Config))).scalars().first()
    return job, drive, cfg


def _source_path(drive: Any) -> str | None:
    """The ISO path a virtual drive plays, as the case's `source_name`; None for any other drive."""
    from arm_backend.identify.facts.source_name import drive_source_name

    return drive.source_path if drive is not None and drive_source_name(drive) else None


def _provider_keys(cfg: Any) -> dict[str, dict[str, str]]:
    """The API keys `cfg` holds, as provider settings: {provider id: {key field: key}}."""
    from arm_backend.metadata.providers.registry import specs
    from arm_backend.metadata.providers.settings_model import key_value

    return {s.id: {s.requires_key: key} for s in specs() if s.requires_key is not None and (key := key_value(cfg, s))}


def record(args: argparse.Namespace) -> None:
    os.environ["ARM_SERVICE_TOKEN"] = SERVICE_TOKEN
    from arm_common.schemas import ScanResult
    from tests.identify_corpus_harness import RecordingTransport, write_recorded_case
    from tests.identify_corpus_new_path import run_new_path

    job, drive, cfg = asyncio.run(_load_job(args.job, open_session()))
    scan = ScanResult.model_validate((job.metadata_json or {})["scan_result"])
    source_name = _source_path(drive)
    keys = _provider_keys(cfg)
    now = datetime.now(UTC)
    recorder = RecordingTransport(live_transport())
    outcome = run_new_path(scan, source_name, now, recorder, keys=keys)
    path = write_recorded_case(
        Path(args.out), args.job, scan=scan, source_name=source_name, now=now, recorded=recorder.recorded, old=outcome
    )
    print(f"wrote {path} ({len(recorder.recorded)} responses)")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    run_parser = sub.add_parser("run", help="run the corpus through an identify path")
    run_parser.add_argument("--path", choices=sorted(RUNNERS), default="new")
    run_parser.add_argument("--case", help="only this case")
    run_parser.add_argument("--corpus", default=str(BACKEND / "tests" / "identify_corpus"), help=argparse.SUPPRESS)
    run_parser.set_defaults(handler=run)
    record_parser = sub.add_parser("record", help="record a job's disc as a new case")
    record_parser.add_argument("--job", required=True)
    record_parser.add_argument("--out", required=True)
    record_parser.set_defaults(handler=record)
    args = parser.parse_args(argv)
    args.handler(args)


if __name__ == "__main__":  # pragma: no cover - the script entry point
    main()
