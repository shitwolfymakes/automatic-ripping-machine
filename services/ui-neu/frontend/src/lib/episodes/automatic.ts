// The episode screen's Automatic line: the settings that placed this job's
// episodes on their own, each as one short phrase.
import { providerLabel } from '$lib/settings/provider-labels';
import { providersWith } from '$lib/stores/metadata-providers.svelte';
import { DISC_MAP_SOURCE } from '$lib/episodes/sources';
import type { ConfigView, IdentityView } from '$lib/types/api.gen';

/** The disc map's phrase: off in Settings, no entry for this disc, a failed lookup, or on (it names the disc
 * before online lookup). Null when no provider has a disc map. */
function discMapPhrase(config: ConfigView, identity: IdentityView | null): string | null {
	const provider = providersWith('disc_map')[0];
	if (!provider) return null;
	const settings = (config.provider_settings as Record<string, Record<string, unknown>> | undefined)?.[provider.id];
	if (settings?.enabled === false) return `${provider.label} off`;
	const status = identity?.sources?.[DISC_MAP_SOURCE]?.status;
	if (status === 'miss') return `${provider.label}: no entry for this disc`;
	if (status === 'error') return `${provider.label}: lookup failed`;
	return `${provider.label} on, before online lookup`;
}

/** The Automatic line's phrases, in order: the disc map, Apply confident matches (held when the job's match is
 * a guess), the TV shows ranking and the runtime tolerance. */
export function automaticPhrases(config: ConfigView, identity: IdentityView | null, unsure: boolean): string[] {
	const apply = config.episode_auto_apply
		? `Apply confident matches on${unsure ? ', held' : ''}`
		: 'Apply confident matches off';
	const ranked = (config.episode_sources ?? []).map((id, i) => `${i + 1} ${providerLabel(id)}`);
	const disc = discMapPhrase(config, identity);
	return [
		...(disc ? [disc] : []),
		apply,
		`TV shows: ${ranked.length ? ranked.join(', ') : 'none'}`,
		`Tolerance ${config.episode_match_tolerance_seconds} s`
	];
}
