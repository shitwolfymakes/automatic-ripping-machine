import { describe, it, expect } from 'vitest';
import { automaticPhrases } from '../automatic';
import { setMetadataProviders } from '$lib/stores/metadata-providers.svelte';
import type { ConfigView, IdentityView } from '$lib/types/api.gen';

const config = (o: Partial<ConfigView> = {}, thediscdb = true) =>
	({
		provider_settings: { thediscdb: { enabled: thediscdb } },
		episode_auto_apply: true,
		episode_sources: ['thediscdb', 'tmdb', 'tvmaze', 'tvdb'],
		episode_match_tolerance_seconds: 300,
		...o
	}) as unknown as ConfigView;
const identity = (status?: 'ok' | 'miss' | 'error'): IdentityView => ({
	sources: status ? { 'placement:disc_map': { status } } : {}
});
const phrases = (c: ConfigView, id: IdentityView | null = identity('ok'), unsure = false) =>
	automaticPhrases(c, id, unsure, 'bluray');

describe('automaticPhrases', () => {
	it('reads the settings that placed the episodes, in order', () => {
		expect(phrases(config())).toEqual([
			'TheDiscDB on, before online lookup',
			'Apply confident matches on',
			'TV shows: 1 TheDiscDB, 2 TMDb, 3 TVmaze, 4 TVDB',
			'Tolerance 300 s'
		]);
	});
	it('says TheDiscDB had no entry or failed', () => {
		expect(phrases(config(), identity('miss'))[0]).toBe('TheDiscDB: no entry for this disc');
		expect(phrases(config(), identity('error'))[0]).toBe('TheDiscDB: lookup failed');
	});
	it('ranked below an online source, TheDiscDB places episodes after it', () => {
		const [disc, , tv] = phrases(config({ episode_sources: ['tmdb', 'thediscdb'] }));
		expect(disc).toBe('TheDiscDB on, after TMDb');
		expect(tv).toBe('TV shows: 1 TMDb, 2 TheDiscDB');
	});
	it('unticked in the TV shows list, TheDiscDB names the disc and places no episode', () => {
		const [disc, , tv] = phrases(config({ episode_sources: ['tmdb'] }));
		expect(disc).toBe('TheDiscDB on, not in the TV shows list');
		expect(tv).toBe('TV shows: 1 TMDb');
	});
	it('with its disc database off, TheDiscDB is off and leaves the TV shows ranking', () => {
		const [disc, , tv] = phrases(config({}, false), identity('miss'));
		expect(disc).toBe('TheDiscDB off');
		expect(tv).toBe('TV shows: 1 TMDb, 2 TVmaze, 3 TVDB');
	});
	it('a disc database that reads no disc of this kind is off for it; a disc of no known kind reads as a Blu-ray', () => {
		expect(automaticPhrases(config(), identity('ok'), false, 'cd')[0]).toBe('TheDiscDB off');
		expect(automaticPhrases(config(), identity('ok'), false, 'dvd')[0]).toBe('TheDiscDB on, before online lookup');
		expect(automaticPhrases(config(), identity('ok'), false, 'unknown')[0]).toBe('TheDiscDB on, before online lookup');
	});
	it('reads the configured ranking with no identity yet', () => {
		expect(phrases(config(), null)).toEqual([
			'TheDiscDB on, before online lookup',
			'Apply confident matches on',
			'TV shows: 1 TheDiscDB, 2 TMDb, 3 TVmaze, 4 TVDB',
			'Tolerance 300 s'
		]);
	});
	it('says a guess was held from automatic apply', () => {
		expect(phrases(config(), identity(), true)[1]).toBe('Apply confident matches on, held');
		expect(phrases(config({ episode_auto_apply: false }), identity(), true)[1]).toBe('Apply confident matches off');
	});
	it('says when no TV show source is ranked, and reads a missing list as none', () => {
		expect(phrases(config({ episode_sources: [] }), null)[2]).toBe('TV shows: none');
		expect(phrases(config({ episode_sources: undefined }), null)[2]).toBe('TV shows: none');
	});
	it('has no disc phrase when no provider maps discs', () => {
		setMetadataProviders([]);
		expect(phrases(config(), null)).toEqual([
			'Apply confident matches on',
			'TV shows: 1 thediscdb, 2 tmdb, 3 tvmaze, 4 tvdb',
			'Tolerance 300 s'
		]);
	});
});
