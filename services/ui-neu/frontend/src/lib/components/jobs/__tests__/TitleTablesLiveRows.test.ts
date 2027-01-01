import { describe, it, expect, vi, afterEach } from 'vitest';
import { renderComponent, screen, fireEvent, cleanup, within } from '$lib/testing/render';
import type { TrackView } from '$lib/types/api.gen';
import { groupTitles } from '$lib/jobs/title-groups';
import { bladeRunnerTracks } from '$lib/__fixtures__/version-sets';
import { createJob } from '$lib/__fixtures__/job';
import TitleGroupTableHarness from './TitleGroupTableHarness.svelte';
import SeriesTitlesTableHarness from './SeriesTitlesTableHarness.svelte';

vi.mock('$lib/stores/auth', async () => {
	const { readable } = await import('svelte/store');
	return { isAdmin: readable(true), isAuthenticated: readable(true), authStore: readable({ role: 'admin' }) };
});

vi.mock('$lib/api/jobs', () => ({
	fetchMatchDetails: vi.fn(() => Promise.resolve({ candidates: [] })),
	updateTrack: vi.fn(() => Promise.resolve({})),
	patchJob: vi.fn(() => Promise.resolve({})),
	clearTrackTitle: vi.fn(),
	searchMetadata: vi.fn(),
	fetchMediaDetail: vi.fn()
}));

afterEach(() => {
	cleanup();
	vi.clearAllMocks();
});

const movie = createJob({ media_type: 'movie', title: 'Feature Title', status: 'awaiting_review' });
const show = createJob({ media_type: 'tv', title: 'Show', status: 'awaiting_review' });

const track = (o: Partial<TrackView>): TrackView =>
	({
		id: 'trk_0',
		index: 0,
		source_ref: '0',
		kind: 'video_title',
		duration_seconds: null,
		excluded: false,
		...o
	}) as TrackView;

// Two episodes; the first has a ticked variant, an unticked one and a leftover decoy.
const seriesTracks = [
	track({ id: 'e0', index: 0, source_ref: '0', title_class: 'primary', role: 'episode', category: 'episode' }),
	track({ id: 'e1', index: 1, source_ref: '1', title_class: 'primary', role: 'episode', category: 'episode' }),
	track({ id: 'v7', index: 7, source_ref: '7', title_class: 'variant', title_class_ref: '0', category: 'episode' }),
	track({
		id: 'v8',
		index: 8,
		source_ref: '8',
		title_class: 'variant',
		title_class_ref: '0',
		category: 'episode',
		excluded: true
	}),
	track({ id: 'd9', index: 9, source_ref: '9', title_class: 'decoy', title_class_ref: '0', excluded: true })
];

function renderMovie(extra: { versionRows?: boolean; responsive?: boolean }, version: Partial<TrackView> = {}) {
	// The variant (#7) is ticked; the other versions stay unticked.
	const tracks = bladeRunnerTracks().map((t) => (t.index === 7 ? { ...t, excluded: false, ...version } : t));
	const group = groupTitles(tracks).find((g) => g.key === 'feature')!;
	renderComponent(TitleGroupTableHarness, {
		props: { group, job: movie, tracks, canEdit: true, isTv: false, ...extra }
	});
}

// The version chooser's own table is not the caller's, so it is left out.
const callerTables = () => screen.getAllByRole('table').filter((t) => !t.classList.contains('version-set-table'));

const openVersions = async () => {
	const family = screen.getAllByTestId('title-family').find((f) => f.dataset.kind === 'versions')!;
	await fireEvent.click(within(family).getAllByRole('button')[0]);
	return family;
};

describe('TitleGroupTable live version rows', () => {
	it('lists the ticked versions as caller rows under the chooser', async () => {
		renderMovie({ versionRows: true });
		const family = await openVersions();
		const members = within(family).getAllByTestId('caller-member');
		expect(members.map((m) => m.querySelector('td')?.textContent)).toEqual(['7']);
	});

	it('lists no version rows unless asked for', async () => {
		renderMovie({});
		const family = await openVersions();
		expect(within(family).queryByTestId('caller-member')).not.toBeInTheDocument();
	});
});

describe('TitleGroupTable closed version fold', () => {
	const closedFamily = () => screen.getAllByTestId('title-family').find((f) => f.dataset.kind === 'versions')!;

	it.each([
		['ripping', { status: 'in_progress' }],
		['cancellable', { can_cancel_rip: true }],
		['failed', { status: 'failed' }]
	] as const)('keeps a %s ticked version listed while the fold is closed', (_name, version) => {
		renderMovie({ versionRows: true }, version);
		const members = within(closedFamily()).getAllByTestId('caller-member');
		expect(members.map((m) => m.querySelector('td')?.textContent)).toEqual(['7']);
	});

	it('lists a waiting version only once the fold is open', async () => {
		renderMovie({ versionRows: true }, { status: 'queued' });
		expect(within(closedFamily()).queryByTestId('caller-member')).not.toBeInTheDocument();
		await openVersions();
		expect(within(closedFamily()).getAllByTestId('caller-member')).toHaveLength(1);
	});
});

describe('TitleGroupTable responsive', () => {
	it('marks every table responsive when asked', async () => {
		renderMovie({ responsive: true, versionRows: true });
		await openVersions();
		const tables = callerTables();
		expect(tables.length).toBeGreaterThan(1);
		for (const t of tables) expect(t).toHaveClass('responsive-table');
	});

	it('leaves the tables as they are otherwise', async () => {
		renderMovie({ versionRows: true });
		await openVersions();
		for (const t of callerTables()) expect(t).not.toHaveClass('responsive-table');
	});
});

describe('SeriesTitlesTable', () => {
	const renderSeries = (extra: { responsive?: boolean }) =>
		renderComponent(SeriesTitlesTableHarness, { props: { job: show, tracks: seriesTracks, canEdit: true, ...extra } });
	const openLeftOut = async () => {
		const family = screen.getByTestId('title-family');
		await fireEvent.click(within(family).getAllByRole('button')[0]);
		return family;
	};

	it('gives every version of an episode a caller row of its own, ticked or not, and folds only the decoy', async () => {
		renderSeries({});
		const rows = screen.getAllByTestId('caller-row').map((r) => r.querySelector('td')?.textContent);
		expect(rows).toEqual(['0', '1', '7', '8']);
		expect(screen.getByTestId('title-family')).toHaveAttribute('data-kind', 'left-out');
		expect(screen.queryByTestId('caller-member')).not.toBeInTheDocument();
		const family = await openLeftOut();
		const members = within(family).getAllByTestId('caller-member');
		expect(members.map((m) => m.querySelector('td')?.textContent)).toEqual(['9']);
	});

	it('marks every table responsive when asked, and none otherwise', async () => {
		renderSeries({ responsive: true });
		await openLeftOut();
		const tables = callerTables();
		expect(tables.length).toBeGreaterThan(1);
		for (const t of tables) expect(t).toHaveClass('responsive-table');
		cleanup();
		renderSeries({});
		await openLeftOut();
		for (const t of callerTables()) expect(t).not.toHaveClass('responsive-table');
	});
});
