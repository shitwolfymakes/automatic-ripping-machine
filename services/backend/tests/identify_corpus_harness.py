"""Replay harness for the labelled identify corpus in `tests/identify_corpus/`.

A case is a scan plus the identity a person wrote down for it; its providers file answers the identify path's
provider calls, either as a catalog of works served the way the providers search (`"mode": "catalog"`) or as
recorded responses replayed exactly (`"mode": "replay"`). `run_case` answers any runner that turns a scan into a
`CorpusOutcome` from those files, so different identify paths can be compared against the same expected identities.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
from arm_common.schemas import ScanResult

from tests.identify_corpus_catalog import Catalog, CatalogTransport, Work

CORPUS_DIR = Path(__file__).resolve().parent / "identify_corpus"
CASES_DIR = CORPUS_DIR / "cases"
PROVIDERS_DIR = CORPUS_DIR / "providers"

# Provider host -> the service name a recorded request key starts with.
SERVICE_HOSTS: dict[str, str] = {
    "api.themoviedb.org": "tmdb",
    "www.omdbapi.com": "omdb",
    "api4.thetvdb.com": "tvdb",
    "api.tvmaze.com": "tvmaze",
    "musicbrainz.org": "musicbrainz",
}
# Query parameters that carry an API key: left out of every request key.
SECRET_PARAMS = frozenset({"api_key", "apikey"})
# Response body fields that carry a credential (TVDB's login token): replaced before a response is stored.
SECRET_BODY_FIELDS = frozenset({"token"})
REDACTED = "redacted"


def request_key(request: httpx.Request) -> str:
    """`"<service> <METHOD> <path>?<sorted query without keys>"`, the key a provider response is stored under."""
    service = SERVICE_HOSTS.get(request.url.host, request.url.host)
    params: list[tuple[str, Any]] = sorted(
        (k, v) for k, v in request.url.params.multi_items() if k.lower() not in SECRET_PARAMS
    )
    query = str(httpx.QueryParams(params))
    return f"{service} {request.method} {request.url.path}?{query}"


def redact_body(body: Any) -> Any:
    """`body` with every credential field's value replaced, at any depth."""
    if isinstance(body, dict):
        return {k: REDACTED if k in SECRET_BODY_FIELDS else redact_body(v) for k, v in body.items()}
    if isinstance(body, list):
        return [redact_body(v) for v in body]
    return body


# Words that only appear where a credential was stored, and the shape of a 32-hex API key.
SECRET_WORDS = ("api_key", "apikey", "Authorization")
HEX_KEY = re.compile(r"\b[0-9a-fA-F]{32}\b")


def _replay_findings(responses: Mapping[str, Any]) -> list[str]:
    found = [f"key {key}" for key in responses if HEX_KEY.search(key.partition("?")[2])]
    for key, recorded in responses.items():
        if json.dumps(recorded["body"]).replace(f'"token": "{REDACTED}"', "").count('"token"'):
            found.append(f"token in {key}")
    return found


def secret_findings(path: Path) -> list[str]:
    """Every credential-looking thing in a corpus file: a secret word anywhere, a 32-hex value in a catalog or in
    a replayed request's query, an unredacted token in a replayed body."""
    text = path.read_text()
    found = [f"word {word}" for word in SECRET_WORDS if word in text]
    data = json.loads(text)
    if isinstance(data, dict) and data.get("mode") == "replay":
        return found + _replay_findings(data["responses"])
    if isinstance(data, dict) and data.get("mode") == "catalog":
        found += [f"hex {value}" for value in HEX_KEY.findall(text)]
    return found


class ReplayTransport(httpx.AsyncBaseTransport):
    """Answers each request from recorded responses; a request with no recording gets a 404 and is kept in `misses`."""

    def __init__(self, responses: Mapping[str, Mapping[str, Any]]) -> None:
        self.responses = responses
        self.misses: list[str] = []

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        key = request_key(request)
        recorded = self.responses.get(key)
        if recorded is None:
            self.misses.append(key)
            return httpx.Response(404, json={}, request=request)
        return httpx.Response(recorded["status"], json=recorded["body"], request=request)


ProviderTransport = ReplayTransport | CatalogTransport


def _catalog_transport(data: Mapping[str, Any]) -> ProviderTransport:
    return CatalogTransport(Catalog([Work.from_json(w) for w in data["works"]]), request_key)


def _replay_transport(data: Mapping[str, Any]) -> ProviderTransport:
    return ReplayTransport(data["responses"])


