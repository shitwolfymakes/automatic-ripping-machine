// Open arms the coverage tool reports that are Svelte's, not the component's:
// each text or attribute `{...}` below compiles to `(...) ?? ''`, and none of
// these values is null where it renders. The IMDb id in both links and the
// match detail (each inside its own #if), the miss line (inside `#if isMusic &&
// missLine`, and with a fallback text in the TV row), the season number, and
// the unmatched and total title counts. The Versions select's `value={...}`
// compiles to a guard that skips an unchanged value; no test re-renders it
// with the same value.
// The review card's facts list, rendered with plain props.
//
// Branch not forced here: the Disc row's `{#if discLine}` never turns false,
// since the disc type label is never empty ("Unknown" stands in for a missing
// type), so the row always shows.
import { describe, it, expect, vi, afterEach } from 'vitest';
import { renderComponent, screen, fireEvent, cleanup, within } from '$lib/testing/render';
import type { JobView, RipMethod, TrackView } from '$lib/types/api.gen';
import { readJobMetadata } from '$lib/jobs/metadata';
import type { EpisodeStatus } from '$lib/episodes/status';
import type { SourceRow } from '$lib/jobs/review-card';
import { plan, createJob, createTrack } from '../../../../__fixtures__/job';
import { BLADE_RUNNER_ACCEPTED, BLADE_RUNNER_NO_MATCH, report } from '../../../../__fixtures__/identify-report';
import { bladeRunnerTracks } from '../../../../__fixtures__/version-sets';
import DiscReviewFacts from '../DiscReviewFacts.svelte';

const SOURCE: SourceRow = { label: 'Drive', value: 'Drive A' };

interface FactsOptions {
	isVideo?: boolean;
	isTv?: boolean;
	isMusic?: boolean;
	isPostRip?: boolean;
	episodeRow?: EpisodeStatus | null;
	sourceRow?: SourceRow;
	tracks?: TrackView[];
	isReviewGate?: boolean;
	appliedSession?: string | null;
	onopenseason?: () => void;
	onopenepisodes?: () => void;
	canEditRip?: boolean;
	onsetversions?: (one: boolean) => void | Promise<void>;
	onsetripmethod?: (method: RipMethod | null) => void | Promise<void>;
}

function renderFacts(job: JobView, options: FactsOptions = {}) {
	const props = {
		job,
		jobMeta: readJobMetadata(job.metadata_json, job),
		isVideo: true,
		isTv: false,
		isMusic: false,
		isPostRip: false,
		episodeRow: null,
		sourceRow: SOURCE,
		tracks: [],
		isReviewGate: false,
		appliedSession: null,
		onopenseason: () => {},
		onopenepisodes: () => {},
		...options
	};
	renderComponent(DiscReviewFacts, { props });
}

function tvJob(overrides: Partial<JobView> = {}): JobView {
	return createJob({ media_type: 'tv', ...overrides });
}

function imdb(): JobView['metadata_json'] {
	return { identity: { provider: 'omdb', external_ids: { imdb: 'tt0133093' } } } as JobView['metadata_json'];
}

function row(label: string): HTMLElement {
	const dt = screen.getAllByText(label, { selector: 'dt' })[0];
	return dt.parentElement as HTMLElement;
}

function episodes(state: EpisodeStatus['state'], rest: Partial<EpisodeStatus> = {}): EpisodeStatus {
	return { state, source: null, total: null, unmatched: null, ...rest };
}

const MISS_JOB: Partial<JobView> = {
	status: 'awaiting_user_id',
	metadata_json: { identify_report: report() }
};

describe('DiscReviewFacts, the Versions switch', () => {
	it('shows Every version picked when the job keeps them all, and reports a switch to one', async () => {
		const onsetversions = vi.fn();
		renderFacts(createJob({ tick_one_version: false }), {
			tracks: bladeRunnerTracks(),
			canEditRip: true,
			onsetversions
		});
		expect(screen.getByRole('radio', { name: 'Every version' })).toHaveAttribute('aria-checked', 'true');
		await fireEvent.click(screen.getByRole('radio', { name: 'One per film' }));
		expect(onsetversions).toHaveBeenCalledWith(true);
	});
});

