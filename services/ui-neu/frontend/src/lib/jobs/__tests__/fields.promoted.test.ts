import { describe, it, expect } from 'vitest';
import { videoTypeLabel, buildMetadataFields, buildFactGroups, type FactGroup } from '../fields';
import { createJob } from '$lib/__fixtures__/job';
import { setMetadataProviders } from '$lib/stores/metadata-providers.svelte';
import { METADATA_PROVIDERS } from '$lib/__fixtures__/metadata-providers';

describe('videoTypeLabel', () => {
	it('maps known types', () => {
		expect(videoTypeLabel('movie')).toBe('Movie');
		expect(videoTypeLabel('series')).toBe('Series');
		expect(videoTypeLabel('music')).toBe('Music');
		expect(videoTypeLabel('data')).toBe('Data');
	});
	it('passes through unknown and falls back for empty', () => {
		expect(videoTypeLabel('anime')).toBe('anime');
		expect(videoTypeLabel(null)).toBe('Unknown');
	});
});

const fieldByLabel = (fields: ReturnType<typeof buildMetadataFields>, label: string) =>
	fields.find((f) => f.label === label);

describe('buildMetadataFields — promoted fields', () => {
	it('promotes Disc # and Disc total as two cells, each set in place', () => {
		const fields = buildMetadataFields(createJob({ disc_number: 1, disc_total: 2 }));
		expect(fieldByLabel(fields, 'Disc #')).toMatchObject({ value: '1', edit: 'disc_number', raw: '1' });
		expect(fieldByLabel(fields, 'Disc total')).toMatchObject({ value: '2', edit: 'disc_total', raw: '2' });
	});

	it('promotes Disc # without total', () => {
		const fields = buildMetadataFields(createJob({ disc_number: 1, disc_total: null }));
		expect(fieldByLabel(fields, 'Disc #')?.value).toBe('1');
		expect(fieldByLabel(fields, 'Disc total')).toBeUndefined();
	});

	it('a TV job always offers Season, Disc # and Disc total, empty as "-"', () => {
		const fields = buildMetadataFields(createJob({ media_type: 'tv', metadata_json: {} }));
		expect(fieldByLabel(fields, 'Season')).toMatchObject({ value: '-', edit: 'season', raw: '' });
		expect(fieldByLabel(fields, 'Disc #')).toMatchObject({ value: '-', edit: 'disc_number', raw: '' });
		expect(fieldByLabel(fields, 'Disc total')).toMatchObject({ value: '-', edit: 'disc_total', raw: '' });
		expect(fieldByLabel(fields, 'Year')).toMatchObject({ edit: 'year' });
	});

	it('shows Poster source Manual then Auto', () => {
		expect(
			fieldByLabel(buildMetadataFields(createJob({ poster_url_manual: 'm', poster_url: 'a' })), 'Poster')?.value
		).toBe('Manual');
		expect(
			fieldByLabel(buildMetadataFields(createJob({ poster_url_manual: null, poster_url: 'a' })), 'Poster')?.value
		).toBe('Auto');
		expect(
			fieldByLabel(buildMetadataFields(createJob({ poster_url_manual: null, poster_url: null })), 'Poster')
		).toBeUndefined();
	});

	it('promotes Type / each provider id (labelled and linked from the provider list) / Season', () => {
		const ids = { imdb: 'tt1234567', tmdb: '1399', tmdb_kind: 'tv', tvdb: '81189', tvmaze: '82', anidb: '5' };
		const fields = buildMetadataFields(
			createJob({ season: 2, media_type: 'tv', metadata_json: { identity: { provider: 'tmdb', external_ids: ids } } })
		);
		expect(fieldByLabel(fields, 'Type')?.value).toBe('Series');
		expect(fieldByLabel(fields, 'IMDb')?.link).toBe('https://www.imdb.com/title/tt1234567/');
		// The kind its kind key names picks TMDb's TV page.
		expect(fieldByLabel(fields, 'TMDb')?.link).toBe('https://www.themoviedb.org/tv/1399');
		expect(fieldByLabel(fields, 'TVDB')?.link).toBe('https://thetvdb.com/dereferrer/series/81189');
		expect(fieldByLabel(fields, 'TVmaze')?.link).toBe('https://www.tvmaze.com/shows/82');
		// An id no provider owns, and a kind tag, get no cell.
		expect(fields.map((f) => f.value)).not.toContain('5');
		expect(fields.map((f) => f.value)).not.toContain('tv');
		expect(fieldByLabel(fields, 'Season')?.value).toBe('02');
	});

	it('shows an id whose kind is unknown without a link, and a CD only its music ids', () => {
		const movie = buildMetadataFields(
			createJob({ metadata_json: { identity: { provider: 'tmdb', external_ids: { tmdb: '603', imdb: 'tt1' } } } })
		);
		expect(fieldByLabel(movie, 'TMDb')).toMatchObject({ value: '603', link: undefined });
		const cd = buildMetadataFields(
			createJob({
				disc_type: 'cd',
				metadata_json: {
					identity: { provider: 'musicbrainz', external_ids: { imdb: 'tt1', musicbrainz_release: 'mb1' } }
				}
			})
		);
		expect(fieldByLabel(cd, 'IMDb')).toBeUndefined();
		expect(fieldByLabel(cd, 'MusicBrainz')?.link).toBe('https://musicbrainz.org/release/mb1');
	});

	it('labels an id with its provider name when the list names no id label', () => {
		setMetadataProviders([{ ...METADATA_PROVIDERS[2], id_label: null }]);
		const fields = buildMetadataFields(
			createJob({ metadata_json: { identity: { provider: 'tvmaze', external_ids: { tvmaze: '82' } } } })
		);
		expect(fieldByLabel(fields, 'TVmaze')?.value).toBe('82');
	});

	it('shows no id cells before the provider list loads', () => {
		setMetadataProviders([]);
		const fields = buildMetadataFields(
			createJob({ metadata_json: { identity: { provider: 'tmdb', external_ids: { tmdb: '603' } } } })
		);
		expect(fields.map((f) => f.value)).not.toContain('603');
	});

	it('promotes Artist / Album', () => {
		const fields = buildMetadataFields(
			createJob({ metadata_json: { music: { artist: 'The Beatles', album: 'Abbey Road' } } })
		);
		expect(fieldByLabel(fields, 'Artist')?.value).toBe('The Beatles');
		expect(fieldByLabel(fields, 'Album')?.value).toBe('Abbey Road');
	});

	it('always offers Artist and Album as text edits on a CD, blank when unset', () => {
		const fields = buildMetadataFields(createJob({ disc_type: 'cd', metadata_json: {} }));
		expect(fieldByLabel(fields, 'Artist')).toMatchObject({ value: '-', raw: '', textEdit: 'artist' });
		expect(fieldByLabel(fields, 'Album')).toMatchObject({ value: '-', raw: '', textEdit: 'album' });
	});

	it('starts the CD Artist and Album editors from the stored values', () => {
		const fields = buildMetadataFields(
			createJob({ disc_type: 'cd', metadata_json: { music: { artist: 'Lali Puna', album: 'Two Windows' } } })
		);
		expect(fieldByLabel(fields, 'Artist')).toMatchObject({ value: 'Lali Puna', raw: 'Lali Puna' });
		expect(fieldByLabel(fields, 'Album')).toMatchObject({ value: 'Two Windows', raw: 'Two Windows' });
	});

	it('keeps Artist read-only on a video disc', () => {
		const fields = buildMetadataFields(createJob({ metadata_json: { music: { artist: 'The Beatles' } } }));
		expect(fieldByLabel(fields, 'Artist')?.textEdit).toBeUndefined();
	});

	it('adds Titles count only when rip_progress is absent', () => {
		const scanned = buildMetadataFields(
			createJob({
				rip_progress: null,
				metadata_json: {
					scan_result: {
						disc_type: 'bluray',
						titles: [
							{ index: 0, duration_seconds: 0 },
							{ index: 1, duration_seconds: 0 },
							{ index: 2, duration_seconds: 0 }
						]
					}
				}
			})
		);
		expect(fieldByLabel(scanned, 'Titles')?.value).toBe('3');

		const ripping = buildMetadataFields(
			createJob({
				rip_progress: {
					tracks_done: 1,
					tracks_total: 3,
					tracks_failed: 0,
					current_track_id: null,
					current_track_index: null
				},
				metadata_json: {
					scan_result: {
						disc_type: 'bluray',
						titles: [
							{ index: 0, duration_seconds: 0 },
							{ index: 1, duration_seconds: 0 },
							{ index: 2, duration_seconds: 0 }
						]
					}
				}
			})
		);
		// Base "Tracks" cell is authoritative; "Titles" not added.
		expect(fieldByLabel(ripping, 'Titles')).toBeUndefined();
		expect(fieldByLabel(ripping, 'Tracks')?.value).toBe('1 / 3');
	});

	it('promotes nothing extra for a bare job but its Movie type', () => {
		const fields = buildMetadataFields(createJob({ metadata_json: {} }));
		expect(fieldByLabel(fields, 'Type')?.value).toBe('Movie');
		for (const label of ['Disc #', 'Poster', 'IMDb', 'TMDb', 'TVDB', 'Season', 'Artist', 'Album', 'Titles']) {
			expect(fieldByLabel(fields, label)).toBeUndefined();
		}
	});
});

