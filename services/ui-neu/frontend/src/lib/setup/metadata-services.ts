// The setup walkthrough's Identification step, worked out from the provider list: the services that need no key,
// and the API keys a movie lookup needs.
import type { ProviderView } from '$lib/types/api.gen';
import { providerFieldKey } from '$lib/settings/provider-settings';

export interface KeylessService {
	name: string;
	what: string;
}

/** What a keyless service does, by the first thing the provider list says it does. */
const WHAT: [(p: ProviderView) => boolean, string][] = [
	[(p) => p.capabilities.includes('episodes'), 'TV episode lookup'],
	[(p) => p.kinds.includes('music'), 'Music CDs'],
	[(p) => p.capabilities.includes('fingerprints'), 'Disc fingerprints from other ARM users'],
	[(p) => p.capabilities.includes('disc_map'), 'Disc maps that label titles and pick the main feature']
];

/** The services that work without a key, in provider order, with what each does. */
export function keylessServices(providers: ProviderView[]): KeylessService[] {
	return providers
		.filter((p) => !p.requires_key)
		.map((p) => ({ name: p.label, what: WHAT.find(([does]) => does(p))?.[1] ?? 'Title lookup' }));
}

/** The names of the keyless services that look titles up. */
export function keylessLookups(providers: ProviderView[]): string[] {
	return providers
		.filter((p) => !p.requires_key && p.capabilities.includes('search') && p.kinds.length)
		.map((p) => p.label);
}

/** The form keys of the API keys that let ARM look movies up. */
export function movieLookupKeys(providers: ProviderView[]): string[] {
	return providers.flatMap((p) =>
		p.requires_key && p.capabilities.includes('search') && p.kinds.includes('movie')
			? [providerFieldKey(p.id, p.requires_key)]
			: []
	);
}
