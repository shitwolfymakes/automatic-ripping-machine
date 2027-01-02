import { describe, it, expect, vi, afterEach } from 'vitest';
import { renderComponent, screen, fireEvent, cleanup, waitFor, within } from '$lib/testing/render';
import { patchJob } from '$lib/api/jobs';
import type { TrackView } from '$lib/types/api.gen';
import SeriesTitlesTable from '../SeriesTitlesTable.svelte';
import SeriesTitlesTableHarness from './SeriesTitlesTableHarness.svelte';
import { createJob, plan } from '../../../__fixtures__/job';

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

const track = (o: Partial<TrackView>): TrackView =>
	({ id: 'trk_0', index: 0, source_ref: '0', kind: 'video_title', duration_seconds: null, ...o }) as TrackView;

const episode = (n: number) =>
	track({
		id: `ep${n}`,
		index: n,
		source_ref: String(n),
		title_class: 'primary',
		role: 'episode',
		category: 'episode',
		episode_number: n + 1
	});
const copyOf = (n: number, index: number) =>
	track({
		id: `cp${index}`,
		index,
		source_ref: String(index),
		title_class: 'duplicate',
		title_class_ref: String(n),
		excluded: true
	});
const decoyOf = (n: number, index: number) => ({
	...copyOf(n, index),
	id: `dc${index}`,
	title_class: 'decoy' as const
});
const loop = track({ id: 'lp', index: 9, source_ref: '9', title_class: 'loop', unrippable: true });
// The second episode has a leftover decoy, which folds under it, and a copy, which may be an episode too.
const tracks = [episode(0), episode(1), decoyOf(1, 5), copyOf(1, 6), loop];
const job = createJob({ media_type: 'tv' });

afterEach(() => {
	cleanup();
	vi.clearAllMocks();
});

