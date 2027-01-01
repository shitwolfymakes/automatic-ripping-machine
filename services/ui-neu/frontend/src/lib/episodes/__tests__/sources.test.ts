import { describe, it, expect } from 'vitest';
import {
	activeSource,
	episodeSourceOptions,
	notConfigured,
	episodeProvider,
	episodeSourceId,
	episodeSources,
	isPlacementSource,
	pickerSourceFor,
	shortSourceLabel,
	sourceLabel
} from '../sources';
import { panelState } from '$lib/episodes/episode-model';
import { METADATA_PROVIDERS } from '$lib/__fixtures__/metadata-providers';
import { setMetadataProviders } from '$lib/stores/metadata-providers.svelte';
import type { IdentityView, SourceSummary, TrackIdentityView, JobView } from '$lib/types/api.gen';

const job = (o: Partial<JobView> = {}) =>
	({ has_series: true, looks_episodic: true, media_type: 'tv', ...o }) as JobView;
const LENGTHS = [3093, 3033, 3092, 3070, 3078, 542];
const NAMES = ['The Ripper', 'The Zombie', 'They Have Been, They Are, They Will Be...', 'The Vampire', 'The Werewolf'];

function identity(o: Partial<IdentityView> = {}, suggestion = false): IdentityView {
	return {
		sources: { 'placement:episode_runtime:tmdb': { status: 'ok', suggestion } },
		pin: {},
		tracks: LENGTHS.map((_, i): TrackIdentityView => ({
			track_id: `trk_${i}`,
			source_ref: `t0${i}`,
			// A held result is on the tracks like a clean one; only the source's flag differs.
			role: i === 5 ? 'extra' : 'episode',
			season: i === 5 ? null : 1,
			episode_number: i === 5 ? null : i + 1,
			episode_name: i === 5 ? null : NAMES[i],
			identity_provenance: i === 5 ? {} : { episode_number: 'placement:episode_runtime:tmdb' },
			proposals:
				i === 5
					? {}
					: {
							'placement:episode_runtime:tmdb': {
								season: 1,
								episode: i + 1,
								episode_name: NAMES[i],
								confidence: suggestion ? 0.6 : 0.9
							}
						}
		})),
		...o
	};
}

it('activeSource is the pinned source id', () => {
	expect(activeSource(identity({ pin: { episode: 'placement:episode_runtime:tvmaze' } }))).toBe(
		'placement:episode_runtime:tvmaze'
	);
});
it('activeSource ignores the manual claims entry', () => {
	expect(
		activeSource(
			identity({ sources: { manual: { status: 'ok' }, 'placement:episode_runtime:tvmaze': { status: 'ok' } } })
		)
	).toBe('placement:episode_runtime:tvmaze');
});