# A providers file's `mode`: a catalog of works served like the providers, or recorded responses replayed exactly.
PROVIDER_MODES: dict[str, Callable[[Mapping[str, Any]], ProviderTransport]] = {
    "catalog": _catalog_transport,
    "replay": _replay_transport,
}


def providers_transport(path: Path) -> ProviderTransport:
    """The transport that answers provider calls from the providers file at `path`."""
    data = json.loads(path.read_text())
    return PROVIDER_MODES[data["mode"]](data)


class RecordingTransport(httpx.AsyncBaseTransport):
    """Passes each request to `inner` and keeps its response, credentials redacted, under its request key."""

    def __init__(self, inner: httpx.AsyncBaseTransport) -> None:
        self.inner = inner
        self.recorded: dict[str, dict[str, Any]] = {}

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        response = await self.inner.handle_async_request(request)
        content = await response.aread()
        try:
            body = json.loads(content) if content else None
        except ValueError:
            body = content.decode(errors="replace")
        self.recorded[request_key(request)] = {"status": response.status_code, "body": redact_body(body)}
        return httpx.Response(response.status_code, headers=response.headers, content=content, request=request)


@dataclass(frozen=True)
class CorpusOutcome:
    """What an identify path decided for one disc: `apply` a work, `hold` it for review (with the rows offered,
    best first; an expected shortlist is sorted by year), or `miss`. `episode_order` lists `[ref, season, episode]`
    for every placed title, by season and episode. `placement_holds` maps each placement claim source to its hold
    reasons (empty for a placement that applies on its own)."""

    decision: str
    work: dict[str, Any] | None = None
    season: int | None = None
    disc: int | None = None
    episode_order: list[list[Any]] | None = None
    shortlist: list[dict[str, Any]] | None = None
    placement_holds: dict[str, list[str]] | None = None
    # Requests the providers file had no response for; not part of the outcome itself.
    misses: tuple[str, ...] = field(default=(), compare=False)

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> CorpusOutcome:
        return cls(
            decision=data["decision"],
            work=data.get("work"),
            season=data.get("season"),
            disc=data.get("disc"),
            episode_order=data.get("episode_order"),
            shortlist=data.get("shortlist"),
            placement_holds=data.get("placement_holds"),
        )

    def to_json(self) -> dict[str, Any]:
        return {
            "decision": self.decision,
            "work": self.work,
            "season": self.season,
            "disc": self.disc,
            "episode_order": self.episode_order,
            "shortlist": self.shortlist,
            "placement_holds": self.placement_holds,
        }


@dataclass(frozen=True)
class CorpusCase:
    name: str
    now: datetime
    source_name: str | None
    scan: ScanResult
    providers: str
    expected: CorpusOutcome
    old: CorpusOutcome | None
    path: Path


Runner = Callable[[ScanResult, str | None, datetime, httpx.AsyncBaseTransport], CorpusOutcome]


def load_case(path: Path) -> CorpusCase:
    data = json.loads(path.read_text())
    return CorpusCase(
        name=data["name"],
        now=datetime.fromisoformat(data["now"]),
        source_name=data.get("source_name"),
        scan=ScanResult.model_validate(data["scan"]),
        providers=data["providers"],
        expected=CorpusOutcome.from_json(data["expected"]),
        old=CorpusOutcome.from_json(data["old"]) if data.get("old") else None,
        path=path,
    )


def load_cases(directory: Path = CASES_DIR) -> list[CorpusCase]:
    """Every case in `directory`, by name."""
    return [load_case(path) for path in sorted(directory.glob("*.json"))]


def run_case(case: CorpusCase, runner: Runner, providers_dir: Path = PROVIDERS_DIR) -> CorpusOutcome:
    """`runner`'s outcome for `case`, its provider calls answered from the case's providers file."""
    transport = providers_transport(providers_dir / case.providers)
    outcome = runner(case.scan, case.source_name, case.now, transport)
    return replace(outcome, misses=tuple(transport.misses))


