import { describe, it, expect } from 'vitest';
import { chooseSource, effectiveSearchProvider, searchSources, sourceKeyed } from '../search-providers';
import { METADATA_PROVIDERS } from '$lib/__fixtures__/metadata-providers';
import { setMetadataProviders } from '$lib/stores/metadata-providers.svelte';

const ALL_KEYED = { tmdb: true, omdb: true, tvdb: true };
const NONE_KEYED = { tmdb: false, omdb: false, tvdb: false };

describe('searchSources', () => {
	it('offers each search type the providers that search it, in the backend order', () => {
		expect(searchSources('movie').map((o) => o.id)).toEqual(['tmdb', 'omdb']);
		expect(searchSources('tv').map((o) => o.id)).toEqual(['tmdb', 'omdb', 'tvmaze', 'tvdb']);
		expect(searchSources('tv').map((o) => o.label)).toEqual(['TMDb', 'OMDb', 'TVmaze', 'TVDB']);
	});

	it('offers a provider the backend adds, and none before the list loads', () => {
		const added = { ...METADATA_PROVIDERS[2], id: 'newtv', label: 'New TV' };
		setMetadataProviders([...METADATA_PROVIDERS, added]);
		expect(searchSources('tv').map((o) => o.id)).toEqual(['tmdb', 'omdb', 'tvmaze', 'tvdb', 'newtv']);
		setMetadataProviders([]);
		expect(searchSources('tv')).toEqual([]);
	});
});

describe('sourceKeyed', () => {
	it('needs no key for TVmaze', () => {
		expect(sourceKeyed('tvmaze', NONE_KEYED)).toBe(true);
	});

	it.each(['tmdb', 'omdb', 'tvdb'] as const)('follows the saved key for %s', (id) => {
		expect(sourceKeyed(id, ALL_KEYED)).toBe(true);
		expect(sourceKeyed(id, NONE_KEYED)).toBe(false);
	});

	it('counts a key the store does not know of as saved, and an unlisted provider as keyless', () => {
		expect(sourceKeyed('tmdb', {})).toBe(true);
		expect(sourceKeyed('unlisted', NONE_KEYED)).toBe(true);
	});
});

describe('chooseSource', () => {
	const tv = searchSources('tv');
	const movie = searchSources('movie');

	it('returns the pick while the type offers it', () => {
		expect(chooseSource(tv, 'tvdb', 'tmdb', ALL_KEYED)).toBe('tvdb');
	});

	it('ignores a pick the type does not offer', () => {
		expect(chooseSource(movie, 'tvdb', 'omdb', ALL_KEYED)).toBe('omdb');
	});

	it('uses the Settings default when it is keyed', () => {
		expect(chooseSource(tv, null, 'omdb', ALL_KEYED)).toBe('omdb');
	});

	it('starts on the first keyed source when the default key was removed', () => {
		expect(chooseSource(tv, null, 'tmdb', { tmdb: false, omdb: false, tvdb: true })).toBe('tvmaze');
		expect(chooseSource(movie, null, 'tmdb', { tmdb: false, omdb: true, tvdb: false })).toBe('omdb');
	});

	it('keeps the unkeyed default when no source is usable', () => {
		expect(chooseSource(movie, null, 'tmdb', NONE_KEYED)).toBe('tmdb');
	});

	it('has no source when the default is not one of the options', () => {
		expect(chooseSource(movie, null, 'tvmaze', ALL_KEYED)).toBeUndefined();
		expect(chooseSource(movie, null, null, ALL_KEYED)).toBeUndefined();
	});
});

/** A config whose provider settings hold a saved key for each provider in `keyed`. */
function withKeys(...keyed: string[]): Record<string, unknown> {
	return {
		provider_settings: Object.fromEntries(
			['tmdb', 'omdb', 'tvdb'].map((id) => [id, { api_key: keyed.includes(id) ? '<hidden>' : null }])
		)
	};
}

describe('effectiveSearchProvider', () => {
	it('honours the choice when its key is saved', () => {
		expect(effectiveSearchProvider({ ...withKeys('omdb'), search_provider_movie: 'omdb' }, 'movie')).toBe('omdb');
		expect(effectiveSearchProvider({ ...withKeys('tmdb'), search_provider_movie: 'tmdb' }, 'movie')).toBe('tmdb');
		expect(effectiveSearchProvider({ ...withKeys(), search_provider_tv: 'tvmaze' }, 'tv')).toBe('tvmaze');
	});

	it('reports the fallback the backend will use when the chosen key is missing', () => {
		// The seeded default is tmdb, so an OMDb-only install must not be told TMDb.
		expect(effectiveSearchProvider({ ...withKeys('omdb'), search_provider_movie: 'tmdb' }, 'movie')).toBe('omdb');
		expect(effectiveSearchProvider({ ...withKeys('tmdb'), search_provider_movie: 'omdb' }, 'movie')).toBe('tmdb');
		expect(effectiveSearchProvider({ ...withKeys(), search_provider_tv: 'tvdb' }, 'tv')).toBe('tvmaze');
	});

	it('has no provider when no movie key is saved', () => {
		// A TVDb-only install: the backend 400s a movie search, so the summary
		// must not name one.
		expect(effectiveSearchProvider(withKeys('tvdb'), 'movie')).toBeNull();
		expect(effectiveSearchProvider({ ...withKeys(), search_provider_movie: 'omdb' }, 'movie')).toBeNull();
	});

	it('ignores a choice the kind does not offer', () => {
		expect(effectiveSearchProvider({ ...withKeys('omdb'), search_provider_movie: 'tvmaze' }, 'movie')).toBe('omdb');
	});
});
