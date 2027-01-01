import { describe, it, expect, vi, afterEach } from 'vitest';
import { renderComponent, screen, fireEvent, cleanup, waitFor } from '$lib/testing/render';
import MusicSearch from '../MusicSearch.svelte';
import { createJob, createTrack } from '../../../__fixtures__/job';
import type { ProviderRecordView } from '$lib/types/api.gen';

vi.mock('$lib/stores/auth', async () => {
	const { derived, writable } = await import('svelte/store');
	const _role = writable<string | null>('admin');
	return {
		role: { subscribe: _role.subscribe },
		isAdmin: derived(_role, (r) => r === 'admin'),
		// Test-only helper — not part of the real module's public API.
		__setRole: (r: string | null) => _role.set(r)
	};
});

vi.mock('$lib/api/jobs', () => ({
	searchMusicMetadata: vi.fn(),
	fetchMusicDetail: vi.fn(),
	resolveJob: vi.fn(() => Promise.resolve({ job: {}, fan_out: [] })),
	patchJob: vi.fn(() => Promise.resolve({}))
}));
import { searchMusicMetadata, fetchMusicDetail, resolveJob, patchJob } from '$lib/api/jobs';
const mockSearch = vi.mocked(searchMusicMetadata);
const mockDetail = vi.mocked(fetchMusicDetail);
const mockResolve = vi.mocked(resolveJob);
const mockPatchJob = vi.mocked(patchJob);

afterEach(() => {
	cleanup();
	vi.clearAllMocks();
});

it('seeds the album/artist inputs from metadata_json.music (typed section, not a bare key)', async () => {
	mockSearch.mockResolvedValue({ candidates: [] });
	renderComponent(MusicSearch, {
		props: {
			job: createJob({
				id: 'job_1',
				disc_type: 'cd',
				title: '',
				metadata_json: { music: { artist: 'Pink Floyd', album: 'The Wall' } }
			}),
			discTracks: []
		}
	});
	expect(screen.getByPlaceholderText('Album or title...')).toHaveValue('The Wall');
	expect(screen.getByPlaceholderText('Artist (optional)')).toHaveValue('Pink Floyd');
	await fireEvent.click(screen.getByRole('button', { name: 'Search' }));
	await waitFor(() =>
		expect(mockSearch).toHaveBeenCalledWith('The Wall', expect.objectContaining({ artist: 'Pink Floyd' }))
	);
});

it('searches with track_count when "match track count" is on and discTracks present', async () => {
	mockSearch.mockResolvedValue({ candidates: [] });
	renderComponent(MusicSearch, {
		props: {
			job: createJob({ id: 'job_1', disc_type: 'cd', title: 'Abbey Road' }),
			discTracks: [createTrack(), createTrack({ id: 'trk_2', index: 1 })]
		}
	});
	await fireEvent.click(screen.getByRole('button', { name: 'Search' }));
	await waitFor(() =>
		expect(mockSearch).toHaveBeenCalledWith('Abbey Road', expect.objectContaining({ track_count: 2 }))
	);
});

it("multi-disc apply writes only the held disc's tracks", async () => {
	mockSearch.mockResolvedValue({
		candidates: [{ title: 'The Wall', year: 1979, kind: 'music', poster_url: null, provider_id: 'rel-2' }]
	});
	mockDetail.mockResolvedValue({
		release_id: 'rel-2',
		title: 'The Wall',
		artist: 'Pink Floyd',
		year: 1979,
		poster_url: null,
		disc_count: 2,
		track_count: 4,
		tracks: [
			{ position: 1, title: 'In the Flesh?', length_ms: 213000, disc_number: 1 },
			{ position: 2, title: 'The Thin Ice', length_ms: 151000, disc_number: 1 },
			{ position: 1, title: 'Hey You', length_ms: 280000, disc_number: 2 },
			{ position: 2, title: 'Is There Anybody Out There?', length_ms: 152000, disc_number: 2 }
		]
	});
	const onapply = vi.fn();
	renderComponent(MusicSearch, {
		props: {
			job: createJob({ id: 'job_wall', disc_type: 'cd', title: 'The Wall', disc_number: 2 }),
			discTracks: [createTrack({ id: 'trk_d2_1', index: 0 }), createTrack({ id: 'trk_d2_2', index: 1 })],
			onapply
		}
	});
	await fireEvent.click(screen.getByRole('button', { name: 'Search' }));
	await waitFor(() => screen.getByText('The Wall'));
	await fireEvent.click(screen.getByText('The Wall'));
	await waitFor(() => screen.getByText('Hey You'));
	await fireEvent.click(screen.getByRole('button', { name: 'Apply' }));
	await waitFor(() => {
		const [, payload] = mockResolve.mock.calls[0] as unknown as [
			string,
			{ music: { tracks: Array<{ title: string; disc_number: number | null }> } }
		];
		const titles = payload.music.tracks.map((t) => t.title);
		expect(titles).toEqual(['Hey You', 'Is There Anybody Out There?']);
		expect(titles).not.toContain('In the Flesh?');
		expect(onapply).toHaveBeenCalled();
	});
});

