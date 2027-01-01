import { describe, it, expect } from 'vitest';
import {
	hintIgnored,
	withHintIgnored,
	enabledLabels,
	enabledSources,
	databasesUnused,
	previewRows,
	isEmptyList,
	discDatabases,
	IGNORE_OPTIONS
} from '../identity-card';
import { METADATA_PROVIDERS } from '$lib/__fixtures__/metadata-providers';
import { setMetadataProviders } from '$lib/stores/metadata-providers.svelte';
import { IDENTITY_METAS, IDENTITY_DEFAULTS } from '../../__fixtures__/identity-metas';

const v = (over: Record<string, unknown> = {}) => ({ ...IDENTITY_DEFAULTS, ...over });

describe('isEmptyList', () => {
	it('an empty array is empty', () => {
		expect(isEmptyList({ movie_sources: [] }, 'movie_sources')).toBe(true);
	});

	it('a non-empty array is not empty', () => {
		expect(isEmptyList({ movie_sources: ['tmdb'] }, 'movie_sources')).toBe(false);
	});

	it('a missing key is not empty', () => {
		expect(isEmptyList({}, 'movie_sources')).toBe(false);
	});

	it('a non-array value is not empty', () => {
		expect(isEmptyList({ movie_sources: '' }, 'movie_sources')).toBe(false);
	});
});

describe('withHintIgnored', () => {
	it('ignoring label keeps bd_title; un-ignoring restores the default order', () => {
		const ignored = withHintIgnored({ disc_hint_sources: ['bd_title', 'iso_name', 'label'] }, 'label', true);
		expect(ignored).toEqual(['bd_title', 'iso_name']);
		expect(withHintIgnored({ disc_hint_sources: ignored }, 'label', false)).toEqual(['bd_title', 'iso_name', 'label']);
	});

	it('ignoring the ISO file name keeps the others; un-ignoring puts it between them', () => {
		const ignored = withHintIgnored({ disc_hint_sources: ['bd_title', 'iso_name', 'label'] }, 'iso_name', true);
		expect(ignored).toEqual(['bd_title', 'label']);
		expect(withHintIgnored({ disc_hint_sources: ignored }, 'iso_name', false)).toEqual([
			'bd_title',
			'iso_name',
			'label'
		]);
	});

	it('un-ignoring bd_title on [label] puts it first, never after label', () => {
		expect(withHintIgnored({ disc_hint_sources: ['label'] }, 'bd_title', false)).toEqual(['bd_title', 'label']);
		expect(withHintIgnored({ disc_hint_sources: ['label'] }, 'iso_name', false)).toEqual(['iso_name', 'label']);
	});

	it('ignoring on an empty list stays empty', () => {
		expect(withHintIgnored({ disc_hint_sources: [] }, 'label', true)).toEqual([]);
		expect(withHintIgnored({ disc_hint_sources: [] }, 'bd_title', true)).toEqual([]);
	});

	it('treats a non-array value as the default', () => {
		expect(withHintIgnored({ disc_hint_sources: null }, 'bd_title', true)).toEqual(['iso_name', 'label']);
		expect(withHintIgnored({}, 'label', false)).toEqual(['bd_title', 'iso_name', 'label']);
	});
});

describe('hintIgnored', () => {
	it('reads absence from disc_hint_sources, a non-array value as the default', () => {
		expect(hintIgnored({ disc_hint_sources: ['bd_title'] }, 'label')).toBe(true);
		expect(hintIgnored({ disc_hint_sources: ['bd_title'] }, 'bd_title')).toBe(false);
		expect(hintIgnored({}, 'label')).toBe(false);
	});
});

describe('enabledLabels', () => {
	it('maps the enabled entries to their enum labels, in order', () => {
		expect(enabledLabels(v({ episode_sources: ['tvdb', 'tmdb'] }), 'episode_sources', IDENTITY_METAS)).toEqual([
			'TVDB',
			'TMDb'
		]);
		expect(enabledLabels(v({ movie_sources: 'x' }), 'movie_sources', IDENTITY_METAS)).toEqual([]);
	});

	it('falls back to the raw entry when the key has no field to label it', () => {
		expect(enabledLabels({ movie_sources: ['tmdb'] }, 'movie_sources', [])).toEqual(['tmdb']);
	});
});

