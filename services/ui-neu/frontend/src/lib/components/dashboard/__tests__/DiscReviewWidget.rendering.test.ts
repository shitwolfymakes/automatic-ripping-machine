// Open arms the coverage tool reports that cannot run. Svelte's, each a text
// `{...}` compiled to `(...) ?? ''`: the title (displayTitle, always a string)
// and the year inside `{#if displayJob.year}`. The widget's own: the final
// `?? ''` of canStart and isPostRip, derived values read only inside the
// `{:else}` of `{#if !job}`, where the job and its status are set.
import { describe, it, expect, vi, afterEach } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { report } from '$lib/__fixtures__/identify-report';
import { renderComponent, screen, fireEvent, cleanup, waitFor, within } from '$lib/testing/render';
import DiscReviewWidget from '../DiscReviewWidget.svelte';
import type { JobView, TrackView } from '$lib/types/api.gen';
import { createJob, createJobDetail, createTrack } from '../../../__fixtures__/job';
import { createDriveSummary } from '$lib/__fixtures__/drive';

/** Build a JobDetailView from explicit job overrides + tracks. */
function detail(jobOverrides: Partial<JobView> = {}, tracks: TrackView[] = []) {
	return { ...createJobDetail({ tracks }), job: createJob(jobOverrides) };
}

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
	fetchJob: vi.fn(() => Promise.resolve(createJobDetail())),
	fetchNamingPreview: vi.fn(() =>
		Promise.resolve({ routed: true, job_output_dir: '', job_output_name: '', items: [] })
	),
	abandonJob: vi.fn(() => Promise.resolve()),
	startWaitingJob: vi.fn(() => Promise.resolve(createJob())),
	pauseWaitingJob: vi.fn(() => Promise.resolve(createJob())),
	resolveJob: vi.fn(() => Promise.resolve(createJob())),
	setJobMediaType: vi.fn(() => Promise.resolve(createJob())),
	updateTrack: vi.fn(() => Promise.resolve(createJob())),
	patchJob: vi.fn(() => Promise.resolve(createJob())),
	applySession: vi.fn(() => Promise.resolve({ created_task_ids: [], collisions: [] })),
	searchMetadata: vi.fn(),
	fetchMediaDetail: vi.fn(),
	searchMusicMetadata: vi.fn(),
	fetchMusicDetail: vi.fn(),
	updateJobTitle: vi.fn(() => Promise.resolve(createJob())),
	clearTrackTitle: vi.fn(() => Promise.resolve(createJob())),
	fetchNamingVariables: vi.fn(() => Promise.resolve({ variables: {} })),
	namingPreview: vi.fn(() => Promise.resolve({ rendered: '' })),
	validatePattern: vi.fn(() => Promise.resolve({ valid: true }))
}));

// ApplySessionDialog (opened by the "Apply session" button) fetches these.
vi.mock('$lib/api/sessions', () => ({
	fetchSessions: vi.fn(() => Promise.resolve([]))
}));
vi.mock('$lib/api/rip-presets', () => ({
	fetchRipPresets: vi.fn(() => Promise.resolve([]))
}));
vi.mock('$lib/api/transcode-presets', () => ({
	fetchTranscodePresets: vi.fn(() => Promise.resolve([]))
}));

import { fetchJob, abandonJob, updateTrack, startWaitingJob, pauseWaitingJob, setJobMediaType } from '$lib/api/jobs';
const mockFetchJob = vi.mocked(fetchJob);
const mockCancel = vi.mocked(abandonJob);
const mockUpdateTrack = vi.mocked(updateTrack);
const mockStart = vi.mocked(startWaitingJob);
const mockPause = vi.mocked(pauseWaitingJob);

/** Render the widget with a JobView. */
function renderWidget(
	jobOverrides: Partial<Parameters<typeof createJob>[0]> = {},
	extraProps: Record<string, unknown> = {}
) {
	return renderComponent(DiscReviewWidget, {
		props: { job: createJob({ status: 'identified', ...jobOverrides }), ...extraProps }
	});
}

