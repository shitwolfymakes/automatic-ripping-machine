// The episode screen's source switcher: one entry per source that can place episodes (the episode providers and
// the disc map), in the settings ranking, each with its state and its result for this disc.
import { metadataProviders } from '$lib/stores/metadata-providers.svelte';
import { plural } from '$lib/utils/plural';
import type { ConfigView, IdentityView, MatchOutcomeView, SourceSummary } from '$lib/types/api.gen';
import { DISC_MAP_SOURCE, episodeSourceId } from './sources';

export type SwitcherState = 'applied' | 'pinned' | 'previewing' | null;

export interface SwitcherSource {
	/** The provider id a match request names. */
	provider: string;
	/** The claim source id its placement is stored under. */
	sourceId: string;
	label: string;
	/** Its place in the settings ranking, from 1; null when the ranking does not list it. */
	rank: number | null;
	/** The disc map: its placement is stored, and season, disc and tolerance do not apply to it. */
	discMap: boolean;
	state: SwitcherState;
	/** Its result for this disc ("6 of 7, guess 0.50", "No entry for this disc", "Not set up"). */
	result: string;
	/** The state, rank and result as one line. */
	text: string;
	/** It can be previewed: it is set up, and a disc map has a placement to show. */
	previewable: boolean;
}

/** The source being previewed: its provider id, and the outcome once the preview landed. */
export interface Previewing {
	provider: string;
	outcome: MatchOutcomeView | null;
}

const STATE_WORD: Record<Exclude<SwitcherState, null>, string> = {
	applied: 'Applied',
	pinned: 'Pinned',
	previewing: 'Previewing'
};

/** The providers that place episodes, in the backend's order. */
function placingProviders(): { id: string; label: string; discMap: boolean }[] {
	return metadataProviders.list
		.filter((p) => p.capabilities.includes('episodes') || p.capabilities.includes('disc_map'))
		.map((p) => ({ id: p.id, label: p.label, discMap: p.capabilities.includes('disc_map') }));
}

function switchedOff(config: ConfigView | null, provider: string): boolean {
	const settings = (config?.provider_settings as Record<string, Record<string, unknown>> | undefined)?.[provider];
	return settings?.enabled === false;
}

/** What a source placed: from the preview's outcome when there is one, else from its stored proposals. */
interface Placed {
	status: SourceSummary['status'];
	placed: number;
	score: number | null;
	suggestion: boolean;
}

function storedPlaced(identity: IdentityView | null, sourceId: string): Placed | null {
	const stored = identity?.sources?.[sourceId];
	if (!stored) return null;
	const proposals = (identity?.tracks ?? []).map((t) => t.proposals?.[sourceId]).filter((p) => p?.episode != null);
	const confidences = proposals.map((p) => p?.confidence).filter((c): c is number => c != null);
	return {
		status: stored.status ?? 'ok',
		placed: proposals.length,
		score: confidences.length ? confidences.reduce((a, b) => a + b, 0) / confidences.length : null,
		suggestion: !!stored.suggestion
	};
}

function outcomePlaced(outcome: MatchOutcomeView): Placed {
	return {
		status: outcome.status ?? 'ok',
		placed: outcome.matches?.length ?? 0,
		score: outcome.score ?? null,
		suggestion: !!outcome.suggestion
	};
}

function resultText(placed: Placed | null, total: number, discMap: boolean): string {
	if (!placed) return 'Not run';
	switch (placed.status) {
		case 'error':
			return 'Lookup failed';
		case 'miss':
			return discMap ? 'No entry for this disc' : 'No match';
		case 'skipped':
			return 'Not run';
	}
	const count = `${placed.placed} of ${total}`;
	if (discMap) return `${count} exact`;
	const score = placed.score == null ? '' : placed.score.toFixed(2);
	const sure = placed.suggestion ? ['guess', score].filter(Boolean).join(' ') : score;
	return [count, sure].filter(Boolean).join(', ');
}

/** The switcher's sources: the settings ranking first (TheDiscDB in it), then every other source that places
 * episodes, unranked. `active` is the claim source id the header shows. */
export function switcherSources(
	identity: IdentityView | null,
	config: ConfigView | null,
	active: string | null,
	previewing: Previewing | null
): SwitcherSource[] {
	const providers = placingProviders();
	const ranking = (config?.episode_sources ?? []).filter((id) => providers.some((p) => p.id === id));
	const ordered = [
		...ranking.flatMap((id) => providers.filter((p) => p.id === id)),
		...providers.filter((p) => !ranking.includes(p.id))
	];
	const total = identity?.tracks?.length ?? 0;
	return ordered.map((p) => {
		const sourceId = p.discMap ? DISC_MAP_SOURCE : episodeSourceId(p.id);
		const rankAt = ranking.indexOf(p.id);
		const rank = rankAt < 0 ? null : rankAt + 1;
		const notSetUp = switchedOff(config, p.id) || identity?.sources?.[sourceId]?.unusable_reason != null;
		const shown = previewing?.provider === p.id && previewing.outcome;
		const placed = shown ? outcomePlaced(shown) : storedPlaced(identity, sourceId);
		const result = notSetUp ? 'Not set up' : resultText(placed, total, p.discMap);
		let state: SwitcherState = null;
		if (previewing?.provider === p.id) state = 'previewing';
		else if (sourceId === active) state = identity?.pin?.episode === sourceId ? 'pinned' : 'applied';
		const text = [state ? STATE_WORD[state] : null, rank == null ? null : `rank ${rank}`, result]
			.filter(Boolean)
			.join(', ');
		const storedOk = storedPlaced(identity, sourceId)?.status === 'ok';
		return {
			provider: p.id,
			sourceId,
			label: p.label,
			rank,
			discMap: p.discMap,
			state,
			result,
			text,
			previewable: !notSetUp && (!p.discMap || storedOk)
		};
	});
}

/** The preview bar's first line: how many tracks the apply changes, the hand-set ones it keeps, and that nothing
 * is saved yet. */
export function previewBarText(changed: number, kept: number, label: string): string {
	const keeps = kept
		? ` ${kept} ${plural(kept, 'track you set by hand is kept', 'tracks you set by hand are kept')}.`
		: '';
	return `${changed} ${plural(changed, 'track changes', 'tracks change')} if you apply ${label}.${keeps} Nothing is saved yet.`;
}

/** What applying does to the order: it pins the source for this job, over the source applied now (when another)
 * and the settings order. */
export function pinSentence(label: string, current: string | null): string {
	const over = current && current !== label ? `${current} and ` : '';
	return `Applying pins ${label} for this job: it outranks ${over}your settings order here.`;
}
