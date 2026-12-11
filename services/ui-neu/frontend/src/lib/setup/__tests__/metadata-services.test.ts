import { describe, expect, it } from 'vitest';
import type { ProviderView } from '$lib/types/api.gen';
import { METADATA_PROVIDERS } from '$lib/__fixtures__/metadata-providers';
import { keylessLookups, keylessServices, movieLookupKeys } from '../metadata-services';

describe('the Identification step from the provider list', () => {
	it('lists the services that need no key, with what each does', () => {
		expect(keylessServices(METADATA_PROVIDERS)).toEqual([
			{ name: 'TVmaze', what: 'TV episode lookup' },
			{ name: 'MusicBrainz', what: 'Music CDs' },
			{ name: 'ARM community database', what: 'Disc fingerprints from other ARM users' },
			{ name: 'TheDiscDB', what: 'Disc maps that label titles and pick the main feature' }
		]);
	});

	it('says a keyless title search looks titles up', () => {
		const added = {
			id: 'x',
			label: 'X',
			requires_key: null,
			capabilities: ['search'],
			kinds: ['movie']
		} as unknown as ProviderView;
		expect(keylessServices([added])).toEqual([{ name: 'X', what: 'Title lookup' }]);
	});

	it('names the keyless services that look titles up', () => {
		expect(keylessLookups(METADATA_PROVIDERS)).toEqual(['TVmaze', 'MusicBrainz']);
	});

	it('names the keys that let ARM look movies up', () => {
		expect(movieLookupKeys(METADATA_PROVIDERS)).toEqual([
			'provider_settings.tmdb.api_key',
			'provider_settings.omdb.api_key'
		]);
	});
});
