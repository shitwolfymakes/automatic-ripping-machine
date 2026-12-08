import asyncio
import contextvars
import logging
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone

import httpx

from arm_backend.external_http import (
    DEFAULT_TIMEOUT_S,
    ExternalHttp,
    LookupError,
    LookupMiss,
    LookupTimeout,
    call_deadline,
)
from arm_backend.metadata.base import LookupNoMatch, MatchKind, MetadataResult
from arm_backend.metadata.match.evidence import TITLE_SOURCES, DiscEvidence, evidence_from_scan
from arm_backend.metadata.match.retrieve import Outcome, Retriever, Step, plan_kinds
from arm_backend.metadata.match.run import explain_exact, identify_weighted
from arm_backend.metadata.source_selection import fingerprint_sources, online_source_ids, sources_for
from arm_backend.metadata.sources import Kind, OnlineSource, capability
from arm_backend.metadata.tmdb import TMDBClient
from arm_common import Config, DiscType, ExternalService, IdentifyAttemptOutcome, IdentifyAttemptStep, MediaType
from arm_common.schemas import IdentifyAttempt, IdentifyMatch, ScanResult, SuggestionCandidate

logger = logging.getLogger("arm_backend.metadata.dispatcher")

# A call's own deadline is PROVIDER_TIMEOUT_SECONDS; the safety net around it
# only fires for a provider that ignores its deadline.
PROVIDER_TIMEOUT_SECONDS = DEFAULT_TIMEOUT_S

SAFETY_SLACK_S = 1.0

DISPATCH_TIMEOUT_SECONDS = 25.0

# Which id of a candidate each source's `details` takes (OMDb takes the IMDb id).
_DETAIL_ID_KEYS = {"tmdb": "tmdb", "omdb": "imdb", "tvdb": "tvdb", "tvmaze": "tvmaze"}


@dataclass
class _AttemptLog:
    """One identify call's attempts."""

    attempts: list[IdentifyAttempt] = field(default_factory=list)


# The current identify call's log. A context variable, not an attribute of the
# shared dispatcher: each request handler runs in its own asyncio task with its
# own copy of the context, so two discs identified at once never see (or
# suppress) each other's attempts.
_attempt_log: contextvars.ContextVar[_AttemptLog | None] = contextvars.ContextVar("identify_attempt_log", default=None)


@dataclass(frozen=True)
class Identification:
    """What one identify concluded: the hit to apply (None for a shortlist or a miss) and, for a video disc,
    the weighted search's breakdown of why (`metadata_json.identify_match`)."""

    result: MetadataResult | None
    match: IdentifyMatch | None = None