describe('DiscReviewWidget', () => {
	afterEach(() => {
		cleanup();
		vi.clearAllMocks();
		mockFetchJob.mockResolvedValue(detail({ title: 'Test Movie', disc_type: 'bluray' }));
	});

	describe('rendering', () => {
		it('leaves the poster unnamed, since the title is written beside it', async () => {
			const poster_url = 'https://image.tmdb.org/t/p/w500/a.jpg';
			mockFetchJob.mockResolvedValue(detail({ title: 'Test Movie', poster_url }));
			const { container } = renderWidget({ title: 'Test Movie', poster_url });
			await waitFor(() => expect(screen.getByText('Test Movie')).toBeInTheDocument());
			expect(container.querySelector('img[data-poster]')).toHaveAttribute('alt', '');
		});

		it('renders job title', async () => {
			renderWidget({ title: 'Test Movie' });
			await waitFor(() => {
				expect(screen.getByText('Test Movie')).toBeInTheDocument();
			});
		});

		it('renders the Start rip button for awaiting_review + Cancel always', async () => {
			renderWidget({ status: 'awaiting_review' });
			await waitFor(() => {
				expect(screen.getByText('Start rip')).toBeInTheDocument();
				expect(screen.getByText('Cancel')).toBeInTheDocument();
			});
		});

		it('offers Apply session on a held disc', async () => {
			renderWidget({ status: 'awaiting_review' });
			await waitFor(() => expect(screen.getByRole('button', { name: /Apply session/ })).toBeInTheDocument());
		});

		it('shows Start rip on an awaiting_user_id job (review-card start)', async () => {
			renderWidget({ status: 'awaiting_user_id' });
			await waitFor(() => expect(screen.getByText('Cancel')).toBeInTheDocument());
			expect(screen.getByText('Start rip')).toBeInTheDocument();
		});

		it('keeps Start rip after the job is identified (saving must not flip it to Done)', async () => {
			renderWidget({ status: 'identified' });
			await waitFor(() => expect(screen.getByText('Cancel')).toBeInTheDocument());
			expect(screen.getByText('Start rip')).toBeInTheDocument();
			// There is no "Done" button — Start rip / Cancel are the actions.
			expect(screen.queryByText('Done')).not.toBeInTheDocument();
		});

		it('renders a View details link to the job page', async () => {
			renderWidget({ id: 'job_vd', status: 'awaiting_user_id' });
			const link = await screen.findByText('View details');
			expect(link.closest('a')?.getAttribute('href')).toBe('/jobs/job_vd');
		});

		it('renders disc type info', async () => {
			renderWidget({ disc_type: 'bluray' });
			await waitFor(() => {
				expect(screen.getByText('Blu-ray')).toBeInTheDocument();
			});
		});

		it('renders drive name from the drive prop', async () => {
			renderWidget({ drive_id: 'drv_1' }, { drive: createDriveSummary({ name: 'Main Drive' }) });
			await waitFor(() => {
				expect(screen.getByText('Main Drive')).toBeInTheDocument();
			});
		});
	});

	describe('search button visibility', () => {
		it('shows Search button for video discs', async () => {
			renderWidget({ disc_type: 'bluray' });
			await waitFor(() => {
				expect(screen.getByText('Search')).toBeInTheDocument();
			});
		});

		it('shows the Movie/TV switch under the title, and switching saves the type and reloads', async () => {
			vi.mocked(fetchJob).mockResolvedValue(detail({ disc_type: 'bluray', media_type: 'movie' }));
			renderWidget({ disc_type: 'bluray', media_type: 'movie' });
			const tv = await screen.findByRole('radio', { name: 'TV' });
			expect(screen.getByRole('radiogroup', { name: 'Media type' })).toBeInTheDocument();
			const calls = vi.mocked(fetchJob).mock.calls.length;
			await fireEvent.click(tv);
			await waitFor(() => expect(setJobMediaType).toHaveBeenCalledWith(expect.any(String), 'tv'));
			await waitFor(() => expect(vi.mocked(fetchJob).mock.calls.length).toBeGreaterThan(calls));
		});

		it('has no Movie/TV switch on a music disc', async () => {
			renderWidget({ disc_type: 'cd' });
			await waitFor(() => expect(screen.getByText('Search')).toBeInTheDocument());
			expect(screen.queryByRole('radiogroup', { name: 'Media type' })).toBeNull();
		});

		it('does NOT show the removed Transcode/Settings buttons', async () => {
			renderWidget({ disc_type: 'bluray' });
			await waitFor(() => expect(screen.getByText('Search')).toBeInTheDocument());
			expect(screen.queryByText('Transcode')).not.toBeInTheDocument();
			expect(screen.queryByText('Settings')).not.toBeInTheDocument();
		});

		it('Info is the first action button and toggles the Info form', async () => {
			renderWidget({ status: 'awaiting_user_id', disc_type: 'dvd' });
			expect(screen.getByRole('button', { name: 'Info' })).toBeInTheDocument();
			await fireEvent.click(screen.getByRole('button', { name: 'Info' }));
			await waitFor(() => expect(screen.getByLabelText('Title')).toBeInTheDocument());
		});

		it('no longer renders a standalone "Disc info" button', () => {
			renderWidget({ status: 'awaiting_user_id', disc_type: 'dvd' });
			expect(screen.queryByRole('button', { name: 'Disc info' })).not.toBeInTheDocument();
		});

		it('opens the Apply session dialog', async () => {
			renderWidget({ disc_type: 'bluray' });
			await waitFor(() => expect(screen.getByText('Apply session')).toBeInTheDocument());
			await fireEvent.click(screen.getByText('Apply session'));
			await waitFor(() => expect(screen.getByRole('dialog', { name: /apply session/i })).toBeInTheDocument());
		});
	});

	describe('interactions', () => {
		it('Start rip calls startWaitingJob for an awaiting_review job', async () => {
			renderWidget({ id: 'job_9', status: 'awaiting_review' });
			const btn = await screen.findByText('Start rip');
			await fireEvent.click(btn);
			await waitFor(() => expect(mockStart).toHaveBeenCalledWith('job_9'));
		});

		it('Start rip saves (resolveJob) before starting an awaiting_user_id job', async () => {
			const { resolveJob } = await import('$lib/api/jobs');
			const mockResolve = vi.mocked(resolveJob);
			renderWidget({ id: 'job_u', status: 'awaiting_user_id' });
			const btn = await screen.findByText('Start rip');
			await fireEvent.click(btn);
			// resolve (the save) fires; for awaiting_user_id no rip-start-review is needed
			await waitFor(() => expect(mockResolve).toHaveBeenCalled());
			expect(mockStart).not.toHaveBeenCalled();
		});

		it('the countdown pause control toggles per-job pause', async () => {
			// awaiting_review + a wait_start_time renders the CountdownTimer with a
			// pause toggle; clicking it calls pauseWaitingJob(id, true).
			renderWidget({
				id: 'job_9',
				status: 'awaiting_review',
				wait_start_time: new Date().toISOString()
			});
			const pauseBtn = await screen.findByTitle('Pause timer');
			await fireEvent.click(pauseBtn);
			await waitFor(() => expect(mockPause).toHaveBeenCalledWith('job_9', true));
		});

		it('calls abandonJob with the job id when Cancel is clicked', async () => {
			renderWidget({ id: 'job_9' });
			await waitFor(() => expect(screen.getByText('Cancel')).toBeInTheDocument());
			await fireEvent.click(screen.getByText('Cancel'));
			await fireEvent.click(screen.getByRole('button', { name: 'Cancel job' }));
			await waitFor(() => {
				expect(mockCancel).toHaveBeenCalledWith('job_9', null);
			});
		});

		it('calls ondismiss after cancel', async () => {
			const ondismiss = vi.fn();
			renderWidget({}, { ondismiss });
			await waitFor(() => expect(screen.getByText('Cancel')).toBeInTheDocument());
			await fireEvent.click(screen.getByText('Cancel'));
			await fireEvent.click(screen.getByRole('button', { name: 'Cancel job' }));
			await waitFor(() => {
				expect(ondismiss).toHaveBeenCalled();
			});
		});

		it('calls onrefresh after cancel', async () => {
			const onrefresh = vi.fn();
			renderWidget({}, { onrefresh });
			await waitFor(() => expect(screen.getByText('Cancel')).toBeInTheDocument());
			await fireEvent.click(screen.getByText('Cancel'));
			await fireEvent.click(screen.getByRole('button', { name: 'Cancel job' }));
			await waitFor(() => {
				expect(onrefresh).toHaveBeenCalled();
			});
		});
	});

	describe('tracks table', () => {
		it('renders v3 track rows (index / title / source)', async () => {
			mockFetchJob.mockResolvedValue(
				detail({ title: 'Kolchak', disc_type: 'bluray' }, [
					createTrack({
						id: 'trk_1',
						index: 0,
						source_ref: 'Kolchak_t00.mkv',
						title: 'Demon in Lace',
						duration_seconds: 3012,
						episode_number: 16
					})
				])
			);
			renderWidget({ disc_type: 'bluray' });
			// The tracks table lives at the bottom of the Info tab — open it first.
			await waitFor(() => expect(screen.getByRole('button', { name: 'Titles' })).toBeInTheDocument());
			await fireEvent.click(screen.getByRole('button', { name: 'Titles' }));
			await waitFor(() => {
				expect(screen.getByText('Demon in Lace')).toBeInTheDocument();
				expect(screen.getByText('Kolchak_t00.mkv')).toBeInTheDocument();
			});
		});

		it('persists an episode-number edit via updateTrack bulk-PATCH', async () => {
			mockFetchJob.mockResolvedValue(
				detail({ id: 'job_3', disc_type: 'bluray', media_type: 'tv' }, [
					createTrack({ id: 'trk_1', index: 0, source_ref: 't00.mkv', title: 'Ep' })
				])
			);
			renderWidget({ id: 'job_3', disc_type: 'bluray', media_type: 'tv' });
			// The tracks table lives at the bottom of the Info tab — open it first.
			await waitFor(() => expect(screen.getByRole('button', { name: 'Titles' })).toBeInTheDocument());
			await fireEvent.click(screen.getByRole('button', { name: 'Titles' }));
			await waitFor(() => expect(screen.getByText('Ep')).toBeInTheDocument());
			const epInput = screen.getByPlaceholderText('--');
			await fireEvent.change(epInput, { target: { value: '7' } });
			await waitFor(() => {
				expect(mockUpdateTrack).toHaveBeenCalledWith('job_3', 'trk_1', { episode_number: 7 });
			});
		});
	});

	describe('a cleared episode number', () => {
		it('shows the stored number again once the card has read the job back', async () => {
			const tv = { id: 'job_3', disc_type: 'bluray', media_type: 'tv' } as const;
			const loaded = () =>
				detail(tv, [createTrack({ id: 'trk_1', index: 0, source_ref: 't00.mkv', title: 'Ep', episode_number: 3 })]);
			mockFetchJob.mockResolvedValue(loaded());
			renderWidget(tv);
			await waitFor(() => expect(screen.getByRole('button', { name: 'Titles' })).toBeInTheDocument());
			await fireEvent.click(screen.getByRole('button', { name: 'Titles' }));
			const epInput = await screen.findByPlaceholderText('--');
			expect(epInput).toHaveValue('3');
			// The server answers a cleared field with the automatic number, the same one: hold the read-back.
			let readBack!: (d: unknown) => void;
			mockFetchJob.mockImplementationOnce(() => new Promise((r) => (readBack = r)) as never);
			await fireEvent.change(epInput, { target: { value: '' } });
			await waitFor(() =>
				expect(mockUpdateTrack).toHaveBeenCalledWith('job_3', 'trk_1', { revert_fields: ['episode_number'] })
			);
			await waitFor(() => expect(readBack).toBeTypeOf('function'));
			expect(epInput).toHaveValue('');
			readBack(loaded());
			await waitFor(() => expect(screen.getByPlaceholderText('--')).toHaveValue('3'));
		});
	});

	describe('post-rip mode', () => {
		it('post-rip job offers Apply session in the Ripped banner, not the row, and hides Start rip', async () => {
			mockFetchJob.mockResolvedValue(detail({ status: 'ripped', title: 'Test Movie', disc_type: 'bluray' }));
			renderWidget({ status: 'ripped' });
			const banner = await screen.findByRole('region', { name: 'Ripped. Choose a session to transcode with' });
			const apply = screen.getByRole('button', { name: 'Apply session' });
			expect(banner).toContainElement(apply);
			expect(apply).toHaveClass('btn-primary');
			expect(screen.queryByText('Apply session & transcode')).toBeNull();
			expect(screen.queryByText('Start rip')).not.toBeInTheDocument();
		});

		it('pre-rip job still shows Start rip (regression)', async () => {
			renderWidget({ status: 'awaiting_review' });
			await waitFor(() => expect(screen.getByText('Start rip')).toBeInTheDocument());
		});
	});

	describe('phase badge + title fallback', () => {
		it('renders a phase badge for a post-rip card', async () => {
			mockFetchJob.mockResolvedValue(detail({ status: 'ripped', title: 'MysterySuspense', disc_type: 'dvd' }));
			renderWidget({ id: 'job_z', status: 'ripped', title: 'MysterySuspense', disc_type: 'dvd' });
			await waitFor(() => {
				expect(screen.getByText('RIPPED | NEEDS SESSION')).toBeInTheDocument();
			});
		});

		it('shows RIPPED | SESSION HELD and the held note for a ripped job with a parked session (#864)', async () => {
			const parked = [
				{
					id: 'sap_a',
					session_id: 'ses_tv',
					reason: 'collisions' as const,
					collisions: [
						{
							output_path: 'TV/Kolchak/S01D01T01.mkv',
							existing_task_id: null,
							on_filesystem: true,
							reason: 'on_disk' as const,
							existing_job_id: null
						}
					]
				}
			];
			mockFetchJob.mockResolvedValue(detail({ status: 'ripped', title: 'Kolchak', parked_applications: parked }));
			renderWidget({ status: 'ripped', title: 'Kolchak', parked_applications: parked });
			await waitFor(() => expect(screen.getByText('RIPPED | SESSION HELD')).toBeInTheDocument());
			expect(screen.getByTestId('parked-note')).toBeInTheDocument();
			expect(screen.getByText('TV/Kolchak/S01D01T01.mkv')).toBeInTheDocument();
		});

		it('shows RIPPED | NEEDS TITLE when post-rip job has a pending session but no title', async () => {
			mockFetchJob.mockResolvedValue(detail({ status: 'ripped', title: null, pending_session_id: 'sess_x' }));
			renderWidget({ status: 'ripped', title: null, pending_session_id: 'sess_x' });
			await waitFor(() => expect(screen.getByText('RIPPED | NEEDS TITLE')).toBeInTheDocument());
		});

		it('unidentified disc shows a clean fallback, not "Untitled"', async () => {
			renderWidget({ id: 'job_u', status: 'awaiting_user_id', title: null, disc_type: 'unknown' as any });
			await waitFor(() => expect(screen.getByText('Cancel')).toBeInTheDocument());
			expect(screen.queryByText('Untitled')).toBeNull();
			expect(screen.getByText(/Unidentified disc/)).toBeInTheDocument();
		});
	});

	it('renders skeleton when job prop is omitted', () => {
		const { container } = renderComponent(DiscReviewWidget, { props: {} });
		expect(container.querySelector('[aria-busy="true"]')).not.toBeNull();
	});

	it('renders scanned titles when the job has no materialized tracks yet', async () => {
		const { fetchJob } = await import('$lib/api/jobs');
		vi.mocked(fetchJob).mockResolvedValueOnce(
			detail(
				{
					status: 'awaiting_user_id',
					metadata_json: {
						scan_result: {
							disc_type: 'dvd',
							titles: [
								{ index: 0, duration_seconds: 3600, source_file: 'B1_t00.mkv' },
								{ index: 1, duration_seconds: 1800, source_file: 'B1_t01.mkv' }
							]
						}
					}
				},
				[]
			)
		);
		renderWidget({ status: 'awaiting_user_id' });
		// The tracks table lives at the bottom of the Info tab — open it first.
		await waitFor(() => expect(screen.getByRole('button', { name: 'Titles' })).toBeInTheDocument());
		await fireEvent.click(screen.getByRole('button', { name: 'Titles' }));
		await waitFor(() => expect(screen.getByText('Scanned titles (2)')).toBeInTheDocument());
	});

	describe('labeled rows', () => {
		it('joins disc type, disc number and title count on the Disc row, and the season on the Show row', async () => {
			// The widget renders chips from `displayJob` = data.job (the loaded
			// detail), not the prop — so drive the metadata through fetchJob.
			mockFetchJob.mockResolvedValueOnce(
				detail({
					status: 'awaiting_review',
					disc_type: 'bluray',
					disc_number: 1,
					disc_total: 3,
					season: 2,
					media_type: 'tv',
					has_series: true,
					year: 1974,
					metadata_json: {
						identity: { provider: 'tmdb', external_ids: { imdb: 'tt0071003' }, facts: { end_year: 1975 } },
						scan_result: {
							disc_type: 'bluray',
							titles: [
								{ index: 0, duration_seconds: 0 },
								{ index: 1, duration_seconds: 0 }
							]
						}
					}
				})
			);
			renderWidget({ status: 'awaiting_review' });
			await waitFor(() => expect(screen.getByText('Blu-ray, Disc 1/3, 2 titles')).toBeInTheDocument());
			const show = screen.getByTestId('match-row');
			expect(show).toHaveTextContent('Show');
			expect(within(show).getByText('tt0071003')).toHaveAttribute('href', 'https://www.imdb.com/title/tt0071003/');
			expect(show).toHaveTextContent(', TV Series, 1974-1975');
			expect(show).not.toHaveTextContent('Season 2');
			// The season has its own row.
			expect(screen.getByTestId('season-row')).toHaveTextContent('Season 2');
			// The TYPE toggle is used rather than a "Series" chip.
			expect(screen.queryByText('Series')).not.toBeInTheDocument();
		});

		it('labels the source row by what the disc came from, with the full value as a tooltip', async () => {
			mockFetchJob.mockResolvedValueOnce(detail({ status: 'awaiting_review' }));
			renderWidget({ status: 'awaiting_review' });
			const drive = await screen.findByText('Drive');
			expect(drive.tagName).toBe('DT');
			const value = drive.nextElementSibling?.querySelector('span');
			expect(value?.getAttribute('title')).toBe(value?.textContent);
		});

		it("a missed identify's disc-label title is not a match", async () => {
			const over = { status: 'identified', title: 'MOVIE_DISC_1', metadata_json: { flags: { unidentified: true } } };
			mockFetchJob.mockResolvedValueOnce(detail(over as never));
			renderWidget(over as never);
			const row = await screen.findByTestId('match-row');
			await waitFor(() => expect(row).toHaveTextContent('No match, pick a title with Search'));
			expect(row).not.toHaveTextContent('Set by hand');
		});

		it('a resolved title with no provider reads as set by hand', async () => {
			mockFetchJob.mockResolvedValueOnce(detail({ status: 'identified', title: 'Heat', metadata_json: {} }));
			renderWidget({ status: 'identified', title: 'Heat' });
			await waitFor(() => expect(screen.getByTestId('match-row')).toHaveTextContent('Set by hand'));
		});

		it("names the job's media type, ignoring the provider's raw video type", async () => {
			const over = {
				status: 'identified',
				title: 'Kolchak',
				year: 1974,
				media_type: 'movie',
				metadata_json: { identity: { provider: 'arm_server' }, provider_raw: { arm_server: { video_type: 'series' } } }
			};
			mockFetchJob.mockResolvedValueOnce(detail(over as never));
			renderWidget(over as never);
			await waitFor(() =>
				expect(screen.getByTestId('match-row')).toHaveTextContent('Matched on ARM community database, Movie, 1974')
			);
		});

		it('a titled CD that missed still says why', async () => {
			const over = {
				status: 'awaiting_user_id',
				title: 'CD-Text Album',
				disc_type: 'cd',
				metadata_json: {
					flags: {},
					identify_report: report({
						queries: ['CD-Text Album'],
						attempts: [{ provider: 'musicbrainz', capability: 'search', status: 'miss', count: 0, ms: 50 }]
					})
				}
			};
			mockFetchJob.mockResolvedValueOnce(detail(over as never));
			renderWidget(over as never);
			expect(await screen.findByTestId('identify-miss-reason')).toHaveTextContent(
				'No source found a close match for "CD-Text Album".'
			);
		});

		it('renders no metadata chips for a bare disc', async () => {
			mockFetchJob.mockResolvedValueOnce(detail({ status: 'awaiting_review', disc_type: 'bluray', metadata_json: {} }));
			renderWidget({ status: 'awaiting_review' });
			await waitFor(() => expect(screen.getByText('Start rip')).toBeInTheDocument());
			expect(screen.queryByText(/titles$/)).not.toBeInTheDocument();
			expect(screen.queryByText(/Disc \d/)).not.toBeInTheDocument();
			expect(screen.queryByText('Session')).not.toBeInTheDocument();
		});
	});

	describe('applied-session row', () => {
		it('shows the resolved session name', async () => {
			const { fetchSessions } = await import('$lib/api/sessions');
			vi.mocked(fetchSessions).mockResolvedValueOnce([
				{ id: 'sess_42', name: '4K Remux', media_type: 'movie' } as never
			]);
			mockFetchJob.mockResolvedValueOnce(detail({ status: 'awaiting_review', pending_session_id: 'sess_42' }));
			renderWidget({ status: 'awaiting_review' });
			await waitFor(() => expect(screen.getByText('4K Remux')).toBeInTheDocument());
		});

		it('falls back to a short id when the session is not in the list', async () => {
			const { fetchSessions } = await import('$lib/api/sessions');
			vi.mocked(fetchSessions).mockResolvedValueOnce([]);
			mockFetchJob.mockResolvedValueOnce(
				detail({ status: 'awaiting_review', pending_session_id: 'sess_0123456789ABCDEF' })
			);
			renderWidget({ status: 'awaiting_review' });
			await waitFor(() => expect(screen.getByText(/^sess_0123456789\.\.\.$/)).toBeInTheDocument());
		});

		it('shows a parked session on a held disc', async () => {
			const { fetchSessions } = await import('$lib/api/sessions');
			vi.mocked(fetchSessions).mockResolvedValueOnce([
				{ id: 'ses_a', name: 'Plex 1080p', media_type: 'movie' } as never
			]);
			mockFetchJob.mockResolvedValueOnce(
				detail({ status: 'awaiting_review', parked_applications: [{ id: 'sap_a', session_id: 'ses_a' }] })
			);
			renderWidget({ status: 'awaiting_review', parked_applications: [{ id: 'sap_a', session_id: 'ses_a' }] });
			await waitFor(() => expect(screen.getByText('Plex 1080p, applies when the rip finishes')).toBeInTheDocument());
		});

		it('falls back to the pending session when nothing is parked', async () => {
			const { fetchSessions } = await import('$lib/api/sessions');
			vi.mocked(fetchSessions).mockResolvedValueOnce([
				{ id: 'ses_a', name: 'Plex 1080p', media_type: 'movie' } as never
			]);
			mockFetchJob.mockResolvedValueOnce(
				detail({ status: 'identified', parked_applications: [], pending_session_id: 'ses_a' })
			);
			renderWidget({ status: 'identified' });
			await waitFor(() => expect(screen.getByText('Plex 1080p')).toBeInTheDocument());
		});

		it('shows no session chip when none is pinned', async () => {
			mockFetchJob.mockResolvedValueOnce(detail({ status: 'awaiting_review', metadata_json: {} }));
			renderWidget({ status: 'awaiting_review' });
			await waitFor(() => expect(screen.getByText('Start rip')).toBeInTheDocument());
			expect(screen.queryByText(/^Session: /)).not.toBeInTheDocument();
		});
	});

	describe('episode lead-in', () => {
		async function renderTv(over: Record<string, unknown>) {
			mockFetchJob.mockResolvedValueOnce(detail({ status: 'awaiting_review', media_type: 'tv', ...over } as never));
			renderWidget({ status: 'awaiting_review', media_type: 'tv', ...over } as never);
		}

		it('waits for the show when none is known, and the Show row asks for one', async () => {
			await renderTv({ has_series: false });
			const line = await screen.findByTestId('episode-status');
			expect(line).toHaveTextContent('Waiting for show');
			expect(line.querySelector('button')).toBeNull();
			expect(screen.getByTestId('match-row')).toHaveTextContent('Needs show, pick a show with Search');
		});

		it('names the matching source as a link that opens the episodes panel', async () => {
			await renderTv({
				has_series: true,
				metadata_json: {
					flags: {},
					identity_claims: { sources: { 'placement:episode_runtime:tvmaze': { status: 'ok' } } }
				}
			});
			const line = await screen.findByTestId('episode-status');
			expect(line).toHaveAttribute('data-state', 'matched');
			await fireEvent.click(within(line).getByRole('button', { name: 'Episodes matched from TVmaze' }));
			expect(await screen.findByTestId('episode-panel')).toBeInTheDocument();
		});

		it('counts the unplaced titles when matching needs attention, with a Review action', async () => {
			mockFetchJob.mockResolvedValueOnce(
				detail(
					{
						status: 'awaiting_review',
						media_type: 'tv',
						has_series: true,
						metadata_json: {
							flags: {},
							identity_claims: { sources: { 'placement:episode_runtime:tmdb': { status: 'miss' } } }
						}
					} as never,
					[
						createTrack({ kind: 'video_title', episode_number: 1, role: 'episode' }),
						createTrack({ kind: 'video_title', episode_number: null, role: null }),
						createTrack({ kind: 'video_title', episode_number: null, role: null })
					]
				)
			);
			renderWidget({ status: 'awaiting_review', media_type: 'tv', has_series: true } as never);
			const line = await screen.findByTestId('episode-status');
			await waitFor(() => expect(line).toHaveTextContent('Episodes need attention, 2 of 3 titles unmatched, Review'));
			await fireEvent.click(within(line).getByRole('button', { name: 'Review' }));
			expect(await screen.findByTestId('episode-panel')).toBeInTheDocument();
		});

		it('is absent for a movie', async () => {
			await renderTv({ media_type: 'movie', has_series: false });
			expect(await screen.findByText('Test Movie')).toBeInTheDocument();
			expect(screen.queryByTestId('episode-status')).toBeNull();
		});

		it('is absent for a post-rip job', async () => {
			await renderTv({ status: 'ripped', has_series: true });
			expect(await screen.findByText('Test Movie')).toBeInTheDocument();
			expect(screen.queryByTestId('episode-status')).toBeNull();
		});
	});

	it('its error notice keeps the Alert first-line icon alignment', () => {
		const css = readFileSync(resolve(__dirname, '../DiscReviewWidget.svelte'), 'utf8').split('<style>')[1];
		const at = css.indexOf(':global(.disc-review-widget-error) {');
		expect(at).toBeGreaterThan(-1);
		expect(css.slice(at).split('}')[0]).not.toMatch(/align-items/);
	});
});
