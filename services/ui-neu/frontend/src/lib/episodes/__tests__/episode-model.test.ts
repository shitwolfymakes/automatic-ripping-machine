import { describe, it, expect } from 'vitest';
import { EXTRA_ROLES } from '$lib/jobs/track-roles';
import {
	failedSources,
	panelState,
	buildRows,
	placedCount,
	formatLength,
	nextInLine,
	pickerOptions,
	parseHandPick,
	pickedEpisodeName,
	placementMark,
	proposalCell,
	usedEpisodeNumbers
} from '../episode-model';
import type {
	EpisodeSummary,
	IdentityView,
	MatchOutcomeView,
	TrackIdentityView,
	JobView,
	TrackView,
	MatchPreview
} from '$lib/types/api.gen';
import { previewOver } from '$lib/__fixtures__/match-preview';

const job = (o: Partial<JobView> = {}) =>
	({ has_series: true, looks_episodic: true, media_type: 'tv', ...o }) as JobView;
const LENGTHS = [3093, 3033, 3092, 3070, 3078, 542];
const NAMES = ['The Ripper', 'The Zombie', 'They Have Been, They Are, They Will Be...', 'The Vampire', 'The Werewolf'];
const tracks = LENGTHS.map((d, i) => ({ id: `trk_${i}`, source_ref: `t0${i}`, duration_seconds: d }) as TrackView);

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

describe('panelState', () => {
	it('asks for the series when none is known (e.g. a movie id)', () => {
		expect(panelState(job({ has_series: false }), identity(), false)).toBe('noseries');
	});
	it('matching wins over stored rows', () => expect(panelState(job(), identity(), true)).toBe('matching'));
	it('applied / unsure; a pin is not a state', () => {
		expect(panelState(job(), identity(), false)).toBe('applied');
		// The resolver's flag on the job says a guess is applied, not the source's own suggestion flag.
		expect(panelState(job(), identity({}, true), false)).toBe('applied');
		expect(panelState(job({ episodes_unsure: true }), identity({}, true), false)).toBe('unsure');
		expect(panelState(job(), identity({ pin: { episode: 'placement:episode_runtime:tmdb' } }), false)).toBe('applied');
	});
	it('no match when every source missed', () => {
		const id = identity({
			sources: {
				'placement:episode_runtime:tmdb': { status: 'miss' },
				'placement:episode_runtime:tvdb': { status: 'skipped' }
			}
		});
		expect(panelState(job(), id, false)).toBe('nomatch');
	});
	it('no sources at all is a plain no match (cleared, or not yet run); only not-configured sources are unavailable', () => {
		expect(panelState(job(), identity({ sources: {} }), false)).toBe('nomatch');
		const off = {
			status: 'skipped',
			detail: 'no tmdb key configured',
			unusable_reason: 'no tmdb key configured'
		} as const;
		expect(
			panelState(
				job(),
				identity({ sources: { 'placement:episode_runtime:tmdb': off, 'placement:episode_runtime:tvmaze': off } }),
				false
			)
		).toBe('unavailable');
	});
});

