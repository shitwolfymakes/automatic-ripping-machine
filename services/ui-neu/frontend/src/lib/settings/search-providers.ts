import { keyedProviders } from '$lib/settings/provider-settings';
import type { KeyedSources } from '$lib/stores/config';
import { providerById, providersWith } from '$lib/stores/metadata-providers.svelte';

export interface SearchSourceOption {
	/** A provider id from the provider list. */
	id: string;
	label: string;
}

/** The sources a search type offers, in picker order: the providers that search that kind of work. */
export function searchSources(kind: 'movie' | 'tv'): SearchSourceOption[] {
	return providersWith('search')
		.filter((p) => p.kinds.includes(kind))
		.map((p) => ({ id: p.id, label: p.label }));
}

/** A keyless source is always usable; the others need a saved key (one `keyed` does not know of counts as saved,
 * like the store before it is hydrated). */
export function sourceKeyed(id: string, keyed: KeyedSources): boolean {
	return !providerById(id)?.requires_key || keyed[id] !== false;
}

/**
 * The source a search uses: the picked one while the type offers it; else the
 * Settings default for the type. When the default's key was removed, the first
 * usable source, or the default itself when none is usable. `undefined` when
 * the default is not one of the type's sources.
 */
export function chooseSource(
	options: SearchSourceOption[],
	picked: string | null,
	fromSettings: string | null,
	keyed: KeyedSources
): string | undefined {
	if (picked && options.some((o) => o.id === picked)) return picked;
	const settingsSource = options.find((o) => o.id === fromSettings)?.id;
	// The default's key was removed after it was chosen: start on the first
	// usable source; with none usable keep the default (the backend's 400 shows).
	if (settingsSource && !sourceKeyed(settingsSource, keyed)) {
		return options.find((o) => sourceKeyed(o.id, keyed))?.id ?? settingsSource;
	}
	return settingsSource;
}

/**
 * The provider the backend will actually search `kind` with, or null when no
 * provider that searches it is usable.
 *
 * `search_provider_<kind>` only takes effect while its key is saved; without
 * one the backend falls back to a source that has its key
 * (`metadata.source_selection.search_source`). Reporting the raw setting told
 * an OMDb-only install that titles come from TMDb.
 */
export function effectiveSearchProvider(config: Record<string, unknown>, kind: 'movie' | 'tv'): string | null {
	const options = searchSources(kind).map((o) => o.id);
	const chosen = config[`search_provider_${kind}`];
	const order = typeof chosen === 'string' && options.includes(chosen) ? [chosen, ...options] : options;
	const keyed = keyedProviders(config.provider_settings as object | undefined);
	return order.find((id) => sourceKeyed(id, keyed)) ?? null;
}