def write_recorded_case(
    out_dir: Path,
    name: str,
    *,
    scan: ScanResult,
    source_name: str | None,
    now: datetime,
    recorded: Mapping[str, Any],
    old: CorpusOutcome,
) -> Path:
    """Write a recorded disc as `cases/<name>.json` and `providers/<name>.json` under `out_dir`. Its `expected`
    is left empty: a person writes it before the case joins the corpus."""
    (out_dir / "cases").mkdir(parents=True, exist_ok=True)
    (out_dir / "providers").mkdir(parents=True, exist_ok=True)
    providers = out_dir / "providers" / f"{name}.json"
    body = {"mode": "replay", "responses": dict(sorted(recorded.items()))}
    providers.write_text(json.dumps(body, indent=1, ensure_ascii=False) + "\n")
    case = {
        "name": name,
        "now": now.isoformat(),
        "source_name": source_name,
        "expected_confidence": "check",
        "scan": scan.model_dump(mode="json", exclude_defaults=True),
        "providers": providers.name,
        "expected": None,
        "old": old.to_json(),
    }
    path = out_dir / "cases" / f"{name}.json"
    path.write_text(json.dumps(case, indent=2, ensure_ascii=False) + "\n")
    return path


# --- the comparison table ------------------------------------------------------------------------------------------


def _work_text(work: Mapping[str, Any]) -> str:
    return f"{work['title']} ({work['year']}) {work['kind']}"


def _episodes_text(order: list[list[Any]]) -> str:
    return " ".join(f"{str(ref).removesuffix('.mpls')}:{season}x{episode}" for ref, season, episode in order)


def describe(outcome: CorpusOutcome | None) -> str:
    """One line for a table cell: decision, work or shortlist, season/disc and the placed episodes."""
    if outcome is None:
        return "-"
    parts = [outcome.decision]
    if outcome.work:
        parts.append(_work_text(outcome.work))
    if outcome.shortlist:
        parts.append("[" + " | ".join(_work_text(w) for w in outcome.shortlist) + "]")
    if outcome.season is not None or outcome.disc is not None:
        parts.append(f"S{outcome.season}D{outcome.disc}")
    if outcome.episode_order:
        parts.append(_episodes_text(outcome.episode_order))
    if outcome.placement_holds:
        parts.append(_holds_text(outcome.placement_holds))
    return " ".join(parts)


def _holds_text(holds: Mapping[str, list[str]]) -> str:
    """`holds[tmdb:ambiguous tvdb:-]`: each placement source by its last id part, `-` when it holds nothing."""
    cells = (f"{source.rsplit(':', 1)[-1]}:{','.join(reasons) or '-'}" for source, reasons in sorted(holds.items()))
    return "holds[" + " ".join(cells) + "]"


def _work_key(work: Mapping[str, Any]) -> tuple[Any, Any, Any]:
    return work.get("title"), work.get("year"), work.get("kind")


def _offers(expected: list[dict[str, Any]], actual: list[dict[str, Any]] | None) -> bool:
    """Every expected row is offered and the best offered row is one of them."""
    if not actual:
        return False
    wanted = {_work_key(w) for w in expected}
    return wanted <= {_work_key(w) for w in actual} and _work_key(actual[0]) in wanted


def meets(expected: CorpusOutcome, actual: CorpusOutcome | None) -> bool:
    """Whether `actual` is what `expected` asks for. A hold's shortlist need not be exactly the expected rows:
    it meets them when it offers every expected row and its best row is one of them (other close rows may
    follow). Everything else must be equal."""
    if actual is None:
        return False
    if expected.decision != "hold" or not expected.shortlist:
        return actual == expected
    same_rest = replace(actual, shortlist=expected.shortlist) == expected
    return same_rest and _offers(expected.shortlist, actual.shortlist)


def mark(expected: CorpusOutcome, actual: CorpusOutcome | None) -> str:
    return "✓" if meets(expected, actual) else "✗"


TableRow = tuple[CorpusCase, CorpusOutcome | None, CorpusOutcome | None, CorpusOutcome | None]


def format_table(rows: Sequence[TableRow]) -> str:
    """The comparison table: one block per case with its expected, old and new outcomes, and ✓/✗ for the
    path that ran (new when it ran, else old)."""
    lines: list[str] = []
    for case, old, new, ran in rows:
        lines.append(f"{mark(case.expected, ran)} {case.name}")
        lines.append(f"    expected: {describe(case.expected)}")
        lines.append(f"    old:      {describe(old)}")
        lines.append(f"    new:      {describe(new)}")
        if ran is not None and ran.misses:
            lines.append(f"    misses:   {len(ran.misses)} unrecorded request(s): {ran.misses[0]}")
    passed = sum(1 for case, _, _, ran in rows if meets(case.expected, ran))
    lines.append(f"{passed}/{len(rows)} match expected")
    return "\n".join(lines)
