import asyncio
import contextvars
import logging
import re
from collections.abc import Mapping
from dataclasses import dataclass, field

import httpx

from arm_backend.identity.sources.registry import hint_sources_setting
from arm_backend.external_http import (
    DEFAULT_TIMEOUT_S,
    ExternalHttp,
    LookupError,
    LookupMiss,
    LookupTimeout,
    call_deadline,
)
from arm_backend.metadata.base import LookupNoMatch, MatchKind, MetadataResult
from arm_backend.metadata.source_selection import fingerprint_sources, online_source_ids, sources_for
from arm_backend.metadata.sources import Kind, OnlineSource, capability
from arm_backend.metadata.tmdb import TMDBClient
from arm_backend.metadata.volume_label import normalize_volume_label
from arm_common import Config, DiscType, ExternalService, IdentifyAttemptOutcome, IdentifyAttemptStep, MediaType
from arm_common.schemas import IdentifyAttempt, ScanResult

logger = logging.getLogger("arm_backend.metadata.dispatcher")

# A call's own deadline is PROVIDER_TIMEOUT_SECONDS; the safety net around it
# only fires for a provider that ignores its deadline.
PROVIDER_TIMEOUT_SECONDS = DEFAULT_TIMEOUT_S

SAFETY_SLACK_S = 1.0

DISPATCH_TIMEOUT_SECONDS = 25.0

# A release year at the end of a disc-hint title (`THE_OFFICE_2005_S1_D2` ->
# "the office 2005"). Capped at 2029 so a title ending in a later number
# (BLADE_RUNNER_2049) is never shortened.
_HINT_YEAR_SUFFIX_RE = re.compile(r"\s*\(?(?:19\d{2}|20[0-2]\d)\)?$")


@dataclass
class _AttemptLog:
    """One identify call's attempts, plus the skips it already recorded."""

    attempts: list[IdentifyAttempt] = field(default_factory=list)
    skips_seen: set[tuple[str | None, str, str | None, str]] = field(default_factory=set)


# The current identify call's log. A context variable, not an attribute of the
# shared dispatcher: each request handler runs in its own asyncio task with its
# own copy of the context, so two discs identified at once never see (or
# suppress) each other's attempts.
_attempt_log: contextvars.ContextVar[_AttemptLog | None] = contextvars.ContextVar("identify_attempt_log", default=None)


# A search candidate: (title, year, tv_first).
_Candidate = tuple[str, int | None, bool]


def _hint_titles(hint: str) -> list[str]:
    """The hint title as given, then without a trailing year when it ends in one."""
    # A trailing year can be the release year (THE_OFFICE_2005_S1_D2)
    # or part of the title (WONDER_WOMAN_1984, 1917), and the label
    # cannot tell which. Search the hint as given first, then without
    # the year.
    without_year = _HINT_YEAR_SUFFIX_RE.sub("", hint).rstrip(" :,")
    return [hint, without_year] if without_year else [hint]


def _search_candidates(
    scan: ScanResult, cfg: Config, title_hint: str | None, title_hint_is_tv: bool, year_hint: int | None = None
) -> list[_Candidate]:
    """The hint, hint-without-year and label titles to search, in order. `year_hint` is the release year a disc hint
    read from brackets in the disc's text. The hint titles are searched with it first and then with the label's
    year, so a bracketed year the provider does not hold (an edition's or a re-release's) costs a second search
    and not the match."""
    # Disc hints (bd_title / iso_name / label, see arm_backend.identity) supply a
    # cleaner search title than the raw volume label — try it first, then
    # fall back to the normalized volume-label title. Empty candidates are
    # skipped. A hint that carries a season claim (a season/box-set disc) is
    # TV-shaped: search TV before movie for THAT candidate only. The
    # label-derived candidate keeps the movie-first order. The label
    # candidate's year is computed first so the hint candidate — which has
    # no year of its own — is searched with the same year filter.
    label_title: str | None = None
    label_year: int | None = None
    if scan.volume_label:
        label_title, label_year = normalize_volume_label(scan.volume_label)
    # The volume label is a search candidate only while the `label`
    # disc hint is enabled; an operator who ignores disc text gets no
    # label search at all. Its year still narrows the hint candidate.
    label_enabled = "label" in hint_sources_setting(cfg)

    candidates: list[_Candidate] = []
    if title_hint and title_hint.strip():
        titles = _hint_titles(title_hint.strip())
        years = [label_year] if year_hint is None else [year_hint, label_year]
        candidates += [(title, year, title_hint_is_tv) for year in years for title in titles]
    if label_title and label_enabled:
        candidates.append((label_title, label_year, False))
    return candidates


