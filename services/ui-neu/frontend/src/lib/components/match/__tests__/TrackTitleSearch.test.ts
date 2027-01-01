import { describe, it, expect, vi, afterEach } from 'vitest';
import { renderComponent, screen, fireEvent, cleanup, waitFor } from '$lib/testing/render';
import TrackTitleSearch from '../TrackTitleSearch.svelte';
import { createTrack } from '../../../__fixtures__/job';
import type { MetadataCandidate } from '$lib/types/api.gen';

vi.mock('$lib/api/jobs', () => ({
	searchMetadata: vi.fn(),
	fetchMediaDetail: vi.fn(),
	clearTrackTitle: vi.fn(() => Promise.resolve()),
	updateTrack: vi.fn(() => Promise.resolve())
}));

import { searchMetadata, clearTrackTitle, updateTrack } from '$lib/api/jobs';
const mockSearchMetadata = vi.mocked(searchMetadata);
const mockClearTrackTitle = vi.mocked(clearTrackTitle);
const mockUpdateTrack = vi.mocked(updateTrack);

function createCandidate(overrides: Partial<MetadataCandidate> = {}): MetadataCandidate {
	return {
		title: 'Result',
		year: 2024,
		kind: 'movie',
		poster_url: null,
		provider_id: 'tt1111',
		...overrides
	};
}

// The search box opens blank: type the query the track would have been searched for.
async function search(query = 't00') {
	const box = screen.getByRole('textbox', { name: 'Search title' }) as HTMLInputElement;
	if (!box.value) await fireEvent.input(box, { target: { value: query } });
	await fireEvent.click(screen.getByText('Search'));
}

