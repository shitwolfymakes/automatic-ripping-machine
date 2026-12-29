"""Identification of one job, in order: Read, Identify, Resolve, Decide inline; Place in the background.

The orchestrator is the only part of identification that touches the session. It reads the disc facts, writes the
claims (hints, the work), resolves and applies them, decides, moves the job's status, stores the identify report,
emits the events and job log lines, commits, and schedules placement. Placement settles the job again through
`settle` once its claims are stored.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Literal, Protocol

from sqlalchemy.ext.asyncio import AsyncSession

from arm_common import Config, Drive, Job, JobStatus, Track
from arm_common.schemas import ScanResult, without_flags
from arm_common.schemas.identify import IdentifyReport, ReportTocCandidate, WorkDisposition

from arm_backend import job_events
from arm_backend.early_staging import stage_selection_change
from arm_backend.identify.decide import WORK_HOLDS, IdentifyDecision, IdentifyDecisionKind, decide, work_call
from arm_backend.identify.events import emit_held, emit_identity, log_outcome
from arm_backend.identify.facts.model import DiscFacts
from arm_backend.identify.facts.read import read_disc_facts
from arm_backend.identify.facts.source_name import drive_source_name, stored_source_name
from arm_backend.identify.intake import (
    adopt_pending_session,
    mark_previously_ripped,
    mark_timeout,
    persist_fingerprints,
    put_hints,
    record_scan,
)
from arm_backend.identify.place.context import enabled_texts
from arm_backend.identify.profiles import RETRIEVAL, IdentifyProfileId
from arm_backend.identify.report import build_report, with_outcome
from arm_backend.identify.resolve.apply import apply_identity
from arm_backend.identify.resolve.claims import (
    claims_of,
    drop_source,
    mark_suggestion,
    put_source,
    reset_for_reidentify,
    set_unsure,
)
from arm_backend.identify.resolve.precedence import MANUAL, WORK_PREFIX
from arm_backend.identify.resolve.resolver import ResolvedIdentity, resolve
from arm_backend.identify.stored import (
    REPORT_KEY,
    claim_ranks,
    disabled_sources,
    job_state,
    job_tracks,
    load_config,
    load_verdict,
    resolve_profile,
    stored_call,
    stored_placements,
    stored_report,
    waits_for_title_map,
)
from arm_backend.identify.transitions import transition
from arm_backend.identify.work.claim import work_claims, work_source_id
from arm_backend.identify.work.identify import identify_work
from arm_backend.identify.work.model import WorkMatchKind, WorkVerdict
from arm_backend.identify.work.pick import refetch_top
from arm_backend.identify.work.provider_calls import ProviderCalls
from arm_backend.metadata.base import ProviderRecord, music_extension
from arm_backend.title_map_service import stored_scan
from arm_backend.version_policy import adopt_session_versions
from arm_backend.ws import WSHub

logger = logging.getLogger(__name__)

# How long the inline identify may spend on its providers.
IDENTIFY_SECONDS = RETRIEVAL.inline_seconds
IDENTIFY_TRIGGER = "identify"
ReplaceTrigger = Literal["title_map", "operator_disc", "settings", "rip_start", "accept", "resolve"]

ProvidersFactory = Callable[[Config], ProviderCalls]


class WorkIdentifier(Protocol):
    """Identifies the work of a disc: `identify_work`, unless a caller hands another."""

    def __call__(
        self, facts: DiscFacts, providers: ProviderCalls, cfg: Config, *, deadline: float
    ) -> Awaitable[WorkVerdict]: ...


class JobBusy(Exception):
    """The job is ripping: its identity cannot be identified again now."""

    def __init__(self, job_id: str) -> None:
        super().__init__(job_id)
        self.job_id = job_id


class NoStoredScan(Exception):
    """The job has no stored scan to identify again."""

    def __init__(self, job_id: str) -> None:
        super().__init__(job_id)
        self.job_id = job_id


class PlacementScheduler(Protocol):
    """The part of `PlacementRunner` the orchestrator drives."""

    def schedule(self, job_id: str, *, reason: str) -> None: ...

    def invalidate(self, job_id: str) -> None: ...

    def release(self, job_id: str, rerun: bool = True) -> None: ...


@dataclass(frozen=True)
class WorkSettlement:
    """A work verdict and what was decided about it (`call`; None while the job waits for its title map), the
    provider record of the work it applies, and whether its top row was auto-picked. A `fresh` verdict comes from
    the identifier just run, so its report is built afresh; otherwise it was read back from the report, which is
    restated."""

    verdict: WorkVerdict
    record: ProviderRecord | None = None
    auto_picked: bool = False
    call: WorkDisposition | None = None
    fresh: bool = True


@dataclass(frozen=True)
class Assessment:
    identity: ResolvedIdentity
    decision: IdentifyDecision


def assess(
    job: Job, tracks: Sequence[Track], cfg: Config, verdict: WorkVerdict | None, call: WorkDisposition | None
) -> Assessment:
    """Resolve the job's stored claims and decide on them; `call` is what was decided about `verdict`. Pure:
    nothing is written."""
    claims = claims_of(job)
    profile = resolve_profile(job, verdict)
    identity = resolve(
        claims, profile=profile, ranks=claim_ranks(cfg, profile.id), disabled=disabled_sources(cfg, profile.id)
    )
    placements = stored_placements(claims, identity.placements)
    return Assessment(identity, decide(identity, verdict, call, placements, cfg, job_state(job, tracks, cfg)))


def _work_held(decision: IdentifyDecision) -> bool:
    """The work itself waits for the operator: a close shortlist (routed as a miss), auto-apply off, an ambiguous
    CD layout. A previously-ripped or placement hold does not hold the work."""
    return any(r in WORK_HOLDS for r in decision.reasons)


def _record_for(
    identity: ResolvedIdentity, outcome: WorkSettlement | None, operator_record: ProviderRecord | None
) -> ProviderRecord | None:
    """The provider record to file with the identity: the operator's for a manual title, the work's for a work
    title, else none."""
    title = identity.job.get("title")
    if title is None:
        return None
    if title.source == MANUAL:
        return operator_record
    if outcome is not None and title.source.startswith(WORK_PREFIX):
        return outcome.record
    return None


def _toc_candidates(verdict: WorkVerdict) -> Sequence[ReportTocCandidate]:
    top = verdict.top
    release = music_extension(top.candidate.result) if top is not None else None
    if verdict.profile is not IdentifyProfileId.MUSIC or release is None:
        return ()
    return release.toc_candidates


def store_unsure(job: Job, unsure: bool) -> int:
    """Store whether a placement guess is on the tracks; 1 when that changed. A guess turning sure restarts the
    review countdown it held, so the disc does not rip at once."""
    if not set_unsure(job, unsure):
        return 0
    if not unsure and job.status == JobStatus.AWAITING_REVIEW and job.wait_start_time is not None:
        job.wait_start_time = datetime.now(UTC)
    return 1


def write_report(job: Job, decision: IdentifyDecision, outcome: WorkSettlement | None) -> IdentifyReport | None:
    """Store the identify report: built afresh from a fresh verdict, else the stored one restated for this decision
    (its placements, what is held and why, what was decided about the work). None when there is neither."""
    placements = stored_placements(claims_of(job))
    held = _work_held(decision)
    if outcome is not None and outcome.fresh:
        report = build_report(
            outcome.verdict,
            held=held,
            hold_reasons=decision.reasons,
            outcome=decision.work,
            auto_picked=outcome.auto_picked,
            now=datetime.now(UTC),
            placements=placements,
            toc_candidates=_toc_candidates(outcome.verdict),
        )
    else:
        stored = stored_report(job)
        if stored is None:
            return None
        report = with_outcome(
            stored,
            held=held,
            hold_reasons=decision.reasons,
            placements=placements,
            outcome=decision.work,
            auto_picked=outcome.auto_picked if outcome is not None else stored.auto_picked,
        )
    job.metadata_json = {**(job.metadata_json or {}), REPORT_KEY: report.model_dump(mode="json")}
    return report


@dataclass
class _Applied:
    """What applying the identity changed: how many fields, which tracks, and each track's `excluded` before."""

    tracks: list[Track]
    excluded_before: Mapping[str, bool]
    changed: int = 0
    track_ids: set[str] = field(default_factory=set)


