import { describe, it, expect, vi, afterEach } from 'vitest';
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

afterEach(() => {
	cleanup();
	vi.clearAllMocks();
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
		expect(searchMetadata).toHaveBeenCalledWith('Show', 'tv', 'tvmaze', null);
	});
});