describe('buildRows', () => {
	it('applied rows read Kolchak disc 1', () => {
		const rows = buildRows(tracks, identity(), null);
		expect(rows.map((r) => r.code)).toEqual(['S01E01', 'S01E02', 'S01E03', 'S01E04', 'S01E05', 'Extra']);
		expect(rows[3]).toMatchObject({
			ref: 't03',
			length: '51:10',
			name: 'The Vampire',
			origin: { kind: 'auto', source: 'placement:episode_runtime:tmdb' },
			confidence: 0.9
		});
		expect(rows[5].origin.kind).toBe('none');
		expect(placedCount(rows)).toBe(6);
		// The picker's own value: the episode as pickerOptions values it, a role for an extra.
		expect(rows[0].pickValue).toBe('s1e1');
		expect(rows[5].pickValue).toBe('extra');
	});
	it('rows placed by a held source are a guess only while the job is unsure', () => {
		const rows = buildRows(tracks, identity({}, true), null, true);
		expect(rows[0]).toMatchObject({
			code: 'S01E01',
			origin: { kind: 'guess', source: 'placement:episode_runtime:tmdb' },
			confidence: 0.6
		});
		// Resolved sure since (a clean result won): the same rows read as auto.
		expect(buildRows(tracks, identity({}, true), null)[0].origin.kind).toBe('auto');
	});
	it('a hand-set row is "you"', () => {
		const id = identity();
		id.tracks![5].identity_provenance = { role: 'manual' };
		expect(buildRows(tracks, id, null)[5]).toMatchObject({ handSet: true, origin: { kind: 'you' } });
	});
	it('a preview marks changed rows', () => {
		const preview = previewOver(identity(), [
			{
				source_id: 'placement:episode_runtime:tvmaze',
				matches: [
					{ source_ref: 't00', season: 1, episode: 2, episode_name: 'The Zombie', confidence: 0.81 },
					{ source_ref: 't01', season: 1, episode: 1, episode_name: 'The Ripper', confidence: 0.79 },
					{ source_ref: 't02', season: 1, episode: 3, episode_name: NAMES[2], confidence: 0.9 }
				]
			}
		]);
		const rows = buildRows(tracks, identity(), preview);
		expect(rows.filter((r) => r.changed).map((r) => r.ref)).toEqual(['t00', 't01']);
		expect(rows[0].proposed).toEqual({ code: 'S01E02', name: 'The Zombie', confidence: 0.81, matched: true });
		// A row the previewed source does not match carries what the apply leaves on it, with no score.
		expect(rows[3].proposed).toEqual({ code: 'S01E04', name: 'The Vampire', confidence: null, matched: false });
	});
	it('a preview proposes what its apply leaves on a track, not what the source matched', () => {
		// TVmaze matches t00 alone; its apply replaces TMDb's result, so t03 loses its episode and t04 turns extra.
		const preview: MatchPreview = {
			outcomes: [
				{
					source_id: 'placement:episode_runtime:tvmaze',
					matches: [{ source_ref: 't00', season: 1, episode: 1, episode_name: NAMES[0], confidence: 0.9 }]
				}
			],
			placements: {
				trk_0: { role: 'episode', season: 1, episode_number: 1, episode_name: NAMES[0] },
				trk_3: {},
				trk_4: { role: 'extra', season: 1, episode_number: 5, episode_name: 'Dropped' }
			}
		};
		const rows = buildRows(tracks, identity(), preview);
		expect(rows.filter((r) => r.changed).map((r) => r.ref)).toEqual(['t03', 't04']);
		expect(rows[3].proposed).toEqual({ code: 'Not placed', name: '', confidence: null, matched: false });
		expect(rows[4].proposed).toEqual({ code: 'Extra', name: '', confidence: null, matched: false });
		// The preview says nothing of t01: no proposal.
		expect(rows[1]).toMatchObject({ proposed: null, changed: false });
	});
	it('an apply result, which carries no placements, proposes nothing', () => {
		const applied: MatchPreview = {
			outcomes: [
				{ source_id: 'placement:episode_runtime:tvmaze', matches: [{ source_ref: 't00', season: 1, episode: 4 }] }
			]
		};
		expect(buildRows(tracks, identity(), applied).map((r) => r.proposed)).toEqual(tracks.map(() => null));
	});
	it('a preview never marks a hand-set row changed', () => {
		const id = identity();
		id.tracks![0].identity_provenance = { episode_number: 'manual' };
		const preview = previewOver(id, [
			{ source_id: 'placement:episode_runtime:tvmaze', matches: [{ source_ref: 't00', season: 1, episode: 4 }] }
		]);
		const [row] = buildRows(tracks, id, preview);
		expect(row.proposed?.code).toBe('S01E04');
		expect(row.changed).toBe(false);
	});
	it('a span renders E03-E04', () => {
		const id = identity();
		id.tracks![2].episode_number_end = 4;
		expect(buildRows(tracks, id, null)[2].code).toBe('S01E03-E04');
	});
	it('a seasonless episode renders no season, never an assumed one', () => {
		const id = identity();
		id.tracks![2].season = null;
		expect(buildRows(tracks, id, null)[2].code).toBe('S-E03');
	});
	it('values a seasonless episode e<n>, which never reads back as season 0', () => {
		const id = identity();
		id.tracks![2].season = null;
		const value = buildRows(tracks, id, null)[2].pickValue;
		expect(value).toBe('e3');
		expect(parseHandPick(value)).toBeNull();
	});
	it('carries the saved season and the length in seconds', () => {
		const id = identity();
		id.tracks![1].season = null;
		const withSeason = tracks.map((t, i) => (i === 1 ? { ...t, season: 3 } : t));
		const rows = buildRows(withSeason, id, null);
		expect(rows[0]).toMatchObject({ season: 1, seconds: 3093 });
		expect(rows[1].season).toBe(3);
		expect(rows[5]).toMatchObject({ season: null, seconds: 542 });
	});
});

