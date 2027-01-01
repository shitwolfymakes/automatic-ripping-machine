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

// The variant (#7) is ticked and the other versions stay unticked; `over` changes titles by their index.
function renderFilm(
	extra: { versionRows?: boolean; responsive?: boolean },
	over: Record<number, Partial<TrackView>> = {},
	more: TrackView[] = [],
	key: 'feature' | 'not-content' = 'feature'
) {
	const tracks = [...bladeRunnerTracks(), ...more].map((t) => ({
		...t,
		...(t.index === 7 ? { excluded: false } : {}),
		...over[t.index]
	}));
	const group = groupTitles(tracks).find((g) => g.key === key)!;
	renderComponent(TitleGroupTableHarness, {
		props: { group, job: movie, tracks, canEdit: true, isTv: false, ...extra }
	});
}

const renderMovie = (extra: { versionRows?: boolean; responsive?: boolean }, version: Partial<TrackView> = {}) =>
	renderFilm(extra, { 7: version });

// The version chooser's own table is not the caller's, so it is left out.
const callerTables = () => screen.getAllByRole('table').filter((t) => !t.classList.contains('version-set-table'));

const familyOf = (kind: 'versions' | 'left-out') =>
	screen.getAllByTestId('title-family').find((f) => f.dataset.kind === kind)!;
const memberIndexes = (family: HTMLElement) =>
	within(family)
		.queryAllByTestId('caller-member')
		.map((m) => m.querySelector('td')?.textContent);

const openFamily = async (kind: 'versions' | 'left-out') => {
	const family = familyOf(kind);
	await fireEvent.click(within(family).getAllByRole('button')[0]);
	return family;
};
const openVersions = () => openFamily('versions');

describe('TitleGroupTable live version rows', () => {
	it('lists every version, ticked or not, as caller rows under the chooser', async () => {
		// A full-disc rip reads the unticked versions too, so each has a status to show.
		renderMovie({ versionRows: true });
		expect(memberIndexes(await openVersions())).toEqual(['4', '5', '6', '7', '11']);
	});

	it('lists no version rows unless asked for', async () => {
		renderMovie({});
		expect(memberIndexes(await openVersions())).toEqual([]);
	});
});

describe('TitleGroupTable closed folds', () => {
	// One more decoy of the film (#3), beside the fixture's #10.
	const decoy = (index: number, over: Partial<TrackView> = {}) =>
		track({
			id: `d${index}`,
			index,
			source_ref: `d${index}`,
			title_class: 'decoy',
			title_class_ref: '00334.mpls:1',
			category: 'main',
			excluded: true,
			...over
		});

	it.each([
		['ripping', { status: 'in_progress' }],
		['cancellable', { can_cancel_rip: true }],
		['failed', { status: 'failed' }],
		['transcoding', { status: 'done', transcode_status: 'in_progress' }]
	] as [string, Partial<TrackView>][])(
		'keeps a %s version listed while the fold is closed, ticked or not',
		(_name, version) => {
			// #7 is ticked and #5 is not.
			renderFilm({ versionRows: true }, { 5: version, 7: version });
			expect(memberIndexes(familyOf('versions'))).toEqual(['5', '7']);
		}
	);

	it('lists a waiting version only once the fold is open', async () => {
		renderMovie({ versionRows: true }, { status: 'queued' });
		expect(memberIndexes(familyOf('versions'))).toEqual([]);
		expect(memberIndexes(await openVersions())).toHaveLength(5);
	});

	it('keeps a failed decoy listed while its left-out fold is closed', () => {
		renderFilm({}, { 10: { status: 'failed' } });
		expect(memberIndexes(familyOf('left-out'))).toEqual(['10']);
	});

	it('keeps a left-out fold closed over titles with nothing to show', () => {
		renderFilm({});
		expect(memberIndexes(familyOf('left-out'))).toEqual([]);
	});

	it('lists a failed title past the first page of an open fold', async () => {
		const more = [20, 21, 22, 23, 24, 25, 26].map((i) => decoy(i, i === 26 ? { status: 'failed' } : {}));
		renderFilm({}, {}, more);
		const family = await openFamily('left-out');
		// The first five, and the failed one from the second page.
		expect(memberIndexes(family)).toEqual(['10', '20', '21', '22', '23', '26']);
		expect(family).toHaveTextContent('Showing 6 of 8');
		await fireEvent.click(within(family).getByRole('button', { name: 'Show all 8' }));
		expect(memberIndexes(family)).toHaveLength(8);
		expect(family).not.toHaveTextContent('Showing');
	});

	it('offers no more to show when the titles past the first page are all listed already', async () => {
		// Six decoys with #10: the sixth failed, so the open fold lists all six.
		const more = [20, 21, 22, 23].map((i) => decoy(i));
		renderFilm({}, {}, [...more, decoy(24, { status: 'failed' })]);
		const family = await openFamily('left-out');
		expect(memberIndexes(family)).toHaveLength(6);
		expect(family).not.toHaveTextContent('Showing');
		expect(within(family).queryByRole('button', { name: /Show all/ })).toBeNull();
	});

	describe('Not content', () => {
		const loop = (over: Partial<TrackView>) =>
			track({ id: 'lp', index: 30, source_ref: 'lp', title_class: 'loop', category: 'extra', ...over });
		const callerRows = () => screen.queryAllByTestId('caller-row').map((r) => r.querySelector('td')?.textContent);

		it('keeps a ripping title listed while the group is closed', async () => {
			renderFilm(
				{},
				{},
				[loop({ status: 'in_progress' }), loop({ id: 'lq', index: 31, source_ref: 'lq' })],
				'not-content'
			);
			expect(callerRows()).toEqual(['30']);
			await fireEvent.click(screen.getByRole('button', { name: /Not content/ }));
			expect(callerRows()).toEqual(['30', '31']);
		});

		it('shows no table while closed over titles with nothing to show', () => {
			renderFilm({}, {}, [loop({})], 'not-content');
			expect(screen.queryByRole('table')).not.toBeInTheDocument();
		});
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