class MetadataDispatcher:
    def __init__(
        self,
        http: httpx.AsyncClient,
        services: dict[ExternalService, ExternalHttp],
        sources: Mapping[str, OnlineSource],
    ) -> None:
        self._http = http
        self._services = services
        self._sources: dict[str, OnlineSource] = dict(sources)
        # One retriever, so its one-hour answer cache serves every identify.
        self._retriever = Retriever(self._sources, timeout=PROVIDER_TIMEOUT_SECONDS, on_attempt=self._on_attempt)

    @property
    def last_attempts(self) -> list[IdentifyAttempt]:
        """The attempts of the identify / identify_from_imdb call last made in
        the caller's context (task). Each call starts a fresh list in its own
        context (see `_attempt_log`), so concurrent identifies on this shared
        dispatcher are isolated; read it in the same task, after (or while
        cancelling) the call."""
        log = _attempt_log.get()
        return log.attempts if log is not None else []

    @property
    def sources(self) -> Mapping[str, OnlineSource]:
        """The online-source registry (shared with the metadata routes)."""
        return self._sources

    async def aclose(self) -> None:
        await self._http.aclose()

    async def identify(
        self, scan: ScanResult, cfg: Config, *, hint_ids: Collection[str] = TITLE_SOURCES, iso_name: str | None = None
    ) -> Identification:
        """Identify a disc. `hint_ids`: the enabled disc-hint sources (`bd_title`, `iso_name`, `label`); a
        disabled one contributes no text to the weighted search. `iso_name`: an ISO rip's file name."""
        self._reset_attempts()
        if scan.disc_type in (DiscType.DATA, DiscType.UNKNOWN):
            return Identification(None)

        if scan.disc_type == DiscType.CD:
            return Identification(await self._identify_cd(scan, cfg))

        ev = self._evidence(scan, hint_ids, iso_name)
        # Fingerprint sources first (the community crc64 -> title DB): the
        # fingerprint is unique to the disc, so its hit wins over any title search.
        hit = await self.identify_from_fingerprint(scan, cfg)
        if hit is not None:
            hit = await self.fill_external_ids(hit, cfg) or hit
            return Identification(hit, explain_exact(ev, hit, "fingerprint"))
        for kind in plan_kinds(ev.p_tv):
            self._walk(cfg, MediaType(kind), IdentifyAttemptStep.TITLE, ev.titles[0].parsed.core if ev.titles else None)
        weighted = await identify_weighted(self._retriever, cfg, ev)
        return Identification(await self.fill_external_ids(weighted.result, cfg), weighted.match)

    @staticmethod
    def _evidence(scan: ScanResult, hint_ids: Collection[str], iso_name: str | None) -> DiscEvidence:
        return evidence_from_scan(scan, iso_name=iso_name, now=datetime.now(timezone.utc), enabled=hint_ids)

    def explain_exact(
        self,
        scan: ScanResult,
        hit: MetadataResult,
        *,
        how: str,
        hint_ids: Collection[str],
        iso_name: str | None = None,
    ) -> Identification:
        """An exact hit found outside `identify` (TheDiscDB's release) with the text score the search would give
        it, for the card to flag a mapping the disc's own text does not support. The hit applies either way."""
        return Identification(hit, explain_exact(self._evidence(scan, hint_ids, iso_name), hit, how))

    async def _identify_cd(self, scan: ScanResult, cfg: Config) -> MetadataResult | None:
        if not scan.musicbrainz_disc_id:
            return None
        disc_id = scan.musicbrainz_disc_id
        for source in self._walk(cfg, MediaType.MUSIC, IdentifyAttemptStep.DISC_ID, disc_id):
            lookup = capability(source, "lookup_disc_id")
            if lookup is None:
                continue
            hit = await self._call(
                source.id,
                lookup(cfg, disc_id, scan.cd_toc),
                step=IdentifyAttemptStep.DISC_ID,
                kind=MediaType.MUSIC,
                detail=disc_id,
            )
            if hit is not None:
                return hit
        return None

    async def identify_from_fingerprint(self, scan: ScanResult, cfg: Config) -> MetadataResult | None:
        """The disc's fingerprint sources only: today the keyless
        community CRC64 database. Split out of `identify` so a caller that
        already holds an exact disc-map title can still consult it — it needs
        no API key, so it is the one online step a keyless install has — without
        also running the fuzzy title search that would outrank that title."""
        crc64 = next((fp.value for fp in scan.fingerprints if fp.algo == "crc64" and fp.value), None)
        if not crc64:
            return None
        for source in fingerprint_sources(cfg, self._sources):
            lookup = capability(source, "lookup_fingerprint")
            if lookup is None:
                continue
            hit = await self._call(
                source.id, lookup(cfg, "crc64", crc64), step=IdentifyAttemptStep.FINGERPRINT, kind=None, detail=crc64
            )
            if hit is not None:
                return hit
        return None

    async def refetch(self, candidate: SuggestionCandidate, cfg: Config) -> MetadataResult | None:
        """A shortlist row's own provider record, asked again by id: the best-ranked provider first, then the others
        that returned it. None when no provider that knows it can be reached; an accept then reports it."""
        asked: set[str] = set()
        for source_id in [candidate.provider, *candidate.providers]:
            key = _DETAIL_ID_KEYS.get(source_id or "")
            source = self._sources.get(source_id or "")
            if source_id in asked or key is None or key not in candidate.ids or source is None:
                continue
            asked.add(source_id or "")
            details = capability(source, "details")
            if details is None or source.configured(cfg) is not None:
                continue
            hit = await self._call(source_id or "", details(cfg, candidate.kind, candidate.ids[key]))
            if hit is not None:
                return await self.fill_external_ids(hit, cfg)
        return None

    def has_imdb_lookup(self, cfg: Config, kind: Kind) -> bool:
        """True when an enabled source for `kind` can resolve an IMDb id."""
        return any(capability(s, "lookup_imdb") is not None for s in sources_for(cfg, kind, self._sources))

    async def identify_from_imdb(self, imdb_id: str, cfg: Config, *, kind: Kind = "movie") -> MetadataResult | None:
        """Exact-ID identify for a TheDiscDB-matched disc: the
        enabled sources for `kind`, in rank order, first hit wins. None when
        the id is empty, no source offers the lookup, or every source misses
        (the caller falls back to the fuzzy identify in that last case)."""
        self._reset_attempts()
        if not imdb_id:
            return None
        media_type = MediaType(kind)
        for source in self._walk(cfg, media_type, IdentifyAttemptStep.IMDB, imdb_id):
            lookup = capability(source, "lookup_imdb")
            if lookup is None:
                continue
            hit = await self._call(
                source.id, lookup(cfg, imdb_id), step=IdentifyAttemptStep.IMDB, kind=media_type, detail=imdb_id
            )
            if hit is not None:
                _fill_missing_ids(hit, imdb=imdb_id)
                return await self.fill_external_ids(hit, cfg)
        return None

    async def fill_external_ids(self, hit: MetadataResult | None, cfg: Config) -> MetadataResult | None:
        """Fill the ids a hit lacks so the stored identity lets every episode
        source find the show. A TMDb hit gets IMDb/TVDB ids from
        its `external_ids`; any other movie/TV hit with an IMDb id gets its
        TMDb id from TMDb /find through the tmdb source, when that source is
        configured. Ids the hit already has win; a failure or
        timeout (bounded by PROVIDER_TIMEOUT_SECONDS) changes nothing."""
        if hit is None or hit.kind not in ("movie", "tv"):
            return hit
        if hit.provider == ExternalService.TMDB:
            return await self._fill_from_tmdb_external_ids(hit, cfg)
        imdb = hit.external_ids.imdb
        if hit.external_ids.tmdb or not imdb:
            return hit
        tmdb = self._sources.get(ExternalService.TMDB)
        if tmdb is None or tmdb.configured(cfg) is not None:
            return hit
        lookup = capability(tmdb, "lookup_imdb")
        if lookup is None:
            return hit
        found = await self._call(ExternalService.TMDB, lookup(cfg, imdb))
        if found is None or found.kind != hit.kind or found.external_ids.tmdb is None:
            return hit
        _fill_missing_ids(hit, tmdb=found.external_ids.tmdb)
        return hit

    async def _fill_from_tmdb_external_ids(self, hit: MetadataResult, cfg: Config) -> MetadataResult:
        kind = hit.kind
        if not cfg.tmdb_api_key or kind not in ("movie", "tv"):
            return hit
        tmdb_id = hit.external_ids.tmdb
        if tmdb_id is None:
            return hit
        if hit.external_ids.imdb and (kind == "movie" or hit.external_ids.tvdb):
            # A detail call already carried the ids (the retriever's runtime lookup does).
            return hit
        try:
            with call_deadline(PROVIDER_TIMEOUT_SECONDS):
                found = await asyncio.wait_for(
                    TMDBClient(cfg.tmdb_api_key, self._services[ExternalService.TMDB]).get_external_id_map(
                        tmdb_id, kind
                    ),
                    timeout=PROVIDER_TIMEOUT_SECONDS + SAFETY_SLACK_S,
                )
        except TimeoutError:
            logger.info("metadata.tmdb_external_ids timeout id=%s", tmdb_id)
            return hit
        _fill_missing_ids(hit, imdb=found.get("imdb_id"), tvdb=found.get("tvdb_id"))
        return hit

    def _on_attempt(self, source_id: str, kind: Kind, step: Step, outcome: Outcome, detail: str) -> None:
        """One call the retriever made, as an attempt on the identify call in the current task."""
        self._record(
            source_id,
            IdentifyAttemptStep.TITLE,
            MediaType(kind),
            IdentifyAttemptOutcome(outcome),
            detail if step == "list" else f"details {detail}",
        )

    def _reset_attempts(self) -> None:
        _attempt_log.set(_AttemptLog())

    def _log(self) -> _AttemptLog:
        log = _attempt_log.get()
        if log is None:
            log = _AttemptLog()
            _attempt_log.set(log)
        return log

    def _record(
        self,
        source: str | None,
        step: IdentifyAttemptStep,
        kind: MediaType | None,
        outcome: IdentifyAttemptOutcome,
        detail: str | None,
        reason: str | None = None,
    ) -> None:
        """Append one attempt; `reason` (why a call failed) only when there is one."""
        attempt: IdentifyAttempt = {"source": source, "step": step, "kind": kind, "outcome": outcome, "detail": detail}
        if reason is not None:
            attempt["reason"] = reason
        self._log().attempts.append(attempt)

    def _walk(
        self, cfg: Config, kind: MediaType, step: IdentifyAttemptStep, detail: str | None
    ) -> tuple[OnlineSource, ...]:
        """`sources_for(cfg, kind)`, recording the listed sources skipped for a
        missing key (`not_configured`) and, when nothing is listed for the kind
        at all, one `no_sources` entry."""
        walk = sources_for(cfg, kind, self._sources)
        skipped = False
        for sid in online_source_ids(cfg, kind):
            source = self._sources.get(sid)
            if source is None or kind not in source.media_types or source.configured(cfg) is None:
                continue
            skipped = True
            self._record(sid, step, kind, IdentifyAttemptOutcome.NOT_CONFIGURED, detail)
        if not walk and not skipped:
            self._record(None, step, kind, IdentifyAttemptOutcome.NO_SOURCES, detail)
        return walk

    async def _call(  # type: ignore[no-untyped-def]
        self,
        source_id: str,
        coro,
        *,
        step: IdentifyAttemptStep | None = None,
        kind: MediaType | None = None,
        detail: str | None = None,
    ) -> MetadataResult | None:
        """Await one provider call. With a `step`, the outcome is recorded in
        `last_attempts` (id enrichment passes none: it is not a match)."""
        outcome: IdentifyAttemptOutcome
        reason: str | None = None
        result: MetadataResult | None = None
        try:
            # The deadline encloses wait_for because the handler reads it from
            # the context when the call runs. The wait_for timeout is only a
            # safety net for a provider that ignores its deadline.
            with call_deadline(PROVIDER_TIMEOUT_SECONDS):
                result = await asyncio.wait_for(coro, timeout=PROVIDER_TIMEOUT_SECONDS + SAFETY_SLACK_S)
        except asyncio.TimeoutError:
            logger.info("metadata.%s timeout", source_id)
            outcome, reason = IdentifyAttemptOutcome.TIMEOUT, f"no answer within {PROVIDER_TIMEOUT_SECONDS:g} s"
        except LookupError as e:
            logger.info("metadata.%s miss: %s", source_id, e)
            outcome, detail, reason = _lookup_error_outcome(e, detail)
        else:
            if result is not None:
                # The source id keys provider_raw and identity.provider.
                result.provider = source_id
            outcome, detail = _answer_outcome(result, detail)
        if step is not None:
            self._record(source_id, step, kind, outcome, detail, reason)
        return result


