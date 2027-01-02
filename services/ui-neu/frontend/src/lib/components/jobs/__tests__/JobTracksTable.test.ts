// Open arm the coverage tool reports that is Svelte's, not the component's:
// `{tracks.length}` in the heading compiles to `(...) ?? ''`, and a length is
// always a number.
import { describe, it, expect, vi, beforeEach, afterEach, onTestFinished } from 'vitest';
import { renderComponent, screen, cleanup, waitFor, fireEvent, within } from '$lib/testing/render';
import JobTracksTable from '../JobTracksTable.svelte';
import { reviewGateOf } from '$lib/jobs/review-gate';
import { createJob, createTrack, plan } from '$lib/__fixtures__/job';
import type { JobView, NamingPreviewItem, ScanTitle, TrackView } from '$lib/types/api.gen';
import type { MusicTrackRow } from '$lib/music/tracks';
import { patchJob, searchMetadata, updateTrack } from '$lib/api/jobs';
import * as authStore from '$lib/stores/auth';
import { NOT_LISTED_LABEL } from '$lib/jobs/title-class';
import { avatarDisc1Tracks } from '$lib/__fixtures__/avatar-ce-disc1';

vi.mock('$lib/stores/auth', async () => {
	const { derived, writable } = await import('svelte/store');
	const _role = writable<string | null>('admin');
	return {
		role: { subscribe: _role.subscribe },
		isAdmin: derived(_role, (r) => r === 'admin'),
		// Test-only helper - not part of the real module's public API.
		__setRole: (r: string | null) => _role.set(r)
	};
});

vi.mock('$lib/api/jobs', () => ({
	fetchMatchDetails: vi.fn(() => Promise.resolve({ candidates: [] })),
	searchMetadata: vi.fn(),
	fetchMediaDetail: vi.fn(),
	clearTrackTitle: vi.fn(),
	updateTrack: vi.fn(),
	patchJob: vi.fn()
}));

const setRole = (authStore as unknown as { __setRole: (r: string | null) => void }).__setRole;

const onexcludedchange = vi.fn();
const ontitleapplied = vi.fn();
const onstageretried = vi.fn();
const ontrackedited = vi.fn();

interface Overrides {
	previews?: NamingPreviewItem[];
	excludeError?: { trackId: string; message: string } | null;
	unrouted?: boolean;
	job?: Partial<JobView>;
	scanTitles?: ScanTitle[];
	titlesPending?: boolean;
	musicTracks?: MusicTrackRow[];
	canEditSongs?: boolean;
}

function renderTable(tracks: TrackView[], overrides: Overrides = {}) {
	const job = createJob(overrides.job ?? {});
	return renderComponent(JobTracksTable, {
		job,
		gate: reviewGateOf(job, undefined, false),
		tracks,
		previewByTrack: new Map((overrides.previews ?? []).map((p) => [p.track_id, p])),
		onexcludedchange,
		excludeError: overrides.excludeError,
		unrouted: overrides.unrouted,
		ontitleapplied,
		onstageretried,
		ontrackedited,
		scanTitles: overrides.scanTitles ?? [],
		titlesPending: overrides.titlesPending ?? false,
		musicTracks: overrides.musicTracks,
		canEditSongs: overrides.canEditSongs
	});
}

const text = (el: HTMLElement) => (el.textContent ?? '').replace(/\s+/g, ' ').trim();
const trackRows = () => Array.from(document.querySelectorAll<HTMLElement>('tr.table-row'));
// Job rows only: the version chooser draws rows of its own.
const jobRowsIn = (el: ParentNode) =>
	Array.from(el.querySelectorAll<HTMLElement>('tr.table-row')).filter((r) => r.querySelector('td[data-label="#"]'));
const cellOf = (row: HTMLElement, label: string) => row.querySelector<HTMLElement>(`td[data-label="${label}"]`)!;
const titleButtonOf = (row: HTMLElement) => within(cellOf(row, 'Title')).getByRole('button');

const series = () => [
	createTrack({ id: 'trk_1', index: 1, title: 'Pilot', status: 'done' }),
	createTrack({ id: 'trk_2', index: 2, title: null, excluded: true, status: 'failed', last_error: 'MakeMKV exited 1' }),
	createTrack({ id: 'trk_3', index: 3, title: null, status: 'done' })
];

beforeEach(() => {
	setRole('admin');
	vi.clearAllMocks();
});