describe('the disc map is a placement source', () => {
	const discMapApplied = (): IdentityView => {
		const base = identity();
		return {
			...base,
			sources: { 'placement:disc_map': { status: 'ok' }, 'placement:episode_runtime:tmdb': { status: 'miss' } },
			tracks: base.tracks!.map((t) => ({ ...t, identity_provenance: { episode_number: 'placement:disc_map' } }))
		};
	};
	it('is the active source when its placements won', () => {
		expect(activeSource(discMapApplied())).toBe('placement:disc_map');
	});
	it('is applied, never a plain no match', () => {
		expect(panelState(job(), discMapApplied(), false)).toBe('applied');
	});
	it('is applied even when every episode source is not set up', () => {
		const id = discMapApplied();
		id.sources!['placement:episode_runtime:tmdb'] = { status: 'skipped', unusable_reason: 'no tmdb key configured' };
		expect(panelState(job(), id, false)).toBe('applied');
	});
	it('without a tracks list (the review card) an ok disc map stands', () => {
		expect(activeSource({ ...discMapApplied(), tracks: undefined })).toBe('placement:disc_map');
	});
	it('stands when only a role came from it', () => {
		const id = discMapApplied();
		id.tracks = id.tracks!.map((t) => ({ ...t, identity_provenance: { role: 'placement:disc_map' } }));
		expect(activeSource(id)).toBe('placement:disc_map');
		expect(panelState(job(), id, false)).toBe('applied');
	});

	describe('ok but it placed no track (its entry joins no title, or it is left out of the TV shows list)', () => {
		const unplaced = (sources: IdentityView['sources']): IdentityView => ({
			...discMapApplied(),
			sources,
			// The disc map ticked the titles and nothing else: a tick is no placement.
			tracks: identity().tracks!.map((t) => ({ ...t, identity_provenance: { excluded: 'placement:disc_map' } }))
		});
		const discMapOnly = () =>
			unplaced({ 'placement:disc_map': { status: 'ok' }, 'placement:episode_runtime:tmdb': { status: 'miss' } });

		it('is not the active source, and the panel is a plain no match', () => {
			expect(activeSource(discMapOnly())).toBeNull();
			expect(panelState(job(), discMapOnly(), false)).toBe('nomatch');
		});
		it('leaves the panel unavailable when every episode source is not set up', () => {
			const id = discMapOnly();
			id.sources!['placement:episode_runtime:tmdb'] = { status: 'skipped', unusable_reason: 'no tmdb key configured' };
			expect(panelState(job(), id, false)).toBe('unavailable');
		});
		it('gives way to an episode source that is ok', () => {
			const id = unplaced({
				'placement:disc_map': { status: 'ok' },
				'placement:episode_runtime:tvmaze': { status: 'ok' }
			});
			expect(activeSource(id)).toBe('placement:episode_runtime:tvmaze');
			expect(panelState(job(), id, false)).toBe('applied');
		});
		it('a track with no provenance counts for nothing', () => {
			const id = discMapOnly();
			id.tracks = id.tracks!.map((t) => ({ ...t, identity_provenance: undefined }));
			expect(activeSource(id)).toBeNull();
		});
	});

	it('names a placement source', () => {
		expect(isPlacementSource('placement:disc_map')).toBe(true);
		expect(isPlacementSource('placement:episode_runtime:tmdb')).toBe(true);
		expect(isPlacementSource('manual')).toBe(false);
		expect(isPlacementSource('hint:volume_label')).toBe(false);
	});
});

describe('activeSource agrees with the resolver', () => {
	const tvmazeApplied = (): IdentityView => {
		const base = identity();
		return {
			...base,
			sources: {
				'placement:episode_runtime:tmdb': { status: 'ok', suggestion: true },
				'placement:episode_runtime:tvmaze': { status: 'ok' }
			},
			tracks: (base.tracks ?? []).map((t) =>
				t.role === 'extra' ? t : { ...t, identity_provenance: { episode_number: 'placement:episode_runtime:tvmaze' } }
			)
		};
	};
	it('the source named in the tracks provenance beats an earlier unpinned suggestion', () => {
		expect(activeSource(tvmazeApplied())).toBe('placement:episode_runtime:tvmaze');
		expect(panelState(job(), tvmazeApplied(), false)).toBe('applied');
	});
	it('without provenance a non-suggestion ok source beats a suggestion', () => {
		const id = { ...tvmazeApplied(), tracks: [] };
		expect(activeSource(id)).toBe('placement:episode_runtime:tvmaze');
	});
	it('without a tracks list a non-suggestion ok source is still chosen', () => {
		const id = { ...tvmazeApplied(), tracks: undefined };
		expect(activeSource(id)).toBe('placement:episode_runtime:tvmaze');
	});
	const withProvenance = (provenance: (string | null)[]): IdentityView => {
		const base = identity();
		return {
			...base,
			sources: {
				'placement:episode_runtime:tmdb': { status: 'ok' },
				'placement:episode_runtime:tvmaze': { status: 'ok' }
			},
			tracks: provenance.map((src, i) => ({
				...(base.tracks ?? [])[i],
				identity_provenance: (src ? { episode_number: src } : {}) as Record<string, string>
			}))
		};
	};
	it('the source with more provenance counts wins over one counted first', () => {
		expect(
			activeSource(
				withProvenance([
					'placement:episode_runtime:tmdb',
					'placement:episode_runtime:tvmaze',
					'placement:episode_runtime:tvmaze'
				])
			)
		).toBe('placement:episode_runtime:tvmaze');
	});
	it('the source counted first keeps the win when the later one has fewer or equal counts', () => {
		expect(
			activeSource(
				withProvenance([
					'placement:episode_runtime:tmdb',
					'placement:episode_runtime:tmdb',
					'placement:episode_runtime:tvmaze'
				])
			)
		).toBe('placement:episode_runtime:tmdb');
		expect(activeSource(withProvenance(['placement:episode_runtime:tmdb', 'placement:episode_runtime:tvmaze']))).toBe(
			'placement:episode_runtime:tmdb'
		);
	});
	it('an identity without sources has no active source', () => {
		expect(activeSource(identity({ sources: undefined, tracks: [] }))).toBeNull();
	});
	it('a track without provenance counts for no source', () => {
		const base = identity();
		const bare = (base.tracks ?? []).map((t) => ({ ...t, identity_provenance: undefined }));
		expect(activeSource({ ...base, tracks: bare })).toBe('placement:episode_runtime:tmdb');
	});
	it('falls back to an ok suggestion when nothing else is ok', () => {
		const id = identity({
			sources: { 'placement:episode_runtime:tmdb': { status: 'ok', suggestion: true } },
			tracks: []
		});
		expect(activeSource(id)).toBe('placement:episode_runtime:tmdb');
	});
});

