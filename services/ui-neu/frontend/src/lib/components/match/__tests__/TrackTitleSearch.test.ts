import { describe, it, expect, vi, afterEach } from 'vitest';
import { renderComponent, screen, fireEvent, cleanup, waitFor } from '$lib/testing/render';
import TrackTitleSearch from '../TrackTitleSearch.svelte';
import { createTrack } from '../../../__fixtures__/job';
import type { MetadataCandidate } from '$lib/types/api.gen';

vi.mock('$lib/stores/auth', async () => {
	const { derived, writable } = await import('svelte/store');
	const _role = writable<string | null>('admin');
	return { role: { subscribe: _role.subscribe }, isAdmin: derived(_role, (r) => r === 'admin') };
});

vi.mock('$lib/stores/config', async () => {
	const { writable } = await import('svelte/store');
	const keyed = writable({ tmdb: true, omdb: true, tvdb: true });
	return { searchProviders: writable({ movie: 'omdb', tv: 'tmdb' }), keyedSources: { subscribe: keyed.subscribe } };
});

vi.mock('$lib/api/jobs', () => ({
	searchMetadata: vi.fn(),
	fetchMediaDetail: vi.fn(),
	fetchMatchDetails: vi.fn(() => Promise.resolve({ candidates: [] })),
	clearTrackTitle: vi.fn(() => Promise.resolve()),
	updateTrack: vi.fn(() => Promise.resolve())
}));

import { searchMetadata, updateTrack } from '$lib/api/jobs';
const mockSearchMetadata = vi.mocked(searchMetadata);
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

const type = (el: HTMLElement, value: string) => fireEvent.input(el, { target: { value } });
const mode = (name: 'Match' | 'Manual') => screen.getByRole('radio', { name });

async function search(candidates: MetadataCandidate[]) {
	mockSearchMetadata.mockResolvedValue({ candidates });
	await type(screen.getByRole('textbox', { name: 'Title' }), 'query');
	await fireEvent.click(screen.getByRole('button', { name: 'Search' }));
	await screen.findByRole('button', { name: 'Use this match' });
}