describe('every claim source places a row', () => {
	const discMap = () => {
		const id = identity({ sources: { 'placement:disc_map': { status: 'ok' } } });
		for (const t of id.tracks!)
			t.identity_provenance = { episode_number: 'placement:disc_map', role: 'placement:disc_map' };
		return id;
	};
	it("TheDiscDB's rows are automatic, from the disc map", () => {
		const rows = buildRows(tracks, discMap(), null);
		expect(rows[0].origin).toEqual({ kind: 'auto', source: 'placement:disc_map' });
		expect(rows[5].origin).toEqual({ kind: 'auto', source: 'placement:disc_map' });
	});
	it('any other source is named too', () => {
		const id = identity();
		id.tracks![0].identity_provenance = { role: 'preset' };
		expect(buildRows(tracks, id, null)[0].origin).toEqual({ kind: 'auto', source: 'preset' });
	});
	it('an Include tick or an output name set by hand leaves the placement automatic', () => {
		const id = identity();
		id.tracks![0].identity_provenance = {
			episode_number: 'placement:episode_runtime:tmdb',
			excluded: 'manual',
			custom_filename: 'manual'
		};
		id.tracks![0].custom_filename = 'Pilot';
		const row = buildRows(tracks, id, null)[0];
		expect(row).toMatchObject({ handSet: false, nameSet: true, origin: { kind: 'auto' } });
	});
});

describe('placementMark', () => {
	const TMDB = 'placement:episode_runtime:tmdb';
	it('marks nothing on a row from the header source', () => {
		expect(placementMark(buildRows(tracks, identity(), null)[0], TMDB)).toBeNull();
	});
	it('marks a hand-set row "you", with no number', () => {
		const id = identity();
		id.tracks![0].identity_provenance = { episode_number: 'manual' };
		expect(placementMark(buildRows(tracks, id, null)[0], TMDB)).toEqual({ text: 'you', tone: 'you', title: null });
	});
	it('marks an unsure runtime match with its confidence and the hold reason', () => {
		const id = identity({}, true);
		id.sources![TMDB].extra = { hold_reasons: ['ambiguous'] };
		const row = buildRows(tracks, id, null, true)[0];
		expect(placementMark(row, TMDB)).toEqual({
			text: 'guess 0.60',
			tone: 'warning',
			title: 'The titles fit equally well one episode earlier or later.'
		});
	});
	it('names another source that filled the row', () => {
		const id = identity({
			sources: { [TMDB]: { status: 'ok' }, 'placement:disc_map': { status: 'ok' } }
		});
		id.tracks![0].identity_provenance = { episode_number: 'placement:disc_map' };
		expect(placementMark(buildRows(tracks, id, null)[0], TMDB)).toEqual({
			text: 'TheDiscDB',
			tone: 'info',
			title: null
		});
	});
	it('marks nothing on an unplaced row', () => {
		expect(placementMark(buildRows(tracks, identity(), null)[5], TMDB)).toBeNull();
	});
});