afterEach(() => {
	cleanup();
});

describe('JobTracksTable', () => {
	it('offers an edition name on each version of the film, the pick included, and not on a lone title', async () => {
		renderTable([
			createTrack({ id: 'trk_1', index: 1, title: null, source_ref: '00800.mpls' }),
			createTrack({
				id: 'trk_2',
				index: 2,
				title: null,
				source_ref: '00801.mpls',
				title_class: 'angle',
				title_class_ref: '00800.mpls'
			}),
			createTrack({ id: 'trk_3', index: 3, title: null, source_ref: '00803.mpls' })
		]);
		// After the start the ticked other version lists under the version chooser.
		await fireEvent.click(within(screen.getByTestId('title-family')).getAllByRole('button')[0]);
		const named = jobRowsIn(document)
			.sort((a, b) => Number(text(cellOf(a, '#'))) - Number(text(cellOf(b, '#'))))
			.map((r) => within(cellOf(r, 'Edition')).queryByTestId('track-edition') !== null);
		expect(named).toEqual([true, true, false]);
	});

	it('shows a failed ticked other version with its fold closed, and keeps the rest folded', () => {
		renderTable([
			createTrack({ id: 'trk_1', index: 1, title: null, source_ref: '00800.mpls', status: 'done' }),
			createTrack({
				id: 'trk_2',
				index: 2,
				title: null,
				source_ref: '00801.mpls',
				title_class: 'angle',
				title_class_ref: '00800.mpls',
				status: 'failed',
				last_error: 'MakeMKV exited 1'
			}),
			createTrack({
				id: 'trk_4',
				index: 4,
				title: null,
				source_ref: '00802.mpls',
				title_class: 'angle',
				title_class_ref: '00800.mpls',
				status: 'done'
			})
		]);
		const family = screen.getByTestId('title-family');
		expect(within(family).getAllByRole('button')[0]).toHaveAttribute('aria-expanded', 'false');
		expect(jobRowsIn(family).map((r) => text(cellOf(r, '#')))).toEqual(['2']);
		expect(within(family).getByText('MakeMKV exited 1')).toBeInTheDocument();
	});

	it('labels each row like the review card: angle, 3D and an unrippable title', () => {
		renderTable([
			createTrack({ id: 'trk_1', index: 1, title: 'Film', source_ref: '00800.mpls:2', stereo_3d: true }),
			createTrack({ id: 'trk_2', index: 2, title: null, source_ref: '00801.mpls', unrippable: true })
		]);
		const [first, second] = trackRows().map((r) => cellOf(r, 'Title'));
		expect(within(first).getByTestId('track-angle')).toHaveTextContent('Angle 2');
		expect(within(first).getByTestId('track-3d')).toBeInTheDocument();
		expect(within(second).getByTestId('track-unrippable')).toHaveTextContent("Not in MakeMKV's list");
	});

	it('titles a flat table with the track count', () => {
		renderTable(series(), { job: { disc_type: 'cd' } });
		expect(screen.getByText('Tracks (3)')).toBeInTheDocument();
	});

	it('notes, as information and not an error, that no session is routed', () => {
		renderTable(series(), { unrouted: true });
		const note = screen
			.getByText('No session is routed to this job yet, so its tracks have no file names.')
			.closest('.alert')!;
		expect(note).toHaveClass('alert', 'alert-info');
		expect(note.querySelector('svg')).toHaveAttribute('data-icon', 'info');
		expect(screen.queryByRole('alert')).not.toBeInTheDocument();
	});

	it.each([
		['transcoding', { transcode_progress: { state: 'transcoding', tasks_total: 1, tasks_done: 0, percent: 0 } }],
		['finished', { transcode_progress: { state: 'done', tasks_total: 1, tasks_done: 1, percent: 100 } }],
		['failed', { transcode_progress: { state: 'failed', tasks_total: 1, tasks_done: 0, percent: 100 } }],
		[
			'parked',
			{ parked_applications: [{ id: 'sap_1', session_id: 'ses_1', reason: null, encoder: null, collisions: [] }] }
		]
	] as [string, Partial<JobView>][])(
		'shows no routing note on an unrouted job with a %s session application',
		(_label, job) => {
			renderTable(series(), { unrouted: true, job });
			expect(screen.queryByText(/No session is routed/)).not.toBeInTheDocument();
		}
	);

	it('notes an unrouted job with an empty parked list as unrouted', () => {
		renderTable(series(), { unrouted: true, job: { parked_applications: [] } });
		expect(screen.getByText(/No session is routed/)).toBeInTheDocument();
	});

	it('shows no routing note by default', () => {
		renderTable(series());
		expect(screen.queryByText(/No session is routed/)).not.toBeInTheDocument();
	});

	it('has the Episode column, before Category, only on a TV disc', () => {
		renderTable(series(), { job: { media_type: 'tv' } });
		const headers = screen.getAllByRole('columnheader').map((h) => h.textContent?.trim());
		expect(headers.slice(0, 5)).toEqual(['#', 'Title', 'Episode', 'Category', 'Filename']);
		cleanup();
		renderTable([createTrack({ id: 'trk_1', status: 'done' })]);
		expect(screen.queryByRole('columnheader', { name: 'Episode' })).not.toBeInTheDocument();
	});

	it('heads the status columns only once the rip has started', () => {
		renderTable(series(), { job: { status: 'awaiting_review' } });
		const extras = () => within(screen.getByTestId('title-group-extras'));
		let headers = extras()
			.getAllByRole('columnheader')
			.map((h) => h.textContent?.trim());
		expect(headers).toEqual(['#', 'Title', 'Edition', 'Category', 'Filename', 'Length', 'Size', 'Rip']);
		expect(cellOf(trackRows()[0], 'Rip status')).toBeNull();
		cleanup();
		renderTable(series(), { job: { status: 'ripping' } });
		headers = extras()
			.getAllByRole('columnheader')
			.map((h) => h.textContent?.trim());
		expect(headers.slice(-3)).toEqual(['Rip', 'Rip status', 'Transcode']);
		expect(cellOf(trackRows()[0], 'Rip status')).not.toBeNull();
	});

	it('renders one row per track and hands each its own preview', () => {
		renderTable(series(), {
			previews: [
				{
					track_id: 'trk_1',
					track_number: 1,
					output_path: 'Dir/One.mkv',
					output_dir: 'Dir',
					output_name: 'One.mkv'
				}
			]
		});
		const rows = trackRows();
		expect(rows).toHaveLength(3);
		expect(text(cellOf(rows[0], 'Filename'))).toBe('One.mkv');
		expect(text(cellOf(rows[2], 'Filename'))).toBe('-');
	});

	it('labels a classed title against the title it refers to, titled or not', () => {
		renderTable([
			createTrack({ id: 'trk_0', index: 0, source_ref: '0', title: null }),
			createTrack({ id: 'trk_1', index: 1, source_ref: '1', title: null, title_class: 'decoy', title_class_ref: '0' }),
			createTrack({
				id: 'trk_2',
				index: 2,
				source_ref: '2',
				title: 'Film',
				title_class: 'duplicate',
				title_class_ref: '0'
			})
		]);
		const rows = trackRows();
		expect(within(rows[0]).queryByTestId('track-class-label')).toBeNull();
		expect(within(rows[1]).getByTestId('track-class-label')).toHaveTextContent('Decoy playlist of #0');
		expect(within(rows[2]).getByTestId('track-class-label')).toHaveTextContent('Copy of #0');
	});

	it('passes the exclusion change on from a row', async () => {
		renderTable(series());
		await fireEvent.click(within(cellOf(trackRows()[1], 'Rip')).getByRole('checkbox'));
		expect(onexcludedchange).toHaveBeenLastCalledWith('trk_2', false);
	});

	it('shows a failed exclusion change on its own row only', () => {
		renderTable(series(), { excludeError: { trackId: 'trk_2', message: 'denied' } });
		const rows = trackRows();
		expect(text(cellOf(rows[1], 'Rip'))).toBe('denied');
		expect(text(cellOf(rows[0], 'Rip'))).toBe('');
		expect(screen.getAllByRole('alert')).toHaveLength(1);
	});

	it('moves the exclusion error and the track count with the props', async () => {
		const job = createJob({ disc_type: 'cd' });
		const props = {
			job,
			gate: reviewGateOf(job, undefined, false),
			tracks: series(),
			previewByTrack: new Map(),
			onexcludedchange,
			ontitleapplied,
			ontrackedited
		};
		const { rerender } = renderComponent(JobTracksTable, {
			...props,
			excludeError: { trackId: 'trk_2', message: 'denied' }
		});
		await rerender({ ...props, tracks: series().slice(0, 2), excludeError: { trackId: 'trk_1', message: 'nope' } });
		expect(screen.getByText('Tracks (2)')).toBeInTheDocument();
		expect(text(cellOf(trackRows()[0], 'Rip'))).toBe('nope');
		expect(text(cellOf(trackRows()[1], 'Rip'))).toBe('');
	});

	it('shows no exclusion error when none is given', () => {
		renderTable(series());
		expect(screen.queryByRole('alert')).not.toBeInTheDocument();
	});

	describe('per-track title search', () => {
		const picked = { title: 'Picked', year: 2001, kind: 'movie', poster_url: null, provider_id: 'tt3333' };
		const two = () => [createTrack({ id: 'trk_1', status: 'done' }), createTrack({ id: 'trk_2', index: 1 })];

		it('opens under the row when an admin clicks the title cell and closes on the next click', async () => {
			renderTable([createTrack({ id: 'trk_1', status: 'done' })]);
			const cell = titleButtonOf(trackRows()[0]);
			await fireEvent.click(cell);
			expect(screen.getByRole('button', { name: 'Search' })).toBeInTheDocument();
			await fireEvent.click(cell);
			expect(screen.queryByRole('button', { name: 'Search' })).not.toBeInTheDocument();
		});

		it('moves from one track to another when a second title cell is clicked', async () => {
			renderTable(two());
			const rows = trackRows();
			await fireEvent.click(titleButtonOf(rows[0]));
			await fireEvent.click(titleButtonOf(rows[1]));
			expect(screen.getAllByRole('button', { name: 'Search' })).toHaveLength(1);
		});

		it('closes from its close button', async () => {
			renderTable(two());
			await fireEvent.click(titleButtonOf(trackRows()[0]));
			await fireEvent.click(screen.getByTitle('Close'));
			expect(screen.queryByRole('button', { name: 'Search' })).not.toBeInTheDocument();
		});

		it('closes on applying a match and calls ontitleapplied', async () => {
			vi.mocked(searchMetadata).mockResolvedValue({ candidates: [picked] });
			vi.mocked(updateTrack).mockResolvedValue(undefined as never);
			renderTable(two());
			await fireEvent.click(titleButtonOf(trackRows()[0]));
			await fireEvent.input(screen.getByRole('textbox', { name: 'Title' }), { target: { value: 'query' } });
			await fireEvent.click(screen.getByRole('button', { name: 'Search' }));
			await fireEvent.click(await screen.findByRole('button', { name: 'Use this match' }));
			await waitFor(() => expect(ontitleapplied).toHaveBeenCalledTimes(1));
			await waitFor(() => expect(screen.queryByRole('button', { name: 'Use this match' })).not.toBeInTheDocument());
		});

		it('opens nothing when a guest clicks a title cell', async () => {
			setRole('guest');
			renderTable(two());
			expect(within(cellOf(trackRows()[0], 'Title')).queryByRole('button')).not.toBeInTheDocument();
			await fireEvent.click(cellOf(trackRows()[0], 'Title'));
			expect(screen.queryByRole('button', { name: 'Search' })).not.toBeInTheDocument();
		});
	});
});