it('passes Type/Format/Country/Status filters to the search', async () => {
	mockSearch.mockResolvedValue({ candidates: [] });
	renderComponent(MusicSearch, {
		props: {
			job: createJob({ id: 'job_f', disc_type: 'cd', title: 'greatest hits' }),
			discTracks: []
		}
	});
	await fireEvent.change(screen.getByLabelText('Type'), { target: { value: 'album' } });
	await fireEvent.change(screen.getByLabelText('Format'), { target: { value: 'CD' } });
	await fireEvent.input(screen.getByLabelText('Country'), { target: { value: 'GB' } });
	await fireEvent.change(screen.getByLabelText('Status'), { target: { value: 'official' } });
	await fireEvent.click(screen.getByRole('button', { name: 'Search' }));
	await waitFor(() =>
		expect(mockSearch).toHaveBeenCalledWith(
			'greatest hits',
			expect.objectContaining({ release_type: 'album', format: 'CD', country: 'GB', status: 'official' })
		)
	);
});

it('renders type/format/country badges on result cards', async () => {
	mockSearch.mockResolvedValue({
		candidates: [
			{
				title: 'Greatest Hits',
				year: 2025,
				kind: 'music',
				poster_url: null,
				provider_id: 'rel-7',
				extension: { kind: 'music', release: { release_type: 'Album', format: 'CD', country: 'GB', track_count: 17 } }
			}
		]
	});
	renderComponent(MusicSearch, {
		props: { job: createJob({ id: 'job_b', disc_type: 'cd', title: 'greatest hits' }), discTracks: [] }
	});
	await fireEvent.click(screen.getByRole('button', { name: 'Search' }));
	await waitFor(() => screen.getByText('Greatest Hits'));
	const badge = (text: string) =>
		screen.getAllByText(text).find((el) => el.tagName === 'SPAN' && el.className.includes('music-search-result-pill'));
	expect(badge('Album')).toBeInTheDocument();
	expect(badge('CD')).toBeInTheDocument();
	expect(screen.getByText('GB')).toBeInTheDocument();
	expect(badge('17 tracks')).toBeInTheDocument();
});

it('flips a result card to show its tracklist', async () => {
	mockSearch.mockResolvedValue({
		candidates: [
			{
				title: 'Greatest Hits',
				year: 2025,
				kind: 'music',
				poster_url: null,
				provider_id: 'rel-flip',
				extension: { kind: 'music', release: { track_count: 2 } }
			}
		]
	});
	mockDetail.mockResolvedValue({
		release_id: 'rel-flip',
		title: 'Greatest Hits',
		artist: 'Metronomy',
		year: 2025,
		poster_url: null,
		disc_count: 1,
		track_count: 2,
		tracks: [
			{ position: 1, title: 'The Look', length_ms: 213000, disc_number: 1 },
			{ position: 2, title: 'The Bay', length_ms: 244000, disc_number: 1 }
		]
	});
	renderComponent(MusicSearch, {
		props: { job: createJob({ id: 'job_flip', disc_type: 'cd', title: 'greatest hits' }), discTracks: [] }
	});
	await fireEvent.click(screen.getByRole('button', { name: 'Search' }));
	await waitFor(() => screen.getByText('Greatest Hits'));

	const flipBtn = screen.getByTitle('Flip to see tracklist');
	await fireEvent.click(flipBtn);
	await waitFor(() => expect(mockDetail).toHaveBeenCalledWith('rel-flip'));
	await waitFor(() => expect(screen.getByText('The Look')).toBeInTheDocument());

	// Flip back: the back-face track title goes away.
	const backBtn = screen.getByTitle('Flip back');
	await fireEvent.click(backBtn);
	await waitFor(() => expect(screen.queryByText('The Look')).not.toBeInTheDocument());
});

