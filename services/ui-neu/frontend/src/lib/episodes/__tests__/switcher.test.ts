import { describe, it, expect } from 'vitest';
import { pinSentence, previewBarText, switcherSources } from '../switcher';
import { setMetadataProviders } from '$lib/stores/metadata-providers.svelte';
import { METADATA_PROVIDERS } from '$lib/__fixtures__/metadata-providers';
import type { ConfigView, IdentityView, MatchOutcomeView } from '$lib/types/api.gen';

const TMDB = 'placement:episode_runtime:tmdb';
const TVMAZE = 'placement:episode_runtime:tvmaze';
const TVDB = 'placement:episode_runtime:tvdb';
const DISC_MAP = 'placement:disc_map';

const config = (o: Record<string, unknown> = {}) =>
	({
		provider_settings: { thediscdb: { enabled: true } },
		episode_sources: ['thediscdb', 'tmdb', 'tvmaze', 'tvdb'],
		...o
	}) as unknown as ConfigView;

/** Seven tracks; `proposals` gives each source's proposal per track index. */
function identity(
	sources: IdentityView['sources'],
	proposals: Record<string, { episode?: number | null; confidence?: number | null; role?: string }[]> = {},
	pin: Record<string, string> = {}
): IdentityView {
	return {
		sources,
		pin,
		tracks: Array.from({ length: 7 }, (_, i) => ({
			track_id: `trk_${i}`,
			source_ref: `t0${i}`,
			proposals: Object.fromEntries(
				Object.entries(proposals)
					.filter(([, list]) => list[i])
					.map(([id, list]) => [id, list[i]])
			)
		}))
	} as unknown as IdentityView;
}

const six = (confidence: number | null) =>
	Array.from({ length: 6 }, (_, i) => ({ episode: i + 1, confidence })) as {
		episode: number;
		confidence: number | null;
	}[];

const byProvider = (list: ReturnType<typeof switcherSources>) => Object.fromEntries(list.map((s) => [s.provider, s]));

describe('switcherSources order', () => {
	it('follows the settings ranking, TheDiscDB included, ranked from 1', () => {
		const list = switcherSources(null, config(), null, null);
		expect(list.map((s) => [s.provider, s.rank])).toEqual([
			['thediscdb', 1],
			['tmdb', 2],
			['tvmaze', 3],
			['tvdb', 4]
		]);
	});

	it('puts a placing source the ranking leaves out after it, unranked, in the provider order', () => {
		const list = switcherSources(null, config({ episode_sources: ['tvmaze', 'tmdb'] }), null, null);
		expect(list.map((s) => [s.provider, s.rank])).toEqual([
			['tvmaze', 1],
			['tmdb', 2],
			['tvdb', null],
			['thediscdb', null]
		]);
		expect(byProvider(list).tvdb.text).toBe('Not run');
	});

	it('skips a ranked id that no provider places episodes for', () => {
		const list = switcherSources(null, config({ episode_sources: ['omdb', 'tvdb'] }), null, null);
		expect(list.map((s) => s.provider)).toEqual(['tvdb', 'tmdb', 'tvmaze', 'thediscdb']);
	});

	it('lists every placing source unranked while the settings have not loaded', () => {
		const list = switcherSources(null, null, null, null);
		expect(list.map((s) => [s.provider, s.rank])).toEqual([
			['tmdb', null],
			['tvmaze', null],
			['tvdb', null],
			['thediscdb', null]
		]);
	});

	it('takes in a provider the backend adds', () => {
		const added = { ...METADATA_PROVIDERS[2], id: 'newtv', label: 'New TV' };
		setMetadataProviders([...METADATA_PROVIDERS, added]);
		const list = switcherSources(null, config(), null, null);
		expect(list.at(-1)).toMatchObject({ provider: 'newtv', label: 'New TV', rank: null, discMap: false });
		expect(list.at(-1)?.sourceId).toBe('placement:episode_runtime:newtv');
	});

	it('marks the disc map and gives it the disc map source id', () => {
		const disc = byProvider(switcherSources(null, config(), null, null)).thediscdb;
		expect(disc).toMatchObject({ discMap: true, sourceId: DISC_MAP, label: 'TheDiscDB' });
	});
});