def _dedupe_searches(candidates: list[_Candidate]) -> list[_Candidate]:
    """Drop candidates that repeat an earlier one's title (ignoring case) and year, so a hint equal to the label
    title doesn't double the provider calls."""
    seen: set[tuple[str, int | None]] = set()
    unique: list[_Candidate] = []
    for title, year, tv_first in candidates:
        key = (title.casefold(), year)
        if key not in seen:
            seen.add(key)
            unique.append((title, year, tv_first))
    return unique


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
        self,
        scan: ScanResult,
        cfg: Config,
        *,
        title_hint: str | None = None,
        title_hint_is_tv: bool = False,
        year_hint: int | None = None,
        prefer_tv: bool = False,
    ) -> MetadataResult | None:
        self._reset_attempts()
        if scan.disc_type in (DiscType.DATA, DiscType.UNKNOWN):
            return None

        if scan.disc_type == DiscType.CD:
            return await self._identify_cd(scan, cfg)

        hit = await self._identify_video(
            scan,
            cfg,
            title_hint=title_hint,
            title_hint_is_tv=title_hint_is_tv,
            year_hint=year_hint,
            prefer_tv=prefer_tv,
        )
        return await self.fill_external_ids(hit, cfg)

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

    async def _identify_video(
        self,
        scan: ScanResult,
        cfg: Config,
        *,
        title_hint: str | None = None,
        title_hint_is_tv: bool = False,
        year_hint: int | None = None,
        prefer_tv: bool = False,
    ) -> MetadataResult | None:
        # Fingerprint sources first (the community crc64 → title DB). A hit
        # beats fuzzy title matching because the fingerprint is unique to the
        # disc and there's no false-positive risk.
        hit = await self.identify_from_fingerprint(scan, cfg)
        if hit is not None:
            return hit

        unique = _dedupe_searches(_search_candidates(scan, cfg, title_hint, title_hint_is_tv, year_hint))
        if prefer_tv:
            return await self._search_tv_then_movie(unique, cfg)
        return await self._search_in_candidate_order(unique, cfg)

    async def _search_tv_then_movie(self, candidates: list[_Candidate], cfg: Config) -> MetadataResult | None:
        """Search TV for every candidate before any movie; the first hit wins."""
        # The disc itself is TV-shaped (arm_common.disc_shape): search TV for
        # every candidate before any movie, so one candidate's movie
        # fallback can't win while another candidate would have found the
        # series.
        for kind in ("tv", "movie"):
            for title, year, _ in candidates:
                hit = await self._search_kind(title, year, cfg, kind)
                if hit is not None:
                    return hit
        return None

    async def _search_in_candidate_order(self, candidates: list[_Candidate], cfg: Config) -> MetadataResult | None:
        """Search each candidate in its own kind order; the first hit wins."""
        for title, year, tv_first in candidates:
            kinds: tuple[Kind, Kind] = ("tv", "movie") if tv_first else ("movie", "tv")
            for kind in kinds:
                hit = await self._search_kind(title, year, cfg, kind)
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

    async def _search_kind(self, title: str, year: int | None, cfg: Config, kind: Kind) -> MetadataResult | None:
        """One kind: every enabled source for it, in the operator's order."""
        media_type = MediaType(kind)
        for source in self._walk(cfg, media_type, IdentifyAttemptStep.TITLE, title):
            search = capability(source, "search_title")
            if search is None:
                continue
            hit = await self._call(
                source.id, search(cfg, kind, title, year), step=IdentifyAttemptStep.TITLE, kind=media_type, detail=title
            )
            if hit is not None:
                return hit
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
                hit.payload.setdefault("imdb_id", imdb_id)
                return await self.fill_external_ids(hit, cfg)
        return None

    async def fill_external_ids(self, hit: MetadataResult | None, cfg: Config) -> MetadataResult | None:
        """Fill the ids a hit lacks so the stored identity lets every episode
        source find the show. A TMDb hit gets IMDb/TVDB ids from
        its `external_ids`; any other movie/TV hit with an IMDb id gets its
        TMDb id from TMDb /find through the tmdb source, when that source is
        configured. Ids already in the payload win; a failure or
        timeout (bounded by PROVIDER_TIMEOUT_SECONDS) changes nothing."""
        if hit is None or hit.kind not in ("movie", "tv"):
            return hit
        if hit.provider == ExternalService.TMDB:
            return await self._fill_from_tmdb_external_ids(hit, cfg)
        imdb = hit.payload.get("imdb_id")
        if hit.payload.get("tmdb_id") or not isinstance(imdb, str) or not imdb:
            return hit
        tmdb = self._sources.get(ExternalService.TMDB)
        if tmdb is None or tmdb.configured(cfg) is not None:
            return hit
        lookup = capability(tmdb, "lookup_imdb")
        if lookup is None:
            return hit
        found = await self._call(ExternalService.TMDB, lookup(cfg, imdb))
        if found is None or found.kind != hit.kind or found.payload.get("id") is None:
            return hit
        hit.payload["tmdb_id"] = str(found.payload["id"])
        return hit

    async def _fill_from_tmdb_external_ids(self, hit: MetadataResult, cfg: Config) -> MetadataResult:
        kind = hit.kind
        if not cfg.tmdb_api_key or kind not in ("movie", "tv"):
            return hit
        tmdb_id = hit.payload.get("id")
        if tmdb_id is None:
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
        for key, value in found.items():
            hit.payload.setdefault(key, value)
        return hit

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
        at all, one `no_sources` entry. Each skip is recorded once per call,
        however many search candidates walk the same list."""
        walk = sources_for(cfg, kind, self._sources)
        skipped = False
        for sid in online_source_ids(cfg, kind):
            source = self._sources.get(sid)
            if source is None or kind not in source.media_types or source.configured(cfg) is None:
                continue
            skipped = True
            self._record_skip(sid, step, kind, IdentifyAttemptOutcome.NOT_CONFIGURED, detail)
        if not walk and not skipped:
            self._record_skip(None, step, kind, IdentifyAttemptOutcome.NO_SOURCES, detail)
        return walk

    def _record_skip(
        self,
        source: str | None,
        step: IdentifyAttemptStep,
        kind: MediaType,
        outcome: IdentifyAttemptOutcome,
        detail: str | None,
    ) -> None:
        key = (source, step, kind, outcome)
        seen = self._log().skips_seen
        if key not in seen:
            seen.add(key)
            self._record(source, step, kind, outcome, detail)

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