describe('TrackTitleSearch', () => {
	afterEach(() => {
		cleanup();
		vi.clearAllMocks();
	});

	describe('the Match / Manual switch', () => {
		it('opens on Match with the standard search form', () => {
			renderComponent(TrackTitleSearch, { props: { jobId: 'job_1', track: createTrack({ title: 'Track Title' }) } });
			expect(mode('Match')).toHaveAttribute('aria-checked', 'true');
			expect(mode('Manual')).toHaveAttribute('aria-checked', 'false');
			expect(screen.getByRole('textbox', { name: 'Title' })).toHaveValue('');
			expect(screen.getByPlaceholderText('IMDb ID (tt...)')).toBeInTheDocument();
			expect(screen.getByRole('button', { name: 'Search' })).toBeInTheDocument();
		});

		it('starts the search box empty, whatever the track is called, and searches nothing on open', () => {
			renderComponent(TrackTitleSearch, {
				props: { jobId: 'job_1', track: createTrack({ title: null, source_ref: 'title_02.mkv' }) }
			});
			expect(screen.getByRole('textbox', { name: 'Title' })).toHaveValue('');
			expect(screen.queryByDisplayValue('title_02')).toBeNull();
			expect(mockSearchMetadata).not.toHaveBeenCalled();
			expect(screen.getByRole('button', { name: 'Search' })).toBeDisabled();
		});

		it('names the selected provider in the search box and follows a change', async () => {
			renderComponent(TrackTitleSearch, { props: { jobId: 'job_1', track: createTrack({ title: 'Track Title' }) } });
			const box = screen.getByRole('textbox', { name: 'Title' });
			expect(box).toHaveAttribute('placeholder', 'Type here to search OMDb');
			await fireEvent.change(screen.getByRole('combobox', { name: 'Search with' }), { target: { value: 'tmdb' } });
			expect(box).toHaveAttribute('placeholder', 'Type here to search TMDb');
		});

		it('Manual swaps the search for the title fields and Match swaps it back', async () => {
			renderComponent(TrackTitleSearch, {
				props: { jobId: 'job_1', track: createTrack({ title: 'Mine', year: 1999, edition: 'Cut' }) }
			});
			await fireEvent.click(mode('Manual'));
			expect(mode('Manual')).toHaveAttribute('aria-checked', 'true');
			expect(screen.queryByRole('button', { name: 'Search' })).toBeNull();
			expect(screen.getByLabelText('Title')).toHaveValue('Mine');
			expect(screen.getByLabelText('Year')).toHaveValue('1999');
			expect(screen.getByLabelText('Type')).toHaveValue('movie');
			expect(screen.getByLabelText('Edition')).toHaveValue('Cut');
			expect(screen.getByLabelText('Poster URL')).toHaveValue('');
			await fireEvent.click(mode('Match'));
			expect(screen.getByRole('button', { name: 'Search' })).toBeInTheDocument();
			expect(screen.queryByLabelText('Edition')).toBeNull();
		});

		it('starts Manual as Series on an episode track', async () => {
			renderComponent(TrackTitleSearch, { props: { jobId: 'job_1', track: createTrack({ role: 'episode' }) } });
			await fireEvent.click(mode('Manual'));
			expect(screen.getByLabelText('Type')).toHaveValue('series');
		});
	});

	describe('Match: the standard search applied to the track', () => {
		it('searches with the track kind and shows the standard results panel', async () => {
			renderComponent(TrackTitleSearch, { props: { jobId: 'job_1', track: createTrack({ role: 'episode' }) } });
			await search([createCandidate({ title: 'Found' })]);
			expect(mockSearchMetadata.mock.calls[0].slice(0, 2)).toEqual(['query', 'tv']);
			expect(screen.getByText(/1 result for/i)).toBeInTheDocument();
			expect(screen.getAllByText('Found').length).toBeGreaterThan(0);
		});

		it('Use this match updates the track with the match, keeping its edition', async () => {
			const onapply = vi.fn();
			renderComponent(TrackTitleSearch, {
				props: { jobId: 'job_3', track: createTrack({ id: 'trk_5', edition: 'Extended' }), onapply }
			});
			await search([createCandidate({ title: 'Picked', year: 2021, poster_url: 'http://p/x.jpg' })]);
			await fireEvent.click(screen.getByRole('button', { name: 'Use this match' }));
			await waitFor(() => expect(onapply).toHaveBeenCalledTimes(1));
			expect(mockUpdateTrack).toHaveBeenCalledWith('job_3', 'trk_5', {
				title: 'Picked',
				year: 2021,
				role: 'main',
				poster_url: 'http://p/x.jpg',
				edition: 'Extended'
			});
			expect(await screen.findByText('Track title updated')).toBeInTheDocument();
		});

		it('a series match sends role episode', async () => {
			renderComponent(TrackTitleSearch, { props: { jobId: 'job_3', track: createTrack({ id: 'trk_5' }) } });
			await search([createCandidate({ title: 'Show', kind: 'tv' })]);
			await fireEvent.click(screen.getByRole('button', { name: 'Use this match' }));
			await waitFor(() =>
				expect(mockUpdateTrack).toHaveBeenCalledWith('job_3', 'trk_5', expect.objectContaining({ role: 'episode' }))
			);
		});

		it('Edit before using applies the typed title and edition', async () => {
			renderComponent(TrackTitleSearch, { props: { jobId: 'job_3', track: createTrack({ id: 'trk_5' }) } });
			await search([createCandidate({ title: 'Picked' })]);
			await fireEvent.click(screen.getByRole('button', { name: 'Edit before using' }));
			await type(screen.getByLabelText('Title', { selector: 'input:not([aria-label])' }), 'Typed');
			await type(screen.getByLabelText('Edition'), 'Director');
			await fireEvent.click(screen.getByRole('button', { name: 'Use this match' }));
			await waitFor(() =>
				expect(mockUpdateTrack).toHaveBeenCalledWith(
					'job_3',
					'trk_5',
					expect.objectContaining({ title: 'Typed', edition: 'Director' })
				)
			);
		});

		it('shows the failure and does not call onapply when the update fails', async () => {
			mockUpdateTrack.mockRejectedValueOnce(new Error('nope'));
			const onapply = vi.fn();
			renderComponent(TrackTitleSearch, { props: { jobId: 'job_3', track: createTrack(), onapply } });
			await search([createCandidate()]);
			await fireEvent.click(screen.getByRole('button', { name: 'Use this match' }));
			expect(await screen.findByText('nope')).toHaveAttribute('data-tone', 'error');
			expect(onapply).not.toHaveBeenCalled();
		});

		it('keeps Load more from the shared panel', async () => {
			renderComponent(TrackTitleSearch, { props: { jobId: 'job_1', track: createTrack() } });
			mockSearchMetadata.mockResolvedValueOnce({ candidates: [createCandidate({ title: 'One' })], has_more: true });
			await type(screen.getByRole('textbox', { name: 'Title' }), 'query');
			await fireEvent.click(screen.getByRole('button', { name: 'Search' }));
			mockSearchMetadata.mockResolvedValueOnce({
				candidates: [createCandidate({ title: 'Two', provider_id: 'tt2' })],
				has_more: false
			});
			await fireEvent.click(await screen.findByRole('button', { name: 'Load more' }));
			await waitFor(() => expect(screen.getByText(/2 results for/i)).toBeInTheDocument());
			expect(screen.queryByRole('button', { name: 'Load more' })).toBeNull();
		});
	});

	describe('Manual: entering the fields directly', () => {
		it('Apply sends the typed fields', async () => {
			const onapply = vi.fn();
			renderComponent(TrackTitleSearch, {
				props: { jobId: 'job_3', track: createTrack({ id: 'trk_5', title: null, source_ref: 'a.mkv' }), onapply }
			});
			await fireEvent.click(mode('Manual'));
			await type(screen.getByLabelText('Title'), '  Typed  ');
			await type(screen.getByLabelText('Year'), '2001');
			await fireEvent.change(screen.getByLabelText('Type'), { target: { value: 'series' } });
			await type(screen.getByLabelText('Edition'), 'Cut');
			await type(screen.getByLabelText('Poster URL'), 'http://p/y.jpg');
			await fireEvent.click(screen.getByRole('button', { name: 'Apply' }));
			await waitFor(() => expect(onapply).toHaveBeenCalledTimes(1));
			expect(mockUpdateTrack).toHaveBeenCalledWith('job_3', 'trk_5', {
				title: 'Typed',
				year: 2001,
				role: 'episode',
				poster_url: 'http://p/y.jpg',
				edition: 'Cut'
			});
		});

		it('Apply is disabled while the title is blank', async () => {
			renderComponent(TrackTitleSearch, {
				props: { jobId: 'job_3', track: createTrack({ title: null, source_ref: 'a.mkv' }) }
			});
			await fireEvent.click(mode('Manual'));
			await type(screen.getByLabelText('Title'), '   ');
			expect(screen.getByRole('button', { name: 'Apply' })).toBeDisabled();
			expect(screen.getByText('Add a title to apply.')).toBeInTheDocument();
			await type(screen.getByLabelText('Title'), 'Typed');
			expect(screen.getByRole('button', { name: 'Apply' })).toBeEnabled();
			expect(screen.queryByText('Add a title to apply.')).toBeNull();
		});

		it('explains the edition in Manual', async () => {
			renderComponent(TrackTitleSearch, {
				props: { jobId: 'job_3', track: createTrack({ title: 'Mine' }) }
			});
			await fireEvent.click(mode('Manual'));
			expect(screen.getByLabelText('Edition')).toHaveAccessibleDescription(
				'Names this version of the film in the rows and in output file names.'
			);
		});
	});
});