describe('switcherSources results', () => {
	it('reads an episode source as placed of total with its mean score', () => {
		const id = identity({ [TVMAZE]: { status: 'ok' } }, { [TVMAZE]: six(0.84) });
		expect(byProvider(switcherSources(id, config(), null, null)).tvmaze.result).toBe('6 of 7, 0.84');
	});

	it('reads a held source as a guess with its score, and a guess with no score as just guess', () => {
		const id = identity({ [TMDB]: { status: 'ok', suggestion: true } }, { [TMDB]: six(0.5) });
		expect(byProvider(switcherSources(id, config(), null, null)).tmdb.result).toBe('6 of 7, guess 0.50');
		const bare = identity({ [TMDB]: { status: 'ok', suggestion: true } }, { [TMDB]: six(null) });
		expect(byProvider(switcherSources(bare, config(), null, null)).tmdb.result).toBe('6 of 7, guess');
	});

	it('counts only the proposals that place an episode', () => {
		const id = identity(
			{ [TVDB]: { status: 'ok' } },
			{ [TVDB]: [{ episode: 1, confidence: 1 }, { role: 'extra' }, { episode: null }] }
		);
		expect(byProvider(switcherSources(id, config(), null, null)).tvdb.result).toBe('1 of 7, 1.00');
	});

	it('reads the disc map as exact', () => {
		const id = identity({ [DISC_MAP]: { status: 'ok' } }, { [DISC_MAP]: six(null) });
		expect(byProvider(switcherSources(id, config(), null, null)).thediscdb.result).toBe('6 of 7 exact');
	});

	it('reads a disc map miss as no entry, and an episode miss as no match', () => {
		const id = identity({ [DISC_MAP]: { status: 'miss' }, [TMDB]: { status: 'miss' } });
		const list = byProvider(switcherSources(id, config(), null, null));
		expect(list.thediscdb.result).toBe('No entry for this disc');
		expect(list.tmdb.result).toBe('No match');
	});

	it('reads an error as a failed lookup', () => {
		const id = identity({ [TVMAZE]: { status: 'error', detail: 'HTTP 502' } });
		expect(byProvider(switcherSources(id, config(), null, null)).tvmaze.result).toBe('Lookup failed');
	});

	it('reads a skipped source, or one with no result, as not run', () => {
		const id = identity({ [TVMAZE]: { status: 'skipped', detail: 'rate limited' } });
		const list = byProvider(switcherSources(id, config(), null, null));
		expect(list.tvmaze.result).toBe('Not run');
		expect(list.tvdb.result).toBe('Not run');
	});

	it('reads a source the backend says cannot be asked as not set up, whatever it returned', () => {
		const id = identity({ [TVDB]: { status: 'skipped', unusable_reason: 'no tvdb key configured' } });
		const tvdb = byProvider(switcherSources(id, config(), null, null)).tvdb;
		expect(tvdb.result).toBe('Not set up');
		expect(tvdb.previewable).toBe(false);
	});

	it('reads a provider switched off in Settings as not set up', () => {
		const id = identity({ [DISC_MAP]: { status: 'ok' } }, { [DISC_MAP]: six(null) });
		const off = config({ provider_settings: { thediscdb: { enabled: false } } });
		const disc = byProvider(switcherSources(id, off, null, null)).thediscdb;
		expect(disc.result).toBe('Not set up');
		expect(disc.previewable).toBe(false);
	});
});