describe('enabledSources', () => {
	it('keeps the list in rank order less the skipped entries; a value that is no list is empty', () => {
		expect(enabledSources(v({ episode_sources: ['thediscdb', 'tvdb', 'tmdb'] }), 'episode_sources')).toEqual([
			'thediscdb',
			'tvdb',
			'tmdb'
		]);
		expect(
			enabledSources(v({ episode_sources: ['thediscdb', 'tvdb'] }), 'episode_sources', new Set(['thediscdb']))
		).toEqual(['tvdb']);
		expect(enabledSources(v({ episode_sources: null }), 'episode_sources')).toEqual([]);
	});
});

describe('databasesUnused', () => {
	it('names the databases switched off, and those that read no disc of the kind', () => {
		expect(databasesUnused('bluray', v())).toEqual(new Set(['arm_server']));
		expect(databasesUnused('dvd', v())).toEqual(new Set());
		expect(databasesUnused('dvd', v({ 'provider_settings.thediscdb.enabled': false }))).toEqual(new Set(['thediscdb']));
	});
});

const MOVIES = [
	{ rank: 1, label: 'TMDb' },
	{ rank: 2, label: 'OMDb' }
];
const TV = [
	{ rank: 1, label: 'TheDiscDB' },
	{ rank: 2, label: 'TMDb' },
	{ rank: 3, label: 'TVmaze' },
	{ rank: 4, label: 'TVDB' }
];
const TRUSTED = 'Applies confident matches';

describe('previewRows with the defaults', () => {
	it('Blu-ray', () => {
		expect(previewRows('bluray', v(), IDENTITY_METAS)).toEqual([
			{ key: 'disc', label: 'Disc', sentence: 'Disc title metadata and volume label, then TheDiscDB' },
			{ key: 'movie', label: 'Movies', sources: MOVIES, trust: TRUSTED },
			{ key: 'tv', label: 'TV shows', sources: TV, trust: TRUSTED }
		]);
	});

	it('DVD with CRC64 on names both databases', () => {
		const rows = previewRows('dvd', v(), IDENTITY_METAS);
		expect(rows.map((r) => r.key)).toEqual(['disc', 'movie', 'tv']);
		expect(rows[0].sentence).toBe('Volume label, then TheDiscDB and ARM community database');
	});

	it('CD has a disc row and a single music row', () => {
		expect(previewRows('cd', v(), IDENTITY_METAS)).toEqual([
			{ key: 'disc', label: 'Disc', sentence: 'Volume label and disc ID (track layout)' },
			{ key: 'music', label: 'Music', sources: [{ rank: 1, label: 'MusicBrainz' }], trust: TRUSTED }
		]);
	});
});