it('shows Disc Length + Match Length columns and a Total row when disc tracks are known', async () => {
	mockSearch.mockResolvedValue({
		candidates: [{ title: 'Abbey Road', year: 1969, kind: 'music', poster_url: null, provider_id: 'rel-cmp' }]
	});
	mockDetail.mockResolvedValue({
		release_id: 'rel-cmp',
		title: 'Abbey Road',
		artist: 'The Beatles',
		year: 1969,
		poster_url: null,
		disc_count: 1,
		track_count: 2,
		tracks: [
			{ position: 1, title: 'Come Together', length_ms: 259000, disc_number: 1 },
			{ position: 2, title: 'Something', length_ms: 182000, disc_number: 1 }
		]
	});
	renderComponent(MusicSearch, {
		props: {
			job: createJob({ id: 'job_cmp', disc_type: 'cd', title: 'Abbey Road' }),
			discTracks: [
				createTrack({ id: 'trk_c1', index: 0, expected_duration_seconds: 259 }),
				createTrack({ id: 'trk_c2', index: 1, expected_duration_seconds: 182 })
			]
		}
	});
	await fireEvent.click(screen.getByRole('button', { name: 'Search' }));
	await waitFor(() => screen.getByText('Abbey Road'));
	await fireEvent.click(screen.getByText('Abbey Road'));
	await waitFor(() => screen.getByText('Come Together'));
	expect(screen.getByText('Disc Length')).toBeInTheDocument();
	expect(screen.getByText('Match Length')).toBeInTheDocument();
	expect(screen.getByText('Total')).toBeInTheDocument();
});

it('warns before applying a total-duration mismatch and applies on confirm', async () => {
	mockSearch.mockResolvedValue({
		candidates: [{ title: 'Wrong Release', year: 2000, kind: 'music', poster_url: null, provider_id: 'rel-mis' }]
	});
	mockDetail.mockResolvedValue({
		release_id: 'rel-mis',
		title: 'Wrong Release',
		artist: 'Someone',
		year: 2000,
		poster_url: null,
		disc_count: 1,
		track_count: 2,
		tracks: [
			{ position: 1, title: 'Track A', length_ms: 400000, disc_number: 1 },
			{ position: 2, title: 'Track B', length_ms: 400000, disc_number: 1 }
		]
	});
	renderComponent(MusicSearch, {
		props: {
			job: createJob({ id: 'job_mis', disc_type: 'cd', title: 'Wrong Release' }),
			discTracks: [
				createTrack({ id: 'trk_m1', index: 0, expected_duration_seconds: 100 }),
				createTrack({ id: 'trk_m2', index: 1, expected_duration_seconds: 100 })
			]
		}
	});
	await fireEvent.click(screen.getByRole('button', { name: 'Search' }));
	await waitFor(() => screen.getByText('Wrong Release'));
	await fireEvent.click(screen.getByText('Wrong Release'));
	await waitFor(() => screen.getByText('Track A'));
	await fireEvent.click(screen.getByRole('button', { name: 'Apply' }));
	await waitFor(() => screen.getByRole('button', { name: 'Apply anyway' }));
	expect(mockResolve).not.toHaveBeenCalled();
	await fireEvent.click(screen.getByRole('button', { name: 'Apply anyway' }));
	await waitFor(() => expect(mockResolve).toHaveBeenCalledTimes(1));
});