describe('skip and duplicate marks', () => {
	it('flags a track the winning source suggests skipping while it is still included', () => {
		const id = identity();
		id.tracks![1].proposals!['placement:episode_runtime:tmdb'].selected = false;
		expect(buildRows(tracks, id, null)[1].skip).toBe(true);
		const excluded = tracks.map((t, i) => (i === 1 ? { ...t, excluded: true } : t));
		expect(buildRows(excluded, id, null)[1].skip).toBe(false);
		expect(buildRows(tracks, id, null)[0].skip).toBe(false);
	});
	it('both rows of a repeated episode name each other', () => {
		const id = identity();
		id.tracks![1].episode_number = 1;
		const rows = buildRows(tracks, id, null);
		expect(rows[0].duplicateOf).toBe('t01');
		expect(rows[1].duplicateOf).toBe('t00');
		expect(rows[2].duplicateOf).toBeNull();
	});
	it('a two-part span overlapping another episode is a repeat', () => {
		const id = identity();
		id.tracks![2].episode_number_end = 4;
		const rows = buildRows(tracks, id, null);
		expect(rows[2].duplicateOf).toBe('t03');
		expect(rows[3].duplicateOf).toBe('t02');
	});
	it('the same number in another season is no repeat', () => {
		const id = identity();
		id.tracks![1].episode_number = 1;
		id.tracks![1].season = 2;
		expect(buildRows(tracks, id, null)[0].duplicateOf).toBeNull();
	});
});

it('formatLength', () => {
	expect(formatLength(3093)).toBe('51:33');
	expect(formatLength(542)).toBe('9:02');
	expect(formatLength(null)).toBe('-');
});
describe('failed sources and hand-set provenance', () => {
	const errOnly = () =>
		identity({
			sources: {
				'placement:episode_runtime:tmdb': { status: 'error', detail: 'boom' },
				'placement:episode_runtime:tvdb': { status: 'error' }
			}
		});
	it('error-only is nomatch and names the failed sources', () => {
		expect(panelState(job(), errOnly(), false)).toBe('nomatch');
		expect(failedSources(errOnly())).toEqual([
			{ id: 'placement:episode_runtime:tmdb', label: 'TMDb', detail: 'boom' },
			{ id: 'placement:episode_runtime:tvdb', label: 'TVDB', detail: null }
		]);
	});
	it('miss+error is nomatch, listing only the error', () => {
		const id = identity({
			sources: {
				'placement:episode_runtime:tmdb': { status: 'miss' },
				'placement:episode_runtime:tvmaze': { status: 'error', detail: 'x' }
			}
		});
		expect(panelState(job(), id, false)).toBe('nomatch');
		expect(failedSources(id).map((f) => f.id)).toEqual(['placement:episode_runtime:tvmaze']);
	});
	it('ok+error is applied', () => {
		const id = identity({
			sources: {
				'placement:episode_runtime:tmdb': { status: 'ok' },
				'placement:episode_runtime:tvdb': { status: 'error' }
			}
		});
		expect(panelState(job(), id, false)).toBe('applied');
	});
	it('any manual provenance value makes the row hand-set', () => {
		const id = identity();
		id.tracks![0].identity_provenance = { role: 'manual', episode_number: 'placement:episode_runtime:tmdb' };
		expect(buildRows(tracks, id, null)[0]).toMatchObject({ handSet: true, origin: { kind: 'you' } });
	});
	it('precedence: matching > unsure; manual-only is a plain no match', () => {
		expect(panelState(job({ episodes_unsure: true }), identity({}, true), true)).toBe('matching');
		expect(
			panelState(
				job({ episodes_unsure: true }),
				identity({ pin: { episode: 'placement:episode_runtime:tmdb' } }, true),
				false
			)
		).toBe('unsure');
		expect(panelState(job(), identity({ sources: { manual: { status: 'ok' } } }), false)).toBe('nomatch');
	});
});

