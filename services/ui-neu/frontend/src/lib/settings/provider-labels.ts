// How a provider and its ids are named and linked to the operator, shared by identify, the search source picker,
// the episode sources, the job page and the setup summary. Everything comes from the backend's provider list.
import { metadataProviders, providerById } from '$lib/stores/metadata-providers.svelte';
import type { ProviderView } from '$lib/types/api.gen';

/** A provider id's display name; an id the provider list does not have shows as itself. */
export function providerLabel(provider: string): string {
	return providerById(provider)?.label ?? provider;
}

/** The listed provider whose own ids use `key`. */
function idOwner(key: string): ProviderView | undefined {
	return metadataProviders.list.find((p) => p.id_key === key);
}

/** What the ids under `key` are called ("IMDb"); the key itself for one no listed provider owns. */
export function idLabel(key: string): string {
	return idOwner(key)?.id_label ?? key;
}

/** A provider's page for the work with id `id`, from its `detail_url_template` (`{id}`, and `{kind}`: the kind its
 * id kind key names in `ids`); undefined when it has no template, or the template needs a kind `ids` does not name. */
export function providerIdLink(
	provider: ProviderView,
	id: string,
	ids: Record<string, string> = {}
): string | undefined {
	const template = provider.detail_url_template;
	const kind = provider.id_kind_key ? ids[provider.id_kind_key] : undefined;
	if (!template || (template.includes('{kind}') && !kind)) return undefined;
	return template.replace('{id}', encodeURIComponent(id)).replace('{kind}', encodeURIComponent(kind ?? ''));
}

/** The page for id `id` under id key `key` (see `providerIdLink`); undefined when no listed provider owns the key. */
export function idLink(key: string, id: string, ids: Record<string, string> = {}): string | undefined {
	const owner = idOwner(key);
	return owner ? providerIdLink(owner, id, ids) : undefined;
}