it('applies directly when totals match (no warning)', async () => {
	mockSearch.mockResolvedValue({
		candidates: [{ title: 'Right Release', year: 2000, kind: 'music', poster_url: null, provider_id: 'rel-ok' }]
	});
	mockDetail.mockResolvedValue({
		release_id: 'rel-ok',
		title: 'Right Release',
		artist: 'Someone',
		year: 2000,
		poster_url: null,
		disc_count: 1,
		track_count: 2,
		tracks: [
			{ position: 1, title: 'Track A', length_ms: 100000, disc_number: 1 },
			{ position: 2, title: 'Track B', length_ms: 100000, disc_number: 1 }
		]
	});
	renderComponent(MusicSearch, {
		props: {
			job: createJob({ id: 'job_ok', disc_type: 'cd', title: 'Right Release' }),
			discTracks: [
				createTrack({ id: 'trk_o1', index: 0, expected_duration_seconds: 100 }),
				createTrack({ id: 'trk_o2', index: 1, expected_duration_seconds: 100 })
			]
		}
	});
	await fireEvent.click(screen.getByRole('button', { name: 'Search' }));
	await waitFor(() => screen.getByText('Right Release'));
	await fireEvent.click(screen.getByText('Right Release'));
	await waitFor(() => screen.getByText('Track A'));
	await fireEvent.click(screen.getByRole('button', { name: 'Apply' }));
	await waitFor(() => expect(mockResolve).toHaveBeenCalledTimes(1));
	expect(screen.queryByRole('button', { name: 'Apply anyway' })).not.toBeInTheDocument();
});

it('previews the disc→release title mapping before applying', async () => {
	mockSearch.mockResolvedValue({
		candidates: [{ title: 'Abbey Road', year: 1969, kind: 'music', poster_url: null, provider_id: 'rel-map' }]
	});
	mockDetail.mockResolvedValue({
		release_id: 'rel-map',
		title: 'Abbey Road',
		artist: 'The Beatles',
		year: 1969,
		poster_url: null,
		disc_count: 1,
		track_count: 2,
		tracks: [
			{ position: 1, title: 'Come Together', length_ms: 259000, disc_number: 1 },
			{ position: 2, title: 'Something', length_ms: 182000, disc_number: 1 }
		]
	});
	renderComponent(MusicSearch, {
		props: {
			job: createJob({ id: 'job_map', disc_type: 'cd', title: 'Abbey Road' }),
			discTracks: [
				createTrack({ id: 'trk_0', kind: 'audio_track', index: 0, expected_duration_seconds: 259 }),
				createTrack({ id: 'trk_1', kind: 'audio_track', index: 1, expected_duration_seconds: 182 })
			]
		}
	});
	await fireEvent.click(screen.getByRole('button', { name: 'Search' }));
	await waitFor(() => screen.getByText('Abbey Road'));
	await fireEvent.click(screen.getByText('Abbey Road'));
	await waitFor(() => screen.getByText('Come Together'));
	await fireEvent.click(screen.getByRole('button', { name: 'Apply' }));
	// A preview appears with a confirm button; resolveJob NOT yet called.
	await waitFor(() => screen.getByRole('button', { name: 'Apply titles' }));
	expect(mockResolve).not.toHaveBeenCalled();
	expect(mockPatchJob).not.toHaveBeenCalled();
});

it('writes release titles onto the disc track rows on confirm', async () => {
	mockSearch.mockResolvedValue({
		candidates: [{ title: 'Abbey Road', year: 1969, kind: 'music', poster_url: null, provider_id: 'rel-map2' }]
	});
	mockDetail.mockResolvedValue({
		release_id: 'rel-map2',
		title: 'Abbey Road',
		artist: 'The Beatles',
		year: 1969,
		poster_url: null,
		disc_count: 1,
		track_count: 2,
		tracks: [
			{ position: 1, title: 'Come Together', length_ms: 259000, disc_number: 1 },
			{ position: 2, title: 'Something', length_ms: 182000, disc_number: 1 }
		]
	});
	const onapply = vi.fn();
	renderComponent(MusicSearch, {
		props: {
			job: createJob({ id: 'job_map2', disc_type: 'cd', title: 'Abbey Road' }),
			discTracks: [
				createTrack({ id: 'trk_0', kind: 'audio_track', index: 0, expected_duration_seconds: 259 }),
				createTrack({ id: 'trk_1', kind: 'audio_track', index: 1, expected_duration_seconds: 182 })
			],
			onapply
		}
	});
	await fireEvent.click(screen.getByRole('button', { name: 'Search' }));
	await waitFor(() => screen.getByText('Abbey Road'));
	await fireEvent.click(screen.getByText('Abbey Road'));
	await waitFor(() => screen.getByText('Come Together'));
	await fireEvent.click(screen.getByRole('button', { name: 'Apply' }));
	await fireEvent.click(await screen.findByRole('button', { name: 'Apply titles' }));
	await waitFor(() => {
		expect(mockResolve).toHaveBeenCalledTimes(1);
		expect(mockPatchJob).toHaveBeenCalledWith(
			'job_map2',
			expect.objectContaining({
				tracks: expect.arrayContaining([
					expect.objectContaining({ track_id: 'trk_0', title: 'Come Together' }),
					expect.objectContaining({ track_id: 'trk_1', title: 'Something' })
				])
			})
		);
		expect(onapply).toHaveBeenCalled();
	});
});