const labelsOf = (groups: FactGroup[], key: FactGroup['key']) =>
	groups.find((g) => g.key === key)?.fields.map((f) => f.label) ?? [];

describe('buildFactGroups', () => {
	it('splits a movie into the Disc, Job and Sources columns, in that order', () => {
		setMetadataProviders(METADATA_PROVIDERS);
		const groups = buildFactGroups(
			createJob({
				status: 'ripped',
				media_type: 'movie',
				rip_method: 'auto',
				rip_invocation: 'mkv_all',
				poster_url: 'http://x/p.jpg',
				metadata_json: { identity: { provider: 'omdb', video_type: 'movie', external_ids: { imdb: 'tt1' } } }
			})
		);
		expect(groups.map((g) => g.key)).toEqual(['disc', 'job', 'sources']);
		expect(labelsOf(groups, 'disc')).toEqual(expect.arrayContaining(['Disc Type', 'Drive']));
		expect(labelsOf(groups, 'job')).toEqual(expect.arrayContaining(['Status', 'Year', 'Rip method', 'State', 'Type']));
		expect(labelsOf(groups, 'sources')).toEqual(['IMDb', 'Poster']);
	});

	it('links the IMDb id in the Sources column, as the title bar badge did', () => {
		setMetadataProviders(METADATA_PROVIDERS);
		const groups = buildFactGroups(
			createJob({ metadata_json: { identity: { provider: 'omdb', external_ids: { imdb: 'tt1' } } } })
		);
		const imdb = groups.find((g) => g.key === 'sources')?.fields.find((f) => f.label === 'IMDb');
		expect(imdb?.link).toBe('https://www.imdb.com/title/tt1/');
	});

	it('puts Disc # and Disc total in the Disc column', () => {
		const groups = buildFactGroups(createJob({ disc_number: 1, disc_total: 2 }));
		expect(labelsOf(groups, 'disc')).toEqual(expect.arrayContaining(['Disc #', 'Disc total']));
	});

	it('puts Season, Artist and Album in the Job column', () => {
		const tv = buildFactGroups(createJob({ media_type: 'tv', season: 2 }));
		expect(labelsOf(tv, 'job')).toContain('Season');
		const cd = buildFactGroups(createJob({ disc_type: 'cd' }));
		expect(labelsOf(cd, 'job')).toEqual(expect.arrayContaining(['Artist', 'Album']));
	});

	it('leaves out a column with nothing in it', () => {
		const groups = buildFactGroups(createJob({ metadata_json: {}, poster_url: null, poster_url_manual: null }));
		expect(groups.map((g) => g.key)).toEqual(['disc', 'job']);
	});

	it("reads the type from the job's media type, so guests keep the Movie / TV word the title bar showed", () => {
		const tv = buildFactGroups(createJob({ media_type: 'tv', metadata_json: {} }));
		expect(tv.flatMap((g) => g.fields).find((f) => f.label === 'Type')?.value).toBe('Series');
		const movie = buildFactGroups(createJob({ disc_type: 'bluray', media_type: 'movie', metadata_json: {} }));
		expect(movie.flatMap((g) => g.fields).find((f) => f.label === 'Type')?.value).toBe('Movie');
		const unset = buildFactGroups(createJob({ disc_type: 'dvd', media_type: null, metadata_json: {} }));
		expect(unset.flatMap((g) => g.fields).find((f) => f.label === 'Type')?.value).toBe('Movie');
		const cd = buildFactGroups(createJob({ disc_type: 'cd', media_type: null, metadata_json: {} }));
		expect(cd.flatMap((g) => g.fields).find((f) => f.label === 'Type')).toBeUndefined();
	});
});