describe('episodeSourceOptions', () => {
	const withSource = (s: Record<string, unknown>) =>
		({ sources: { 'placement:episode_runtime:tvmaze': s } }) as unknown as IdentityView;
	const tvmaze = (i: IdentityView | null) => episodeSourceOptions(i).find((o) => o.id === 'tvmaze');

	it('lists the three sources in order with their labels', () => {
		expect(episodeSourceOptions(null).map((o) => [o.id, o.label])).toEqual([
			['tmdb', 'TMDb'],
			['tvmaze', 'TVmaze'],
			['tvdb', 'TVDB']
		]);
	});

	it('turns a source off when the backend says its provider cannot be asked', () => {
		const off = { status: 'skipped', detail: 'tvmaze is switched off', unusable_reason: 'tvmaze is switched off' };
		expect(tvmaze(withSource(off))?.disabled).toBe(true);
	});

	it('keeps a source on when it was skipped for another reason', () => {
		expect(tvmaze(withSource({ status: 'skipped', detail: 'rate limited' }))?.disabled).toBe(false);
	});

	it('keeps a source on when it was skipped with no detail', () => {
		expect(tvmaze(withSource({ status: 'skipped' }))?.disabled).toBe(false);
	});

	it('keeps a source on whose detail merely reads like a missing setting', () => {
		expect(tvmaze(withSource({ status: 'skipped', detail: 'not configured' }))?.disabled).toBe(false);
	});

	it('keeps every source on with no identity', () => {
		expect(episodeSourceOptions(null).map((o) => o.disabled)).toEqual([false, false, false]);
	});
});

describe('shortSourceLabel', () => {
	it('names a known source', () => {
		expect(shortSourceLabel('tmdb')).toBe('TMDb');
	});

	it('uses an id with no label as its own label', () => {
		expect(shortSourceLabel('other')).toBe('other');
	});

	it('gives "" for no id', () => {
		expect(shortSourceLabel(null)).toBe('');
		expect(shortSourceLabel(undefined)).toBe('');
	});
});

describe('episodeProvider', () => {
	it('is the provider an episode source id names', () => {
		expect(episodeProvider('placement:episode_runtime:tvdb')).toBe('tvdb');
	});

	it('is null for any other source, a bare prefix, or no id', () => {
		expect(episodeProvider('placement:disc_map')).toBeNull();
		expect(episodeProvider('tvdb')).toBeNull();
		expect(episodeProvider('placement:episode_runtime:')).toBeNull();
		expect(episodeProvider('placement:episode_runtime:other')).toBeNull();
		expect(episodeProvider(null)).toBeNull();
		expect(episodeProvider(undefined)).toBeNull();
	});
});

describe('episodeSourceId', () => {
	it('is the claim source id of a provider', () => {
		expect(episodeSourceId('tvmaze')).toBe('placement:episode_runtime:tvmaze');
	});
});

describe('sourceLabel', () => {
	it('names an episode source by its provider, and the disc map as TheDiscDB', () => {
		expect(sourceLabel('placement:episode_runtime:tmdb')).toBe('TMDb');
		expect(sourceLabel('placement:disc_map')).toBe('TheDiscDB');
	});

	it('uses any other id, or an unknown provider, as its own label', () => {
		expect(sourceLabel('hint:volume_label')).toBe('hint:volume_label');
		expect(sourceLabel('placement:episode_runtime:other')).toBe('other');
	});
});