def _fill_missing_ids(hit: MetadataResult, **ids: str | None) -> None:
    """Set each named id on the hit's `external_ids` when the hit has none and
    a value is given. A filled TMDb id brings the hit's kind, so a movie id is
    never read as a show id later."""
    for name, value in ids.items():
        if value is None or getattr(hit.external_ids, name) is not None:
            continue
        setattr(hit.external_ids, name, value)
        if name == "tmdb" and hit.kind in ("movie", "tv"):
            hit.external_ids.tmdb_kind = hit.kind


def _answer_outcome(result: MetadataResult | None, detail: str | None) -> tuple[IdentifyAttemptOutcome, str | None]:
    """(outcome, detail) for a provider call that answered."""
    if result is None:
        return IdentifyAttemptOutcome.MISS, detail
    if result.match is MatchKind.TRACK_LAYOUT:
        return IdentifyAttemptOutcome.HIT, "matched by track layout"
    return IdentifyAttemptOutcome.HIT, detail


def _lookup_error_outcome(e: LookupError, detail: str | None) -> tuple[IdentifyAttemptOutcome, str | None, str | None]:
    """(outcome, detail, reason) for a provider's LookupError. A provider that
    searched and found nothing (`LookupMiss`: no results, not found, no
    layout match) is a miss, an answer rather than a fault, with no reason;
    `LookupNoMatch` carries its own message as the detail, any other miss the
    call's detail. A timeout (including running out of call budget) is a
    timeout and anything else an error; both carry the message as the reason."""
    if isinstance(e, LookupNoMatch):
        return IdentifyAttemptOutcome.MISS, str(e), None
    if isinstance(e, LookupMiss):
        return IdentifyAttemptOutcome.MISS, detail, None
    if isinstance(e, LookupTimeout):
        return IdentifyAttemptOutcome.TIMEOUT, detail, str(e)
    return IdentifyAttemptOutcome.ERROR, detail, str(e)
