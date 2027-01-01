// The episode screen's Automatic line: the settings that placed this job's
// episodes on their own, each as one short phrase, read the way the Identity
// card's Preview reads them.
import { databasesUnused, enabledSources, type DiscKind } from '$lib/jobs/identity-card';
import { providerLabel } from '$lib/settings/provider-labels';
import { withProviderValues } from '$lib/settings/provider-settings';
import { providersWith } from '$lib/stores/metadata-providers.svelte';
import { DISC_MAP_SOURCE } from '$lib/episodes/sources';
import type { ConfigView, DiscType, IdentityView, ProviderView } from '$lib/types/api.gen';

/** The disc kind the Preview knows a job's disc as; a disc of no known kind reads as a Blu-ray. */
function discKind(disc: DiscType): DiscKind {
	return disc === 'dvd' || disc === 'cd' ? disc : 'bluray';
}

/** The disc map's phrase: off (its disc database is off, or reads no disc of this kind), no entry for this disc, a
 * failed lookup, or on: before online lookup when it heads the TV shows list, after the source above it when it
 * is ranked lower, and naming the disc only (no episode placed) when it is not in the list. */
function discMapPhrase(
	provider: ProviderView,
	ranked: string[],
	unused: ReadonlySet<string>,
	identity: IdentityView | null
): string {
	if (unused.has(provider.id)) return `${provider.label} off`;
	const status = identity?.sources?.[DISC_MAP_SOURCE]?.status;
	if (status === 'miss') return `${provider.label}: no entry for this disc`;
	if (status === 'error') return `${provider.label}: lookup failed`;
	const rank = ranked.indexOf(provider.id);
	if (rank < 0) return `${provider.label} on, not in the TV shows list`;
	return rank === 0
		? `${provider.label} on, before online lookup`
		: `${provider.label} on, after ${providerLabel(ranked[rank - 1])}`;
}

/** The Automatic line's phrases, in order: the disc map, Apply confident matches (held when the job's match is
 * a guess), the TV shows ranking (less a disc database that places nothing on this disc) and the runtime
 * tolerance. */
export function automaticPhrases(
	config: ConfigView,
	identity: IdentityView | null,
	unsure: boolean,
	disc: DiscType
): string[] {
	const values = withProviderValues(config as unknown as Record<string, unknown>);
	const unused = databasesUnused(discKind(disc), values);
	const ranked = enabledSources(values, 'episode_sources', unused);
	const provider = providersWith('disc_map')[0];
	const apply = config.episode_auto_apply
		? `Apply confident matches on${unsure ? ', held' : ''}`
		: 'Apply confident matches off';
	const tv = ranked.map((id, i) => `${i + 1} ${providerLabel(id)}`);
	return [
		...(provider ? [discMapPhrase(provider, ranked, unused, identity)] : []),
		apply,
		`TV shows: ${tv.length ? tv.join(', ') : 'none'}`,
		`Tolerance ${config.episode_match_tolerance_seconds} s`
	];
}