it('still applies identity when there are no disc tracks (no mapping step)', async () => {
	mockSearch.mockResolvedValue({
		candidates: [{ title: 'Abbey Road', year: 1969, kind: 'music', poster_url: null, provider_id: 'rel-nomap' }]
	});
	mockDetail.mockResolvedValue({
		release_id: 'rel-nomap',
		title: 'Abbey Road',
		artist: 'The Beatles',
		year: 1969,
		poster_url: null,
		disc_count: 1,
		track_count: 1,
		tracks: [{ position: 1, title: 'Come Together', length_ms: 259000, disc_number: 1 }]
	});
	const onapply = vi.fn();
	renderComponent(MusicSearch, {
		props: { job: createJob({ id: 'job_nomap', disc_type: 'cd', title: 'Abbey Road' }), discTracks: [], onapply }
	});
	await fireEvent.click(screen.getByRole('button', { name: 'Search' }));
	await waitFor(() => screen.getByText('Abbey Road'));
	await fireEvent.click(screen.getByText('Abbey Road'));
	await waitFor(() => screen.getByText('Come Together'));
	await fireEvent.click(screen.getByRole('button', { name: 'Apply' }));
	await waitFor(() => expect(mockResolve).toHaveBeenCalledTimes(1));
	expect(screen.queryByRole('button', { name: 'Apply titles' })).not.toBeInTheDocument();
	expect(mockPatchJob).not.toHaveBeenCalled();
	expect(onapply).toHaveBeenCalled();
});

it('loads detail and applies the chosen release via resolveJob', async () => {
	mockSearch.mockResolvedValue({
		candidates: [{ title: 'Abbey Road', year: 1969, kind: 'music', poster_url: null, provider_id: 'rel-1' }]
	});
	mockDetail.mockResolvedValue({
		release_id: 'rel-1',
		title: 'Abbey Road',
		artist: 'The Beatles',
		year: 1969,
		poster_url: null,
		disc_count: 1,
		track_count: 1,
		tracks: [{ position: 1, title: 'Come Together', length_ms: 259000, disc_number: 1 }]
	});
	const onapply = vi.fn();
	renderComponent(MusicSearch, {
		props: { job: createJob({ id: 'job_9', disc_type: 'cd', title: 'Abbey Road' }), discTracks: [], onapply }
	});
	await fireEvent.click(screen.getByRole('button', { name: 'Search' }));
	await waitFor(() => screen.getByText('Abbey Road'));
	await fireEvent.click(screen.getByText('Abbey Road'));
	await waitFor(() => screen.getByText('Come Together'));
	await fireEvent.click(screen.getByRole('button', { name: 'Apply' }));
	await waitFor(() => {
		expect(mockResolve).toHaveBeenCalledWith(
			'job_9',
			expect.objectContaining({
				title: 'Abbey Road',
				music: expect.objectContaining({ artist: 'The Beatles', album: 'Abbey Road' })
			})
		);
		expect(onapply).toHaveBeenCalled();
	});
});

