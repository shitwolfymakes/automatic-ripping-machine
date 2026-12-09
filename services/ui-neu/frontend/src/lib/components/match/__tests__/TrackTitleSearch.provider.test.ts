import { describe, it, expect, vi, afterEach } from 'vitest';
import { tick } from 'svelte';
import { renderComponent, screen, fireEvent, cleanup } from '$lib/testing/render';
import TrackTitleSearch from '../TrackTitleSearch.svelte';
import { createTrack } from '../../../__fixtures__/job';

// The per-track search names the provider Settings chose for the track's type, and searches it.

vi.mock('$lib/api/jobs', () => ({
	searchMetadata: vi.fn(),
	fetchMediaDetail: vi.fn(),
	clearTrackTitle: vi.fn(),
	updateTrack: vi.fn()
}));

vi.mock('$lib/stores/config', async () => {
	const { writable } = await import('svelte/store');
	return {
		searchProviders: writable({ movie: 'omdb', tv: 'tvmaze' }),
		keyedSources: writable({ tmdb: true, omdb: true, tvdb: true })
	};
});

import { searchMetadata } from '$lib/api/jobs';
import { searchProviders } from '$lib/stores/config';

const providers = searchProviders as unknown as { set: (v: { movie: string; tv: string }) => void };

afterEach(() => {
	cleanup();
	vi.clearAllMocks();
	providers.set({ movie: 'omdb', tv: 'tvmaze' });
});

describe('TrackTitleSearch provider', () => {
	it('says which provider the box searches, and nothing is searched on open', () => {
		renderComponent(TrackTitleSearch, { props: { jobId: 'job_1', track: createTrack({ role: 'main' }) } });
		expect(screen.getByRole('textbox', { name: 'Search title' })).toHaveAttribute(
			'placeholder',
			'Type here to search OMDb'
		);
		expect(searchMetadata).not.toHaveBeenCalled();
	});

	it('searches the TV provider for an episode and heads the results with the query and the provider', async () => {
		vi.mocked(searchMetadata).mockResolvedValue({
			candidates: [
				{ title: 'Pilot', year: 2001, kind: 'tv', poster_url: null, provider_id: '1' },
				{ title: 'Pilot II', year: 2002, kind: 'tv', poster_url: null, provider_id: '2' }
			]
		} as never);
		renderComponent(TrackTitleSearch, {
			props: { jobId: 'job_1', track: createTrack({ role: 'episode', year: null }) }
		});
		expect(screen.getByRole('textbox', { name: 'Search title' })).toHaveAttribute(
			'placeholder',
			'Type here to search TVmaze'
		);
		await fireEvent.input(screen.getByRole('textbox', { name: 'Search title' }), { target: { value: ' Show ' } });
		await fireEvent.click(screen.getByRole('button', { name: 'Search' }));
		expect(await screen.findByText('2 results for Show on TVmaze')).toBeInTheDocument();
		expect(searchMetadata).toHaveBeenCalledWith('Show', 'tv', 'tvmaze');
	});

	describe('Load more', () => {
		const loadMore = () => screen.queryByRole('button', { name: 'Load more' });
		const searchOnce = async () => {
			vi.mocked(searchMetadata).mockResolvedValue({
				candidates: [{ title: 'Film', year: 2001, kind: 'movie', poster_url: null, provider_id: '1' }],
				has_more: true
			} as never);
			await fireEvent.input(screen.getByRole('textbox', { name: 'Search title' }), { target: { value: 'Film' } });
			await fireEvent.click(screen.getByRole('button', { name: 'Search' }));
			await screen.findByText('Film');
		};

		it("hides when the track's type changes", async () => {
			const { rerender } = renderComponent(TrackTitleSearch, {
				props: { jobId: 'job_1', track: createTrack({ role: 'main' }) }
			});
			await searchOnce();
			expect(loadMore()).not.toBeNull();
			await rerender({ jobId: 'job_1', track: createTrack({ role: 'episode' }) });
			expect(loadMore()).toBeNull();
		});

		it('hides when the Settings provider changes', async () => {
			renderComponent(TrackTitleSearch, { props: { jobId: 'job_1', track: createTrack({ role: 'main' }) } });
			await searchOnce();
			expect(loadMore()).not.toBeNull();
			providers.set({ movie: 'tmdb', tv: 'tvmaze' });
			await tick();
			expect(loadMore()).toBeNull();
		});
	});
});