describe('pickerOptions', () => {
	it('lists the episodes by number and leaves a used one in place, marked used', () => {
		const eps = [
			{ number: 3, name: 'C', runtime_s: 1520 },
			{ number: 1, name: 'A', runtime_s: 2700 },
			{ number: 2, name: 'B', runtime_s: 1500 }
		];
		expect(
			pickerOptions(eps, 2, new Set([2]))
				.slice(0, 3)
				.map((o) => [o.value, o.label])
		).toEqual([
			['s2e1', 'E01 A, 45m'],
			['s2e2', 'E02 B, 25m (used)'],
			['s2e3', 'E03 C, 25m']
		]);
	});
	it('labels specials as season 0 after the season, then the roles', () => {
		const eps = [
			{ number: 2, name: 'No runtime' },
			{ number: 1, name: 'Pilot', runtime_s: 4440, special: true },
			{ number: 1, name: 'First', runtime_s: 3000 }
		];
		expect(pickerOptions(eps, 1, new Set()).map((o) => [o.value, o.label])).toEqual([
			['s1e1', 'E01 First, 50m'],
			['s1e2', 'E02 No runtime'],
			['s0e1', 'S00E01 Pilot, 74m, special'],
			['trailer', 'Trailer'],
			['featurette', 'Featurette'],
			['deleted_scene', 'Deleted scene'],
			['behind_the_scenes', 'Behind the scenes'],
			['interview', 'Interview'],
			['short', 'Short'],
			['extra', 'Extra']
		]);
	});
});

describe('nextInLine', () => {
	const at = (trackId: string, pickValue = '') => ({ trackId, pickValue });
	const eps = [1, 2, 3, 4, 5].map((number) => ({ number, name: `E${number}` }));

	it('is the first free episode after the closest placed row above', () => {
		const rows = [at('a', 's1e1'), at('b', 's1e2'), at('c')];
		expect(nextInLine(rows, 'c', 1, eps, new Set([1, 2]))).toBe(3);
	});
	it('skips an episode another row holds', () => {
		const rows = [at('a', 's1e2'), at('b'), at('c', 's1e3')];
		expect(nextInLine(rows, 'b', 1, eps, new Set([2, 3]))).toBe(4);
	});
	it('starts from the season when no row above is placed in it', () => {
		const rows = [at('a', 's2e4'), at('b', 'extra'), at('c')];
		expect(nextInLine(rows, 'c', 1, eps, new Set([3]))).toBe(1);
	});
	it('goes back to the first free episode when none is free after the row above', () => {
		const rows = [at('a', 's1e5'), at('b')];
		expect(nextInLine(rows, 'b', 1, eps, new Set([1, 5]))).toBe(2);
	});
	it('is null when every episode is held, and passes over specials', () => {
		const rows = [at('a')];
		expect(nextInLine(rows, 'a', 1, eps, new Set([1, 2, 3, 4, 5]))).toBeNull();
		const withSpecial = [{ number: 1, name: 'Pilot', special: true }, ...eps.slice(1)];
		expect(nextInLine(rows, 'a', 1, withSpecial, new Set())).toBe(2);
	});
});

describe('placedCount', () => {
	const row = (code: string, kind: 'auto' | 'guess' | 'you' | 'none') =>
		({
			code,
			origin: { kind, source: kind === 'none' ? null : 'placement:episode_runtime:tmdb' }
		}) as unknown as ReturnType<typeof buildRows>[number];

	it('counts every placement on the tracks, a guess included', () => {
		const rows = [
			row('S01E01', 'auto'),
			row('S01E02', 'you'),
			row('Extra', 'none'),
			row('S01E04', 'guess'),
			row('Not placed', 'none')
		];
		expect(placedCount(rows)).toBe(4);
	});
});