describe('previewRows states', () => {
	const disc = (kind: 'bluray' | 'dvd' | 'cd', over: Record<string, unknown>) =>
		previewRows(kind, v(over), IDENTITY_METAS)[0].sentence;

	it('both databases off leaves the volume label alone; one off drops only that one', () => {
		expect(
			disc('dvd', { 'provider_settings.thediscdb.enabled': false, 'provider_settings.arm_server.enabled': false })
		).toBe('Volume label');
		expect(disc('dvd', { 'provider_settings.thediscdb.enabled': false })).toBe(
			'Volume label, then ARM community database'
		);
		expect(disc('bluray', { 'provider_settings.thediscdb.enabled': false })).toBe(
			'Disc title metadata and volume label'
		);
	});

	it('TheDiscDB leaves the TV shows ranking when its disc database is off, the others keep their order', () => {
		const tv = (over: Record<string, unknown>) => previewRows('bluray', v(over), IDENTITY_METAS)[2].sources;
		expect(tv({ 'provider_settings.thediscdb.enabled': false })).toEqual([
			{ rank: 1, label: 'TMDb' },
			{ rank: 2, label: 'TVmaze' },
			{ rank: 3, label: 'TVDB' }
		]);
		expect(tv({ episode_sources: ['tmdb', 'thediscdb'] })).toEqual([
			{ rank: 1, label: 'TMDb' },
			{ rank: 2, label: 'TheDiscDB' }
		]);
	});

	it('an ignored hint drops out of the Disc sentence', () => {
		expect(disc('bluray', { disc_hint_sources: ['label'] })).toBe('Volume label, then TheDiscDB');
		expect(disc('bluray', { disc_hint_sources: ['bd_title'] })).toBe('Disc title metadata, then TheDiscDB');
		expect(disc('cd', { disc_hint_sources: ['bd_title'] })).toBe('Disc ID (track layout)');
	});

	it('no hint left reads Disc text ignored', () => {
		expect(disc('bluray', { disc_hint_sources: [] })).toBe('Disc text ignored');
		expect(disc('dvd', { disc_hint_sources: ['bd_title'] })).toBe('Disc text ignored');
	});

	it('an empty list has no pills and reads No sources on', () => {
		const movie = previewRows('bluray', v({ movie_sources: [] }), IDENTITY_METAS)[1];
		expect(movie).toEqual({ key: 'movie', label: 'Movies', sources: [], empty: 'No sources on', trust: TRUSTED });
	});

	it('an auto-apply switch off reads Waits for review', () => {
		const rows = previewRows('bluray', v({ movie_auto_apply: false }), IDENTITY_METAS);
		expect(rows[1].trust).toBe('Waits for review');
		expect(rows[2].trust).toBe(TRUSTED);
		expect(previewRows('cd', v({ music_auto_apply: false }), IDENTITY_METAS)[1].trust).toBe('Waits for review');
	});

	it('the TV row follows the TV show switch, not the episode one', () => {
		expect(previewRows('bluray', v({ tv_auto_apply: false }), IDENTITY_METAS)[2].trust).toBe('Waits for review');
		expect(previewRows('bluray', v({ episode_auto_apply: false }), IDENTITY_METAS)[2].trust).toBe(TRUSTED);
	});
});

describe('discDatabases', () => {
	it("lists each disc database's switch with its chips, and no other field", () => {
		expect(discDatabases(IDENTITY_METAS).map((db) => [db.key, db.name, db.chips])).toEqual([
			['provider_settings.thediscdb.enabled', 'TheDiscDB', ['Blu-ray', 'UHD', 'DVD']],
			['provider_settings.arm_server.enabled', 'ARM community database', ['DVD']]
		]);
	});

	it('names a disc kind it has no chip label for as it is', () => {
		const [thediscdb] = METADATA_PROVIDERS.filter((p) => p.id === 'thediscdb');
		const fields = thediscdb.settings_fields.map((f) => (f.name === 'enabled' ? { ...f, disc_kinds: ['hddvd'] } : f));
		setMetadataProviders([{ ...thediscdb, settings_fields: fields }]);
		expect(discDatabases(IDENTITY_METAS).map((db) => db.chips)).toEqual([['hddvd']]);
		setMetadataProviders(METADATA_PROVIDERS);
	});
});

describe('IGNORE_OPTIONS help', () => {
	const bdTitleHelp = () => IGNORE_OPTIONS.filter((o) => o.hint === 'bd_title').map((o) => o.help)[0];
	const [discMap] = METADATA_PROVIDERS.filter((p) => p.id === 'thediscdb');

	it('names the providers that map a disc, joined', () => {
		setMetadataProviders([discMap, { ...discMap, id: 'other_map', label: 'Other Map' }]);
		expect(bdTitleHelp()).toContain('the volume label, TheDiscDB and Other Map and online lookup');
		setMetadataProviders(METADATA_PROVIDERS);
	});

	it('says "the disc map" before the provider list loads', () => {
		setMetadataProviders([]);
		expect(bdTitleHelp()).toContain('the volume label, the disc map and online lookup');
		setMetadataProviders(METADATA_PROVIDERS);
	});
});