describe('guest write-control gating', () => {
	afterEach(async () => {
		cleanup();
		vi.clearAllMocks();
		const auth = (await import('$lib/stores/auth')) as unknown as {
			__setRole: (r: string | null) => void;
		};
		auth.__setRole('admin');
	});

	it('hides the Apply button for guests', async () => {
		const auth = (await import('$lib/stores/auth')) as unknown as {
			__setRole: (r: string | null) => void;
		};
		auth.__setRole('guest');
		mockSearch.mockResolvedValue({
			candidates: [{ title: 'Abbey Road', year: 1969, kind: 'music', poster_url: null, provider_id: 'rel-1' }]
		});
		mockDetail.mockResolvedValue({
			release_id: 'rel-1',
			title: 'Abbey Road',
			artist: 'The Beatles',
			year: 1969,
			poster_url: null,
			disc_count: 1,
			track_count: 1,
			tracks: [{ position: 1, title: 'Come Together', length_ms: 259000, disc_number: 1 }]
		});
		renderComponent(MusicSearch, {
			props: { job: createJob({ id: 'job_9', disc_type: 'cd', title: 'Abbey Road' }), discTracks: [] }
		});
		await fireEvent.click(screen.getByRole('button', { name: 'Search' }));
		await waitFor(() => screen.getByText('Abbey Road'));
		await fireEvent.click(screen.getByText('Abbey Road'));
		await waitFor(() => screen.getByText('Come Together'));
		expect(screen.queryByRole('button', { name: 'Apply' })).not.toBeInTheDocument();
	});

	it('shows the Apply button for admins', async () => {
		mockSearch.mockResolvedValue({
			candidates: [{ title: 'Abbey Road', year: 1969, kind: 'music', poster_url: null, provider_id: 'rel-1' }]
		});
		mockDetail.mockResolvedValue({
			release_id: 'rel-1',
			title: 'Abbey Road',
			artist: 'The Beatles',
			year: 1969,
			poster_url: null,
			disc_count: 1,
			track_count: 1,
			tracks: [{ position: 1, title: 'Come Together', length_ms: 259000, disc_number: 1 }]
		});
		renderComponent(MusicSearch, {
			props: { job: createJob({ id: 'job_9', disc_type: 'cd', title: 'Abbey Road' }), discTracks: [] }
		});
		await fireEvent.click(screen.getByRole('button', { name: 'Search' }));
		await waitFor(() => screen.getByText('Abbey Road'));
		await fireEvent.click(screen.getByText('Abbey Road'));
		await waitFor(() => screen.getByText('Come Together'));
		expect(screen.getByRole('button', { name: 'Apply' })).toBeInTheDocument();
	});
});