describe('pickerSourceFor', () => {
	const ran = (s: Record<string, string>) =>
		({
			sources: Object.fromEntries(Object.entries(s).map(([k, v]) => [`placement:episode_runtime:${k}`, { status: v }]))
		}) as unknown as IdentityView;

	it('uses the active source', () => {
		expect(pickerSourceFor(ran({ tmdb: 'ok' }), 'placement:episode_runtime:tvdb')).toBe('tvdb');
	});

	it('takes the first source that ran ok', () => {
		expect(pickerSourceFor(ran({ tvmaze: 'ok', tvdb: 'ok' }), null)).toBe('tvmaze');
	});

	it('takes the first source that ran miss', () => {
		expect(pickerSourceFor(ran({ tvdb: 'miss' }), null)).toBe('tvdb');
	});

	it('passes over error and skipped', () => {
		expect(pickerSourceFor(ran({ tmdb: 'error', tvmaze: 'skipped', tvdb: 'ok' }), null)).toBe('tvdb');
	});

	it('lists episodes from the first episode source when the disc map placed the tracks', () => {
		expect(pickerSourceFor(ran({ tvdb: 'miss' }), 'placement:disc_map')).toBe('tvdb');
		expect(pickerSourceFor(ran({}), 'placement:disc_map')).toBe(episodeSources()[0]);
	});

	it('gives null when none ran', () => {
		expect(pickerSourceFor(ran({ tmdb: 'error' }), null)).toBeNull();
	});

	it('gives null with no identity', () => {
		expect(pickerSourceFor(null, null)).toBeNull();
	});

	it('gives null when the disc map placed the tracks and no provider lists episodes', () => {
		setMetadataProviders([]);
		expect(pickerSourceFor(ran({}), 'placement:disc_map')).toBeNull();
	});
});

describe('notConfigured', () => {
	const claim = (o: Partial<SourceSummary>) => ({ status: 'ok', ...o }) as SourceSummary;

	it('is true when the backend states why the provider cannot be asked', () => {
		expect(notConfigured(claim({ status: 'skipped', unusable_reason: 'no tvdb key configured' }))).toBe(true);
		expect(notConfigured(claim({ status: 'ok', unusable_reason: 'tvdb is switched off' }))).toBe(true);
	});

	it('is false without a reason, whatever the detail says', () => {
		expect(notConfigured(claim({ status: 'skipped', detail: 'not configured' }))).toBe(false);
		expect(notConfigured(claim({ status: 'skipped', unusable_reason: null }))).toBe(false);
		expect(notConfigured(claim({ status: 'skipped' }))).toBe(false);
	});

	it('is false with no claim', () => {
		expect(notConfigured(undefined)).toBe(false);
	});
});

describe('the episode sources come from the provider list', () => {
	it('are the providers that list episodes, in the backend order', () => {
		expect(episodeSources()).toEqual(['tmdb', 'tvmaze', 'tvdb']);
	});

	it('take in a provider the backend adds, with its label', () => {
		const added = { ...METADATA_PROVIDERS[2], id: 'newtv', label: 'New TV' };
		setMetadataProviders([...METADATA_PROVIDERS, added]);
		expect(episodeSources()).toEqual(['tmdb', 'tvmaze', 'tvdb', 'newtv']);
		expect(episodeProvider('placement:episode_runtime:newtv')).toBe('newtv');
		expect(sourceLabel('placement:episode_runtime:newtv')).toBe('New TV');
		expect(episodeSourceOptions(null).at(-1)).toEqual({ id: 'newtv', label: 'New TV', disabled: false });
	});

	it('name the disc map after the provider that has one, and stay readable before the list loads', () => {
		expect(sourceLabel('placement:disc_map')).toBe('TheDiscDB');
		setMetadataProviders([]);
		expect(episodeSources()).toEqual([]);
		expect(sourceLabel('placement:disc_map')).toBe('Disc map');
		expect(sourceLabel('placement:episode_runtime:tmdb')).toBe('tmdb');
	});
});