describe('usedEpisodeNumbers', () => {
	const held = (trackId: string, season: number | null, episode: number | null, end?: number) =>
		({ track_id: trackId, season, episode_number: episode, episode_number_end: end }) as TrackIdentityView;

	it('leaves out the asking track own episode', () => {
		expect(usedEpisodeNumbers([held('a', 1, 2), held('b', 1, 3)], 1, 'a')).toEqual(new Set([3]));
	});

	it('leaves out the tracks of another season', () => {
		expect(usedEpisodeNumbers([held('a', 2, 2), held('b', 1, 3)], 1, 'z')).toEqual(new Set([3]));
	});

	it('leaves out a track with no episode', () => {
		expect(usedEpisodeNumbers([held('a', 1, null), held('b', 1, 3)], 1, 'z')).toEqual(new Set([3]));
	});

	it('adds the whole span of a two-part track', () => {
		expect(usedEpisodeNumbers([held('a', 1, 4, 6)], 1, 'z')).toEqual(new Set([4, 5, 6]));
	});

	it('adds up several tracks', () => {
		expect(usedEpisodeNumbers([held('a', 1, 1), held('b', 1, 2, 3)], 1, 'z')).toEqual(new Set([1, 2, 3]));
	});

	it('gives an empty set for no tracks', () => {
		expect(usedEpisodeNumbers([], 1, 'z')).toEqual(new Set());
	});
});

describe('parseHandPick', () => {
	it.each(EXTRA_ROLES)('reads %s as that role', (role) => {
		expect(parseHandPick(role)).toEqual({ role });
	});

	it('reads s2e5 as season 2, episode 5', () => {
		expect(parseHandPick('s2e5')).toEqual({ season: 2, episode: 5 });
	});

	it('reads s0e3 as season 0, episode 3', () => {
		expect(parseHandPick('s0e3')).toEqual({ season: 0, episode: 3 });
	});

	it.each(['', 'episode', 's2', 's2e', 'x2e5'])('gives null for %j', (value) => {
		expect(parseHandPick(value)).toBeNull();
	});

	it('reads back every value pickerOptions gives', () => {
		const eps = [
			{ number: 1, name: 'First', runtime_s: 3000 },
			{ number: 4, name: 'Fourth' },
			{ number: 2, name: 'Pilot', special: true }
		] as EpisodeSummary[];
		const picks = pickerOptions(eps, 3, new Set([4])).map((o) => [o.value, parseHandPick(o.value)]);
		expect(picks).toEqual([
			['s3e1', { season: 3, episode: 1 }],
			['s3e4', { season: 3, episode: 4 }],
			['s0e2', { season: 0, episode: 2 }],
			['trailer', { role: 'trailer' }],
			['featurette', { role: 'featurette' }],
			['deleted_scene', { role: 'deleted_scene' }],
			['behind_the_scenes', { role: 'behind_the_scenes' }],
			['interview', { role: 'interview' }],
			['short', { role: 'short' }],
			['extra', { role: 'extra' }]
		]);
	});
});

describe('pickedEpisodeName', () => {
	const list = [
		{ number: 1, name: 'First' },
		{ number: 2 },
		{ number: 1, name: 'Pilot', special: true }
	] as EpisodeSummary[];

	it('gives the name of a regular episode', () => {
		expect(pickedEpisodeName(list, 1, 1, 1)).toBe('First');
	});

	it('gives null when the list does not hold the episode', () => {
		expect(pickedEpisodeName(list, 1, 1, 9)).toBeNull();
	});

	it('gives null for a found episode with no name', () => {
		expect(pickedEpisodeName(list, 1, 1, 2)).toBeNull();
	});

	it('takes a special for a season 0 pick from a regular season list', () => {
		expect(pickedEpisodeName(list, 1, 0, 1)).toBe('Pilot');
	});

	it('does not take a regular episode of the same number for a season 0 pick', () => {
		expect(pickedEpisodeName([list[0]], 1, 0, 1)).toBeNull();
	});

	it('does not take a special for a regular season pick', () => {
		expect(pickedEpisodeName([list[2]], 1, 1, 1)).toBeNull();
	});

	it('matches every episode of a season 0 list to a season 0 pick', () => {
		expect(pickedEpisodeName([list[0]], 0, 0, 1)).toBe('First');
	});

	it('gives null for no list', () => {
		expect(pickedEpisodeName([], null, 1, 1)).toBeNull();
	});
});