describe('TrackTitleSearch', () => {
	afterEach(() => {
		cleanup();
		vi.clearAllMocks();
	});

	describe('rendering', () => {
		it('opens the search box blank, names the search, and searches nothing on open', () => {
			renderComponent(TrackTitleSearch, {
				props: { jobId: 'job_1', track: createTrack({ title: 'Track Title' }) }
			});
			const box = screen.getByRole('textbox', { name: 'Search title' });
			expect(box).toHaveValue('');
			expect(box).toHaveAttribute('placeholder', 'Type here to search');
			expect(mockSearchMetadata).not.toHaveBeenCalled();
		});

		it('renders search button', () => {
			renderComponent(TrackTitleSearch, {
				props: { jobId: 'job_1', track: createTrack() }
			});
			expect(screen.getByText('Search')).toBeInTheDocument();
		});
	});

	describe('interactions', () => {
		it('calls searchMetadata on search', async () => {
			mockSearchMetadata.mockResolvedValue({
				candidates: [createCandidate({ title: 'Found Title', provider_id: 'tt2222' })]
			});
			renderComponent(TrackTitleSearch, {
				props: { jobId: 'job_1', track: createTrack() }
			});
			await search();
			await waitFor(() => {
				expect(mockSearchMetadata).toHaveBeenCalledWith('t00', 'movie', undefined, null);
				expect(screen.getByText('Found Title')).toBeInTheDocument();
			});
		});

		it('shows no results message', async () => {
			mockSearchMetadata.mockResolvedValue({ candidates: [] });
			renderComponent(TrackTitleSearch, {
				props: { jobId: 'job_1', track: createTrack() }
			});
			await search();
			await waitFor(() => {
				expect(screen.getByText(/No results found/)).toBeInTheDocument();
			});
		});

		it('shows error on search failure', async () => {
			mockSearchMetadata.mockRejectedValue(new Error('Search failed'));
			renderComponent(TrackTitleSearch, {
				props: { jobId: 'job_1', track: createTrack() }
			});
			await search();
			await waitFor(() => {
				expect(screen.getByText('Search failed')).toBeInTheDocument();
			});
		});

		it('shows detail editor when result is selected', async () => {
			mockSearchMetadata.mockResolvedValue({
				candidates: [createCandidate({ title: 'Picked', provider_id: 'tt3333' })]
			});
			renderComponent(TrackTitleSearch, {
				props: { jobId: 'job_1', track: createTrack() }
			});
			await search();
			await waitFor(() => expect(screen.getByText('Picked')).toBeInTheDocument());
			await fireEvent.click(screen.getByText('Picked'));
			await waitFor(() => {
				expect(screen.getByDisplayValue('Picked')).toBeInTheDocument();
				expect(screen.getByText('Apply')).toBeInTheDocument();
			});
		});

		it('renders close button when onclose provided', () => {
			const onclose = vi.fn();
			renderComponent(TrackTitleSearch, {
				props: { jobId: 'job_1', track: createTrack(), onclose }
			});
			const closeBtn = screen.getByTitle('Close');
			expect(closeBtn).toBeInTheDocument();
		});

		it('renders Clear Override button when track has title', () => {
			renderComponent(TrackTitleSearch, {
				props: { jobId: 'job_1', track: createTrack({ title: 'Override Title' }) }
			});
			expect(screen.getByText('Clear Override')).toBeInTheDocument();
		});

		it('calls clearTrackTitle on Clear Override click', async () => {
			const onclear = vi.fn();
			renderComponent(TrackTitleSearch, {
				props: { jobId: 'job_7', track: createTrack({ id: 'trk_9', title: 'Override' }), onclear }
			});
			await fireEvent.click(screen.getByText('Clear Override'));
			await waitFor(() => {
				expect(mockClearTrackTitle).toHaveBeenCalledWith('job_7', 'trk_9');
				expect(onclear).toHaveBeenCalled();
			});
		});

		it('renders year input with pre-filled value', () => {
			renderComponent(TrackTitleSearch, {
				props: { jobId: 'job_1', track: createTrack({ year: 2023 }) }
			});
			expect(screen.getByDisplayValue('2023')).toBeInTheDocument();
		});

		it('applies a track title edit via bulk-PATCH wrap', async () => {
			mockSearchMetadata.mockResolvedValue({ candidates: [createCandidate({ title: 'Picked', year: 2021 })] });
			renderComponent(TrackTitleSearch, {
				props: { jobId: 'job_3', track: createTrack({ id: 'trk_5' }) }
			});
			await search();
			await waitFor(() => expect(screen.getByText('Picked')).toBeInTheDocument());
			await fireEvent.click(screen.getByText('Picked'));
			await fireEvent.click(screen.getByText('Apply'));
			await waitFor(() => {
				expect(mockUpdateTrack).toHaveBeenCalledWith(
					'job_3',
					'trk_5',
					expect.objectContaining({ title: 'Picked', year: 2021 })
				);
			});
		});

		it('opens a picked result with the track edition and keeps it on Apply', async () => {
			mockSearchMetadata.mockResolvedValue({ candidates: [createCandidate({ title: 'Picked' })] });
			renderComponent(TrackTitleSearch, {
				props: { jobId: 'job_3', track: createTrack({ id: 'trk_5', edition: 'Extended' }) }
			});
			await search();
			await waitFor(() => expect(screen.getByText('Picked')).toBeInTheDocument());
			await fireEvent.click(screen.getByText('Picked'));
			expect(screen.getByLabelText('Edition')).toHaveValue('Extended');
			await fireEvent.click(screen.getByText('Apply'));
			await waitFor(() => expect(mockUpdateTrack).toHaveBeenCalledTimes(1));
			expect(mockUpdateTrack.mock.calls[0][2]).toMatchObject({ edition: 'Extended' });
		});

		it('keeps a typed title and edition when the parent passes a new track object', async () => {
			mockSearchMetadata.mockResolvedValue({ candidates: [createCandidate({ title: 'Picked' })] });
			const track = createTrack({ id: 'trk_5', edition: 'Extended' });
			const { rerender } = renderComponent(TrackTitleSearch, { props: { jobId: 'job_3', track } });
			await search();
			await waitFor(() => expect(screen.getByText('Picked')).toBeInTheDocument());
			await fireEvent.click(screen.getByText('Picked'));
			await fireEvent.input(screen.getByLabelText('Title'), { target: { value: 'Typed Title' } });
			await fireEvent.input(screen.getByLabelText('Edition'), { target: { value: 'Typed Cut' } });
			await rerender({ jobId: 'job_3', track: { ...track } });
			expect(screen.getByLabelText('Title')).toHaveValue('Typed Title');
			expect(screen.getByLabelText('Edition')).toHaveValue('Typed Cut');
		});

		it('applying with Type=Series sends role: episode', async () => {
			mockSearchMetadata.mockResolvedValue({
				candidates: [createCandidate({ title: 'Picked Show', kind: 'series' })]
			});
			renderComponent(TrackTitleSearch, {
				props: { jobId: 'job_3', track: createTrack({ id: 'trk_5' }) }
			});
			await search();
			await waitFor(() => expect(screen.getByText('Picked Show')).toBeInTheDocument());
			await fireEvent.click(screen.getByText('Picked Show'));
			await fireEvent.click(screen.getByText('Apply'));
			await waitFor(() => {
				expect(mockUpdateTrack).toHaveBeenCalledWith('job_3', 'trk_5', expect.objectContaining({ role: 'episode' }));
			});
		});

		it('applying with Type=Movie sends role: main', async () => {
			mockSearchMetadata.mockResolvedValue({
				candidates: [createCandidate({ title: 'Picked Movie', kind: 'movie' })]
			});
			renderComponent(TrackTitleSearch, {
				props: { jobId: 'job_3', track: createTrack({ id: 'trk_5' }) }
			});
			await search();
			await waitFor(() => expect(screen.getByText('Picked Movie')).toBeInTheDocument());
			await fireEvent.click(screen.getByText('Picked Movie'));
			await fireEvent.click(screen.getByText('Apply'));
			await waitFor(() => {
				expect(mockUpdateTrack).toHaveBeenCalledWith('job_3', 'trk_5', expect.objectContaining({ role: 'main' }));
			});
		});

		it('shows the no-results message without a "Set manually" button', async () => {
			mockSearchMetadata.mockResolvedValue({ candidates: [] } as any);
			renderComponent(TrackTitleSearch, { props: { jobId: 'job_1', track: createTrack({ title: '' }) } });
			await fireEvent.input(screen.getByRole('textbox', { name: 'Search title' }), { target: { value: 'Nope' } });
			await fireEvent.click(screen.getByRole('button', { name: /search/i }));
			await waitFor(() => expect(screen.getByText(/No results/i)).toBeInTheDocument());
			expect(screen.queryByText('Set manually')).not.toBeInTheDocument();
		});
	});

	describe('the results heading', () => {
		const ask = async (query: string) => {
			await fireEvent.input(screen.getByRole('textbox', { name: 'Search title' }), { target: { value: query } });
			await fireEvent.click(screen.getByText('Search'));
		};
		const shown = () =>
			renderComponent(TrackTitleSearch, { props: { jobId: 'job_1', track: createTrack({ year: null }) } });

		it('keeps naming the search its results came from after a later search fails', async () => {
			mockSearchMetadata
				.mockResolvedValueOnce({ candidates: [createCandidate({ title: 'Alien' })] })
				.mockRejectedValueOnce(new Error('down'));
			shown();
			await ask('Alien');
			expect(await screen.findByText('1 result for Alien')).toBeInTheDocument();
			await ask('Heat');
			expect(await screen.findByText('down')).toBeInTheDocument();
			expect(screen.getByText('1 result for Alien')).toBeInTheDocument();
			expect(screen.queryByText('1 result for Heat')).toBeNull();
		});

		it('keeps it while the next search is on its way, and names the new one with its results', async () => {
			let answer!: (value: { candidates: MetadataCandidate[] }) => void;
			mockSearchMetadata
				.mockResolvedValueOnce({ candidates: [createCandidate({ title: 'Alien' })] })
				.mockReturnValueOnce(new Promise((resolve) => (answer = resolve)));
			shown();
			await ask('Alien');
			expect(await screen.findByText('1 result for Alien')).toBeInTheDocument();
			await ask('Heat');
			expect(screen.getByText('1 result for Alien')).toBeInTheDocument();
			answer({ candidates: [createCandidate({ title: 'Heat' }), createCandidate({ title: 'Heat 2' })] });
			expect(await screen.findByText('2 results for Heat')).toBeInTheDocument();
		});
	});

	describe('Manual', () => {
		const manual = () => fireEvent.click(screen.getByRole('radio', { name: 'Manual' }));

		it('switches between Match and Manual on its own row, Match first', async () => {
			renderComponent(TrackTitleSearch, { props: { jobId: 'job_3', track: createTrack() } });
			const group = screen.getByRole('radiogroup', { name: 'Title source' });
			expect(screen.getByRole('radio', { name: 'Match' })).toHaveAttribute('aria-checked', 'true');
			expect(group).toContainElement(screen.getByRole('radio', { name: 'Manual' }));
			await manual();
			expect(screen.getByRole('radio', { name: 'Manual' })).toHaveAttribute('aria-checked', 'true');
			expect(screen.queryByRole('button', { name: 'Search' })).toBeNull();
			await manual();
			expect(screen.getByText('Apply')).toBeInTheDocument();
			await fireEvent.click(screen.getByRole('radio', { name: 'Match' }));
			expect(screen.getByRole('button', { name: 'Search' })).toBeInTheDocument();
			expect(screen.queryByText('Apply')).not.toBeInTheDocument();
		});

		it('closes an opened result when the mode changes, so Match comes back to the list', async () => {
			mockSearchMetadata.mockResolvedValue({ candidates: [createCandidate({ title: 'Picked' })] });
			renderComponent(TrackTitleSearch, { props: { jobId: 'job_3', track: createTrack() } });
			await search();
			await waitFor(() => expect(screen.getByText('Picked')).toBeInTheDocument());
			await fireEvent.click(screen.getByText('Picked'));
			expect(screen.getByLabelText('Title')).toHaveValue('Picked');
			await manual();
			await fireEvent.click(screen.getByRole('radio', { name: 'Match' }));
			expect(screen.queryByText('Apply')).toBeNull();
			expect(screen.getByText('Picked')).toBeInTheDocument();
		});

		it('opens the edit fields with no search and saves title, year and edition without imdb or poster', async () => {
			renderComponent(TrackTitleSearch, {
				props: { jobId: 'job_3', track: createTrack({ id: 'trk_5', title: null, source_ref: 'title_02.mkv' }) }
			});
			expect(screen.queryByText('Apply')).not.toBeInTheDocument();
			await manual();
			expect(mockSearchMetadata).not.toHaveBeenCalled();
			expect(screen.getByLabelText('Title')).toHaveValue('title_02');
			await fireEvent.input(screen.getByLabelText('Title'), { target: { value: ' The Mole People ' } });
			await fireEvent.input(screen.getByLabelText('Year'), { target: { value: '1956' } });
			await fireEvent.input(screen.getByLabelText('Edition'), { target: { value: " Director's Cut " } });
			await fireEvent.click(screen.getByText('Apply'));
			await waitFor(() => {
				expect(mockUpdateTrack).toHaveBeenCalledWith('job_3', 'trk_5', {
					title: 'The Mole People',
					year: 1956,
					role: 'main',
					poster_url: undefined,
					edition: "Director's Cut"
				});
			});
		});

		it('starts from the track title, year, kind and edition', async () => {
			renderComponent(TrackTitleSearch, {
				props: {
					jobId: 'job_3',
					track: createTrack({ title: 'Show', year: 2001, role: 'episode', edition: 'Directors Cut' })
				}
			});
			await manual();
			expect(screen.getByLabelText('Title')).toHaveValue('Show');
			expect(screen.getByLabelText('Year')).toHaveValue('2001');
			expect(screen.getByLabelText('Type')).toHaveValue('series');
			expect(screen.getByLabelText('Edition')).toHaveValue('Directors Cut');
		});

		it('starts from the track year, not the year typed as a search filter', async () => {
			renderComponent(TrackTitleSearch, {
				props: { jobId: 'job_3', track: createTrack({ title: 'Show', year: 2001 }) }
			});
			await fireEvent.input(screen.getByPlaceholderText('Year'), { target: { value: '1974' } });
			await manual();
			expect(screen.getByLabelText('Year')).toHaveValue('2001');
		});

		it('saves an episode typed on an untitled series track without giving the track a title', async () => {
			mockUpdateTrack.mockResolvedValue({} as never);
			renderComponent(TrackTitleSearch, {
				props: {
					jobId: 'job_3',
					mediaType: 'tv',
					track: createTrack({ id: 'trk_5', title: null, source_ref: '00334.mpls:2', role: 'episode' })
				}
			});
			await manual();
			expect(screen.getByLabelText('Title')).toHaveValue('');
			expect(screen.getByText('Apply')).toBeDisabled();
			expect(screen.getByText('Add a title or change the episode to apply.')).toBeInTheDocument();
			await fireEvent.input(screen.getByPlaceholderText('Episode #'), { target: { value: '3' } });
			expect(screen.queryByText('Add a title or change the episode to apply.')).toBeNull();
			await fireEvent.click(screen.getByText('Apply'));
			await waitFor(() =>
				expect(mockUpdateTrack).toHaveBeenCalledWith('job_3', 'trk_5', { episode_number: 3, episode_name: null })
			);
		});

		it('starts blank for a track with neither a title nor a source ref', async () => {
			renderComponent(TrackTitleSearch, {
				props: { jobId: 'job_3', track: createTrack({ title: null, source_ref: null as unknown as string }) }
			});
			await manual();
			expect(screen.getByLabelText('Title')).toHaveValue('');
		});

		it('says what the edition does, and why Apply waits for a title', async () => {
			renderComponent(TrackTitleSearch, { props: { jobId: 'job_3', track: createTrack({ title: 'Alien' }) } });
			await manual();
			expect(screen.getByLabelText('Edition')).toHaveAccessibleDescription(
				'Names this version in the rows and in output file names.'
			);
			expect(screen.queryByText('Add a title to apply.')).toBeNull();
			await fireEvent.input(screen.getByLabelText('Title'), { target: { value: '  ' } });
			expect(screen.getByText('Add a title to apply.')).toBeInTheDocument();
			expect(screen.getByText('Apply')).toBeDisabled();
		});

		it('opens with an empty edition for a track that has none', async () => {
			renderComponent(TrackTitleSearch, { props: { jobId: 'job_3', track: createTrack({ edition: null }) } });
			await manual();
			expect(screen.getByLabelText('Edition')).toHaveValue('');
		});

		it('sends a null edition when the stored one is blanked', async () => {
			renderComponent(TrackTitleSearch, {
				props: { jobId: 'job_3', track: createTrack({ id: 'trk_5', title: 'Alien', edition: 'Directors Cut' }) }
			});
			await manual();
			await fireEvent.input(screen.getByLabelText('Edition'), { target: { value: '' } });
			await fireEvent.click(screen.getByText('Apply'));
			await waitFor(() => expect(mockUpdateTrack).toHaveBeenCalledTimes(1));
			expect(mockUpdateTrack.mock.calls[0][2]).toMatchObject({ edition: null });
		});

		it('offers no Back: Match is the way back to the search', async () => {
			renderComponent(TrackTitleSearch, { props: { jobId: 'job_3', track: createTrack() } });
			await manual();
			expect(screen.queryByText('Back')).not.toBeInTheDocument();
		});
	});

	describe('episode in the edit fields', () => {
		const manual = () => fireEvent.click(screen.getByRole('radio', { name: 'Manual' }));

		it('seeds the episode from the track and saves it with the title on Apply', async () => {
			renderComponent(TrackTitleSearch, {
				props: {
					jobId: 'job_9',
					track: createTrack({ id: 'trk_8', title: 'Show', role: 'episode', episode_number: 2, episode_name: 'Two' })
				}
			});
			await manual();
			expect(screen.getByPlaceholderText('Episode #')).toHaveValue('2');
			expect(screen.getByPlaceholderText('Episode name')).toHaveValue('Two');
			await fireEvent.input(screen.getByPlaceholderText('Episode #'), { target: { value: ' 3 ' } });
			await fireEvent.input(screen.getByPlaceholderText('Episode name'), { target: { value: '  The One ' } });
			await fireEvent.click(screen.getByText('Apply'));
			await waitFor(() => expect(mockUpdateTrack).toHaveBeenCalledTimes(1));
			expect(mockUpdateTrack.mock.calls[0][2]).toMatchObject({
				title: 'Show',
				role: 'episode',
				episode_number: 3,
				episode_name: 'The One'
			});
		});

		it.each([
			['blank', ''],
			['not a number', 'abc']
		])('sends a null episode number and name when they are %s', async (_n, value) => {
			renderComponent(TrackTitleSearch, {
				props: { jobId: 'job_9', track: createTrack({ title: 'Show', role: 'episode', episode_number: null }) }
			});
			await manual();
			expect(screen.getByPlaceholderText('Episode #')).toHaveValue('');
			await fireEvent.input(screen.getByPlaceholderText('Episode #'), { target: { value } });
			await fireEvent.input(screen.getByPlaceholderText('Episode name'), { target: { value: '  ' } });
			await fireEvent.click(screen.getByText('Apply'));
			await waitFor(() => expect(mockUpdateTrack).toHaveBeenCalledTimes(1));
			expect(mockUpdateTrack.mock.calls[0][2]).toMatchObject({ episode_number: null, episode_name: null });
		});

		it('sends no episode keys when the operator left the episode fields alone', async () => {
			renderComponent(TrackTitleSearch, {
				props: {
					jobId: 'job_9',
					track: createTrack({ title: 'Show', role: 'episode', episode_number: 2, episode_name: 'Two' })
				}
			});
			await manual();
			await fireEvent.input(screen.getByLabelText('Title'), { target: { value: 'Show Two' } });
			await fireEvent.click(screen.getByText('Apply'));
			await waitFor(() => expect(mockUpdateTrack).toHaveBeenCalledTimes(1));
			expect(mockUpdateTrack.mock.calls[0][2]).toMatchObject({ title: 'Show Two' });
			expect(Object.keys(mockUpdateTrack.mock.calls[0][2])).not.toContain('episode_number');
			expect(Object.keys(mockUpdateTrack.mock.calls[0][2])).not.toContain('episode_name');
		});

		it('does not wipe an episode matched after the editor opened', async () => {
			mockSearchMetadata.mockResolvedValue({ candidates: [createCandidate({ title: 'Show', kind: 'series' })] });
			const track = createTrack({ id: 'trk_8', role: 'episode', episode_number: null, episode_name: null });
			const { rerender } = renderComponent(TrackTitleSearch, { props: { jobId: 'job_9', track } });
			await search();
			await waitFor(() => expect(screen.getByText('Show')).toBeInTheDocument());
			await fireEvent.click(screen.getByText('Show'));
			expect(screen.getByPlaceholderText('Episode #')).toHaveValue('');
			await rerender({ jobId: 'job_9', track: { ...track, episode_number: 4, episode_name: 'Four' } });
			await fireEvent.click(screen.getByText('Apply'));
			await waitFor(() => expect(mockUpdateTrack).toHaveBeenCalledTimes(1));
			expect(Object.keys(mockUpdateTrack.mock.calls[0][2])).not.toContain('episode_number');
		});

		it('re-seeds the episode fields from the track each time the editor opens', async () => {
			const track = createTrack({ id: 'trk_8', role: 'episode', episode_number: 1, episode_name: 'One' });
			const { rerender } = renderComponent(TrackTitleSearch, { props: { jobId: 'job_9', track } });
			await manual();
			expect(screen.getByPlaceholderText('Episode #')).toHaveValue('1');
			await fireEvent.click(screen.getByRole('radio', { name: 'Match' }));
			await rerender({ jobId: 'job_9', track: { ...track, episode_number: 5, episode_name: 'Five' } });
			await manual();
			expect(screen.getByPlaceholderText('Episode #')).toHaveValue('5');
			expect(screen.getByPlaceholderText('Episode name')).toHaveValue('Five');
		});

		it('sends no episode keys for a track that is not an episode', async () => {
			renderComponent(TrackTitleSearch, {
				props: { jobId: 'job_9', track: createTrack({ title: 'Film', role: 'main' }) }
			});
			await manual();
			expect(screen.queryByPlaceholderText('Episode #')).toBeNull();
			await fireEvent.click(screen.getByText('Apply'));
			await waitFor(() => expect(mockUpdateTrack).toHaveBeenCalledTimes(1));
			expect(Object.keys(mockUpdateTrack.mock.calls[0][2])).not.toContain('episode_number');
		});

		it('shows the episode fields for an episode role, else for a TV job, never for a main feature', async () => {
			renderComponent(TrackTitleSearch, {
				props: { jobId: 'job_1', track: createTrack({ role: 'episode' }), mediaType: 'movie' }
			});
			await manual();
			expect(screen.queryByLabelText(/^episode$/i)).not.toBeNull();
			cleanup();
			renderComponent(TrackTitleSearch, {
				props: { jobId: 'job_1', track: createTrack({ role: null }), mediaType: 'tv' }
			});
			await manual();
			expect(screen.queryByLabelText(/^episode$/i)).not.toBeNull();
			cleanup();
			renderComponent(TrackTitleSearch, {
				props: { jobId: 'job_1', track: createTrack({ role: 'main' }), mediaType: 'tv' }
			});
			await manual();
			expect(screen.queryByLabelText(/^episode$/i)).toBeNull();
		});
	});
});