describe('switcherSources states', () => {
	const id = identity({ [TMDB]: { status: 'ok' }, [TVMAZE]: { status: 'ok' } }, { [TMDB]: six(0.9) });

	it('marks the active source applied, with its rank', () => {
		const tmdb = byProvider(switcherSources(id, config(), TMDB, null)).tmdb;
		expect(tmdb.state).toBe('applied');
		expect(tmdb.text).toBe('Applied, rank 2, 6 of 7, 0.90');
	});

	it('marks the active source pinned when the pin names it', () => {
		const pinned = { ...id, pin: { episode: TMDB } };
		const tmdb = byProvider(switcherSources(pinned, config(), TMDB, null)).tmdb;
		expect(tmdb.state).toBe('pinned');
		expect(tmdb.text).toBe('Pinned, rank 2, 6 of 7, 0.90');
	});

	it('marks the previewed source previewing, with the preview outcome as its result', () => {
		const outcome = {
			source_id: TVMAZE,
			status: 'ok',
			score: 0.84,
			matches: [1, 2, 3].map((n) => ({ source_ref: `t0${n}`, episode: n }))
		} as MatchOutcomeView;
		const list = byProvider(switcherSources(id, config(), TMDB, { provider: 'tvmaze', outcome }));
		expect(list.tvmaze.state).toBe('previewing');
		expect(list.tvmaze.text).toBe('Previewing, rank 3, 3 of 7, 0.84');
		expect(list.tmdb.state).toBe('applied');
	});

	it('counts a preview outcome that lists no matches as placing none', () => {
		const outcome = { source_id: TVMAZE, status: 'ok' } as MatchOutcomeView;
		const list = byProvider(switcherSources(id, config(), TMDB, { provider: 'tvmaze', outcome }));
		expect(list.tvmaze.text).toBe('Previewing, rank 3, 0 of 7');
	});

	it('keeps the stored result while the preview runs', () => {
		const list = byProvider(switcherSources(id, config(), TMDB, { provider: 'tvmaze', outcome: null }));
		expect(list.tvmaze.text).toBe('Previewing, rank 3, 0 of 7');
	});

	it('previewing the applied source shows it as previewing', () => {
		const tmdb = byProvider(switcherSources(id, config(), TMDB, { provider: 'tmdb', outcome: null })).tmdb;
		expect(tmdb.state).toBe('previewing');
	});

	it('leaves a source with no rank and no state as its result alone', () => {
		const tvdb = byProvider(switcherSources(id, config({ episode_sources: [] }), TMDB, null)).tvdb;
		expect(tvdb.text).toBe('Not run');
		expect(tvdb.state).toBeNull();
	});
});

describe('switcherSources previewable', () => {
	it('lets any set-up episode source be previewed, run or not', () => {
		const list = byProvider(switcherSources(identity({ [TMDB]: { status: 'error' } }), config(), null, null));
		expect(list.tmdb.previewable).toBe(true);
		expect(list.tvdb.previewable).toBe(true);
	});

	it('lets the disc map be previewed only with a stored placement', () => {
		const stored = identity({ [DISC_MAP]: { status: 'ok' } }, { [DISC_MAP]: six(null) });
		expect(byProvider(switcherSources(stored, config(), null, null)).thediscdb.previewable).toBe(true);
		const miss = identity({ [DISC_MAP]: { status: 'miss' } });
		expect(byProvider(switcherSources(miss, config(), null, null)).thediscdb.previewable).toBe(false);
		expect(byProvider(switcherSources(null, config(), null, null)).thediscdb.previewable).toBe(false);
	});
});

describe('previewBarText', () => {
	it('counts the changed tracks and says nothing is saved', () => {
		expect(previewBarText(3, 0, 'TVmaze')).toBe('3 tracks change if you apply TVmaze. Nothing is saved yet.');
		expect(previewBarText(1, 0, 'TMDb')).toBe('1 track changes if you apply TMDb. Nothing is saved yet.');
		expect(previewBarText(0, 0, 'TMDb')).toBe('0 tracks change if you apply TMDb. Nothing is saved yet.');
	});

	it('says how many hand-set tracks are kept', () => {
		expect(previewBarText(3, 1, 'TVmaze')).toBe(
			'3 tracks change if you apply TVmaze. 1 track you set by hand is kept. Nothing is saved yet.'
		);
		expect(previewBarText(2, 2, 'TMDb')).toBe(
			'2 tracks change if you apply TMDb. 2 tracks you set by hand are kept. Nothing is saved yet.'
		);
	});
});

describe('pinSentence', () => {
	it('names the source applied now when it is another', () => {
		expect(pinSentence('TMDb', 'TheDiscDB')).toBe(
			'Applying pins TMDb for this job: it outranks TheDiscDB and your settings order here.'
		);
	});

	it('names only the settings order when nothing else is applied, or the same source is', () => {
		const only = 'Applying pins TMDb for this job: it outranks your settings order here.';
		expect(pinSentence('TMDb', null)).toBe(only);
		expect(pinSentence('TMDb', 'TMDb')).toBe(only);
	});
});
