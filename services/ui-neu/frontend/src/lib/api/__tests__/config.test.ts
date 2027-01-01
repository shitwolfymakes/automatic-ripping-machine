import { describe, it, expect, vi, beforeEach } from 'vitest';

vi.mock('$lib/api/client', () => ({
	get: vi.fn(),
	apiFetch: vi.fn()
}));

import { get } from '$lib/api/client';
import type { ConfigView } from '$lib/types/api.gen';
import { fetchConfig } from '../config';
import { keyedProviders } from '$lib/settings/provider-settings';

const mockGet = vi.mocked(get);

/** Provider settings whose API keys are all `key` (a missing key when undefined), and a keyless provider's. */
function keys(key: string | undefined): ConfigView['provider_settings'] {
	const settings = Object.fromEntries(
		['tmdb', 'omdb', 'tvdb'].map((id) => [id, key === undefined ? {} : { api_key: key }])
	);
	return { ...settings, tvmaze: { base_url: 'https://api.tvmaze.com' } } as unknown as ConfigView['provider_settings'];
}

const FULL: Partial<ConfigView> = {
	transcode_capable: false,
	transcode_enabled: false,
	search_provider_movie: 'tmdb',
	search_provider_tv: 'tvdb',
	provider_settings: keys('<hidden>'),
	remove_raw_on_delete: false,
	remove_raw_on_abandon: true
};

function respondWith(view: Partial<ConfigView>) {
	mockGet.mockResolvedValue(view as ConfigView);
}

beforeEach(() => {
	mockGet.mockReset();
});

describe('fetchConfig', () => {
	it('GETs /api/config and maps every field of the response', async () => {
		respondWith(FULL);
		expect(await fetchConfig()).toEqual({
			transcoder_capable: false,
			transcoder_enabled: false,
			search_provider_movie: 'tmdb',
			search_provider_tv: 'tvdb',
			provider_settings: keys('<hidden>'),
			remove_raw_on_delete: false,
			remove_raw_on_abandon: true
		});
		expect(mockGet).toHaveBeenCalledWith('/api/config');
	});

	it('reads both transcode flags as true when the response leaves them out', async () => {
		// The backend always sends both flags today.
		const { transcode_capable: _capable, transcode_enabled: _enabled, ...rest } = FULL;
		respondWith(rest);
		const cfg = await fetchConfig();
		expect(cfg.transcoder_capable).toBe(true);
		expect(cfg.transcoder_enabled).toBe(true);
	});

	it('reads the search providers as null when the response leaves them out', async () => {
		const { search_provider_movie: _movie, search_provider_tv: _tv, ...rest } = FULL;
		respondWith(rest);
		const cfg = await fetchConfig();
		expect(cfg.search_provider_movie).toBeNull();
		expect(cfg.search_provider_tv).toBeNull();
	});

	it('reads both raw-files settings as null when the response leaves them out', async () => {
		const { remove_raw_on_delete: _onDelete, remove_raw_on_abandon: _onAbandon, ...rest } = FULL;
		respondWith(rest);
		const cfg = await fetchConfig();
		expect(cfg.remove_raw_on_delete).toBeNull();
		expect(cfg.remove_raw_on_abandon).toBeNull();
	});

	it.each([
		['a real key', 'sk-real'],
		['an empty string', ''],
		['a missing key', undefined]
	])('reads each keyed flag as false for %s', async (_label, key) => {
		respondWith({ ...FULL, provider_settings: keys(key) });
		expect(keyedProviders((await fetchConfig()).provider_settings)).toEqual({
			tmdb: false,
			omdb: false,
			tvdb: false,
			tvmaze: false
		});
	});

	it('reads only the mask as a saved key, one provider at a time', async () => {
		const settings = { tmdb: { api_key: '<hidden>' }, omdb: { api_key: 'sk-real' }, tvdb: null };
		respondWith({ ...FULL, provider_settings: settings as unknown as ConfigView['provider_settings'] });
		expect(keyedProviders((await fetchConfig()).provider_settings)).toEqual({ tmdb: true, omdb: false, tvdb: false });
	});

	it('knows no provider when the response leaves the provider settings out', async () => {
		const { provider_settings: _settings, ...rest } = FULL;
		respondWith(rest);
		expect((await fetchConfig()).provider_settings).toEqual({});
		expect(keyedProviders(undefined)).toEqual({});
	});
});
