// The backend's metadata providers (GET /api/metadata/providers): every
// provider it has registered, with its label, id keys, kinds and
// capabilities. The match picker, the episode sources and every provider
// label read it, so the UI names no provider itself. A module-level
// singleton the root layout fills once per page load (`hydrateMetadataProviders`
// in stores/config.ts); empty until then, when labels show the ids.

import type { ProviderView } from '$lib/types/api.gen';

let providers = $state<ProviderView[]>([]);

export function setMetadataProviders(list: ProviderView[]): void {
	providers = list;
}

export const metadataProviders = {
	get list(): ProviderView[] {
		return providers;
	}
};

/** The provider with id `id`; undefined for an id the backend did not list. */
export function providerById(id: string | null | undefined): ProviderView | undefined {
	return providers.find((p) => p.id === id);
}

/** The providers that have `capability` (`search`, `episodes`, ...), in the backend's order. */
export function providersWith(capability: string): ProviderView[] {
	return providers.filter((p) => p.capabilities.includes(capability));
}