describe('DiscReviewFacts', () => {
	afterEach(cleanup);

	it('is a single dl whose rows are its direct children', () => {
		renderFacts(createJob());
		const list = document.querySelector('dl.disc-review-widget-rows') as HTMLElement;
		expect(list.parentElement).toBe(document.body.firstElementChild);
		expect(list.children.length).toBeGreaterThan(0);
		for (const child of Array.from(list.children)) {
			expect(child).toHaveClass('disc-review-widget-row');
		}
	});

	describe('Match / Show row', () => {
		it('is hidden off video discs', () => {
			renderFacts(createJob(), { isVideo: false });
			expect(screen.queryByTestId('match-row')).toBeNull();
		});

		it('labels a movie Match and a TV disc Show', () => {
			renderFacts(createJob());
			expect(within(screen.getByTestId('match-row')).getByText('Match')).toBeInTheDocument();
			cleanup();
			renderFacts(tvJob(), { isTv: true });
			expect(within(screen.getByTestId('match-row')).getByText('Show')).toBeInTheDocument();
		});

		it('links the IMDb id twice and adds the match detail', () => {
			renderFacts(createJob({ metadata_json: imdb(), year: 1999 }));
			const links = within(screen.getByTestId('match-row')).getAllByRole('link');
			expect(links.map((a) => a.getAttribute('href'))).toEqual([
				'https://www.imdb.com/title/tt0133093/',
				'https://www.imdb.com/title/tt0133093/'
			]);
			expect(links[0]).toHaveTextContent('IMDb');
			expect(links[1]).toHaveTextContent('tt0133093');
			expect(screen.getByTestId('match-row')).toHaveTextContent(', 1999');
		});

		it('shows an IMDb match without a detail when the job has no year or type', () => {
			renderFacts(createJob({ metadata_json: imdb(), year: null }));
			const match = screen.getByTestId('match-row');
			expect(match).toHaveTextContent('Match IMDb tt0133093');
			expect(match.querySelector('.disc-review-widget-muted')).toBeNull();
		});

		it('names the provider of a movie matched without an IMDb id', () => {
			renderFacts(createJob({ year: 1999, metadata_json: { identity: { provider: 'tmdb' } } }));
			expect(screen.getByTestId('match-row')).toHaveTextContent('Matched on TMDb, 1999');
		});

		it('says "Set by hand" for a title no provider matched, without a detail', () => {
			renderFacts(createJob({ year: null }));
			const match = screen.getByTestId('match-row');
			expect(match).toHaveTextContent('Set by hand');
			expect(match.querySelector('.disc-review-widget-muted')).toBeNull();
		});

		it('adds the detail to a hand-set match', () => {
			renderFacts(createJob({ year: 1999, media_type: 'movie' }));
			expect(screen.getByTestId('match-row')).toHaveTextContent('Set by hand, Movie, 1999');
		});

		it('keys a TV match on has_series', () => {
			renderFacts(tvJob({ has_series: true, year: 1974, metadata_json: { identity: { provider: 'tvdb' } } }), {
				isTv: true
			});
			expect(screen.getByTestId('match-row')).toHaveTextContent('Show Matched on TVDB, TV Series, 1974');
		});

		it('treats an identify miss as no match even with a title', () => {
			renderFacts(createJob({ title: 'Disc Title', status: 'awaiting_user_id' }));
			expect(screen.getByTestId('match-row')).toHaveTextContent('No match');
		});

		it('treats a blank title as no match', () => {
			renderFacts(createJob({ title: '  ' }));
			expect(screen.getByTestId('match-row')).toHaveTextContent('No match, pick a title with Search');
		});

		it('hints at the Search for an unmatched TV disc', () => {
			renderFacts(tvJob({ has_series: false }), { isTv: true });
			const match = screen.getByTestId('match-row');
			expect(match).toHaveTextContent('Needs show, pick a show with Search');
			expect(within(match).queryByTestId('identify-miss-reason')).toBeNull();
		});

		it('gives the miss reason, with its test id, for an unmatched disc', () => {
			renderFacts(createJob(MISS_JOB));
			const match = screen.getByTestId('match-row');
			expect(match).toHaveTextContent('No match');
			expect(within(match).getByTestId('identify-miss-reason')).toHaveTextContent(
				', No online source is switched on and set up for this kind of disc.'
			);
		});
	});

	describe('failed attempts', () => {
		const failed: Partial<JobView> = {
			status: 'awaiting_user_id',
			metadata_json: {
				identify_report: report({
					attempts: [
						{
							provider: 'tmdb',
							capability: 'search',
							status: 'timeout',
							count: 0,
							ms: 8000,
							error: 'no answer within 8 s'
						},
						{ provider: 'omdb', capability: 'search', status: 'error', count: 0, ms: 40, error: 'status=503' }
					]
				})
			}
		};

		it('lists each failed source under the miss line', () => {
			renderFacts(createJob(failed));
			const lines = screen.getAllByTestId('identify-failed-attempts');
			expect(lines.map((l) => l.textContent?.trim())).toEqual([
				'Sources TMDb: no answer within 8 s',
				'OMDb: status=503'
			]);
		});

		it('lists them on a music disc too', () => {
			renderFacts(createJob({ ...failed, disc_type: 'cd' }), { isVideo: false, isMusic: true });
			expect(screen.getAllByTestId('identify-failed-attempts')).toHaveLength(2);
		});

		it('shows nothing when no source failed', () => {
			renderFacts(createJob(MISS_JOB));
			expect(screen.queryByTestId('identify-failed-attempts')).toBeNull();
		});
	});

	describe('Season row', () => {
		it('shows "Season N" when a season is set', () => {
			renderFacts(tvJob({ season: 3 }), { isTv: true, isPostRip: true });
			expect(screen.getByTestId('season-row')).toHaveTextContent('Season 3');
			expect(within(screen.getByTestId('season-row')).queryByRole('button')).toBeNull();
		});

		it('offers "Season not set" before the rip and calls onopenseason', async () => {
			const onopenseason = vi.fn();
			renderFacts(tvJob(), { isTv: true, onopenseason });
			await fireEvent.click(within(screen.getByTestId('season-row')).getByRole('button', { name: 'Season not set' }));
			expect(onopenseason).toHaveBeenCalledOnce();
		});

		it('is hidden post-rip on TV with no season', () => {
			renderFacts(tvJob(), { isTv: true, isPostRip: true });
			expect(screen.queryByTestId('season-row')).toBeNull();
		});

		it('is hidden off TV', () => {
			renderFacts(createJob({ season: 3 }));
			expect(screen.queryByTestId('season-row')).toBeNull();
		});
	});

	describe('Episodes row', () => {
		it('is hidden when there is no episode state', () => {
			renderFacts(tvJob(), { isTv: true, episodeRow: null });
			expect(screen.queryByTestId('episode-status')).toBeNull();
		});

		it('lets a matched row name its source and calls onopenepisodes', async () => {
			const onopenepisodes = vi.fn();
			renderFacts(tvJob(), { isTv: true, episodeRow: episodes('matched', { source: 'TheDiscDB' }), onopenepisodes });
			const status = screen.getByTestId('episode-status');
			expect(status).toHaveAttribute('data-state', 'matched');
			await fireEvent.click(within(status).getByRole('button', { name: 'Episodes matched from TheDiscDB' }));
			expect(onopenepisodes).toHaveBeenCalledOnce();
		});

		it('lets a matched row without a source say so plainly', () => {
			renderFacts(tvJob(), { isTv: true, episodeRow: episodes('matched') });
			expect(screen.getByRole('button', { name: 'Episodes matched' })).toBeInTheDocument();
		});

		it('flags a guess and links Review', async () => {
			const onopenepisodes = vi.fn();
			renderFacts(tvJob(), { isTv: true, episodeRow: episodes('guess'), onopenepisodes });
			const status = screen.getByTestId('episode-status');
			expect(status).toHaveAttribute('data-state', 'guess');
			expect(status).toHaveTextContent('Episodes placed, a guess,');
			await fireEvent.click(within(status).getByRole('button', { name: 'Review' }));
			expect(onopenepisodes).toHaveBeenCalledOnce();
		});

		it('counts the unmatched titles of an attention row and links Review', async () => {
			const onopenepisodes = vi.fn();
			renderFacts(tvJob(), {
				isTv: true,
				episodeRow: episodes('attention', { total: 8, unmatched: 3 }),
				onopenepisodes
			});
			const status = screen.getByTestId('episode-status');
			expect(status).toHaveAttribute('data-state', 'attention');
			expect(status).toHaveTextContent('Episodes need attention, 3 of 8 titles unmatched,');
			await fireEvent.click(within(status).getByRole('button', { name: 'Review' }));
			expect(onopenepisodes).toHaveBeenCalledOnce();
		});

		it.each([
			['no total', { total: null, unmatched: 3 }],
			['no unmatched count', { total: 8, unmatched: 0 }]
		])('leaves the count out of an attention row with %s', (_name, counts) => {
			renderFacts(tvJob(), { isTv: true, episodeRow: episodes('attention', counts) });
			expect(screen.getByTestId('episode-status')).not.toHaveTextContent('unmatched');
		});

		it('shows the matching detail while episodes match', () => {
			renderFacts(tvJob(), {
				isTv: true,
				episodeRow: episodes('matching', { source: 'TheDiscDB', total: 8, unmatched: 3 })
			});
			const status = screen.getByTestId('episode-status');
			expect(status).toHaveAttribute('data-state', 'matching');
			expect(status).toHaveTextContent('Matching episodes... TheDiscDB, 5 of 8 titles');
		});

		it('shows no detail while matching without one', () => {
			renderFacts(tvJob(), { isTv: true, episodeRow: episodes('matching') });
			const status = screen.getByTestId('episode-status');
			expect(status).toHaveTextContent('Matching episodes...');
			expect(status.querySelector('.disc-review-widget-muted')).toBeNull();
		});

		it('waits for a show', () => {
			renderFacts(tvJob(), { isTv: true, episodeRow: episodes('waiting') });
			const status = screen.getByTestId('episode-status');
			expect(status).toHaveAttribute('data-state', 'waiting');
			expect(status).toHaveTextContent('Waiting for show');
		});
	});

	describe('music Match row', () => {
		const cd: Partial<JobView> = { ...MISS_JOB, disc_type: 'cd' };

		it('shows the miss reason on a music disc', () => {
			renderFacts(createJob(cd), { isVideo: false, isMusic: true });
			const matchRow = row('Match');
			expect(matchRow).toHaveTextContent('No match');
			expect(within(matchRow).getByTestId('identify-miss-reason')).toHaveTextContent(
				'No online source is switched on and set up for this kind of disc.'
			);
		});

		it('is hidden on a music disc with no miss reason', () => {
			renderFacts(createJob({ disc_type: 'cd' }), { isVideo: false, isMusic: true });
			expect(screen.queryByText('Match', { selector: 'dt' })).toBeNull();
		});

		it('is hidden when the disc is not music', () => {
			renderFacts(createJob(cd), { isVideo: false, isMusic: false });
			expect(screen.queryByText('Match', { selector: 'dt' })).toBeNull();
		});
	});

	describe('Artist and Album rows', () => {
		it('show the values with a title attribute', () => {
			renderFacts(createJob({ metadata_json: { music: { artist: 'Daft Punk', album: 'Discovery' } } }), {
				isVideo: false
			});
			expect(within(row('Artist')).getByText('Daft Punk')).toHaveAttribute('title', 'Daft Punk');
			expect(within(row('Album')).getByText('Discovery')).toHaveAttribute('title', 'Discovery');
		});

		it('are hidden when unset', () => {
			renderFacts(createJob(), { isVideo: false });
			expect(screen.queryByText('Artist', { selector: 'dt' })).toBeNull();
			expect(screen.queryByText('Album', { selector: 'dt' })).toBeNull();
		});
	});

	describe('Disc row', () => {
		it('shows the disc type, number and title count with a title attribute', () => {
			renderFacts(
				createJob({
					disc_type: 'bluray',
					disc_number: 1,
					disc_total: 4,
					metadata_json: {
						scan_result: { disc_type: 'bluray', titles: [1, 2, 3].map((index) => ({ index, duration_seconds: 60 })) }
					}
				})
			);
			expect(within(row('Disc')).getByText('Blu-ray, Disc 1/4, 3 titles')).toHaveAttribute(
				'title',
				'Blu-ray, Disc 1/4, 3 titles'
			);
		});
	});

	describe('Source row', () => {
		it('shows its label, value and title', () => {
			renderFacts(createJob(), { sourceRow: { label: 'ISO', value: 'movie.iso' } });
			const source = row('ISO');
			expect(within(source).getByText('movie.iso')).toHaveAttribute('title', 'movie.iso');
			expect(within(source).getByText('movie.iso')).toHaveClass('disc-review-widget-source');
		});
	});

	describe('Versions row', () => {
		const versions = (job: JobView, appliedSession: string | null) =>
			renderFacts(job, { tracks: bladeRunnerTracks(), appliedSession });

		it('says the value is the default of the applied session', () => {
			versions(createJob({ tick_one_version: true }), 'Film night');
			expect(within(row('Versions')).getByText('One per film')).toBeInTheDocument();
			expect(screen.getByTestId('versions-hint')).toHaveTextContent('from the session');
		});

		it('says the value is the default when no session is applied', () => {
			versions(createJob({ tick_one_version: false }), null);
			expect(within(row('Versions')).getByText('Every version')).toBeInTheDocument();
			expect(screen.getByTestId('versions-hint')).toHaveTextContent('the default');
		});

		it('says the operator changed it for this job once they did', () => {
			versions(
				createJob({ metadata_json: { flags: { versions_overridden: true } } as JobView['metadata_json'] }),
				'Film night'
			);
			expect(screen.getByTestId('versions-hint')).toHaveTextContent('changed for this job');
		});

		it('is hidden on a disc that holds the film once', () => {
			renderFacts(createJob(), { tracks: [createTrack({ id: 'trk_1', source_ref: '00001.mpls' })] });
			expect(screen.queryByText('Versions', { selector: 'dt' })).toBeNull();
		});
	});

	describe('Session row', () => {
		it('shows the applied session with a title attribute', () => {
			renderFacts(createJob(), { appliedSession: 'Film night' });
			expect(within(row('Session')).getByText('Film night')).toHaveAttribute('title', 'Film night');
		});

		it('is hidden when no session is applied', () => {
			renderFacts(createJob(), { appliedSession: null });
			expect(screen.queryByText('Session', { selector: 'dt' })).toBeNull();
		});
	});

	describe('Rip row', () => {
		const GB = 1024 ** 3;
		const four = [0, 1, 2, 3].map((i) =>
			createTrack({ id: `t${i}`, index: i, expected_size_bytes: 10 * GB, excluded: i > 1 })
		);
		const gate = (mode: 'mkv_all' | 'per_title') => createJob({ status: 'awaiting_review', rip_plan: plan(mode) });

		it('counts the titles a per-title rip takes out of those MakeMKV can rip, whatever the tracks are', () => {
			const rip_plan = plan('per_title', { titles: 1, disc_titles: 3, size_bytes: 10 * GB });
			renderFacts(createJob({ status: 'awaiting_review', rip_plan }), { tracks: four, isReviewGate: true });
			expect(screen.getByTestId('rip-row')).toHaveTextContent('Single titles 1 of 3, about 10 GB');
		});

		it('counts every title of a whole-disc rip', () => {
			renderFacts(gate('mkv_all'), { tracks: four, isReviewGate: true });
			expect(screen.getByTestId('rip-row')).toHaveTextContent('Full disc 4 titles, about 40 GB');
		});

		it('is hidden off the review gate', () => {
			renderFacts(gate('mkv_all'), { tracks: four, isReviewGate: false });
			expect(screen.queryByTestId('rip-row')).toBeNull();
		});

		it('is hidden for a disc the backend has no plan for', () => {
			renderFacts(createJob({ status: 'awaiting_review' }), { tracks: four, isReviewGate: true });
			expect(screen.queryByTestId('rip-row')).toBeNull();
		});
	});

	describe('Versions row', () => {
		const versions = [
			createTrack({ id: 'a', index: 0, source_ref: '00334.mpls:1', title_class: 'primary' }),
			createTrack({
				id: 'b',
				index: 1,
				source_ref: '00334.mpls:2',
				title_class: 'angle',
				title_class_ref: '00334.mpls:1',
				excluded: true
			})
		];
		const option = (name: string) => screen.getByRole('radio', { name });

		it('is not shown for a disc that holds each film once', () => {
			renderFacts(createJob({ media_type: 'movie' }), { tracks: [versions[0]], canEditRip: true });
			expect(screen.queryByTestId('versions-row')).toBeNull();
		});

		it.each([
			[true, 'One per film'],
			[false, 'Every version']
		])('reads the policy %s as text when it cannot be changed', (tick_one_version, text) => {
			renderFacts(createJob({ media_type: 'movie', tick_one_version }), { tracks: versions });
			expect(screen.getByTestId('versions-row')).toHaveTextContent(text);
			expect(screen.queryByRole('radiogroup', { name: 'Versions to rip' })).toBeNull();
		});

		it('shows every version as the stored policy and asks for one per film on a change', async () => {
			const onsetversions = vi.fn();
			renderFacts(createJob({ media_type: 'movie', tick_one_version: false }), {
				tracks: versions,
				canEditRip: true,
				onsetversions
			});
			expect(screen.getByRole('radiogroup', { name: 'Versions to rip' })).toBeInTheDocument();
			expect(option('Every version')).toBeChecked();
			await fireEvent.click(option('One per film'));
			expect(onsetversions).toHaveBeenCalledWith(true);
		});

		it('keeps showing the stored policy when the change was refused', async () => {
			const onsetversions = vi.fn(() => Promise.resolve());
			renderFacts(createJob({ media_type: 'movie', tick_one_version: true }), {
				tracks: versions,
				canEditRip: true,
				onsetversions
			});
			await fireEvent.click(option('Every version'));
			expect(onsetversions).toHaveBeenCalledWith(false);
			await Promise.resolve();
			expect(option('One per film')).toBeChecked();
			expect(option('Every version')).not.toBeChecked();
		});

		it('is off while a change is saved and read back, so a click on the policy it still shows is not dropped', async () => {
			let saved!: () => void;
			const onsetversions = vi.fn(() => new Promise<void>((resolve) => (saved = resolve)));
			renderFacts(createJob({ media_type: 'movie', tick_one_version: true }), {
				tracks: versions,
				canEditRip: true,
				onsetversions
			});
			await fireEvent.click(option('Every version'));
			expect(option('One per film')).toBeDisabled();
			expect(option('Every version')).toBeDisabled();
			saved();
			await vi.waitFor(() => expect(option('One per film')).toBeEnabled());
			expect(onsetversions).toHaveBeenCalledTimes(1);
		});

		it('keeps showing the stored policy when nothing saves a change', async () => {
			renderFacts(createJob({ media_type: 'movie', tick_one_version: false }), {
				tracks: versions,
				canEditRip: true
			});
			await fireEvent.click(option('One per film'));
			expect(option('Every version')).toBeChecked();
		});
	});
});