describe('load more', () => {
	const album = (id: string, title: string) =>
		({ title, provider_id: id, kind: 'music', year: 1999 }) as unknown as ProviderRecordView;
	const open = async () => {
		renderComponent(MusicSearch, {
			props: { job: createJob({ id: 'job_1', disc_type: 'cd', title: 'Abbey Road' }), discTracks: [] }
		});
		await fireEvent.click(screen.getByRole('button', { name: 'Search' }));
	};
	const loadMore = () => screen.queryByRole('button', { name: 'Load more' });

	it('is hidden when the provider has no further page', async () => {
		mockSearch.mockResolvedValue({ candidates: [album('r1', 'First')], has_more: false });
		await open();
		await screen.findByText('First');
		expect(loadMore()).toBeNull();
	});

	it('lists the later search when an earlier one answers last', async () => {
		let answerEarlier!: (v: { candidates: ProviderRecordView[]; has_more: boolean }) => void;
		mockSearch.mockReturnValueOnce(new Promise((r) => (answerEarlier = r)));
		mockSearch.mockResolvedValueOnce({ candidates: [album('l1', 'Later')], has_more: true });
		await open();
		await fireEvent.keyDown(screen.getByPlaceholderText('Album or title...'), { key: 'Enter' });
		await screen.findByText('Later');
		answerEarlier({ candidates: [album('e1', 'Earlier')], has_more: true });
		await new Promise((r) => setTimeout(r, 20));
		expect(screen.queryByText('Earlier')).toBeNull();
		expect(screen.getByText('Later')).toBeInTheDocument();
		expect(loadMore()).not.toBeNull();
	});

	it('appends the next page with the same query and options, skipping repeats, then hides', async () => {
		mockSearch.mockResolvedValueOnce({ candidates: [album('r1', 'First')], has_more: true });
		await open();
		await screen.findByText('First');
		mockSearch.mockResolvedValueOnce({
			candidates: [album('r1', 'First again'), album('r2', 'Second')],
			has_more: false
		});
		await fireEvent.click(loadMore()!);
		await screen.findByText('Second');
		expect(screen.queryByText('First again')).toBeNull();
		expect(mockSearch.mock.calls[1][0]).toBe(mockSearch.mock.calls[0][0]);
		expect(mockSearch.mock.calls[1][1]).toEqual(mockSearch.mock.calls[0][1]);
		expect(mockSearch.mock.calls[1][2]).toBe(2);
		expect(loadMore()).toBeNull();
	});

	it('shows the loading state while a page is fetching', async () => {
		mockSearch.mockResolvedValueOnce({ candidates: [album('r1', 'First')], has_more: true });
		await open();
		await screen.findByText('First');
		let resolve!: (v: { candidates: ProviderRecordView[]; has_more: boolean }) => void;
		mockSearch.mockReturnValueOnce(new Promise((r) => (resolve = r)));
		await fireEvent.click(loadMore()!);
		expect(screen.getByRole('button', { name: 'Loading...' })).toBeDisabled();
		resolve({ candidates: [], has_more: false });
		await waitFor(() => expect(loadMore()).toBeNull());
	});

	it('a new search starts over at page 1', async () => {
		mockSearch.mockResolvedValueOnce({ candidates: [album('r1', 'First')], has_more: true });
		await open();
		await screen.findByText('First');
		mockSearch.mockResolvedValueOnce({ candidates: [album('r2', 'Second')], has_more: true });
		await fireEvent.click(loadMore()!);
		await screen.findByText('Second');
		mockSearch.mockResolvedValueOnce({ candidates: [album('r9', 'Fresh')], has_more: true });
		await fireEvent.click(screen.getByRole('button', { name: 'Search' }));
		await screen.findByText('Fresh');
		expect(screen.queryByText('First')).toBeNull();
		expect(mockSearch.mock.calls[2][2]).toBeUndefined();
	});

	it('shows the failure and keeps the rows and the button when a page fails', async () => {
		mockSearch.mockResolvedValueOnce({ candidates: [album('r1', 'First')], has_more: true });
		await open();
		await screen.findByText('First');
		mockSearch.mockRejectedValueOnce(new Error('page broke'));
		await fireEvent.click(loadMore()!);
		expect(await screen.findByText('page broke')).toBeInTheDocument();
		expect(screen.getByText('First')).toBeInTheDocument();
		expect(loadMore()).not.toBeNull();
	});

	it('an empty page ends the paging', async () => {
		mockSearch.mockResolvedValueOnce({ candidates: [album('r1', 'First')], has_more: true });
		await open();
		await screen.findByText('First');
		mockSearch.mockResolvedValueOnce({ candidates: [], has_more: true });
		await fireEvent.click(loadMore()!);
		await waitFor(() => expect(loadMore()).toBeNull());
	});

	it("drops an earlier search's page that lands after a new search, which then pages from 2", async () => {
		mockSearch.mockResolvedValueOnce({ candidates: [album('r1', 'First')], has_more: true });
		await open();
		await screen.findByText('First');
		let resolveStale!: (v: { candidates: ProviderRecordView[]; has_more: boolean }) => void;
		mockSearch.mockReturnValueOnce(new Promise((r) => (resolveStale = r)));
		await fireEvent.click(loadMore()!);
		mockSearch.mockResolvedValueOnce({ candidates: [album('r9', 'Fresh')], has_more: true });
		await fireEvent.click(screen.getByRole('button', { name: 'Search' }));
		await screen.findByText('Fresh');
		resolveStale({ candidates: [album('r2', 'Stale')], has_more: true });
		await waitFor(() => expect(screen.getByRole('button', { name: 'Load more' })).toBeEnabled());
		expect(screen.queryByText('Stale')).toBeNull();
		expect(screen.queryByText('First')).toBeNull();
		mockSearch.mockResolvedValueOnce({ candidates: [], has_more: false });
		await fireEvent.click(loadMore()!);
		await waitFor(() => expect(mockSearch).toHaveBeenCalledTimes(4));
		expect(mockSearch.mock.calls[3][2]).toBe(2);
	});

	it("shows the provider's failure on a page and keeps the rows and the button", async () => {
		mockSearch.mockResolvedValueOnce({ candidates: [album('r1', 'First')], has_more: true });
		await open();
		await screen.findByText('First');
		mockSearch.mockResolvedValueOnce({ candidates: [], detail: 'MusicBrainz timed out' });
		await fireEvent.click(loadMore()!);
		expect(await screen.findByText('MusicBrainz timed out')).toBeInTheDocument();
		expect(screen.getByText('First')).toBeInTheDocument();
		expect(loadMore()).not.toBeNull();
	});
});
