"""The music strategies: an audio CD's MusicBrainz disc id, then its track layout (TOC).

`music_disc_id` asks for the disc id. `music_track_layout` asks for the TOC alone, so a disc id MusicBrainz does not
list still finds the releases whose track lengths fit; when several fit they are candidates in closest-fit order for
the operator to choose from.
"""

from __future__ import annotations


from arm_common import Config
from arm_common.schemas import ExternalIds
from arm_common.schemas.identify import ReportTocCandidate

from arm_backend.identify.facts.model import DiscFacts
from arm_backend.identify.work.model import StrategyResult, WorkCandidate
from arm_backend.identify.work.provider_calls import ProviderCalls
from arm_backend.identify.work.strategy import NoQueriesStrategy, attempts_since, record_candidate, first_hit, found
from arm_backend.metadata.base import ProviderRecord, ProviderRef, music_extension
from arm_backend.metadata.providers.registry import spec
from arm_backend.metadata.years import year_from


async def _lookup(providers: ProviderCalls, capability: str, value: str) -> ProviderRecord | None:
    return await first_hit(providers, providers.ordered("music"), capability, value, query_text=value)


def _release_ids(provider: str | None, release_id: str | None) -> ExternalIds:
    """`release_id` under the id key of the provider that listed it."""
    owner = spec(provider or "")
    return {owner.id_key: release_id} if owner is not None and owner.id_key and release_id else {}


def _toc_candidate(hit: ProviderRecord, toc: ReportTocCandidate) -> WorkCandidate:
    """Another release the layout fits, as the top release's provider lists it."""
    result = ProviderRecord(
        title=toc.title or "",
        year=year_from(toc.date or ""),
        kind="music",
        ids=_release_ids(hit.ref.provider, toc.id),
        ref=ProviderRef(provider=hit.ref.provider, ref=toc.id),
    )
    return record_candidate(result)


class MusicDiscIdStrategy(NoQueriesStrategy):
    id = "music_disc_id"

    def applies_to(self, facts: DiscFacts, cfg: Config) -> str | None:
        return None if facts.ids.musicbrainz_disc_id else "no disc id"

    async def run(self, facts: DiscFacts, providers: ProviderCalls) -> StrategyResult:
        mark = len(providers.attempts)
        hit = await _lookup(providers, "lookup_disc_id", str(facts.ids.musicbrainz_disc_id))
        return found(self.id, providers, mark, *([record_candidate(hit)] if hit else []))


class MusicTrackLayoutStrategy(NoQueriesStrategy):
    id = "music_track_layout"

    def applies_to(self, facts: DiscFacts, cfg: Config) -> str | None:
        if not facts.ids.musicbrainz_disc_id:
            return "no disc id"
        return None if facts.ids.cd_toc else "no toc"

    async def run(self, facts: DiscFacts, providers: ProviderCalls) -> StrategyResult:
        mark = len(providers.attempts)
        hit = await _lookup(providers, "lookup_toc", str(facts.ids.cd_toc))
        if hit is None:
            return found(self.id, providers, mark)
        release = music_extension(hit)
        toc_candidates = release.toc_candidates if release is not None else []
        if len(toc_candidates) <= 1:
            return found(self.id, providers, mark, record_candidate(hit))
        # The first TOC candidate is the top release itself.
        others = tuple(_toc_candidate(hit, toc) for toc in toc_candidates[1:])
        return StrategyResult(self.id, (record_candidate(hit), *others), False, attempts_since(providers, mark))
