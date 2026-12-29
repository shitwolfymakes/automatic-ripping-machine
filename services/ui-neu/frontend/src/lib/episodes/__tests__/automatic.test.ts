import { describe, it, expect } from 'vitest';
import { automaticPhrases } from '../automatic';
import type { ConfigView, IdentityView } from '$lib/types/api.gen';

const config = (o: Partial<ConfigView> = {}) =>
	({
		provider_settings: { thediscdb: { enabled: true } },
		episode_auto_apply: true,
		episode_sources: ['thediscdb', 'tmdb', 'tvmaze', 'tvdb'],
		episode_match_tolerance_seconds: 300,
		...o
	}) as unknown as ConfigView;
const identity = (status?: 'ok' | 'miss' | 'error'): IdentityView => ({
	sources: status ? { 'placement:disc_map': { status } } : {}
});

describe('automaticPhrases', () => {
	it('reads the settings that placed the episodes, in order', () => {
		expect(automaticPhrases(config(), identity('ok'), false)).toEqual([
			'TheDiscDB on, before online lookup',
			'Apply confident matches on',
			'TV shows: 1 TheDiscDB, 2 TMDb, 3 TVmaze, 4 TVDB',
			'Tolerance 300 s'
		]);
	});
	it('says TheDiscDB had no entry, failed, or is off', () => {
		expect(automaticPhrases(config(), identity('miss'), false)[0]).toBe('TheDiscDB: no entry for this disc');
		expect(automaticPhrases(config(), identity('error'), false)[0]).toBe('TheDiscDB: lookup failed');
		const off = config({
			provider_settings: { thediscdb: { enabled: false } } as unknown as ConfigView['provider_settings']
		});
		expect(automaticPhrases(off, identity('miss'), false)[0]).toBe('TheDiscDB off');
	});
	it('says a guess was held from automatic apply', () => {
		expect(automaticPhrases(config(), identity(), true)[1]).toBe('Apply confident matches on, held');
		expect(automaticPhrases(config({ episode_auto_apply: false }), identity(), true)[1]).toBe(
			'Apply confident matches off'
		);
	});
	it('says when no TV show source is ranked', () => {
		expect(automaticPhrases(config({ episode_sources: [] }), null, false)[2]).toBe('TV shows: none');
	});
});