// A film: the feature with a decoy folded under it, an extra, and a loop that is not content.
const film = (over: Partial<TrackView> = {}) => [
	createTrack({
		id: 'trk_1',
		index: 1,
		title: null,
		category: 'main',
		source_ref: '00800.mpls',
		title_class: 'primary',
		title_class_reason: 'operator'
	}),
	createTrack({
		id: 'trk_2',
		index: 2,
		title: null,
		category: 'main',
		source_ref: '00801.mpls',
		title_class: 'decoy',
		title_class_ref: '00800.mpls',
		excluded: true,
		...over
	}),
	createTrack({ id: 'trk_3', index: 3, title: null, category: 'extra', source_ref: '00802.mpls' }),
	createTrack({
		id: 'trk_4',
		index: 4,
		title: null,
		source_ref: '00803.mpls',
		title_class: 'loop',
		title_class_ref: '00800.mpls'
	})
];

const REVIEW = { status: 'awaiting_review' } as const;
const LIVE = { status: 'ripping' } as const;
const headersIn = (el: HTMLElement) =>
	within(el)
		.getAllByRole('columnheader')
		.map((h) => text(h));
const openFamily = () => fireEvent.click(within(screen.getByTestId('title-family')).getAllByRole('button')[0]);

describe('JobTracksTable grouped like the review card', () => {
	it('on the job page, the copies of every cut sit in one closed list whose rows say whose copy they are', async () => {
		renderTable(avatarDisc1Tracks(), { job: { ...REVIEW, media_type: 'movie' } });
		const family = screen.getByTestId('title-family');
		expect(family.dataset.kind).toBe('left-out');
		expect(family).toHaveTextContent('6 copies');
		expect(within(family).getAllByRole('button')[0]).toHaveAttribute('aria-expanded', 'false');
		expect(screen.queryByTestId('title-group-extras')).toBeNull();
		await openFamily();
		const rows = jobRowsIn(screen.getByTestId('title-family'));
		expect(rows).toHaveLength(5);
		expect(rows[0]).toHaveTextContent('Copy of #0');
	});

	it('film tracks render Feature, Extras and Not content groups', () => {
		renderTable(film(), { job: REVIEW });
		for (const key of ['feature', 'extras', 'not-content']) {
			expect(screen.getByTestId(`title-group-${key}`)).toBeInTheDocument();
		}
		const rowsIn = (key: string) =>
			within(screen.getByTestId(`title-group-${key}`))
				.getAllByRole('row')
				.filter((r) => r.matches('.table-row'))
				.map((r) => text(cellOf(r, '#')));
		expect(rowsIn('feature')).toEqual(['1']);
		expect(rowsIn('extras')).toEqual(['3']);
	});

	it('review rows have Rip but no Rip status column', () => {
		renderTable(film(), { job: REVIEW });
		expect(headersIn(screen.getByTestId('title-group-feature'))).toEqual([
			'#',
			'Title',
			'Edition',
			'Category',
			'Filename',
			'Length',
			'Size',
			'Rip'
		]);
		expect(cellOf(trackRows()[0], 'Rip status')).toBeNull();
		expect(
			within(screen.getByTestId('title-group-feature')).getByRole('checkbox', { name: /Rip every title/ })
		).toBeInTheDocument();
	});

	it('live rows add Rip status and Transcode', () => {
		renderTable(film(), { job: LIVE });
		expect(headersIn(screen.getByTestId('title-group-feature')).slice(-3)).toEqual(['Rip', 'Rip status', 'Transcode']);
		expect(cellOf(trackRows()[0], 'Rip status')).not.toBeNull();
		expect(cellOf(trackRows()[0], 'Transcode')).not.toBeNull();
	});

	it('an open decoy fold-out shows full job rows with their rip status', async () => {
		renderTable(film({ status: 'skipped' }), { job: LIVE });
		await openFamily();
		const family = screen.getByTestId('title-family');
		const [member] = within(family)
			.getAllByRole('row')
			.filter((r) => r.matches('.table-row'));
		expect(text(cellOf(member, '#'))).toBe('2');
		expect(cellOf(member, 'Rip status')).not.toBeNull();
		expect(headersIn(family).slice(-2)).toEqual(['Rip status', 'Transcode']);
	});

	it('Choose another shows at review and not after the start', async () => {
		const scroll = Element.prototype.scrollIntoView;
		Element.prototype.scrollIntoView = vi.fn();
		onTestFinished(() => {
			Element.prototype.scrollIntoView = scroll;
		});
		renderTable(film(), { job: REVIEW });
		await fireEvent.click(screen.getByRole('button', { name: 'Choose another' }));
		await waitFor(() => expect(screen.getByRole('button', { name: 'Use as the film' })).toBeInTheDocument());
		cleanup();
		renderTable(film(), { job: LIVE });
		expect(screen.queryByRole('button', { name: 'Choose another' })).not.toBeInTheDocument();
		await openFamily();
		expect(screen.queryByRole('button', { name: 'Use as the film' })).not.toBeInTheDocument();
	});

	it('Use as the film in an open fold-out keeps that title and reloads the job', async () => {
		renderTable(film(), { job: REVIEW });
		await openFamily();
		await fireEvent.click(screen.getByRole('button', { name: 'Use as the film' }));
		await waitFor(() => expect(ontrackedited).toHaveBeenCalledTimes(1));
		expect(patchJob).toHaveBeenCalledWith(expect.any(String), { tracks: [{ track_id: 'trk_2', make_kept: true }] });
	});

	it('notes the hand-set ticks and why a title is kept under its name', () => {
		renderTable(film(), { job: REVIEW });
		const [feature] = trackRows();
		expect(within(cellOf(feature, 'Title')).getByTestId('track-reason')).toHaveTextContent('Chosen by you.');
		expect(within(cellOf(feature, 'Title')).getByTestId('track-playlist')).toHaveTextContent('00800.mpls');
	});

	it("marks a title MakeMKV can't rip, in the table and in a fold-out", async () => {
		renderTable(film({ unrippable: true }), { job: REVIEW });
		await openFamily();
		const member = within(screen.getByTestId('title-family'))
			.getAllByRole('row')
			.filter((r) => r.matches('.table-row'))[0];
		expect(within(cellOf(member, 'Title')).getByTestId('track-cant-rip')).toHaveTextContent("Can't rip");
		expect(within(cellOf(member, 'Title')).getByTestId('track-unrippable')).toHaveTextContent(NOT_LISTED_LABEL);
	});

	it('TV tracks render one table with the Episode column', () => {
		renderTable(
			[
				createTrack({ id: 'trk_1', index: 1, role: 'episode', episode_number: 1 }),
				createTrack({ id: 'trk_2', index: 2, role: 'episode', episode_number: 2 })
			],
			{ job: { ...REVIEW, media_type: 'tv' } }
		);
		expect(document.querySelectorAll('table')).toHaveLength(1);
		expect(screen.queryByTestId('title-group-feature')).not.toBeInTheDocument();
		expect(screen.getAllByRole('columnheader').map(text)).toEqual([
			'#',
			'Title',
			'Episode',
			'Category',
			'Filename',
			'Length',
			'Size',
			'Rip'
		]);
		expect(trackRows()).toHaveLength(2);
	});

	describe("a series' folded titles", () => {
		const episode = createTrack({
			id: 'trk_1',
			index: 1,
			source_ref: '00001.mpls',
			title_class: 'primary',
			role: 'episode',
			category: 'episode',
			episode_number: 1
		});
		const decoy = createTrack({
			id: 'trk_5',
			index: 5,
			source_ref: '00005.mpls',
			title_class: 'decoy',
			title_class_ref: '00001.mpls',
			excluded: true
		});
		const loop = createTrack({ id: 'trk_9', index: 9, source_ref: '00009.mpls', title_class: 'loop', excluded: true });
		const tv = (job: Partial<JobView>, over: Partial<TrackView> = {}) =>
			renderTable([episode, { ...decoy, ...over }, { ...loop, ...over }], { job: { media_type: 'tv', ...job } });
		const indexes = (el: ParentNode) => jobRowsIn(el).map((r) => text(cellOf(r, '#')));
		const openFold = async (el: HTMLElement) => fireEvent.click(within(el).getAllByRole('button')[0]);

		it('draws a decoy and a not-content title as job rows once their folds open, with the choice at review', async () => {
			tv(REVIEW);
			const family = screen.getByTestId('title-family');
			const notContent = screen.getByTestId('title-group-not-content');
			expect([indexes(family), indexes(notContent)]).toEqual([[], []]);
			await openFold(family);
			await openFold(notContent);
			expect([indexes(family), indexes(notContent)]).toEqual([['5'], ['9']]);
			expect(headersIn(family)).toContain('Episode');
			expect(headersIn(notContent)).toContain('Episode');
			expect(within(family).getByRole('button', { name: 'Keep this one' })).toBeInTheDocument();
			expect(family.querySelector('table')).toHaveClass('responsive-table');
			expect(notContent.querySelector('table')).toHaveClass('responsive-table');
		});

		it('offers no choice once the rip has started', async () => {
			tv(LIVE);
			const family = screen.getByTestId('title-family');
			await openFold(family);
			expect(indexes(family)).toEqual(['5']);
			expect(within(family).queryByRole('button', { name: 'Keep this one' })).toBeNull();
		});

		it('lists a folded title that is ripping, with its Cancel button, while its fold is closed', () => {
			tv(LIVE, { status: 'in_progress', can_cancel_rip: true });
			const family = screen.getByTestId('title-family');
			const notContent = screen.getByTestId('title-group-not-content');
			expect([indexes(family), indexes(notContent)]).toEqual([['5'], ['9']]);
			expect(within(family).getByRole('button', { name: 'Cancel' })).toBeInTheDocument();
			expect(within(notContent).getByRole('button', { name: 'Cancel' })).toBeInTheDocument();
		});
	});

	it('lists every version of the film once the rip is live, so an unticked one that failed shows its error', async () => {
		const film = createTrack({
			id: 'trk_1',
			index: 1,
			source_ref: '00800.mpls',
			title_class: 'primary',
			status: 'done'
		});
		const cut = createTrack({
			id: 'trk_2',
			index: 2,
			source_ref: '00801.mpls',
			title_class: 'variant',
			title_class_ref: '00800.mpls',
			excluded: true,
			status: 'failed',
			last_error: 'MakeMKV exited 1'
		});
		const other = {
			...cut,
			id: 'trk_3',
			index: 3,
			source_ref: '00802.mpls',
			status: 'done' as const,
			last_error: null
		};
		renderTable([film, cut, other], { job: LIVE });
		const family = screen.getByTestId('title-family');
		// Closed: the failed version alone. Open: both, under the chooser.
		expect(jobRowsIn(family).map((r) => text(cellOf(r, '#')))).toEqual(['2']);
		expect(family).toHaveTextContent('MakeMKV exited 1');
		await fireEvent.click(within(family).getAllByRole('button')[0]);
		expect(jobRowsIn(family).map((r) => text(cellOf(r, '#')))).toEqual(['2', '3']);
	});

	it('CD tracks render one flat table with editable names', () => {
		const song = { number: 1, title: 'Birds', rawTitle: 'Birds', durationLabel: '-' };
		renderTable([createTrack({ id: 'trk_1', index: 1, kind: 'audio_track' })], {
			job: { disc_type: 'cd', status: 'ripped' },
			musicTracks: [song],
			canEditSongs: true
		});
		expect(document.querySelectorAll('table')).toHaveLength(1);
		expect(screen.queryByTestId('title-group-feature')).not.toBeInTheDocument();
		expect(screen.getByText('Tracks (1)')).toBeInTheDocument();
		expect(screen.getAllByRole('columnheader').map(text)).toEqual([
			'#',
			'Name',
			'Filename',
			'Length',
			'Size',
			'Rip',
			'Rip status',
			'Transcode'
		]);
		expect(cellOf(trackRows()[0], 'Category')).toBeNull();
		expect(screen.getByRole('button', { name: 'Edit Track 1 title' })).toBeInTheDocument();
	});

	it('says a CD or data disc has no tracks yet before it has tracks or scanned titles', () => {
		for (const disc_type of ['cd', 'data'] as const) {
			renderTable([], { job: { disc_type, ...REVIEW } });
			expect(document.querySelector('table')).toBeNull();
			expect(screen.getByText('No tracks yet.')).toBeInTheDocument();
			expect(screen.queryByText('No titles yet')).toBeNull();
			cleanup();
		}
	});

	it('data tracks render one flat table with no category to pick', () => {
		renderTable([createTrack({ id: 'trk_1', index: 1, kind: 'data_dump' })], { job: { disc_type: 'data', ...REVIEW } });
		expect(document.querySelectorAll('table')).toHaveLength(1);
		expect(screen.getAllByRole('columnheader').map(text)).toEqual(['#', 'Title', 'Filename', 'Length', 'Size', 'Rip']);
		expect(cellOf(trackRows()[0], 'Category')).toBeNull();
		expect(screen.queryByRole('combobox')).not.toBeInTheDocument();
		expect(screen.queryByRole('button', { name: /Edit Track 1 title/ })).not.toBeInTheDocument();
	});

	it('every version chosen, after the start the second version shows its rip status', async () => {
		const versions = () => [
			createTrack({ id: 'trk_1', index: 1, title: null, category: 'main', source_ref: '00800.mpls', status: 'done' }),
			createTrack({
				id: 'trk_2',
				index: 2,
				title: null,
				category: 'main',
				source_ref: '00801.mpls',
				title_class: 'angle',
				title_class_ref: '00800.mpls',
				status: 'in_progress'
			})
		];
		renderTable(versions(), { job: LIVE });
		await openFamily();
		const [second] = jobRowsIn(screen.getByTestId('title-family'));
		expect(text(cellOf(second, '#'))).toBe('2');
		expect(cellOf(second, 'Rip status')).not.toBeNull();
		cleanup();
		renderTable(versions(), { job: REVIEW });
		await openFamily();
		expect(jobRowsIn(screen.getByTestId('title-family'))).toEqual([]);
	});

	it('marks a hand-ticked title Changed by you', () => {
		const tracks = film();
		tracks[2] = { ...tracks[2], excluded: true, identity_provenance: { excluded: 'manual' } };
		renderTable(tracks, { job: REVIEW });
		const extra = trackRows().find((r) => text(cellOf(r, '#')) === '3')!;
		expect(within(cellOf(extra, 'Title')).getByTestId('track-changed')).toHaveTextContent('Changed by you');
	});

	it('stacks every table on a narrow screen, fold-outs included', async () => {
		renderTable(film(), { job: LIVE });
		await openFamily();
		const tables = Array.from(document.querySelectorAll('table'));
		expect(tables.length).toBeGreaterThan(1);
		expect(tables.every((t) => t.classList.contains('responsive-table'))).toBe(true);
		cleanup();
		renderTable(series(), { job: { media_type: 'tv' } });
		expect(document.querySelector('table')).toHaveClass('responsive-table');
		cleanup();
		renderTable(series(), { job: { disc_type: 'cd' } });
		expect(document.querySelector('table')).toHaveClass('responsive-table');
	});

	it('a video job without tracks shows its scanned titles', () => {
		renderTable([], { job: REVIEW, scanTitles: [{ index: 0, duration_seconds: 5400 } as ScanTitle] });
		expect(screen.getByText('Scanned titles (1)')).toBeInTheDocument();
		// The tab frames the titles; the card's own rule and padding stay off.
		expect(document.querySelector('.review-tracks-table-wrap')).toBeNull();
	});

	it('notes that MakeMKV is still reading its titles', () => {
		renderTable(film(), { job: REVIEW, titlesPending: true });
		expect(screen.getByTestId('titles-pending')).toBeInTheDocument();
	});

	it("notes it once over a series' titles, inside the series table under its save error", () => {
		renderTable(series(), { job: { media_type: 'tv', ...REVIEW }, titlesPending: true });
		const notes = screen.getAllByTestId('titles-pending');
		expect(notes).toHaveLength(1);
		// The series draws the note itself, where its save error goes first: straight above its heading.
		expect(notes[0].nextElementSibling).toBe(screen.getByRole('heading', { name: 'Tracks (3)' }));
	});

	it('the summary counts ripped and waiting titles after the start', () => {
		const tracks = film();
		tracks[0] = { ...tracks[0], status: 'done' };
		renderTable(tracks, { job: LIVE });
		const summary = text(screen.getByTestId('title-summary'));
		expect(summary).toContain('4 titles on the disc');
		expect(summary).toContain('1 ripped, 2 waiting');
		cleanup();
		renderTable(film(), { job: REVIEW });
		expect(text(screen.getByTestId('title-summary'))).not.toContain('waiting');
	});

	it('shows a guest the ticks and categories as text, with no select-all', () => {
		setRole('guest');
		renderTable(film(), { job: REVIEW });
		expect(screen.queryAllByRole('checkbox')).toEqual([]);
		const [feature] = trackRows();
		expect(text(cellOf(feature, 'Rip'))).toBe('Included');
		expect(within(cellOf(feature, 'Category')).queryByRole('combobox')).not.toBeInTheDocument();
		expect(text(cellOf(feature, 'Category'))).toBe('Main feature');
	});
});

describe('JobTracksTable, the rip mode', () => {
	const tracks = [
		createTrack({ id: 'f', index: 0, category: 'main' }),
		createTrack({ id: 'x', index: 1, category: 'extra', excluded: true })
	];
	const film: Partial<JobView> = { disc_type: 'bluray', media_type: 'movie' };
	const headers = () => screen.getAllByRole('columnheader').map(text);

	it('before a whole-disc rip, says so and heads the ticks Transcode', () => {
		renderTable(tracks, { job: { ...film, status: 'awaiting_review', rip_plan: plan('mkv_all') } });
		expect(screen.getByTestId('title-summary')).toHaveTextContent('Full disc');
		expect(screen.getByText('1 of 1 titles rip, 0 to transcode')).toBeInTheDocument();
		expect(headers()).toContain('Transcode');
		expect(headers()).not.toContain('Rip');
	});

	it('once the rip has started, keeps the mode and the Rip column beside the Transcode status', () => {
		renderTable(tracks, { job: { ...film, status: 'ripping', rip_invocation: 'per_title' } });
		expect(screen.getByTestId('rip-mode')).toHaveTextContent('Single titles');
		expect(headers()).toEqual(expect.arrayContaining(['Rip', 'Transcode']));
	});
});