describe('proposalCell', () => {
	// t00 changes (E01 -> E02), t01 stays E02, t02 is not in the preview, t05 (the extra) is not placed by it.
	const OUTCOMES: MatchOutcomeView[] = [
		{
			source_id: 'placement:episode_runtime:tvmaze',
			matches: [
				{ source_ref: 't00', season: 1, episode: 2, episode_name: 'The Zombie', confidence: 0.81 },
				{ source_ref: 't01', season: 1, episode: 2, episode_name: 'The Zombie', confidence: 0.88 },
				{ source_ref: 't03', season: 1, episode: 9 }
			]
		}
	];
	const preview = previewOver(identity(), OUTCOMES);

	it('shows a changed proposal with its code, name and score', () => {
		const rows = buildRows(tracks, identity(), preview);
		expect(proposalCell(rows[0], 'TVmaze')).toEqual({
			kind: 'changed',
			code: 'S01E02',
			name: 'The Zombie',
			confidence: 0.81
		});
	});

	it('reads a proposal that keeps the placement as same, with its score', () => {
		const rows = buildRows(tracks, identity(), preview);
		expect(proposalCell(rows[1], 'TVmaze')).toEqual({ kind: 'same', confidence: 0.88 });
	});

	it('keeps a hand-set row, whatever the source proposes', () => {
		const id = identity();
		id.tracks![3].identity_provenance = { episode_number: 'manual' };
		expect(proposalCell(buildRows(tracks, id, preview)[3], 'TVmaze')).toEqual({ kind: 'kept' });
	});

	it('names the source that keeps a placed row the preview does not place', () => {
		const rows = buildRows(tracks, identity(), preview);
		expect(proposalCell(rows[2], 'TVmaze')).toEqual({ kind: 'unplaced', text: 'not placed by TVmaze, TMDb keeps it' });
	});

	it('reads a placed row with no placing source as just not placed by the source', () => {
		const id = identity();
		id.tracks![5].role = 'extra';
		const rows = buildRows(tracks, id, preview);
		expect(rows[5].code).toBe('Extra');
		expect(proposalCell(rows[5], 'TVmaze')).toEqual({ kind: 'unplaced', text: 'not placed by TVmaze' });
	});

	it('reads an unplaced row the preview leaves unplaced as same, with no score', () => {
		const id = identity();
		Object.assign(id.tracks![2], { role: null, season: null, episode_number: null, identity_provenance: {} });
		const rows = buildRows(tracks, id, previewOver(id, OUTCOMES));
		expect(proposalCell(rows[2], 'TVmaze')).toEqual({ kind: 'same', confidence: null });
	});

	it('shows a placed row the apply takes the episode off as changed, never as kept by its source', () => {
		const dropped: MatchPreview = { ...preview, placements: { ...preview.placements, trk_2: { role: 'extra' } } };
		const rows = buildRows(tracks, identity(), dropped);
		expect(proposalCell(rows[2], 'TVmaze')).toEqual({ kind: 'changed', code: 'Extra', name: '', confidence: null });
	});

	it('reads a placed row outside a preview as not placed by the source', () => {
		const rows = buildRows(tracks, identity(), null);
		expect(proposalCell(rows[2], 'TVmaze')).toEqual({ kind: 'unplaced', text: 'not placed by TVmaze, TMDb keeps it' });
	});
});
