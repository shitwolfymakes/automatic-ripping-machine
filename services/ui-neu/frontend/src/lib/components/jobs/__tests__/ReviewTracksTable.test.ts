import { describe, it, expect, vi, afterEach } from 'vitest';
import { renderComponent, screen, cleanup, fireEvent, waitFor } from '$lib/testing/render';
import { updateTrack, searchMetadata } from '$lib/api/jobs';
import ReviewTracksTable from '../ReviewTracksTable.svelte';
import type { TrackView } from '$lib/types/api.gen';
import { createJob } from '../../../__fixtures__/job';

vi.mock('$lib/stores/auth', async () => {
	const { readable } = await import('svelte/store');
	return { isAdmin: readable(true), isAuthenticated: readable(true), authStore: readable({ role: 'admin' }) };
});

vi.mock('$lib/api/jobs', () => ({
	updateTrack: vi.fn(() => Promise.resolve({})),
	clearTrackTitle: vi.fn(),
	searchMetadata: vi.fn(),
	fetchMediaDetail: vi.fn()
}));

const track = (o: Partial<TrackView>): TrackView =>
	({ id: 'trk_0', index: 0, source_ref: '0', kind: 'video_title', duration_seconds: null, ...o }) as TrackView;

afterEach(cleanup);

describe('ReviewTracksTable', () => {
	it('keeps a click on the category select from opening the title search', async () => {
		renderComponent(ReviewTracksTable, {
			props: {
				job: createJob({ media_type: 'movie' }),
				tracks: [track({ id: 'trk_3', index: 3, category: 'extra' })],
				isVideo: true,
				isTv: false,
				isMusic: false
			}
		});
		await fireEvent.click(screen.getByRole('combobox', { name: 'Category for track 3' }));
		expect(screen.queryByText('Search')).toBeNull();
	});

	it('lets an admin set a title category and sends the role edit', async () => {
		const onrefresh = vi.fn();
		renderComponent(ReviewTracksTable, {
			props: {
				job: createJob({ media_type: 'movie' }),
				tracks: [track({ id: 'trk_3', index: 3, category: 'extra', duration_seconds: 300 })],
				isVideo: true,
				isTv: false,
				isMusic: false,
				onrefresh
			}
		});
		const select = screen.getByRole('combobox', { name: 'Category for track 3' });
		expect(select).toHaveValue('auto');
		await fireEvent.change(select, { target: { value: 'trailer' } });
		await waitFor(() => expect(updateTrack).toHaveBeenCalledWith(expect.any(String), 'trk_3', { role: 'trailer' }));
		await waitFor(() => expect(onrefresh).toHaveBeenCalled());
	});

	it('shows the scan estimate as the length before the rip', () => {
		renderComponent(ReviewTracksTable, {
			props: {
				job: createJob({ media_type: 'tv' }),
				tracks: [track({ expected_duration_seconds: 3093 })],
				isVideo: true,
				isTv: true,
				isMusic: false
			}
		});
		expect(screen.getByText('51m 33s')).toBeInTheDocument();
		expect(screen.queryByText('--')).toBeNull();
	});

	it('labels an extra instead of showing it as unplaced', () => {
		renderComponent(ReviewTracksTable, {
			props: {
				job: createJob({ media_type: 'tv' }),
				tracks: [
					track({
						id: 'trk_0',
						index: 0,
						source_ref: '0',
						role: 'episode',
						episode_number: 1,
						episode_name: 'The Ripper',
						duration_seconds: 3093
					}),
					track({ id: 'trk_5', index: 5, source_ref: '5', role: 'extra', duration_seconds: 542 }),
					track({ id: 'trk_6', index: 6, source_ref: '6', duration_seconds: 2990 })
				],
				isVideo: true,
				isTv: true,
				isMusic: false
			}
		});
		expect(screen.getByTestId('track-role')).toHaveTextContent('Extra');
		// Every track has an Include box, like the job page.
		expect(screen.getAllByRole('checkbox', { name: /Include track/ })).toHaveLength(3);
		// The placed episode shows its name beside the number, as on the job page.
		expect(screen.getByTestId('track-episode-name')).toHaveTextContent('The Ripper');
		// The episode and the unplaced title keep their number box.
		expect(screen.getAllByPlaceholderText('--')).toHaveLength(2);
	});

	it('shows the generated name as the episode once a session names the track', () => {
		renderComponent(ReviewTracksTable, {
			props: {
				job: createJob({ media_type: 'tv' }),
				tracks: [track({ id: 'trk_0', role: 'episode', episode_number: 1, episode_name: 'The Ripper' })],
				fileNames: new Map([['trk_0', 'Kolchak - S01E01 - The Ripper.mkv']]),
				isVideo: true,
				isTv: true,
				isMusic: false
			}
		});
		expect(screen.getByTestId('track-generated-name')).toHaveTextContent('Kolchak - S01E01 - The Ripper.mkv');
		expect(screen.queryByPlaceholderText('--')).toBeNull();
	});

	it('the Include box leaves a track out of the output', async () => {
		renderComponent(ReviewTracksTable, {
			props: {
				job: createJob({ media_type: 'tv' }),
				tracks: [track({ id: 'trk_0' })],
				isVideo: true,
				isTv: true,
				isMusic: false
			}
		});
		const box = screen.getByRole('checkbox', { name: 'Include track 0' });
		expect(box).toBeChecked();
		await fireEvent.click(box);
		expect(updateTrack).toHaveBeenCalledWith(expect.anything(), 'trk_0', { excluded: true });
	});

	it('keeps a typed title and edition in the open editor when the tracks reload', async () => {
		vi.mocked(searchMetadata).mockResolvedValue({
			candidates: [{ title: 'Picked', year: 2024, kind: 'movie', poster_url: null, provider_id: 'tt1111' }]
		});
		const job = createJob({ media_type: 'movie' });
		const tracks = [track({ id: 'trk_0', title: 'Feature', edition: 'Extended' })];
		const { rerender } = renderComponent(ReviewTracksTable, {
			props: { job, tracks, isVideo: true, isMusic: false }
		});
		await fireEvent.click(screen.getByTitle('Search title'));
		await fireEvent.click(screen.getByText('Search'));
		await waitFor(() => expect(screen.getByText('Picked')).toBeInTheDocument());
		await fireEvent.click(screen.getByText('Picked'));
		await fireEvent.input(screen.getByLabelText('Title'), { target: { value: 'Typed Title' } });
		await fireEvent.input(screen.getByLabelText('Edition'), { target: { value: 'Typed Cut' } });
		// The dashboard card reloads the job detail on each job event: new track objects.
		await rerender({ job, tracks: tracks.map((t) => ({ ...t })), isVideo: true, isMusic: false });
		expect(screen.getByLabelText('Title')).toHaveValue('Typed Title');
		expect(screen.getByLabelText('Edition')).toHaveValue('Typed Cut');
	});
});