describe('SeriesTitlesTable', () => {
	it('folds a leftover decoy under its episode, keeps a copy as a row, and puts not content below', async () => {
		renderComponent(SeriesTitlesTable, { props: { job, tracks, canEdit: true } });
		const table = screen.getAllByRole('table')[0];
		const rows = within(table)
			.getAllByRole('row')
			.slice(1)
			.map((r) =>
				r.querySelector('[data-testid="title-family"]') ? 'family' : r.querySelector('td')?.textContent?.trim()
			);
		expect(rows).toEqual(['0', '1', 'family', '6']);
		expect(within(table).getByTestId('title-family')).toHaveTextContent('1 decoy playlist');
		expect(screen.getByRole('heading', { name: 'Tracks (3)' })).toBeInTheDocument();
		const notContent = screen.getByTestId('title-group-not-content');
		expect(table).not.toContainElement(notContent);
		await fireEvent.click(within(notContent).getByRole('button', { name: /Not content/ }));
		expect(notContent).toHaveTextContent('Loop');
	});

	it('offers a category on a video title only: a data dump or a disc image has no extras routing', () => {
		const dump = track({ id: 'dd', index: 7, source_ref: '7', kind: 'data_dump' });
		renderComponent(SeriesTitlesTable, { props: { job, tracks: [episode(0), dump], canEdit: true } });
		expect(screen.getAllByRole('combobox').map((c) => c.getAttribute('aria-label'))).toEqual(['Category for track 0']);
	});

	it('waits for the refresh before it shows the stored episode number again', async () => {
		let refreshed!: () => void;
		const onrefresh = vi.fn(() => new Promise<void>((r) => (refreshed = r)));
		renderComponent(SeriesTitlesTable, { props: { job, tracks: [episode(0)], canEdit: true, onrefresh } });
		const input = screen.getByRole('textbox', { name: 'Episode number of track 0' });
		expect(input).toHaveValue('1');
		// Cleared: the title goes back to its automatic number, the same one, so the row's track does not change.
		await fireEvent.change(input, { target: { value: '' } });
		await vi.waitFor(() => expect(onrefresh).toHaveBeenCalledTimes(1));
		expect(input).toHaveValue('');
		refreshed();
		await vi.waitFor(() => expect(input).toHaveValue('1'));
	});

	const firstCells = () =>
		within(screen.getAllByRole('table')[0])
			.getAllByRole('row')
			.slice(1)
			.map((r) => r.querySelector('td')?.textContent?.trim());

	it('marks each look-up button with the search icon', () => {
		renderComponent(SeriesTitlesTable, { props: { job, tracks, canEdit: true } });
		const search = screen.getAllByTitle('Search title')[0];
		expect(search.querySelector('svg')).toHaveAttribute('data-icon', 'search');
		expect(search.querySelector('svg')).toHaveClass('h-3.5', 'w-3.5');
	});

	it('lists the episodes in episode order, then the titles with none in disc order', () => {
		const at = (n: number, episode_number: number | null, o: Partial<TrackView> = {}) => ({
			...episode(n),
			episode_number,
			...o
		});
		const disc = [
			at(0, 2),
			at(1, 3),
			at(2, null),
			at(3, 1),
			at(4, 1, { season: 2 }),
			// An extra keeps its own place even with an old episode number.
			at(5, 1, { role: 'extra', category: 'extra' })
		];
		renderComponent(SeriesTitlesTable, {
			props: { job: createJob({ media_type: 'tv', season: 1 }), tracks: disc, canEdit: true }
		});
		expect(firstCells()).toEqual(['3', '0', '1', '4', '2', '5']);
	});

	it('includes every title from the header, leaving out one that cannot rip', async () => {
		const onrefresh = vi.fn();
		const disc = [{ ...episode(0), excluded: true }, episode(1), { ...episode(2), excluded: true, unrippable: true }];
		renderComponent(SeriesTitlesTable, { props: { job, tracks: disc, canEdit: true, onrefresh } });
		await fireEvent.click(screen.getByRole('checkbox', { name: 'Include every title' }));
		expect(patchJob).toHaveBeenCalledWith(job.id, { tracks: [{ track_id: 'ep0', excluded: false }] });
		await waitFor(() => expect(onrefresh).toHaveBeenCalled());
	});

	it('says when including every title fails', async () => {
		vi.mocked(patchJob).mockRejectedValueOnce(new Error('boom'));
		renderComponent(SeriesTitlesTable, { props: { job, tracks, canEdit: true } });
		await fireEvent.click(screen.getByRole('checkbox', { name: 'Include every title' }));
		expect(await screen.findByText('Failed to update the titles: boom')).toBeInTheDocument();
	});

	it('has no select-all for someone who cannot edit', () => {
		renderComponent(SeriesTitlesTable, { props: { job, tracks, canEdit: false } });
		expect(screen.queryByRole('checkbox')).not.toBeInTheDocument();
	});

	it('renders caller rows under the caller header, with the select-all in it', async () => {
		renderComponent(SeriesTitlesTableHarness, { props: { job, tracks, canEdit: true } });
		const table = screen.getAllByRole('table')[0];
		expect(
			within(table)
				.getAllByTestId('caller-row')
				.map((r) => r.querySelector('td')?.textContent)
		).toEqual(['0', '1', '6']);
		expect(within(table).getByTestId('caller-rip-header')).toHaveTextContent('Rip');
		expect(
			within(within(table).getByTestId('caller-rip-header')).getByRole('checkbox', { name: 'Include every title' })
		).toBeInTheDocument();
		expect(within(table).queryByPlaceholderText('--')).toBeNull();
		const family = within(table).getByTestId('title-family');
		await fireEvent.click(within(family).getAllByRole('button')[0]);
		expect(
			within(family)
				.getAllByTestId('caller-member')
				.map((r) => r.querySelector('td')?.textContent)
		).toEqual(['5']);
		// Not content takes the caller's rows too.
		const notContent = screen.getByTestId('title-group-not-content');
		await fireEvent.click(within(notContent).getByRole('button', { name: /Not content/ }));
		expect(
			within(notContent)
				.getAllByTestId('caller-row')
				.map((r) => r.querySelector('td')?.textContent)
		).toEqual(['9']);
	});

	it('shows the rip mode by its heading and over the tick column', () => {
		renderComponent(SeriesTitlesTable, {
			props: { job: { ...job, rip_plan: plan('mkv_all') }, tracks, canEdit: true }
		});
		expect(screen.getByTestId('rip-mode')).toHaveTextContent('Full disc');
		expect(screen.getAllByRole('columnheader', { name: /Transcode/ }).length).toBeGreaterThan(0);
		expect(screen.queryByRole('columnheader', { name: /Include/ })).toBeNull();
	});
});