class IdentifySettler:
    """Resolve, apply, decide, move the status, store the report and emit, without committing. Without a hub
    nothing is announced (a caller with no WebSocket hub)."""

    def __init__(self, hub: WSHub | None) -> None:
        self._hub = hub

    async def settle(
        self,
        session: AsyncSession,
        job: Job,
        trigger: str,
        outcome: WorkSettlement | None = None,
        *,
        touched: Iterable[str] = (),
        record: ProviderRecord | None = None,
        keep_review: bool = False,
    ) -> IdentifyDecision:
        """Settle `job` on its stored claims; `outcome` carries a work verdict just decided (and its job log line),
        without one the stored report's verdict and call stand. `touched` are tracks the caller already changed:
        they are announced with the settle's own. `record` is the provider record of the work the operator chose,
        filed while their title stands; `keep_review` leaves an applied review hold as it is (`transition`)."""
        cfg = await load_config(session)
        verdict = outcome.verdict if outcome is not None else load_verdict(job)
        call = outcome.call if outcome is not None else stored_call(job)
        tracks = await job_tracks(session, job.id)
        first = assess(job, tracks, cfg, verdict, call)
        applied = _Applied(tracks, {t.id: t.excluded for t in tracks}, track_ids=set(touched))
        self._apply(job, applied, first.identity, _record_for(first.identity, outcome, record))
        applied.changed += store_unsure(job, first.identity.unsure)
        prior_status = job.status
        if await transition(session, job, first.decision, cfg, keep_review=keep_review):
            await self._apply_to_new_tracks(session, job, applied, cfg, verdict, call)
        report = write_report(job, first.decision, outcome)
        await self._save(session, job, applied)
        await self._emit(session, job, applied, first.decision, prior_status)
        logger.debug("settle job_id=%s trigger=%s: %s", job.id, trigger, first.decision.status.value)
        if outcome is not None and report is not None:
            log_outcome(job, first.decision, report, outcome.record)
        return first.decision

    @staticmethod
    def _apply(job: Job, applied: _Applied, identity: ResolvedIdentity, record: ProviderRecord | None) -> None:
        applied.changed += apply_identity(
            job, applied.tracks, identity, provider_record=record, changed_track_ids=applied.track_ids
        )

    async def _apply_to_new_tracks(
        self,
        session: AsyncSession,
        job: Job,
        applied: _Applied,
        cfg: Config,
        verdict: WorkVerdict | None,
        call: WorkDisposition | None,
    ) -> None:
        """The transition persisted tracks (and the preset's claims for them): resolve again onto every track."""
        applied.tracks = await job_tracks(session, job.id)
        applied.excluded_before = {t.id: applied.excluded_before.get(t.id, t.excluded) for t in applied.tracks}
        self._apply(job, applied, assess(job, applied.tracks, cfg, verdict, call).identity, None)

    async def _save(self, session: AsyncSession, job: Job, applied: _Applied) -> None:
        """Flush the job and its tracks, then follow every track whose `excluded` flipped."""
        for track in applied.tracks:
            session.add(track)
        session.add(job)
        await session.flush()
        flipped = [t for t in applied.tracks if t.excluded != applied.excluded_before[t.id]]
        await stage_selection_change(session, flipped, hub=self._hub)

    async def _emit(
        self, session: AsyncSession, job: Job, applied: _Applied, decision: IdentifyDecision, prior_status: JobStatus
    ) -> None:
        if self._hub is None:
            return
        # A status move alone (the title map releasing a wait) is news for the job too.
        changed = applied.changed + int(job.status != prior_status)
        await emit_identity(session, self._hub, job, changed=changed, track_ids=applied.track_ids)
        await emit_held(session, self._hub, job, decision, prior_status=prior_status)