describe('DiscReviewFacts: the weighted match', () => {
	afterEach(cleanup);

	it('Why this match breaks an accepted match into its parts and evidence', () => {
		renderFacts(
			createJob({
				title: 'Blade Runner 2049',
				metadata_json: { identity: { provider: 'tmdb' }, identify_report: BLADE_RUNNER_ACCEPTED } as never
			})
		);
		const why = screen.getByTestId('match-why');
		expect(within(why).getByText('Why this match')).toBeInTheDocument();
		expect(why).toHaveTextContent('Runtime 20.0, runtime 164 vs disc 163 min');
		expect(why).toHaveTextContent('Year 13.5, year 2017 from the file name');
	});

	it('after a resolve to another title, does not explain the report winner', () => {
		renderFacts(
			createJob({
				status: 'identified',
				title: 'Something Else',
				identity_provenance: { title: 'manual' },
				metadata_json: { identity: { provider: 'tmdb' }, identify_report: BLADE_RUNNER_ACCEPTED } as never
			})
		);
		expect(screen.queryByTestId('match-why')).toBeNull();
		expect(screen.queryByText(/ARM's own match/)).toBeNull();
	});

	it('says when the top row of a close shortlist was applied automatically', () => {
		renderFacts(
			createJob({
				status: 'identified',
				title: 'Blade Runner 2049',
				year: 2017,
				metadata_json: {
					identity: { provider: 'tmdb' },
					identify_report: { ...BLADE_RUNNER_ACCEPTED, picked: 0, auto_picked: true }
				} as never
			})
		);
		expect(screen.getByTestId('match-why')).toHaveTextContent('ARM applied the top one');
	});

	it('a miss names the closest rejected candidate and offers no breakdown', () => {
		renderFacts(
			createJob({
				status: 'awaiting_user_id',
				title: 'BLADE_RUNNER_2049',
				metadata_json: { identify_report: BLADE_RUNNER_NO_MATCH }
			})
		);
		expect(screen.getByTestId('identify-miss-reason')).toHaveTextContent(
			'No close match for "Blade Runner 2049". Closest: Blade Runner 2099 (2026, TV), a movie disc.'
		);
		expect(screen.queryByTestId('match-why')).toBeNull();
	});
});

describe('DiscReviewFacts: Versions row', () => {
	afterEach(cleanup);
	const tracks = () => bladeRunnerTracks();

	it('is absent when the disc holds no version of the film twice', () => {
		renderFacts(createJob({ status: 'awaiting_review' }), { tracks: [] });
		expect(screen.queryByTestId('versions-row')).toBeNull();
	});

	it('reads One per film by default, as text for a viewer', () => {
		renderFacts(createJob({ status: 'awaiting_review' }), { tracks: tracks() });
		expect(within(screen.getByTestId('versions-row')).getByText('One per film')).toBeInTheDocument();
		expect(screen.queryByRole('radiogroup')).toBeNull();
	});

	it('reads Every version when the job ticks them all', () => {
		renderFacts(createJob({ status: 'awaiting_review', tick_one_version: false }), { tracks: tracks() });
		expect(within(screen.getByTestId('versions-row')).getByText('Every version')).toBeInTheDocument();
	});

	it('says the value was changed for this job once the operator set it', () => {
		const job = createJob({
			status: 'awaiting_review',
			tick_one_version: false,
			metadata_json: { flags: { versions_overridden: true } }
		});
		renderFacts(job, { tracks: tracks() });
		expect(screen.getByTestId('versions-hint')).toHaveTextContent('changed for this job');
	});

	it('Versions is a two-way switch for an admin, checked on Every version when the job ticks them all', () => {
		renderFacts(createJob({ status: 'awaiting_review', tick_one_version: false }), {
			tracks: tracks(),
			canEditRip: true
		});
		const group = screen.getByRole('radiogroup', { name: 'Versions to rip' });
		expect(within(group).getAllByRole('radio')).toHaveLength(2);
		expect(within(group).getByRole('radio', { name: 'Every version' })).toBeChecked();
		expect(within(group).getByRole('radio', { name: 'One per film' })).not.toBeChecked();
		// the reason follows the switch
		expect(group.nextElementSibling).toBe(screen.getByTestId('versions-hint'));
	});

	it('reports the new policy when the switch changes', async () => {
		const onsetversions = vi.fn();
		renderFacts(createJob({ status: 'awaiting_review', tick_one_version: true }), {
			tracks: tracks(),
			canEditRip: true,
			onsetversions
		});
		expect(screen.getByRole('radio', { name: 'One per film' })).toBeChecked();
		await fireEvent.click(screen.getByRole('radio', { name: 'Every version' }));
		expect(onsetversions).toHaveBeenCalledWith(false);
		cleanup();
		renderFacts(createJob({ status: 'awaiting_review', tick_one_version: false }), {
			tracks: tracks(),
			canEditRip: true,
			onsetversions
		});
		await fireEvent.click(screen.getByRole('radio', { name: 'One per film' }));
		expect(onsetversions).toHaveBeenLastCalledWith(true);
	});
});

describe('DiscReviewFacts, changing how the disc rips', () => {
	afterEach(cleanup);

	const held = createJob({ status: 'awaiting_review', rip_plan: plan('mkv_all') });

	it('an admin sets the method for the disc', async () => {
		const onsetripmethod = vi.fn();
		renderFacts(held, { isReviewGate: true, canEditRip: true, onsetripmethod });
		await fireEvent.click(screen.getByRole('button', { name: 'Change how this disc rips' }));
		await fireEvent.click(screen.getByRole('radio', { name: 'Single titles' }));
		expect(onsetripmethod).toHaveBeenCalledWith('per_title');
	});

	it('the switch shows the method in force, not a fixed option', async () => {
		const fullDisc = createJob({ status: 'awaiting_review', rip_plan: plan('mkv_all', { method: 'mkv_all' }) });
		renderFacts(fullDisc, { isReviewGate: true, canEditRip: true });
		await fireEvent.click(screen.getByRole('button', { name: 'Change how this disc rips' }));
		expect(screen.getByRole('radio', { name: 'Full disc' })).toBeChecked();
		expect(screen.getByRole('radio', { name: 'Auto' })).not.toBeChecked();
	});

	it('is off while a change is saved and read back, so a click on the method it still shows is not dropped', async () => {
		let saved!: () => void;
		const onsetripmethod = vi.fn(() => new Promise<void>((resolve) => (saved = resolve)));
		const own = createJob({
			status: 'awaiting_review',
			rip_plan: plan('mkv_all'),
			metadata_json: { flags: { rip_method_overridden: true } } as never
		});
		renderFacts(own, { isReviewGate: true, canEditRip: true, onsetripmethod });
		await fireEvent.click(screen.getByRole('button', { name: 'Change how this disc rips' }));
		await fireEvent.click(screen.getByRole('radio', { name: 'Full disc' }));
		for (const name of ['Auto', 'Full disc', 'Single titles'])
			expect(screen.getByRole('radio', { name })).toBeDisabled();
		expect(screen.getByRole('button', { name: 'Use the settings' })).toBeDisabled();
		saved();
		await vi.waitFor(() => expect(screen.getByRole('radio', { name: 'Auto' })).toBeEnabled());
		expect(screen.getByRole('button', { name: 'Use the settings' })).toBeEnabled();
		expect(onsetripmethod).toHaveBeenCalledTimes(1);
	});

	it('says a title with no row ruled the full disc out, under the Single titles badge', () => {
		const forced = createJob({
			status: 'awaiting_review',
			rip_plan: plan('per_title', { method: 'mkv_all', forced_per_title: true })
		});
		renderFacts(forced, { isReviewGate: true });
		expect(screen.getByTestId('rip-row')).toHaveTextContent('Single titles');
		expect(screen.getByTestId('rip-reason')).toHaveTextContent(
			'Full disc is not possible: MakeMKV lists a title that has no row here'
		);
	});

	it('a guest sees the reason and no Change', () => {
		renderFacts(held, { isReviewGate: true });
		expect(screen.getByTestId('rip-reason')).toHaveTextContent('Auto: 80% ticked, full disc from 50%');
		expect(screen.queryByRole('button', { name: 'Change how this disc rips' })).toBeNull();
	});
});
