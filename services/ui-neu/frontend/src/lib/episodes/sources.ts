// The episode sources in an identity's claims: their ids, their display
// names, and which one the resolver applied.
import { providerLabel } from '$lib/settings/provider-labels';
import { providersWith } from '$lib/stores/metadata-providers.svelte';
import type { IdentityView, SourceSummary, TrackIdentityView } from '$lib/types/api.gen';

/** The claim source id prefix of every placement: the disc map and each episode-runtime match. */
const PLACEMENT_PREFIX = 'placement:';
/** The claim source id prefix of an episode-runtime placement; the provider follows it. */
export const EPISODE_PREFIX = 'placement:episode_runtime:';
/** The claim source id of the disc map placement. */
export const DISC_MAP_SOURCE = 'placement:disc_map';

/** Whether a claim source id is a placement source: the disc map or an episode-runtime match. */
export function isPlacementSource(sourceId: string): boolean {
	return sourceId.startsWith(PLACEMENT_PREFIX);
}

/** The provider an episode source id names; null for any other source, or a suffix that is no episode provider
 * of the provider list. */
export function episodeProvider(sourceId: string | null | undefined): string | null {
	if (!sourceId?.startsWith(EPISODE_PREFIX)) return null;
	const provider = sourceId.slice(EPISODE_PREFIX.length);
	return episodeSources().find((p) => p === provider) ?? null;
}

/** The claim source id of a provider's episode placement. */
export function episodeSourceId(provider: string): string {
	return `${EPISODE_PREFIX}${provider}`;
}

/** A placement source's display name: its provider's label ("TMDb", "TheDiscDB"). Before the provider list
 * loads, an episode source shows its provider id and the disc map "Disc map"; any other id is its own label. */
export function sourceLabel(sourceId: string): string {
	if (sourceId === DISC_MAP_SOURCE) return providersWith('disc_map')[0]?.label ?? 'Disc map';
	if (sourceId.startsWith(EPISODE_PREFIX)) return providerLabel(sourceId.slice(EPISODE_PREFIX.length));
	return sourceId;
}

/** Whether the disc map placed a track: its role or its episode number came from it. */
function placedByDiscMap(track: TrackIdentityView): boolean {
	const provenance = track.identity_provenance ?? {};
	return provenance.role === DISC_MAP_SOURCE || provenance.episode_number === DISC_MAP_SOURCE;
}

/** The placement sources whose result stands, in claim order: those with status ok (a claim with no status is
 * ok). The disc map is ok whenever it knows the disc, even when its entry placed no title or it is left out of
 * the TV shows list, so with the tracks at hand it stands only when it placed one of them. Without a tracks
 * list (the review card) it cannot be told apart and stands. */
export function standingSources(identity: IdentityView): string[] {
	const sources = identity.sources ?? {};
	const ok = Object.keys(sources).filter((id) => isPlacementSource(id) && (sources[id]?.status ?? 'ok') === 'ok');
	if (!identity.tracks || identity.tracks.some(placedByDiscMap)) return ok;
	return ok.filter((id) => id !== DISC_MAP_SOURCE);
}

/** The placement source the resolver applied, in its order: the pin, then the
 * source the tracks' provenance names (what actually won), then the first standing
 * clean source, then the first standing held source (applied as a guess). */
export function activeSource(identity: IdentityView): string | null {
	const pinned = identity.pin?.episode;
	if (pinned) return pinned;
	const sources = identity.sources ?? {};
	const ok = standingSources(identity);
	const counts = new Map<string, number>();
	for (const t of identity.tracks ?? []) {
		for (const src of Object.values(t.identity_provenance ?? {})) {
			if (ok.includes(src)) counts.set(src, (counts.get(src) ?? 0) + 1);
		}
	}
	let applied: string | null = null;
	let best = 0;
	for (const [src, n] of counts) {
		if (n > best) {
			applied = src;
			best = n;
		}
	}
	return applied ?? ok.find((id) => !sources[id]?.suggestion) ?? ok[0] ?? null;
}

/** The episode sources the panel can run, by their provider ids, in the
 * order it offers them: the providers that list episodes. */
export function episodeSources(): string[] {
	return providersWith('episodes').map((p) => p.id);
}

/** One choice of the Fix match form's source select. */
export interface EpisodeSourceOption {
	id: string;
	label: string;
	/** Its provider can't be asked under the current settings: the source can't run. */
	disabled: boolean;
}

/** A source whose provider the backend says can't be asked (switched off, no key): it can't run until it is
 * set up in Settings. */
export function notConfigured(claim: SourceSummary | undefined): boolean {
	return claim?.unusable_reason != null;
}

/** The Fix match form's source choices, in `episodeSources` order. A source whose provider can't be asked is
 * off. */
export function episodeSourceOptions(identity: IdentityView | null): EpisodeSourceOption[] {
	return episodeSources().map((id) => {
		const off = notConfigured(identity?.sources?.[episodeSourceId(id)]);
		return { id, label: providerLabel(id), disabled: off };
	});
}

/** A provider's label ("tmdb" is "TMDb"). An id with no label is its own
 * label, and no id is ''. */
export function shortSourceLabel(id: string | null | undefined): string {
	return id ? providerLabel(id) : '';
}

/** The source the per-row picker lists episodes from: the active source
 * when it is an episode source, else the first of `episodeSources` that ran
 * and could answer (ok or miss). With nothing ran, the first of
 * `episodeSources` when another source (the disc map) placed the tracks;
 * null otherwise. */
export function pickerSourceFor(identity: IdentityView | null, active: string | null): string | null {
	const own = episodeProvider(active);
	if (own) return own;
	const ran = episodeSources().find((id) => {
		const st = identity?.sources?.[episodeSourceId(id)]?.status;
		return st === 'ok' || st === 'miss';
	});
	if (ran) return ran;
	return active ? (episodeSources()[0] ?? null) : null;
}