class IdentifyOrchestrator:
    def __init__(
        self,
        hub: WSHub,
        placement: PlacementScheduler,
        providers_factory: ProvidersFactory,
        *,
        identifier: WorkIdentifier = identify_work,
    ) -> None:
        self._settler = IdentifySettler(hub)
        self._placement = placement
        self._providers_factory = providers_factory
        self._identifier = identifier

    # -- entry points -----------------------------------------------------------------------------------------------

    async def identify(
        self,
        session: AsyncSession,
        job: Job,
        scan: ScanResult,
        drive: Drive,
        *,
        pending_session_id: str | None = None,
        previous_job_id: str | None = None,
    ) -> IdentifyDecision:
        """Identify a newly scanned disc: Read, Identify, Resolve, Decide, commit, then schedule placement unless
        the job waits for its title map. `pending_session_id` is the session chosen at a manual trigger;
        `previous_job_id` the earlier rip this disc repeats."""
        return await self._identify(
            session,
            job,
            scan,
            drive_source_name(drive),
            pending_session_id=pending_session_id,
            previous_job_id=previous_job_id,
        )

    async def reidentify(self, session: AsyncSession, job: Job, *, discard_manual: bool) -> IdentifyDecision:
        """Identify the job again from its stored scan. The work, hint and placement claims are dropped; the
        operator's claims stay unless `discard_manual`. Refused with `JobBusy` while the job rips."""
        if job.status == JobStatus.RIPPING:
            raise JobBusy(job.id)
        scan = stored_scan(job)
        if scan is None:
            raise NoStoredScan(job.id)
        self._placement.invalidate(job.id)
        try:
            reset_for_reidentify(job, discard_manual=discard_manual)
            return await self._identify(session, job, scan, stored_source_name(job))
        finally:
            self._placement.release(job.id)

    async def replace(
        self,
        session: AsyncSession,
        job: Job,
        *,
        trigger: ReplaceTrigger,
        touched: Iterable[str] = (),
        before_commit: Callable[[], Awaitable[None]] | None = None,
        record: ProviderRecord | None = None,
        keep_review: bool = False,
        place_when: Callable[[], bool] | None = None,
    ) -> IdentifyDecision:
        """New facts about the disc (its title map, the operator's work, season or disc, a settings change, the
        tracks a rip start stores): settle the job on its stored claims and place it again. The work is not
        identified again. `touched` are tracks the caller already changed (announced with the settle's own);
        `before_commit` runs on the settled job before the commit, so placement only ever sees its result;
        `record` is the provider record of the work the operator chose and `keep_review` keeps an applied review hold
        as it is; `place_when`, asked after the commit, says whether to place the job again (always, when not
        given)."""
        self._placement.invalidate(job.id)
        try:
            outcome = await self._deferred_work(session, job)
            decision = await self._settler.settle(
                session, job, trigger, outcome, touched=touched, record=record, keep_review=keep_review
            )
            if before_commit is not None:
                await before_commit()
            await session.commit()
        finally:
            self._placement.release(job.id)
        if place_when is None or place_when():
            self._schedule(job, decision, trigger)
        return decision

    async def settle(
        self, session: AsyncSession, job: Job, trigger: str, *, touched: Iterable[str] = ()
    ) -> IdentifyDecision:
        """Resolve, apply, decide, move the status, store the report and emit, without committing; the stored
        report's verdict and call stand (`_deferred_work` makes a call the job still owes). `touched` are tracks the
        caller already changed."""
        outcome = await self._deferred_work(session, job)
        return await self._settler.settle(session, job, trigger, outcome, touched=touched)

    def providers(self, cfg: Config) -> ProviderCalls:
        """The online providers `cfg` enables, for one operator request (an accept's refetch)."""
        return self._providers_factory(cfg)

    # -- identify ---------------------------------------------------------------------------------------------------

    async def _identify(
        self,
        session: AsyncSession,
        job: Job,
        scan: ScanResult,
        source_name: str | None,
        *,
        pending_session_id: str | None = None,
        previous_job_id: str | None = None,
    ) -> IdentifyDecision:
        cfg = await load_config(session)
        job.metadata_json = without_flags(job.metadata_json, "dispatch_timeout")
        facts = await self._take_in(session, job, scan, source_name, cfg)
        await adopt_pending_session(session, job, pending_session_id)
        await adopt_session_versions(session, job)
        mark_previously_ripped(job, previous_job_id)
        providers = self._providers_factory(cfg)
        verdict = await self._identifier(facts, providers, cfg, deadline=time.monotonic() + IDENTIFY_SECONDS)
        mark_timeout(job, verdict)
        outcome = await self._claim_work(session, job, verdict, providers, cfg)
        decision = await self._settler.settle(session, job, IDENTIFY_TRIGGER, outcome)
        await session.commit()
        self._schedule(job, decision, IDENTIFY_TRIGGER)
        return decision

    async def _take_in(
        self, session: AsyncSession, job: Job, scan: ScanResult, source_name: str | None, cfg: Config
    ) -> DiscFacts:
        """Store the scan and fingerprints, read the disc facts and store their hint claims."""
        record_scan(job, scan, source_name)
        await persist_fingerprints(session, job, scan)
        facts = read_disc_facts(scan, source_name=source_name, enabled_texts=enabled_texts(cfg), now=datetime.now(UTC))
        put_hints(job, facts)
        return facts

    async def _claim_work(
        self, session: AsyncSession, job: Job, verdict: WorkVerdict, providers: ProviderCalls, cfg: Config
    ) -> WorkSettlement:
        """Store the verdict's top candidate as the work claim (a suggestion for a shortlist), then decide the work
        (`_decide_work`), unless the job waits for its title map: that decision is made once the map lands. No match
        stores nothing."""
        top = verdict.top
        if verdict.decision is not WorkMatchKind.NO_MATCH and top is not None and verdict.strategy is not None:
            shortlist = verdict.decision is WorkMatchKind.SHORTLIST
            claims = work_claims(top.candidate, suggestion=shortlist, now=datetime.now(UTC))
            put_source(job, work_source_id(verdict.strategy), claims)
        if waits_for_title_map(job, await job_tracks(session, job.id)):
            return WorkSettlement(verdict, top.candidate.result if top is not None else None)
        return await self._decide_work(job, verdict, cfg, providers, fresh=True)

    async def _deferred_work(self, session: AsyncSession, job: Job) -> WorkSettlement | None:
        """The work disposition a job put off while it waited for its title map, made now that it waits no more
        (`_decide_work` on the stored verdict); None when no decision is owed."""
        report = stored_report(job)
        if report is None or report.outcome is not None:
            return None
        verdict = load_verdict(job)
        if verdict is None or waits_for_title_map(job, await job_tracks(session, job.id)):
            return None
        cfg = await load_config(session)
        return await self._decide_work(job, verdict, cfg, self._providers_factory(cfg), fresh=False)

    async def _decide_work(
        self, job: Job, verdict: WorkVerdict, cfg: Config, providers: ProviderCalls, *, fresh: bool
    ) -> WorkSettlement:
        """Apply what the switches make of `verdict` (`work_call`) to its stored work claim, once: an auto-pick
        refetches the top row and applies it (a failed refetch leaves a close shortlist); a close shortlist drops the
        claim (the job keeps its miss title, the report offers the rows); a held work is a suggestion, an applied
        one is not. A `fresh` verdict's top row is the record to file; a stored one's record is already filed."""
        call = work_call(verdict, cfg)
        top = verdict.top
        if call is WorkDisposition.MISS or top is None or verdict.strategy is None:
            return WorkSettlement(verdict, call=WorkDisposition.MISS, fresh=fresh)
        source_id = work_source_id(verdict.strategy)
        if call is WorkDisposition.AUTO_PICKED:
            picked = await self._auto_pick(job, verdict, providers, source_id, fresh=fresh)
            if picked is not None:
                return picked
            verdict, call = replace(verdict, auto_pickable=False), WorkDisposition.CLOSE_MISS
        if call is WorkDisposition.CLOSE_MISS:
            drop_source(job, source_id)
        else:
            mark_suggestion(job, source_id, call is WorkDisposition.HELD)
        return WorkSettlement(verdict, top.candidate.result if fresh else None, call=call, fresh=fresh)

    async def _auto_pick(
        self, job: Job, verdict: WorkVerdict, providers: ProviderCalls, source_id: str, *, fresh: bool
    ) -> WorkSettlement | None:
        """Apply the shortlist's top row as its provider's `details` record names it; None when the provider does
        not answer."""
        picked = await refetch_top(providers, verdict)
        if picked is None:
            logger.info("identify job_id=%s: auto-pick found no provider record; shortlist kept", job.id)
            return None
        best = picked.ranked[0]
        put_source(job, source_id, work_claims(best.candidate, suggestion=False, now=datetime.now(UTC)))
        job_events.log_auto_picked(job, best.candidate.title, best.candidate.year, best.score)
        record = best.candidate.result
        return WorkSettlement(picked, record, auto_picked=True, call=WorkDisposition.AUTO_PICKED, fresh=fresh)

    def _schedule(self, job: Job, decision: IdentifyDecision, reason: str) -> None:
        if decision.status is not IdentifyDecisionKind.WAIT:
            self._placement.schedule(job.id, reason=reason)
