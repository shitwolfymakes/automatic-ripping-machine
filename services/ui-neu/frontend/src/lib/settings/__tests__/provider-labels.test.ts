import { describe, it, expect } from 'vitest';
import { idLabel, idLink, providerLabel } from '$lib/settings/provider-labels';
import { METADATA_PROVIDERS } from '$lib/__fixtures__/metadata-providers';
import { setMetadataProviders } from '$lib/stores/metadata-providers.svelte';

describe('providerLabel', () => {
	it('names a provider as the provider list does', () => {
		expect(providerLabel('tmdb')).toBe('TMDb');
		expect(providerLabel('arm_server')).toBe('ARM community database');
	});
	it('falls back to the id itself', () => {
		expect(providerLabel('somewhere_else')).toBe('somewhere_else');
	});
	it('shows every id as itself before the list loads', () => {
		setMetadataProviders([]);
		expect(providerLabel('tmdb')).toBe('tmdb');
	});
});

describe('idLabel / idLink', () => {
	it('name and link an id by the provider that owns its key', () => {
		expect(idLabel('imdb')).toBe('IMDb');
		expect(idLink('imdb', 'tt0133093')).toBe('https://www.imdb.com/title/tt0133093/');
		expect(idLink('tmdb', '1399', { tmdb_kind: 'tv' })).toBe('https://www.themoviedb.org/tv/1399');
	});
	it('give no link for a key no provider owns, or one whose kind is unknown', () => {
		expect(idLabel('anidb')).toBe('anidb');
		expect(idLink('anidb', '5')).toBeUndefined();
		expect(idLink('tmdb', '1399')).toBeUndefined();
	});
	it('give a provider with no page no link', () => {
		setMetadataProviders([{ ...METADATA_PROVIDERS[1], detail_url_template: null }]);
		expect(idLink('imdb', 'tt1')).toBeUndefined();
	});
});
