// Open arms the coverage tool reports that are Svelte's, not the page's: the
// page title's `{detail?.job.title || 'Job Detail'}` compiles to
// `(...) ?? ''`, and an `||` with a string fallback is never nullish.
import { get } from 'svelte/store';
import { describe, it, expect, vi, afterEach } from 'vitest';
import { heldReport } from '$lib/__fixtures__/identify-report';
import { posterSrc } from '$lib/match/poster';
import { renderComponent, screen, cleanup, waitFor, fireEvent, within } from '$lib/testing/render';
import Page from '../+page.svelte';
import { createDecision, createJob, actionsFor, createJobDetail, createTrack, plan } from '$lib/__fixtures__/job';
import type { IdentityView, JobView, TrackView } from '$lib/types/api.gen';

// --- Mocks ---

const mockGoto = vi.fn();
vi.mock('$app/navigation', () => ({ goto: (...args: unknown[]) => mockGoto(...args) }));

vi.mock('$app/stores', async () => {
	const { writable } = await import('svelte/store');
	const _page = writable({ params: { id: 'job_42' } });
	return {
		page: { subscribe: _page.subscribe },
		// Test-only helper: simulate client-side navigation to another job.
		__setPageId: (id: string) => _page.set({ params: { id } })
	};
});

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
	fetchJob: vi.fn(() =>
		Promise.resolve({
			job: createJob({
				id: 'job_42',
				title: 'Test Movie',
				year: 2024,
				status: 'ripped',
				disc_type: 'bluray'
			}),
			tracks: [createTrack({ id: 'trk_1', source_ref: 'title_01.mkv', status: 'done' })],
			fingerprints: [],
			titles_read: { state: 'ready' as const },
			decision: createDecision()
		})
	),
	updateTrack: vi.fn(() => Promise.resolve()),
	fetchNamingPreview: vi.fn(() =>
		Promise.resolve({ routed: true, job_output_dir: '', job_output_name: '', items: [] })
	),
	resolveJob: vi.fn(() => Promise.resolve({ job: createJob({ id: 'job_42' }), fan_out: [] })),
	acceptIdentitySuggestion: vi.fn(() => Promise.resolve({ job: createJob({ id: 'job_42' }), fan_out: [] })),
	applySession: vi.fn(() => Promise.resolve({ session_application: {}, tasks: [], collisions: [], idempotent: false })),
	searchMusicMetadata: vi.fn(() => Promise.resolve({ candidates: [] })),
	fetchMusicDetail: vi.fn(() => Promise.resolve({})),
	setJobMediaType: vi.fn(() => Promise.resolve(createJob({ id: 'job_42' }))),
	patchJob: vi.fn(() => Promise.resolve(createJob({ id: 'job_42' }))),
	startWaitingJob: vi.fn(() => Promise.resolve()),
	pauseWaitingJob: vi.fn(() => Promise.resolve()),
	abandonJob: vi.fn(() => Promise.resolve()),
	ripWholeDisc: vi.fn(() => Promise.resolve(createJob({ id: 'job_42' }))),
	cancelTrackRip: vi.fn(() => Promise.resolve()),
	retryTitlesRead: vi.fn(() => Promise.resolve(createJob({ id: 'job_42' })))
}));

// The Match Episodes panel reads the job's identity on mount.
vi.mock('$lib/api/identity', () => ({
	fetchIdentity: vi.fn(() => new Promise(() => {})),
	matchIdentity: vi.fn(() => new Promise(() => {})),
	unpinIdentity: vi.fn(() => new Promise(() => {})),
	fetchEpisodes: vi.fn(() => new Promise(() => {}))
}));

vi.mock('$lib/api/sessions', () => ({
	fetchSessions: vi.fn(() => Promise.resolve([]))
}));

// ApplySessionDialog fetches the preset lists to enrich its recipe preview.
vi.mock('$lib/api/rip-presets', () => ({
	fetchRipPresets: vi.fn(() => Promise.resolve([]))
}));

vi.mock('$lib/api/transcode-presets', () => ({
	fetchTranscodePresets: vi.fn(() => Promise.resolve([]))
}));

vi.mock('$lib/api/logs', () => ({
	fetchStructuredLogContent: vi.fn(() => Promise.resolve({ entries: [] })),
	fetchStructuredTranscoderLogContent: vi.fn(() => Promise.resolve({ entries: [] })),
	fetchTranscoderLogForArmJob: vi.fn(() => Promise.resolve({ found: false })),
	fetchLogContent: vi.fn(() => Promise.resolve({ content: '' })),
	fetchJobLog: vi.fn(() => Promise.resolve([])),
	jobLogDownloadUrl: (id: string) => `/api/logs/${id}.zip`
}));

// The job log panel opens its own WS subscription for an active job (this
// suite's fixture job is 'ripped', a terminal status, so it never subscribes
// in practice) - stub the client so no real WebSocket gets created in jsdom.
vi.mock('$lib/api/ws', () => ({
	wsClient: { subscribe: vi.fn(() => vi.fn()), start: vi.fn(), stop: vi.fn() }
}));

// Capture the page's ripper-event listener so a test can fire an event for this job.
type RipperListener = (jobIds: Set<string>, eventTypes: Map<string, Set<string>>) => void;
const ripperListeners: RipperListener[] = [];
function fireRipperEvent(jobId: string, eventType: string) {
	ripperListeners.forEach((fn) => fn(new Set([jobId]), new Map([[jobId, new Set([eventType])]])));
}
vi.mock('$lib/stores/ripper-events.svelte', () => ({
	startRipperEvents: vi.fn(),
	onRipperEvent: (fn: RipperListener) => {
		ripperListeners.push(fn);
		return () => ripperListeners.splice(ripperListeners.indexOf(fn), 1);
	}
}));

vi.mock('$lib/api/settings', () => ({
	fetchSettings: vi.fn(() => Promise.resolve({ transcoder_config: { config: {} } }))
}));

import {
	abandonJob,
	ripWholeDisc,
	fetchJob,
	updateTrack,
	fetchNamingPreview,
	setJobMediaType,
	acceptIdentitySuggestion,
	applySession,
	resolveJob,
	patchJob,
	startWaitingJob,
	pauseWaitingJob,
	cancelTrackRip,
	retryTitlesRead
} from '$lib/api/jobs';
import * as authStore from '$lib/stores/auth';
import { dashboard } from '$lib/stores/dashboard';
import { bladeRunnerTracks } from '$lib/__fixtures__/version-sets';
import { fetchJobLog } from '$lib/api/logs';
import { wsClient } from '$lib/api/ws';
import { fetchIdentity } from '$lib/api/identity';
import { ApiError } from '$lib/api/client';
const mockFetchJob = vi.mocked(fetchJob);
const mockUpdateTrack = vi.mocked(updateTrack);
const mockFetchNamingPreview = vi.mocked(fetchNamingPreview);

describe('Job detail page (v3)', () => {
	afterEach(() => {
		cleanup();
		vi.clearAllMocks();
	});

	it('renders the job title from the JobDetailView job', async () => {
		renderComponent(Page);
		await waitFor(() => {
			expect(screen.getByRole('heading', { name: 'Test Movie' })).toBeInTheDocument();
		});
	});

	it('polls the naming preview only every sixth poll once it answers that no session is routed', async () => {
		const jobImpl = mockFetchJob.getMockImplementation();
		const previewImpl = mockFetchNamingPreview.getMockImplementation();
		vi.useFakeTimers({ shouldAdvanceTime: true });
		try {
			mockFetchJob.mockResolvedValue({ ...createJobDetail(), job: createJob({ id: 'job_42', status: 'ripping' }) });
			mockFetchNamingPreview.mockResolvedValue({ routed: false, job_output_dir: '', job_output_name: '', items: [] });
			renderComponent(Page);
			await waitFor(() => expect(mockFetchNamingPreview).toHaveBeenCalledTimes(1));
			await vi.advanceTimersByTimeAsync(11_000);
			await waitFor(() => expect(mockFetchJob.mock.calls.length).toBeGreaterThanOrEqual(3));
			expect(mockFetchNamingPreview).toHaveBeenCalledTimes(1);
			// ...but asks again every sixth poll, so a route added elsewhere shows up.
			await vi.advanceTimersByTimeAsync(20_000);
			await waitFor(() => expect(mockFetchNamingPreview).toHaveBeenCalledTimes(2));
		} finally {
			vi.useRealTimers();
			mockFetchJob.mockImplementation(jobImpl!);
			mockFetchNamingPreview.mockImplementation(previewImpl!);
		}
	});

	it('renders the breadcrumb', async () => {
		renderComponent(Page);
		await waitFor(() => {
			expect(screen.getByText('Dashboard')).toBeInTheDocument();
		});
	});

	it('renders the year from the job', async () => {
		renderComponent(Page);
		await waitFor(() => {
			const year = Array.from(document.querySelectorAll('.fact-columns-row > dt')).find(
				(dt) => dt.textContent === 'Year'
			);
			expect(year?.nextElementSibling).toHaveTextContent('2024');
		});
	});

	it('renders tracks from JobDetailView.tracks', async () => {
		renderComponent(Page);
		await waitFor(() => {
			expect(screen.getByText(/^1 title on the disc/)).toBeInTheDocument();
		});
		// The table has Category + Filename columns; assert on the Category header.
		expect(screen.getAllByRole('columnheader', { name: 'Category' }).length).toBeGreaterThan(0);
	});

	it('the tab panel is the shared tab-panel container', async () => {
		renderComponent(Page);
		await screen.findByRole('tablist');
		expect(screen.getByRole('tabpanel')).toHaveClass('tab-panel');
	});

	it('the tab strip and its panel sit in one tab-frame card, as in the design', async () => {
		renderComponent(Page);
		const strip = await screen.findByRole('tablist');
		const frame = strip.parentElement!;
		expect(frame).toHaveClass('tab-frame');
		expect(screen.getByRole('tabpanel').parentElement).toBe(frame);
	});

	it('renders the JobLogPanel with a link to the full job log on the Log tab', async () => {
		renderComponent(Page);
		await fireEvent.click(await screen.findByRole('tab', { name: 'Log' }));
		const panel = screen.getByRole('tabpanel', { name: 'Log' });
		expect(screen.getByRole('tablist').nextElementSibling).toBe(panel);
		await waitFor(() => {
			expect(screen.getByTestId('job-log-open')).toHaveAttribute('href', '/logs/job_42');
		});
	});

	describe('the live log across tab switches', () => {
		const logSubscriptions = () =>
			vi.mocked(wsClient.subscribe).mock.calls.filter(([topic]) => topic === 'logs.job_42');

		// A live job, so the Log panel subscribes to the stream.
		const ripping = () => ({ ...createJobDetail(), job: createJob({ id: 'job_42', status: 'ripping' }) });
		const fetchJobImpl = mockFetchJob.getMockImplementation()!;
		afterEach(() => {
			mockFetchJob.mockImplementation(fetchJobImpl);
			vi.mocked(wsClient.subscribe).mockImplementation(() => vi.fn());
		});

		async function visit(name: string) {
			await fireEvent.click(await screen.findByRole('tab', { name }));
		}

		it('opens the stream and fetches the log once over Disc, Log, Disc, Log', async () => {
			mockFetchJob.mockResolvedValue(ripping());
			renderComponent(Page);
			await visit('Disc');
			await visit('Log');
			await waitFor(() => expect(logSubscriptions()).toHaveLength(1));
			await visit('Disc');
			await visit('Log');
			expect(logSubscriptions()).toHaveLength(1);
			expect(fetchJobLog).toHaveBeenCalledTimes(1);
		});

		it('keeps a visited log out of the accessibility tree while another tab shows', async () => {
			renderComponent(Page);
			await visit('Log');
			const log = await screen.findByTestId('job-log-open');
			await visit('Disc');
			expect(screen.getByRole('tabpanel', { name: 'Disc' })).toContainElement(log);
			expect(screen.queryByTestId('job-log-open')).toBe(log);
			expect(log.closest('[hidden]')).not.toBeNull();
			expect(screen.queryByRole('link', { name: 'Open full log' })).toBeNull();
		});

		it('does not fetch the log before the Log tab is visited', async () => {
			renderComponent(Page);
			await screen.findByRole('heading', { name: 'Test Movie' });
			expect(fetchJobLog).not.toHaveBeenCalled();
		});

		it("swaps to the next job's log when client-side navigation changes the job id", async () => {
			mockFetchJob.mockImplementation((id: string) =>
				Promise.resolve({ ...createJobDetail(), job: createJob({ id, status: 'ripping' }) })
			);
			const stores = (await import('$app/stores')) as unknown as { __setPageId: (id: string) => void };
			renderComponent(Page);
			await visit('Log');
			await waitFor(() => expect(fetchJobLog).toHaveBeenCalledWith('job_42', 200));
			try {
				stores.__setPageId('job_43');
				await waitFor(() => expect(fetchJobLog).toHaveBeenCalledWith('job_43', 200));
				expect(wsClient.subscribe).toHaveBeenCalledWith('logs.job_43', expect.any(Function));
			} finally {
				stores.__setPageId('job_42');
			}
		});

		it('scrolls a following log to the latest line when the Log tab shows again', async () => {
			renderComponent(Page);
			await visit('Log');
			const view = await screen.findByTestId('job-log-view');
			// jsdom has no layout: give the view a height, and drop the offset like a browser does once it is hidden.
			Object.defineProperty(view, 'scrollHeight', { value: 1000, configurable: true });
			Object.defineProperty(view, 'scrollTop', { value: 0, configurable: true, writable: true });
			await visit('Disc');
			view.scrollTop = 0;
			await visit('Log');
			expect(screen.getByTestId('job-log-view')).toBe(view);
			expect(view.scrollTop).toBe(1000);
		});

		it("does not fetch the next job's log until its Log tab shows", async () => {
			mockFetchJob.mockImplementation((id: string) =>
				Promise.resolve({ ...createJobDetail(), job: createJob({ id, status: 'ripping' }) })
			);
			const stores = (await import('$app/stores')) as unknown as { __setPageId: (id: string) => void };
			renderComponent(Page);
			await visit('Log');
			await waitFor(() => expect(fetchJobLog).toHaveBeenCalledWith('job_42', 200));
			await visit('Disc');
			try {
				stores.__setPageId('job_43');
				await waitFor(() => expect(mockFetchJob).toHaveBeenCalledWith('job_43'));
				await screen.findByRole('tab', { name: 'Log' });
				expect(fetchJobLog).not.toHaveBeenCalledWith('job_43', 200);
				expect(wsClient.subscribe).not.toHaveBeenCalledWith('logs.job_43', expect.any(Function));
				await visit('Log');
				await waitFor(() => expect(fetchJobLog).toHaveBeenCalledWith('job_43', 200));
			} finally {
				stores.__setPageId('job_42');
			}
		});

		it('closes the stream when the page unmounts', async () => {
			const unsubscribe = vi.fn();
			vi.mocked(wsClient.subscribe).mockReturnValue(unsubscribe);
			mockFetchJob.mockResolvedValue(ripping());
			renderComponent(Page);
			await visit('Log');
			await waitFor(() => expect(logSubscriptions()).toHaveLength(1));
			await visit('Disc');
			expect(unsubscribe).not.toHaveBeenCalled();
			cleanup();
			expect(unsubscribe).toHaveBeenCalled();
		});
	});

	it('reloads when client-side navigation changes the job id', async () => {
		renderComponent(Page);
		await waitFor(() => expect(mockFetchJob).toHaveBeenCalledWith('job_42'));
		const stores = (await import('$app/stores')) as unknown as { __setPageId: (id: string) => void };
		stores.__setPageId('job_43');
		await waitFor(() => expect(mockFetchJob).toHaveBeenCalledWith('job_43'));
		// The mocked store is module-wide: put the id back for the tests that follow.
		stores.__setPageId('job_42');
	});

	it('redirects to home on 404', async () => {
		mockFetchJob.mockRejectedValueOnce(new ApiError(404, 'unknown job_id: job_42', null));
		renderComponent(Page);
		await waitFor(() => {
			expect(mockGoto).toHaveBeenCalledWith('/');
		});
	});

	// A disc still waiting for an identity: it is identified in place, not in a dialog.
	const awaitingIdentity = () => ({
		...createJobDetail({ tracks: [] }),
		job: createJob({ id: 'job_42', status: 'awaiting_user_id', title: null })
	});

	it('has no Identify button on a disc waiting for an identity: its title and year are fields', async () => {
		mockFetchJob.mockResolvedValueOnce(awaitingIdentity());
		renderComponent(Page);
		expect(await screen.findByRole('button', { name: 'Edit Title' })).toBeInTheDocument();
		expect(screen.getByRole('button', { name: 'Edit Year' })).toBeInTheDocument();
		expect(screen.queryByTestId('identify-open')).not.toBeInTheDocument();
		expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
	});

	it('offers Apply session in the Ripped banner, not the heading, and opens the ApplySessionDialog', async () => {
		renderComponent(Page);
		const btn = await screen.findByRole('button', { name: 'Apply session' });
		expect(screen.getByRole('region', { name: 'Ripped. Choose a session to transcode with' })).toContainElement(btn);
		expect(screen.queryByTestId('apply-open')).toBeNull();
		await fireEvent.click(btn);
		await waitFor(() => {
			expect(screen.getByTestId('apply-session-select')).toBeInTheDocument();
		});
	});

	it('shows the held note for a parked session whose output collides, and overwrites from it (#864)', async () => {
		const collision = {
			output_path: 'TV/Kolchak/S01D01T01.mkv',
			existing_task_id: null,
			on_filesystem: true,
			reason: 'on_disk' as const,
			existing_job_id: null
		};
		const held = createJob({
			id: 'job_42',
			title: 'Kolchak',
			status: 'ripped',
			parked_applications: [{ id: 'sap_1', session_id: 'ses_tv', reason: 'collisions', collisions: [collision] }]
		});
		mockFetchJob.mockResolvedValue({ job: held, tracks: [], fingerprints: [] } as never);
		renderComponent(Page);
		expect(await screen.findByTestId('parked-note')).toHaveTextContent('is held: its output already exists');
		expect(screen.getByText('TV/Kolchak/S01D01T01.mkv')).toBeInTheDocument();
		await fireEvent.click(screen.getByTestId('parked-note-overwrite'));
		await waitFor(() => expect(applySession).toHaveBeenCalledWith('job_42', { session_id: 'ses_tv', overwrite: true }));
		await waitFor(() => expect(screen.getByTestId('action-note')).toBeInTheDocument());
		mockFetchJob.mockReset();
	});

	it('opens the music search from the Title tab on a cd job', async () => {
		mockFetchJob.mockResolvedValueOnce({
			job: createJob({ id: 'job_cd', disc_type: 'cd', status: 'ripped', title: 'Abbey Road' }),
			tracks: [],
			fingerprints: [],
			titles_read: { state: 'ready' as const },
			decision: createDecision()
		});
		renderComponent(Page);
		await fireEvent.click(await screen.findByRole('tab', { name: 'Title' }));
		expect(screen.getByPlaceholderText('Album or title...')).toBeInTheDocument();
	});

	it('says a CD with no tracks and no song list has no tracks yet on the Disc tab', async () => {
		mockFetchJob.mockResolvedValueOnce({
			job: createJob({ id: 'job_cd', disc_type: 'cd', status: 'ripped', title: 'Abbey Road', metadata_json: {} }),
			tracks: [],
			fingerprints: [],
			titles_read: { state: 'ready' as const },
			decision: createDecision()
		});
		renderComponent(Page);
		await fireEvent.click(await screen.findByRole('tab', { name: 'Disc' }));
		expect(screen.getByText('No tracks yet.')).toBeInTheDocument();
	});

	it('opens the title search, not the music search, from the Title tab on a video job', async () => {
		renderComponent(Page);
		await fireEvent.click(await screen.findByRole('tab', { name: 'Title' }));
		expect(screen.getByRole('combobox', { name: 'Search with' })).toBeInTheDocument();
		expect(screen.queryByPlaceholderText('Album or title...')).not.toBeInTheDocument();
	});

	it("shows a video job's scanned titles on the Disc tab before it has tracks", async () => {
		mockFetchJob.mockResolvedValue({
			job: createJob({
				id: 'job_42',
				status: 'awaiting_review',
				metadata_json: { scan_result: { titles: [{ index: 0, duration_seconds: 5400 }] } } as JobView['metadata_json']
			}),
			tracks: [],
			fingerprints: [],
			titles_read: { state: 'ready' as const },
			decision: createDecision()
		});
		renderComponent(Page);
		expect(await screen.findByText('Scanned titles (1)')).toBeInTheDocument();
	});

	it('notes on the Disc tab that MakeMKV is still reading its titles', async () => {
		mockFetchJob.mockResolvedValue({
			job: createJob({ id: 'job_42', status: 'awaiting_review' }),
			tracks: [createTrack({ id: 'trk_1', status: 'queued' })],
			fingerprints: [],
			titles_read: { state: 'pending' as const },
			decision: createDecision()
		});
		renderComponent(Page);
		expect(await screen.findByTestId('titles-pending')).toBeInTheDocument();
	});

	it('excludes a track via the Rip checkbox', async () => {
		renderComponent(Page);
		await waitFor(() => {
			expect(screen.getByText(/^1 title on the disc/)).toBeInTheDocument();
		});
		// The single track row's Rip checkbox, checked for a non-excluded track.
		const checkbox = document.querySelector<HTMLInputElement>('td[data-label="Rip"] input[type="checkbox"]')!;
		expect(checkbox.checked).toBe(true);
		await fireEvent.click(checkbox);
		await waitFor(() => {
			expect(mockUpdateTrack).toHaveBeenCalledWith('job_42', 'trk_1', { excluded: true });
		});
	});

	it('renders filename and fingerprints; hides the fallback Tracklist when track rows exist', async () => {
		mockFetchJob.mockResolvedValue({
			job: createJob({
				id: 'job_42',
				title: 'Test Album',
				disc_type: 'cd',
				status: 'ripped',
				metadata_json: { music: { tracks: [{ title: 'Opening', length_ms: 95000 }] } }
			}),
			tracks: [createTrack({ id: 'trk_1', kind: 'audio_track', status: 'done' })],
			fingerprints: [
				{ algo: 'crc64', value: 'ABCDEF0123456789' },
				{ algo: 'matrix256', value: 'c0ffee' + 'ab'.repeat(29) }
			],
			titles_read: { state: 'ready' as const },
			decision: createDecision()
		});
		mockFetchNamingPreview.mockResolvedValue({
			routed: true,
			job_output_dir: 'Album',
			job_output_name: 'Album',
			items: [
				{
					track_id: 'trk_1',
					track_number: 1,
					output_path: 'Album/01 Opening.flac',
					output_dir: 'Album',
					output_name: '01 Opening.flac'
				}
			]
		});

		renderComponent(Page);

		// Filename cell renders the naming-preview output_name.
		expect(await screen.findByText('01 Opening.flac')).toBeInTheDocument();

		// The metadata_json Tracklist is a FALLBACK: with real track rows present
		// it must NOT render (the Tracks table is authoritative), matching neu.
		expect(screen.queryByText('Tracklist')).not.toBeInTheDocument();

		// Disc fingerprints render their populated rows on the Metadata tab.
		await fireEvent.click(screen.getByRole('tab', { name: 'Metadata' }));
		expect(screen.getByText('Disc fingerprints')).toBeInTheDocument();
		expect(screen.getByText('ABCDEF0123456789')).toBeInTheDocument();
		// matrix256 rides the same generic algo/value table as every other algo.
		expect(screen.getByText('matrix256')).toBeInTheDocument();
		expect(screen.getByText('c0ffee' + 'ab'.repeat(29))).toBeInTheDocument();
	});

	it('renders the fallback Tracklist when there are no track rows', async () => {
		mockFetchJob.mockResolvedValue({
			job: createJob({
				id: 'job_42',
				title: 'Test Album',
				disc_type: 'cd',
				status: 'ripped',
				metadata_json: { music: { tracks: [{ title: 'Opening', length_ms: 95000 }] } }
			}),
			tracks: [],
			fingerprints: [],
			titles_read: { state: 'ready' as const },
			decision: createDecision()
		});

		renderComponent(Page);

		// With no Track rows, the MusicBrainz tracklist is shown as a fallback.
		await waitFor(() => {
			expect(screen.getByText('Tracklist')).toBeInTheDocument();
		});
		expect(screen.getByText('Opening')).toBeInTheDocument();
	});

	it('renders the Raw metadata open as a JSON tree on the Metadata tab', async () => {
		mockFetchJob.mockResolvedValue({
			job: createJob({
				id: 'job_42',
				title: 'Test Movie',
				status: 'ripped',
				metadata_json: {
					imdb_id: 'tt9999999',
					scan_result: { disc_type: 'bluray', titles: [{ index: 0, duration_seconds: 0 }] }
				}
			}),
			tracks: [],
			fingerprints: [],
			titles_read: { state: 'ready' as const },
			decision: createDecision()
		});
		renderComponent(Page);

		await fireEvent.click(await screen.findByRole('tab', { name: 'Metadata' }));
		expect(screen.getByRole('button', { name: 'Raw metadata' })).toHaveAttribute('aria-expanded', 'true');
		await waitFor(() => {
			// Top-level keys render as tree node names.
			expect(screen.getByText('imdb_id')).toBeInTheDocument();
			expect(screen.getByText('scan_result')).toBeInTheDocument();
			// scan_result is open one level (depth 1) → its child "titles" disclosure shows.
			expect(screen.getByText('titles')).toBeInTheDocument();
		});
	});

	it('omits the Raw metadata section when metadata_json is empty', async () => {
		mockFetchJob.mockResolvedValue({
			job: createJob({ id: 'job_42', title: 'Bare', status: 'ripped', metadata_json: {} }),
			tracks: [],
			fingerprints: [],
			titles_read: { state: 'ready' as const },
			decision: createDecision()
		});
		renderComponent(Page);
		await fireEvent.click(await screen.findByRole('tab', { name: 'Metadata' }));
		expect(screen.queryByRole('button', { name: 'Raw metadata' })).not.toBeInTheDocument();
		expect(screen.getByText('No metadata yet')).toBeInTheDocument();
	});

	it('renders a track poster thumbnail and IMDb link when present', async () => {
		mockFetchJob.mockResolvedValue({
			job: createJob({ id: 'job_42', title: 'Test Movie', status: 'ripped' }),
			tracks: [
				createTrack({
					id: 'trk_1',
					status: 'done',
					title: 'Feature',
					imdb_id: 'tt5555555',
					poster_url: 'https://example.test/p.jpg'
				})
			],
			fingerprints: [],
			titles_read: { state: 'ready' as const },
			decision: createDecision()
		});
		renderComponent(Page);
		await waitFor(() => expect(screen.getByText(/^1 title on the disc/)).toBeInTheDocument());
		const imdb = screen.getByRole('link', { name: 'IMDb' });
		expect(imdb.getAttribute('href')).toBe('https://www.imdb.com/title/tt5555555/');
		expect(
			document.querySelector('img[src="/api/images/proxy?url=https%3A%2F%2Fexample.test%2Fp.jpg"]')
		).not.toBeNull();
	});

	it('shows the encoder frame rate beside an in-progress transcode', async () => {
		mockFetchJob.mockResolvedValue({
			job: createJob({ id: 'job_42', title: 'Test Movie', status: 'ripped' }),
			tracks: [
				createTrack({
					id: 'trk_1',
					status: 'done',
					transcode_status: 'in_progress',
					transcode_fps: 45.67,
					transcode_avg_fps: 23.46
				}),
				createTrack({ id: 'trk_2', status: 'done', transcode_status: 'done', transcode_fps: 45.67 })
			],
			fingerprints: [],
			titles_read: { state: 'ready' as const },
			decision: createDecision()
		});
		renderComponent(Page);
		await waitFor(() => expect(screen.getByText(/^2 titles on the disc/)).toBeInTheDocument());
		// Only the running task shows a rate; the finished one keeps the badge alone.
		expect(screen.getByTitle('Encoder frame rate')).toHaveTextContent('45.7 fps (avg 23.5)');
	});

	it('renders an Episode column on a TV disc', async () => {
		mockFetchJob.mockResolvedValue({
			job: createJob({ id: 'job_42', title: 'Show', status: 'ripped', media_type: 'tv' }),
			tracks: [
				createTrack({
					id: 'trk_1',
					status: 'done',
					role: 'episode',
					episode_number: 3,
					episode_name: 'The One With The Test'
				})
			],
			fingerprints: [],
			titles_read: { state: 'ready' as const },
			decision: createDecision()
		});
		mockFetchNamingPreview.mockResolvedValue({ routed: true, job_output_dir: '', job_output_name: '', items: [] });
		renderComponent(Page);
		await waitFor(() => expect(screen.getByText('Tracks (1)')).toBeInTheDocument());
		expect(screen.getByRole('columnheader', { name: 'Episode' })).toBeInTheDocument();
		expect(screen.getByText('The One With The Test')).toBeInTheDocument();
	});

	it('the Episode column reads the generated name once a session names the track', async () => {
		mockFetchJob.mockResolvedValue({
			job: createJob({ id: 'job_42', title: 'Show', status: 'ripped', media_type: 'tv' }),
			tracks: [createTrack({ id: 'trk_1', status: 'done', role: 'episode', episode_number: 3, episode_name: 'Ep 3' })],
			fingerprints: [],
			titles_read: { state: 'ready' as const },
			decision: createDecision()
		});
		mockFetchNamingPreview.mockResolvedValue({
			routed: true,
			job_output_dir: '/media/tv/Show/Season 01',
			job_output_name: 'Show',
			items: [
				{
					track_id: 'trk_1',
					output_name: 'Show - S01E03 - Ep 3.mkv',
					output_path: '/media/tv/Show/Season 01/Show - S01E03 - Ep 3.mkv'
				}
			]
		} as never);
		renderComponent(Page);
		await waitFor(() => expect(screen.getByText('Tracks (1)')).toBeInTheDocument());
		await waitFor(() => expect(screen.getAllByText('Show - S01E03 - Ep 3.mkv').length).toBeGreaterThan(0));
		expect(screen.queryByText('Ep 3')).toBeNull();
	});

	it('omits the Episode column for non-series tracks', async () => {
		// default mockFetchJob: one non-series track
		mockFetchJob.mockResolvedValue({
			job: createJob({ id: 'job_42', title: 'Test Movie', status: 'ripped' }),
			tracks: [createTrack({ id: 'trk_1', status: 'done' })],
			fingerprints: [],
			titles_read: { state: 'ready' as const },
			decision: createDecision()
		});
		renderComponent(Page);
		await waitFor(() => expect(screen.getByText(/^1 title on the disc/)).toBeInTheDocument());
		expect(screen.queryByRole('columnheader', { name: 'Episode' })).not.toBeInTheDocument();
	});

	it('shows the Episode column for a TV job whose tracks have no role and no episode_number yet', async () => {
		mockFetchJob.mockResolvedValue({
			job: createJob({ id: 'job_42', title: 'Show', status: 'ripped', media_type: 'tv' }),
			tracks: [createTrack({ id: 'trk_1', status: 'done', role: null })],
			fingerprints: [],
			titles_read: { state: 'ready' as const },
			decision: createDecision()
		});
		renderComponent(Page);
		await waitFor(() => expect(screen.getByText('Tracks (1)')).toBeInTheDocument());
		expect(screen.getByRole('columnheader', { name: 'Episode' })).toBeInTheDocument();
	});

	it('omits the Episode column on a movie disc, even for a track in the episode role', async () => {
		mockFetchJob.mockResolvedValue({
			job: createJob({ id: 'job_42', title: 'Film', status: 'ripped', media_type: 'movie' }),
			tracks: [createTrack({ id: 'trk_1', status: 'done', role: 'episode', episode_number: 3 })],
			fingerprints: [],
			titles_read: { state: 'ready' as const },
			decision: createDecision()
		});
		renderComponent(Page);
		await waitFor(() => expect(screen.getByText(/^1 title on the disc/)).toBeInTheDocument());
		expect(screen.queryByRole('columnheader', { name: 'Episode' })).not.toBeInTheDocument();
	});

	it('keeps the Episode column on a TV disc whose only track is role main', async () => {
		mockFetchJob.mockResolvedValue({
			job: createJob({ id: 'job_42', title: 'Show', status: 'ripped', media_type: 'tv' }),
			tracks: [createTrack({ id: 'trk_1', status: 'done', role: 'main' })],
			fingerprints: [],
			titles_read: { state: 'ready' as const },
			decision: createDecision()
		});
		renderComponent(Page);
		await waitFor(() => expect(screen.getByText('Tracks (1)')).toBeInTheDocument());
		expect(screen.getByRole('columnheader', { name: 'Episode' })).toBeInTheDocument();
	});

	it('shows a set edition in the Edition column', async () => {
		mockFetchJob.mockResolvedValue({
			job: createJob({ id: 'job_42', title: 'Test Movie', status: 'ripped' }),
			tracks: [createTrack({ id: 'trk_1', status: 'done', title: 'Feature', edition: "Director's Cut" })],
			fingerprints: [],
			titles_read: { state: 'ready' as const },
			decision: createDecision()
		});
		renderComponent(Page);
		await waitFor(() => expect(screen.getByText(/^1 title on the disc/)).toBeInTheDocument());
		expect(screen.getByRole('textbox', { name: 'Edition name' })).toHaveValue("Director's Cut");
		expect(screen.getByRole('textbox', { name: 'Edition name' }).closest('td')).toHaveAttribute(
			'data-label',
			'Edition'
		);
	});

	it('renders the IMDb badge in the title bar and no Multi-Title or Source badge', async () => {
		mockFetchJob.mockResolvedValue({
			job: createJob({
				id: 'job_42',
				title: 'Test Movie',
				status: 'ripped',
				disc_type: 'bluray',
				metadata_json: {
					identity: { provider: 'tmdb', external_ids: { imdb: 'tt7777777' } },
					provider_raw: { arm_server: { multi_title: true, source_type: 'iso' } }
				}
			}),
			tracks: [],
			fingerprints: [],
			titles_read: { state: 'ready' as const },
			decision: createDecision()
		});
		renderComponent(Page);
		await waitFor(() => expect(screen.getByRole('heading', { name: 'Test Movie' })).toBeInTheDocument());
		// IMDb appears both as a grid link and a header pill — at least one link to the title page.
		const imdbLinks = screen.getAllByRole('link', { name: 'IMDb' });
		expect(imdbLinks.some((a) => a.getAttribute('href') === 'https://www.imdb.com/title/tt7777777/')).toBe(true);
		expect(screen.queryByText('Multi-Title')).not.toBeInTheDocument();
		expect(screen.queryByText('ISO')).not.toBeInTheDocument();
	});

	it('omits header badges when metadata_json lacks them', async () => {
		// explicit empty metadata_json — no badge data present
		mockFetchJob.mockResolvedValue({
			job: createJob({ id: 'job_42', title: 'Test Movie', status: 'ripped', disc_type: 'bluray', metadata_json: {} }),
			tracks: [],
			fingerprints: [],
			titles_read: { state: 'ready' as const },
			decision: createDecision()
		});
		renderComponent(Page);
		await waitFor(() => expect(screen.getByRole('heading', { name: 'Test Movie' })).toBeInTheDocument());
		expect(screen.queryByText('Multi-Title')).not.toBeInTheDocument();
		expect(screen.queryByText('ISO')).not.toBeInTheDocument();
		expect(screen.queryByText('Folder')).not.toBeInTheDocument();
	});

	it('does not show the IMDb header pill for a music disc', async () => {
		mockFetchJob.mockResolvedValue({
			job: createJob({
				id: 'job_42',
				title: 'Abbey Road',
				status: 'ripped',
				disc_type: 'cd',
				metadata_json: { imdb_id: 'tt0000000' }
			}),
			tracks: [],
			fingerprints: [],
			titles_read: { state: 'ready' as const },
			decision: createDecision()
		});
		renderComponent(Page);
		await waitFor(() => expect(screen.getByRole('heading', { name: 'Abbey Road' })).toBeInTheDocument());
		// No IMDb pill/link for music (grid also suppresses it via not-music gate in neu; here disc_type cd).
		expect(screen.queryByRole('link', { name: 'IMDb' })).not.toBeInTheDocument();
	});

	it('shows a Transcode badge when the track has a transcode_status', async () => {
		mockFetchJob.mockResolvedValueOnce({
			job: createJob({
				id: 'job_42',
				status: 'ripped',
				// Not live: a live job opens the log panel, which has its own "Transcode" label.
				transcode_progress: { state: 'done', tasks_total: 1, tasks_done: 1, tasks_failed: 0, percent: 100 }
			}),
			tracks: [
				createTrack({ id: 'trk_1', source_ref: 'title_01.mkv', status: 'done', transcode_status: 'failed' } as any)
			],
			fingerprints: [],
			titles_read: { state: 'ready' as const },
			decision: createDecision()
		} as any);
		renderComponent(Page);
		// "Transcode" is the column header; the track's Transcode cell renders the
		// failed badge.
		await waitFor(() => expect(screen.getAllByText('Transcode').length).toBeGreaterThan(0));
		expect(screen.getByText('Failed')).toBeInTheDocument();
	});

	it('shows only the rip badge when transcode_status is null', async () => {
		mockFetchJob.mockResolvedValueOnce({
			job: createJob({ id: 'job_42', status: 'ripped' }),
			tracks: [createTrack({ id: 'trk_2', source_ref: 'title_02.mkv', status: 'done', transcode_status: null } as any)],
			fingerprints: [],
			titles_read: { state: 'ready' as const },
			decision: createDecision()
		} as any);
		renderComponent(Page);
		// The track's Transcode cell shows a dash (no transcode task yet).
		// Scope to the Transcode <td> (data-label="Transcode") — other cells also
		// render "-", so a global getByText('—') is ambiguous.
		await waitFor(() => expect(document.querySelector('td[data-label="Transcode"]')).not.toBeNull());
		const transcodeCell = document.querySelector('td[data-label="Transcode"]');
		expect(transcodeCell?.textContent?.trim()).toBe('-');
	});
	describe('failure reason', () => {
		const failed = (failure_reason: string | null) => ({
			job: createJob({ id: 'job_42', status: 'failed', title: 'MY_DISC', disc_type: 'bluray', failure_reason }),
			tracks: [],
			fingerprints: [],
			titles_read: { state: 'ready' as const },
			decision: createDecision()
		});

		it('shows the reason in the shared alert inside the header', async () => {
			const original = mockFetchJob.getMockImplementation();
			mockFetchJob.mockImplementation(() => Promise.resolve(failed('MakeMKV could not open this disc.')));
			try {
				renderComponent(Page);
				const alert = await screen.findByTestId('job-failure-reason');
				expect(alert).toHaveClass('alert', 'alert-danger');
				expect(alert.querySelector('svg')).toHaveAttribute('data-icon', 'stop-octagon');
				expect(alert.closest('.job-detail-header-card')).not.toBeNull();
				expect(alert).toHaveTextContent('MakeMKV could not open this disc.');
			} finally {
				mockFetchJob.mockImplementation(original!);
			}
		});

		it('shows no alert when the job has no reason', async () => {
			const original = mockFetchJob.getMockImplementation();
			mockFetchJob.mockImplementation(() => Promise.resolve(failed(null)));
			try {
				renderComponent(Page);
				await waitFor(() => expect(document.querySelector('.job-detail-header-card')).not.toBeNull());
				expect(screen.queryByTestId('job-failure-reason')).toBeNull();
			} finally {
				mockFetchJob.mockImplementation(original!);
			}
		});
	});
	describe('held identity suggestion', () => {
		const held = () => ({
			job: createJob({
				id: 'job_42',
				status: 'awaiting_review',
				title: 'MY_DISC',
				disc_type: 'bluray',
				wait_start_time: null,
				metadata_json: {
					identify_report: heldReport({
						provider: 'tmdb',
						title: 'Iron Man',
						year: 2008,
						kind: 'movie',
						poster_url: 'https://image.tmdb.org/t/p/w500/abc.jpg'
					}),
					flags: { unidentified: true }
				} as never
			}),
			tracks: [],
			fingerprints: [],
			titles_read: { state: 'ready' as const },
			decision: createDecision()
		});

		it('shows the banner in the header and Use this title reloads the job', async () => {
			const original = mockFetchJob.getMockImplementation();
			mockFetchJob.mockImplementation(() => Promise.resolve(held()));
			try {
				renderComponent(Page);
				const banner = await screen.findByTestId('identity-suggestion');
				expect(banner.closest('.job-detail-header-card')).not.toBeNull();
				expect(banner.closest('.banner')).toHaveClass('banner-info');
				expect(screen.getByText('Iron Man (2008), from TMDb')).toBeInTheDocument();
				const calls = mockFetchJob.mock.calls.length;
				await fireEvent.click(screen.getByRole('button', { name: 'Use this title' }));
				await waitFor(() => expect(acceptIdentitySuggestion).toHaveBeenCalledWith('job_42'));
				await waitFor(() => expect(mockFetchJob.mock.calls.length).toBeGreaterThan(calls));
			} finally {
				mockFetchJob.mockImplementation(original!);
			}
		});

		it('accepting hands the resolve response on, so queued and held sessions are announced', async () => {
			const original = mockFetchJob.getMockImplementation();
			mockFetchJob.mockImplementation(() => Promise.resolve(held()));
			vi.mocked(acceptIdentitySuggestion).mockResolvedValueOnce({
				job: createJob({ id: 'job_42' }),
				fan_out: [{ status: 'queued' }, { status: 'waiting_identify', skipped_reason: 'no_outputs' }]
			} as never);
			try {
				renderComponent(Page);
				await fireEvent.click(await screen.findByRole('button', { name: 'Use this title' }));
				expect(await screen.findByTestId('action-note')).toHaveTextContent('1 session queued, 1 held');
			} finally {
				mockFetchJob.mockImplementation(original!);
			}
		});

		it('leads a ripped disc too: the heading keeps Apply session & transcode, which opens the dialog', async () => {
			const original = mockFetchJob.getMockImplementation();
			// identified (no unidentified flag) and ripped: the match leads, the Ripped banner stands aside
			const ripped = held();
			const metadata_json = { identify_report: ripped.job.metadata_json!.identify_report };
			mockFetchJob.mockImplementation(() =>
				Promise.resolve({
					...ripped,
					job: { ...ripped.job, status: 'ripped', actions: actionsFor('ripped'), metadata_json }
				})
			);
			try {
				renderComponent(Page);
				expect(
					await screen.findByRole('region', { name: 'ARM found a match. Use it, or search?' })
				).toBeInTheDocument();
				expect(screen.queryByRole('region', { name: 'Ripped. Choose a session to transcode with' })).toBeNull();
				await fireEvent.click(screen.getByTestId('apply-open'));
				await waitFor(() => expect(screen.getByTestId('apply-session-select')).toBeInTheDocument());
			} finally {
				mockFetchJob.mockImplementation(original!);
			}
		});

		it('a guest sees the banner without its buttons', async () => {
			const original = mockFetchJob.getMockImplementation();
			mockFetchJob.mockImplementation(() => Promise.resolve(held()));
			const auth = authStore as unknown as { __setRole: (r: string | null) => void };
			auth.__setRole('guest');
			try {
				renderComponent(Page);
				expect(await screen.findByTestId('identity-suggestion')).toBeInTheDocument();
				expect(screen.queryByRole('button', { name: 'Use this title' })).toBeNull();
			} finally {
				auth.__setRole('admin');
				mockFetchJob.mockImplementation(original!);
			}
		});
	});

	describe('TV episode matching', () => {
		afterEach(() => {
			(authStore as unknown as { __setRole: (r: string | null) => void }).__setRole('admin');
			vi.mocked(fetchIdentity).mockImplementation(() => new Promise(() => {}));
		});

		const tvJob = ({ tracks = [], ...job }: Partial<JobView> & { tracks?: TrackView[] } = {}) => ({
			...createJobDetail({ tracks }),
			job: createJob({
				id: 'job_42',
				media_type: 'tv',
				disc_type: 'bluray',
				has_series: true,
				status: 'ripped',
				...job
			})
		});

		const openTitle = async () => fireEvent.click(await screen.findByRole('tab', { name: 'Title' }));
		const openEpisodes = async () => fireEvent.click(await screen.findByRole('tab', { name: 'Episodes' }));

		it('offers an Episodes tab with episode matching for TV jobs', async () => {
			mockFetchJob.mockResolvedValue(tvJob());
			renderComponent(Page);
			await openEpisodes();
			expect(screen.getByRole('region', { name: 'Match episodes' })).toBeInTheDocument();
		});

		it('puts the Movie | TV switch, as one control, first: then Start rip', async () => {
			mockFetchJob.mockResolvedValue(tvJob({ status: 'awaiting_user_id' }));
			renderComponent(Page);
			const start = await screen.findByRole('button', { name: 'Start rip' });
			const group = screen.getByRole('radiogroup', { name: 'Media type' });
			expect(group).toContainElement(screen.getByRole('radio', { name: 'Movie' }));
			expect(group).toContainElement(screen.getByRole('radio', { name: 'TV' }));
			const switchRoot = group.parentElement!;
			expect(switchRoot.parentElement).toBe(start.parentElement);
			expect(switchRoot.nextElementSibling).toBe(start);
			expect(screen.queryByTestId('apply-open')).not.toBeInTheDocument();
		});

		it('opens the Episodes tab from the apply dialog when tracks share a placement', async () => {
			const { fetchSessions } = await import('$lib/api/sessions');
			vi.mocked(fetchSessions).mockResolvedValue([{ id: 'ses_tv', name: 'TV HEVC', media_type: 'tv' } as never]);
			vi.mocked(applySession).mockRejectedValueOnce(
				new ApiError(409, 'Conflict', {
					detail: {
						collisions: [
							{
								output_path: 'TV/Show/Show - S01E01.mkv',
								existing_task_id: null,
								on_filesystem: false,
								reason: 'duplicate_in_request',
								track_ids: ['trk_1', 'trk_2'],
								cause: { field: 'placement', source: 'manual', value: 'S01E01' }
							}
						]
					}
				})
			);
			mockFetchJob.mockResolvedValue(tvJob());
			renderComponent(Page);
			await fireEvent.click(await screen.findByRole('button', { name: 'Apply session' }));
			await waitFor(() => expect(screen.getByText(/TV HEVC/)).toBeInTheDocument());
			await fireEvent.change(screen.getByTestId('apply-session-select'), { target: { value: 'ses_tv' } });
			await fireEvent.click(screen.getByTestId('apply-session-apply'));

			await fireEvent.click(await screen.findByTestId('apply-session-open-episodes'));

			expect(screen.queryByTestId('apply-session-select')).toBeNull();
			expect(screen.queryByTestId('duplicate-collision')).toBeNull();
			await waitFor(() =>
				expect(screen.getByRole('tab', { name: 'Episodes' })).toHaveAttribute('aria-selected', 'true')
			);
			expect(screen.getByRole('region', { name: 'Match episodes' })).toBeInTheDocument();
			vi.mocked(fetchSessions).mockResolvedValue([]);
		});

		it('offers no episode screen from the apply dialog on a film, which has none', async () => {
			const { fetchSessions } = await import('$lib/api/sessions');
			vi.mocked(fetchSessions).mockResolvedValue([
				{ id: 'ses_movie', name: 'Movie HEVC', media_type: 'movie' } as never
			]);
			vi.mocked(applySession).mockRejectedValueOnce(
				new ApiError(409, 'Conflict', {
					detail: {
						collisions: [
							{
								output_path: 'Movies/Film/Film.mkv',
								existing_task_id: null,
								on_filesystem: false,
								reason: 'duplicate_in_request',
								track_ids: ['trk_1', 'trk_2'],
								cause: { field: 'custom_filename', source: 'manual', value: 'Film' }
							}
						]
					}
				})
			);
			mockFetchJob.mockResolvedValue(tvJob({ media_type: 'movie', has_series: false }));
			renderComponent(Page);
			await fireEvent.click(await screen.findByRole('button', { name: 'Apply session' }));
			await waitFor(() => expect(screen.getByText(/Movie HEVC/)).toBeInTheDocument());
			await fireEvent.change(screen.getByTestId('apply-session-select'), { target: { value: 'ses_movie' } });
			await fireEvent.click(screen.getByTestId('apply-session-apply'));

			expect(await screen.findByTestId('duplicate-collision')).toBeInTheDocument();
			expect(screen.queryByTestId('apply-session-open-episodes')).toBeNull();
			vi.mocked(fetchSessions).mockResolvedValue([]);
		});

		it('starts on the Disc tab with episode matching closed', async () => {
			mockFetchJob.mockResolvedValue(tvJob());
			renderComponent(Page);
			expect(await screen.findByRole('tab', { name: 'Disc' })).toHaveAttribute('aria-selected', 'true');
			expect(screen.queryByRole('region', { name: 'Match episodes' })).not.toBeInTheDocument();
		});

		it('has no Info tab: season, disc and total are set in place on the facts grid', async () => {
			mockFetchJob.mockResolvedValue(tvJob({ status: 'identified', season: null, disc_number: 1, disc_total: null }));
			renderComponent(Page);
			await screen.findByRole('tab', { name: 'Title' });
			expect(screen.queryByRole('button', { name: 'Info' })).toBeNull();
			expect(screen.getByTestId('fact-season')).toHaveTextContent('-');
			expect(screen.getByTestId('fact-disc_number')).toHaveTextContent('1');
			expect(screen.getByTestId('fact-disc_total')).toHaveTextContent('-');
			expect(screen.getByRole('button', { name: 'Edit Season' })).toBeInTheDocument();
		});

		it('saves a season set in place through resolve and starts matching', async () => {
			mockFetchJob.mockResolvedValue(tvJob({ status: 'identified', season: null, title: 'Kolchak', year: 1974 }));
			vi.mocked(resolveJob).mockResolvedValueOnce({
				job: createJob({ id: 'job_42', media_type: 'tv', season: 3 }),
				fan_out: []
			});
			renderComponent(Page);
			await fireEvent.click(await screen.findByRole('button', { name: 'Edit Season' }));
			const input = screen.getByLabelText('Season');
			await fireEvent.input(input, { target: { value: '3' } });
			await fireEvent.keyDown(input, { key: 'Enter' });
			await waitFor(() =>
				expect(resolveJob).toHaveBeenCalledWith('job_42', { title: 'Kolchak', year: 1974, season: 3 })
			);
			await openEpisodes();
			const panel = await screen.findByRole('region', { name: 'Match episodes' });
			expect(await within(panel).findByText('Matching episodes...')).toBeInTheDocument();
		});

		it('does not start matching when a movie job year is set in place', async () => {
			mockFetchJob.mockResolvedValue(
				tvJob({ status: 'identified', media_type: 'movie', has_series: false, year: null })
			);
			vi.mocked(resolveJob).mockResolvedValueOnce({
				job: createJob({ id: 'job_42', media_type: 'movie', year: 1999 }),
				fan_out: []
			});
			renderComponent(Page);
			await fireEvent.click(await screen.findByRole('button', { name: 'Edit Year' }));
			const input = screen.getByLabelText('Year');
			await fireEvent.input(input, { target: { value: '1999' } });
			await fireEvent.keyDown(input, { key: 'Enter' });
			await waitFor(() => expect(resolveJob).toHaveBeenCalled());
			expect(screen.queryByRole('region', { name: 'Match episodes' })).toBeNull();
			expect(screen.queryByText('Matching episodes...')).not.toBeInTheDocument();
		});

		it('edits the title in place', async () => {
			mockFetchJob.mockResolvedValue(tvJob({ status: 'identified', title: 'Kolchak', year: 1974 }));
			vi.mocked(resolveJob).mockResolvedValueOnce({
				job: createJob({ id: 'job_42', media_type: 'tv', title: 'Kolchak: The Night Stalker' }),
				fan_out: []
			});
			renderComponent(Page);
			await fireEvent.click(await screen.findByRole('button', { name: 'Edit Title' }));
			const input = screen.getByLabelText('Title');
			await fireEvent.input(input, { target: { value: 'Kolchak: The Night Stalker' } });
			await fireEvent.keyDown(input, { key: 'Enter' });
			await waitFor(() =>
				expect(resolveJob).toHaveBeenCalledWith('job_42', { title: 'Kolchak: The Night Stalker', year: 1974 })
			);
		});

		it('offers no Episodes tab for a movie job', async () => {
			mockFetchJob.mockResolvedValue(tvJob({ media_type: 'movie', has_series: false }));
			renderComponent(Page);
			await openTitle();
			expect(screen.getByRole('combobox', { name: 'Search with' })).toBeInTheDocument();
			expect(screen.queryByRole('tab', { name: 'Episodes' })).not.toBeInTheDocument();
		});

		it('the header switch flips a movie to TV and opens episode matching', async () => {
			// First load is the movie; the refresh after the flip returns the TV job.
			mockFetchJob.mockResolvedValueOnce(tvJob({ media_type: 'movie', has_series: false }));
			mockFetchJob.mockResolvedValue(tvJob());
			vi.mocked(setJobMediaType).mockResolvedValue(createJob({ id: 'job_42', media_type: 'tv' }));
			renderComponent(Page);
			await fireEvent.click(await screen.findByRole('radio', { name: 'TV' }));
			expect(setJobMediaType).toHaveBeenCalledWith('job_42', 'tv');
			await waitFor(() =>
				expect(screen.getByRole('tab', { name: 'Episodes' })).toHaveAttribute('aria-selected', 'true')
			);
			expect(screen.getByRole('region', { name: 'Match episodes' })).toBeInTheDocument();
		});

		it('shows matching after the flip until job.identity_updated arrives for the job', async () => {
			mockFetchJob.mockResolvedValueOnce(tvJob({ media_type: 'movie', has_series: false }));
			mockFetchJob.mockResolvedValue(tvJob());
			renderComponent(Page);
			await fireEvent.click(await screen.findByRole('radio', { name: 'TV' }));
			expect(await screen.findByText('Matching episodes...')).toBeInTheDocument();
			// The page awaits the panel's reload before clearing, so the identity must load.
			vi.mocked(fetchIdentity).mockResolvedValue({ sources: {}, pin: null } as unknown as IdentityView);
			const identityCalls = vi.mocked(fetchIdentity).mock.calls.length;
			// Another job's identity update leaves it matching.
			fireRipperEvent('job_other', 'job.identity_updated');
			expect(screen.getByText('Matching episodes...')).toBeInTheDocument();
			// The resolve's own event refreshes the job but the stage is still running.
			const fetches = mockFetchJob.mock.calls.length;
			fireRipperEvent('job_42', 'rip.identify_resolved');
			await waitFor(() => expect(mockFetchJob.mock.calls.length).toBeGreaterThan(fetches));
			await waitFor(() => expect(vi.mocked(fetchIdentity).mock.calls.length).toBeGreaterThan(identityCalls));
			// Let the refresh fully settle before checking the state stuck.
			await new Promise((r) => setTimeout(r, 50));
			expect(screen.getByText('Matching episodes...')).toBeInTheDocument();
			fireRipperEvent('job_42', 'job.identity_updated');
			await waitFor(() => expect(screen.queryByText('Matching episodes...')).not.toBeInTheDocument());
			expect(vi.mocked(fetchIdentity).mock.calls.length).toBeGreaterThan(identityCalls);
		});

		it('clears matching after a bounded timeout when no event arrives', async () => {
			vi.useFakeTimers({ shouldAdvanceTime: true });
			try {
				mockFetchJob.mockResolvedValueOnce(tvJob({ media_type: 'movie', has_series: false }));
				mockFetchJob.mockResolvedValue(tvJob());
				renderComponent(Page);
				await fireEvent.click(await screen.findByRole('radio', { name: 'TV' }));
				expect(await screen.findByText('Matching episodes...')).toBeInTheDocument();
				await vi.advanceTimersByTimeAsync(60_000);
				await waitFor(() => expect(screen.queryByText('Matching episodes...')).not.toBeInTheDocument());
			} finally {
				vi.useRealTimers();
			}
		});

		it('keeps the type and shows an alert when the switch fails', async () => {
			mockFetchJob.mockResolvedValue(tvJob({ media_type: 'movie', has_series: false }));
			vi.mocked(setJobMediaType).mockRejectedValueOnce(new Error('409 Conflict'));
			renderComponent(Page);
			await fireEvent.click(await screen.findByRole('radio', { name: 'TV' }));
			expect(await screen.findByRole('alert')).toHaveTextContent('409 Conflict');
			expect(screen.getByRole('radio', { name: 'TV' })).toHaveAttribute('aria-checked', 'false');
			expect(screen.getByRole('radio', { name: 'Movie' })).toHaveAttribute('aria-checked', 'true');
			expect(screen.queryByRole('region', { name: 'Match episodes' })).not.toBeInTheDocument();
		});

		it('asks before switching a job with hand-set episodes to Movie', async () => {
			const tracks = [createTrack({ id: 'trk_1', identity_provenance: { episode_number: 'manual' } })];
			mockFetchJob.mockResolvedValue(tvJob({ tracks }));
			renderComponent(Page);
			await fireEvent.click(await screen.findByRole('radio', { name: 'Movie' }));
			expect(setJobMediaType).not.toHaveBeenCalled();
			expect(screen.getByText('1 track has episodes you set by hand. Switch to Movie anyway?')).toBeInTheDocument();
			await fireEvent.click(screen.getByRole('button', { name: 'Switch to Movie' }));
			await waitFor(() => expect(setJobMediaType).toHaveBeenCalledWith('job_42', 'movie'));
		});

		it('pluralises the confirm message for several hand-set tracks', async () => {
			const tracks = [
				createTrack({ id: 'trk_1', identity_provenance: { episode_number: 'manual' } }),
				createTrack({ id: 'trk_2', identity_provenance: { role: 'manual' } }),
				createTrack({ id: 'trk_3', identity_provenance: { episode_number: 'auto' } })
			];
			mockFetchJob.mockResolvedValue(tvJob({ tracks }));
			renderComponent(Page);
			await fireEvent.click(await screen.findByRole('radio', { name: 'Movie' }));
			expect(screen.getByText('2 tracks have episodes you set by hand. Switch to Movie anyway?')).toBeInTheDocument();
		});

		it('switches straight to Movie when no episodes were set by hand', async () => {
			mockFetchJob.mockResolvedValue(tvJob());
			renderComponent(Page);
			await fireEvent.click(await screen.findByRole('radio', { name: 'Movie' }));
			await waitFor(() => expect(setJobMediaType).toHaveBeenCalledWith('job_42', 'movie'));
		});

		it('guests see the type as text, not a switch, and can still open episode matching', async () => {
			(authStore as unknown as { __setRole: (r: string | null) => void }).__setRole('guest');
			mockFetchJob.mockResolvedValue(tvJob());
			renderComponent(Page);
			await openEpisodes();
			expect(screen.getByRole('region', { name: 'Match episodes' })).toBeInTheDocument();
			expect(screen.queryByRole('radiogroup', { name: 'Media type' })).not.toBeInTheDocument();
			const type = Array.from(document.querySelectorAll('.fact-columns-row > dt')).find(
				(dt) => dt.textContent === 'Type'
			);
			expect(type?.nextElementSibling).toHaveTextContent('Series');
		});
	});
});

describe('Job detail page: no show id note', () => {
	const auth = authStore as unknown as { __setRole: (r: string | null) => void };

	async function renderJob(job: Partial<Parameters<typeof createJob>[0]>, role = 'admin') {
		auth.__setRole(role);
		mockFetchJob.mockResolvedValue({
			...createJobDetail({ tracks: [] }),
			job: createJob({ id: 'job_42', status: 'ripped', title: 'Test Show', ...job })
		});
		renderComponent(Page);
		await screen.findByRole('heading', { name: /^Test Show/ });
	}

	afterEach(() => {
		cleanup();
		auth.__setRole('admin');
		mockFetchJob.mockReset();
	});

	it('shows the note in an info alert on a TV disc with no show id', async () => {
		await renderJob({ disc_type: 'dvd', media_type: 'tv', has_series: false });
		const note = screen.getByTestId('no-show-id-note');
		expect(note).toHaveClass('alert', 'alert-info');
		// one info icon, drawn by Alert; the title no longer places its own
		expect(note.querySelectorAll('svg')).toHaveLength(1);
		expect(note.querySelector('svg')).toHaveAttribute('data-icon', 'info');
		expect(note).toHaveTextContent("Without a search result ARM has no show id, so episodes can't be matched");
	});

	it('shows the note on a movie job that looks episodic', async () => {
		await renderJob({ disc_type: 'bluray', media_type: 'movie', looks_episodic: true, has_series: false });
		expect(screen.getByTestId('no-show-id-note')).toBeInTheDocument();
	});

	it.each([
		['a TV disc with a show id', { disc_type: 'dvd', media_type: 'tv', has_series: true }],
		['a movie job', { disc_type: 'bluray', media_type: 'movie', looks_episodic: false }],
		['a CD', { disc_type: 'cd', media_type: 'tv', has_series: false }]
	] as const)('shows no note on %s', async (_label, job) => {
		await renderJob(job);
		expect(screen.queryByTestId('no-show-id-note')).not.toBeInTheDocument();
	});

	it('shows no note to a guest', async () => {
		await renderJob({ disc_type: 'dvd', media_type: 'tv', has_series: false }, 'guest');
		expect(screen.queryByTestId('no-show-id-note')).not.toBeInTheDocument();
	});
});

describe('Job detail page: CD identity', () => {
	const auth = authStore as unknown as { __setRole: (r: string | null) => void };
	const cdMeta = {
		music: { artist: 'Lali', album: 'Two Windows', tracks: [{ title: 'A' }, { title: 'B' }] },
		scan_result: { titles: [{ index: 0 }, { index: 1 }] }
	} as unknown as JobView['metadata_json'];
	const music = (change: object) => ({
		artist: 'Lali',
		album: 'Two Windows',
		tracks: [{ title: 'A' }, { title: 'B' }],
		...change
	});

	async function renderCd(job: Partial<JobView>, { tracks = [] as TrackView[], role = 'admin' } = {}) {
		auth.__setRole(role);
		mockFetchJob.mockResolvedValue({
			...createJobDetail({ tracks }),
			job: createJob({
				id: 'job_42',
				disc_type: 'cd',
				status: 'ripped',
				title: 'Two Windows',
				year: 2020,
				metadata_json: cdMeta,
				...job
			})
		});
		renderComponent(Page);
		await screen.findByTestId('fact-album');
	}

	async function editAndSave(label: string, value: string) {
		await fireEvent.click(screen.getByRole('button', { name: `Edit ${label}` }));
		const input = screen.getByLabelText(label);
		await fireEvent.input(input, { target: { value } });
		await fireEvent.keyDown(input, { key: 'Enter' });
	}

	const songRow = () => createTrack({ id: 'trk_2', index: 2, kind: 'audio_track', status: 'done' });

	afterEach(() => {
		cleanup();
		auth.__setRole('admin');
		vi.clearAllMocks();
	});

	it('saves an album set in place on an identified CD', async () => {
		await renderCd({});
		await editAndSave('Album', 'Three Doors');
		await waitFor(() =>
			expect(resolveJob).toHaveBeenCalledWith('job_42', {
				title: 'Three Doors',
				year: 2020,
				music: music({ album: 'Three Doors' })
			})
		);
	});

	it('saves an artist set in place on an identified CD', async () => {
		await renderCd({});
		await editAndSave('Artist', 'Lali Puna');
		await waitFor(() =>
			expect(resolveJob).toHaveBeenCalledWith('job_42', {
				title: 'Two Windows',
				year: 2020,
				music: music({ artist: 'Lali Puna' })
			})
		);
	});

	it("saves a song title set in place on a track row, for that row's track", async () => {
		await renderCd({}, { tracks: [songRow()] });
		await editAndSave('Track 2 title', 'Bee');
		await waitFor(() =>
			expect(resolveJob).toHaveBeenCalledWith('job_42', {
				title: 'Two Windows',
				year: 2020,
				music: music({ tracks: [{ title: 'A' }, { title: 'Bee' }] })
			})
		);
	});

	it('saves a song title set in place on the fallback tracklist', async () => {
		await renderCd({});
		await editAndSave('Track 2 title', 'Bee');
		await waitFor(() =>
			expect(resolveJob).toHaveBeenCalledWith('job_42', {
				title: 'Two Windows',
				year: 2020,
				music: music({ tracks: [{ title: 'A' }, { title: 'Bee' }] })
			})
		);
	});

	it.each([
		['track rows', [songRow()]],
		['the fallback tracklist', []]
	] as const)('gives a guest no song editors on %s', async (_label, tracks) => {
		await renderCd({}, { tracks: [...tracks], role: 'guest' });
		expect(screen.getByText('B')).toBeInTheDocument();
		expect(screen.queryByRole('button', { name: /^Edit Track \d title$/ })).not.toBeInTheDocument();
		expect(screen.queryByRole('button', { name: 'Edit Album' })).not.toBeInTheDocument();
	});

	// A CD not yet identified takes its identity a field at a time, in any
	// order; each save identifies it with what is known.
	const unidentified = (flags = {}) => ({
		title: 'AUDIO_CD',
		year: null,
		metadata_json: { scan_result: cdMeta.scan_result, flags } as JobView['metadata_json']
	});

	it("saves an artist first on a CD not yet identified, keeping the disc's title until an album is set", async () => {
		await renderCd({ status: 'awaiting_user_id', ...unidentified() });
		await editAndSave('Artist', 'Lali');
		await waitFor(() =>
			expect(resolveJob).toHaveBeenCalledWith('job_42', {
				title: 'AUDIO_CD',
				year: null,
				music: { artist: 'Lali', album: '', tracks: [{ title: '' }, { title: '' }] }
			})
		);
	});

	it('saves a song title on a ripped CD still waiting for its identity', async () => {
		await renderCd(
			{ status: 'ripped_awaiting_identify', ...unidentified({ unidentified: true }) },
			{ tracks: [songRow()] }
		);
		await editAndSave('Track 2 title', 'Bee');
		await waitFor(() =>
			expect(resolveJob).toHaveBeenCalledWith('job_42', {
				title: 'AUDIO_CD',
				year: null,
				music: { artist: '', album: '', tracks: [{ title: '' }, { title: 'Bee' }] }
			})
		);
	});

	it('tells the operator how a CD MusicBrainz missed gets its files named', async () => {
		await renderCd({ status: 'identified', ...unidentified({ unidentified: true }) }, { role: 'guest' });
		const note = screen.getByTestId('cd-unidentified-note');
		expect(note).toHaveClass('alert', 'alert-info');
		expect(note.querySelectorAll('svg')).toHaveLength(1);
		expect(note.querySelector('svg')).toHaveAttribute('data-icon', 'info');
		expect(note).toHaveTextContent(
			"This CD wasn't found in MusicBrainz. ARM rips it unidentified and names the files with what is known when the rip is applied: Unknown Artist, Unknown Album and Track NN for anything blank. Edits made after that don't rename files already written."
		);
	});

	it('shows no unidentified note on an identified CD', async () => {
		await renderCd({});
		expect(screen.queryByTestId('cd-unidentified-note')).not.toBeInTheDocument();
	});

	it('shows no CD note on a CD MusicBrainz found but held for confirmation', async () => {
		const meta = {
			scan_result: cdMeta.scan_result,
			flags: { unidentified: true },
			identify_report: heldReport({
				provider: 'musicbrainz',
				title: 'Two Windows',
				year: 2020,
				kind: 'music',
				poster_url: null
			})
		} as unknown as JobView['metadata_json'];
		await renderCd({ status: 'awaiting_review', title: 'AUDIO_CD', year: null, metadata_json: meta });
		expect(screen.getByTestId('identity-suggestion')).toBeInTheDocument();
		expect(screen.queryByTestId('cd-unidentified-note')).not.toBeInTheDocument();
	});

	it('shows no CD note on a video disc flagged unidentified', async () => {
		auth.__setRole('admin');
		mockFetchJob.mockResolvedValue({
			...createJobDetail(),
			job: createJob({ id: 'job_42', disc_type: 'dvd', status: 'identified', ...unidentified({ unidentified: true }) })
		});
		renderComponent(Page);
		await screen.findAllByText('AUDIO_CD');
		expect(screen.queryByTestId('cd-unidentified-note')).not.toBeInTheDocument();
	});
});

describe('Job detail page: review', () => {
	const reviewJob = (job: Partial<JobView> = {}, detail: object = {}) => ({
		...createJobDetail(),
		job: createJob({
			id: 'job_42',
			disc_type: 'bluray',
			status: 'awaiting_review',
			title: 'Test Movie',
			wait_start_time: new Date().toISOString(),
			...job
		}),
		...detail
	});

	afterEach(() => {
		cleanup();
		vi.clearAllMocks();
	});

	it('shows the review countdown at awaiting_review', async () => {
		mockFetchJob.mockResolvedValue(reviewJob());
		renderComponent(Page);
		const ready = await screen.findByText('Ready. Ripping starts in');
		// the banner names the state with its icon, from the same map as the dashboard's review panel, and
		// carries the countdown on its headline and Start rip in its actions
		const banner = ready.closest('.banner')!;
		expect(banner).toHaveClass('banner-info');
		expect(banner.querySelector('svg')).toHaveAttribute('data-icon', 'play-circle');
		expect(banner).toHaveTextContent('Review the titles now, or let it start on its own.');
		expect(banner.querySelector('.banner-headline')).toContainElement(screen.getByTitle('Pause timer'));
		expect(banner).toContainElement(screen.getByRole('button', { name: 'Start rip' }));
		expect(screen.getAllByRole('button', { name: 'Start rip' })).toHaveLength(1);
	});

	it("pauses this disc's countdown", async () => {
		mockFetchJob.mockResolvedValue(reviewJob());
		renderComponent(Page);
		await fireEvent.click(await screen.findByTitle('Pause timer'));
		await waitFor(() => expect(pauseWaitingJob).toHaveBeenCalledWith('job_42', true));
	});

	it('shows the previously ripped notice at review', async () => {
		mockFetchJob.mockResolvedValue(
			reviewJob(
				{ metadata_json: { previously_ripped: { job_id: 'job_7' } } },
				{
					previous_rip: {
						job_id: 'job_7',
						title: 'Earlier Rip',
						year: 2024,
						status: 'completed',
						ripped_at: null,
						outputs_present: true
					}
				}
			)
		);
		renderComponent(Page);
		const banner = await screen.findByRole('region', { name: 'Already ripped. Rip it again, or abandon?' });
		expect(banner).toHaveTextContent('Ripped as Earlier Rip. Its files are still in the library.');
		expect(within(banner).getByRole('link', { name: 'Earlier Rip' })).toHaveAttribute('href', '/jobs/job_7');
		// the decision's buttons sit in the banner, after the link, and nowhere else
		expect([...banner.querySelectorAll('a, button')].map((el) => el.textContent?.trim())).toEqual([
			'Earlier Rip',
			'Rip again',
			'Abandon'
		]);
		expect(screen.getAllByRole('button', { name: 'Rip again' })).toHaveLength(1);
		expect(screen.getAllByRole('button', { name: 'Abandon' })).toHaveLength(1);
		// the decision banner is the only banner: nothing says Ready, Discard or Ripped before
		expect(screen.getAllByRole('region')).toHaveLength(1);
		expect(screen.queryByText(/Discard|Ripped before|Ripping starts in/)).toBeNull();
		expect(document.querySelector('.badge-hero')).toBeNull();
	});

	it("the banner's Abandon asks first, then abandons the job and reloads it", async () => {
		mockFetchJob.mockResolvedValue(reviewJob({ metadata_json: { previously_ripped: { job_id: 'job_7' } } }));
		renderComponent(Page);
		await fireEvent.click(await screen.findByRole('button', { name: 'Abandon' }));
		const dialog = screen.getByRole('dialog');
		expect(within(dialog).getByText('Abandon job')).toBeInTheDocument();
		expect(abandonJob).not.toHaveBeenCalled();
		const loads = mockFetchJob.mock.calls.length;
		await fireEvent.click(within(dialog).getByRole('button', { name: 'Abandon' }));
		await waitFor(() => expect(abandonJob).toHaveBeenCalledWith('job_42', null));
		await waitFor(() => expect(mockFetchJob.mock.calls.length).toBe(loads + 1));
	});

	it("the banner's Rip again starts the rip", async () => {
		mockFetchJob.mockResolvedValue(reviewJob({ metadata_json: { previously_ripped: { job_id: 'job_7' } } }));
		renderComponent(Page);
		await fireEvent.click(await screen.findByRole('button', { name: 'Rip again' }));
		await waitFor(() => expect(startWaitingJob).toHaveBeenCalledWith('job_42'));
	});

	it("the banner's Cancel in the dialog closes it and abandons nothing", async () => {
		mockFetchJob.mockResolvedValue(reviewJob({ metadata_json: { previously_ripped: { job_id: 'job_7' } } }));
		renderComponent(Page);
		await fireEvent.click(await screen.findByRole('button', { name: 'Abandon' }));
		await fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Cancel' }));
		expect(screen.queryByRole('dialog')).toBeNull();
		expect(abandonJob).not.toHaveBeenCalled();
	});

	it("a held disc whose title read failed carries MakeMKV's ways out in the banner", async () => {
		mockFetchJob.mockResolvedValue(
			reviewJob({ metadata_json: { previously_ripped: { job_id: 'job_7' } } }, { titles_read: { state: 'failed' } })
		);
		renderComponent(Page);
		const banner = await screen.findByRole('region', { name: 'MakeMKV cannot read this disc' });
		expect(screen.queryByRole('region', { name: /Already ripped/ })).toBeNull();
		expect(within(banner).queryByRole('button', { name: 'Rip again' })).toBeNull();
		await fireEvent.click(within(banner).getByRole('button', { name: 'Retry title read' }));
		await waitFor(() => expect(retryTitlesRead).toHaveBeenCalledWith('job_42'));
		await fireEvent.click(within(banner).getByRole('button', { name: 'ISO dump' }));
		await waitFor(() => expect(ripWholeDisc).toHaveBeenCalledWith('job_42', 'iso'));
	});

	it('keeps the countdown and its Pause on the banner while MakeMKV reads the titles', async () => {
		mockFetchJob.mockResolvedValue(reviewJob({}, { titles_read: { state: 'pending' } }));
		renderComponent(Page);
		const banner = await screen.findByRole('region', { name: /Reading titles with MakeMKV/ });
		expect(banner).toHaveTextContent(
			'The rip starts on its own once the titles are read and the countdown has run out.'
		);
		await fireEvent.click(within(banner).getByRole('button', { name: 'Pause timer' }));
		await waitFor(() => expect(pauseWaitingJob).toHaveBeenCalledWith('job_42', true));
	});

	// A job still ripping keeps the heading's Abandon; one that ended has none anywhere.
	it.each([
		['abandoned', 0],
		['failed', 0],
		['ripping', 1]
	] as const)(
		'a failed title read left on a job that is %s draws no banner: the read decides nothing once the rip started or ended',
		async (status, abandonButtons) => {
			mockFetchJob.mockResolvedValue(
				reviewJob({ status, actions: actionsFor(status) }, { titles_read: { state: 'failed' } })
			);
			renderComponent(Page);
			await screen.findByRole('heading', { name: /Test Movie/ });
			expect(screen.queryByTestId('review-banner')).toBeNull();
			expect(screen.queryAllByRole('button', { name: 'Abandon' })).toHaveLength(abandonButtons);
		}
	);

	it('the failed-read banner offers no Abandon on a job that cannot be abandoned', async () => {
		const actions = { ...actionsFor('awaiting_review'), can_abandon: false };
		mockFetchJob.mockResolvedValue(reviewJob({ actions }, { titles_read: { state: 'failed' } }));
		renderComponent(Page);
		const banner = await screen.findByRole('region', { name: 'MakeMKV cannot read this disc' });
		expect(within(banner).getByRole('button', { name: 'Retry title read' })).toBeEnabled();
		expect(within(banner).queryByRole('button', { name: 'Abandon' })).toBeNull();
	});

	it.each(['identified', 'awaiting_user_id'] as const)(
		'a job that is %s with nothing to decide draws no banner',
		async (status) => {
			mockFetchJob.mockResolvedValue(reviewJob({ status, actions: actionsFor(status), wait_start_time: null }));
			renderComponent(Page);
			await screen.findByRole('heading', { name: /Test Movie/ });
			expect(screen.queryByTestId('review-banner')).toBeNull();
		}
	);

	it('a CD ripped without an identity gets the banner with no Search: the page has no title search for it', async () => {
		const status = 'ripped_awaiting_identify';
		mockFetchJob.mockResolvedValue(
			reviewJob({ status, actions: actionsFor(status), disc_type: 'cd', wait_start_time: null })
		);
		renderComponent(Page);
		const banner = await screen.findByRole('region', { name: /Ripped, but not identified/ });
		expect(within(banner).queryByRole('button', { name: 'Search' })).toBeNull();
	});

	it('a guest sees the decision banner with its link and no buttons', async () => {
		const auth = authStore as unknown as { __setRole: (r: string | null) => void };
		auth.__setRole('guest');
		try {
			mockFetchJob.mockResolvedValue(reviewJob({ metadata_json: { previously_ripped: { job_id: 'job_7' } } }));
			renderComponent(Page);
			const banner = await screen.findByRole('region', { name: /Already ripped/ });
			expect(within(banner).queryByRole('button')).toBeNull();
		} finally {
			auth.__setRole('admin');
		}
	});

	it("resumes this disc's countdown", async () => {
		mockFetchJob.mockResolvedValue(reviewJob({ manual_pause: true }));
		renderComponent(Page);
		await fireEvent.click(await screen.findByTitle('Resume timer'));
		await waitFor(() => expect(pauseWaitingJob).toHaveBeenCalledWith('job_42', false));
	});

	it('shows the poster in the facts when the job has one', async () => {
		mockFetchJob.mockResolvedValue(reviewJob({ poster_url: 'https://img.example/p.jpg' }));
		renderComponent(Page);
		const poster = await screen.findByRole('img', { name: 'Test Movie' });
		expect(poster).toHaveAttribute('src', posterSrc('https://img.example/p.jpg'));
		expect(poster).toHaveClass('fact-columns-poster');
	});

	it('changing how the disc rips saves the method and reloads the job', async () => {
		mockFetchJob.mockResolvedValue(reviewJob({ rip_plan: plan('per_title') }));
		renderComponent(Page);
		await fireEvent.click(await screen.findByRole('button', { name: 'Change how this disc rips' }));
		await fireEvent.click(screen.getByRole('radio', { name: 'Full disc' }));
		await waitFor(() => expect(patchJob).toHaveBeenCalledWith('job_42', { rip_method: 'mkv_all' }));
	});

	it('a ripping job has no decision banner, and Abandon stays in the heading', async () => {
		mockFetchJob.mockResolvedValue(reviewJob({ status: 'ripping' }));
		renderComponent(Page);
		expect(await screen.findByRole('button', { name: 'Abandon' })).toBeInTheDocument();
		expect(screen.queryByRole('region', { name: /Already ripped/ })).toBeNull();
	});

	it('Start rip calls startRip and reloads the job', async () => {
		mockFetchJob.mockResolvedValue(reviewJob());
		renderComponent(Page);
		await fireEvent.click(await screen.findByRole('button', { name: 'Start rip' }));
		await waitFor(() => expect(startWaitingJob).toHaveBeenCalledWith('job_42'));
		expect(resolveJob).toHaveBeenCalledWith('job_42', expect.objectContaining({ title: 'Test Movie' }));
		await waitFor(() => expect(mockFetchJob.mock.calls.length).toBeGreaterThan(1));
	});

	// Settles every pending microtask and macrotask the action chained.
	const settle = () => new Promise((r) => setTimeout(r, 0));

	it('Start rip reloads the job once', async () => {
		mockFetchJob.mockResolvedValue(reviewJob());
		renderComponent(Page);
		const start = await screen.findByRole('button', { name: 'Start rip' });
		await settle();
		const before = mockFetchJob.mock.calls.length;
		await fireEvent.click(start);
		await waitFor(() => expect(startWaitingJob).toHaveBeenCalledWith('job_42'));
		await settle();
		expect(mockFetchJob.mock.calls.length - before).toBe(1);
	});

	it('keeps Start rip off until the job it started has reloaded', async () => {
		mockFetchJob.mockResolvedValue(reviewJob());
		renderComponent(Page);
		const start = await screen.findByRole('button', { name: 'Start rip' });
		await settle();
		let reloaded!: (detail: ReturnType<typeof reviewJob>) => void;
		mockFetchJob.mockImplementationOnce(() => new Promise<ReturnType<typeof reviewJob>>((r) => (reloaded = r)));
		await fireEvent.click(start);
		await waitFor(() => expect(startWaitingJob).toHaveBeenCalledWith('job_42'));
		await settle();
		// The start landed and the page still shows the job as it was: a second press would start it again.
		expect(screen.getByRole('button', { name: 'Starting...' })).toBeDisabled();
		reloaded(reviewJob({ status: 'ripping' }));
		await waitFor(() => expect(screen.queryByRole('button', { name: /^Start/ })).not.toBeInTheDocument());
	});

	it("leaves one job's error behind when another job opens", async () => {
		mockFetchJob.mockImplementation((id: string) => Promise.resolve(reviewJob({ id })));
		const stores = (await import('$app/stores')) as unknown as { __setPageId: (id: string) => void };
		renderComponent(Page);
		try {
			vi.mocked(pauseWaitingJob).mockRejectedValueOnce(new Error('ripper is away'));
			await fireEvent.click(await screen.findByRole('button', { name: 'Pause timer' }));
			expect(await screen.findByText('ripper is away')).toBeInTheDocument();

			stores.__setPageId('job_43');
			await waitFor(() => expect(mockFetchJob).toHaveBeenCalledWith('job_43'));
			await waitFor(() => expect(screen.queryByText('ripper is away')).not.toBeInTheDocument());
		} finally {
			stores.__setPageId('job_42');
		}
	});

	it("leaves one job's pending title-read retry behind when another job opens", async () => {
		// job_42's title read failed and is pending once retried; job_43's is pending with no retry asked here.
		let titles42: 'failed' | 'pending' = 'failed';
		mockFetchJob.mockImplementation((id: string) =>
			Promise.resolve(reviewJob({ id }, { titles_read: { state: id === 'job_42' ? titles42 : 'pending' } }))
		);
		const stores = (await import('$app/stores')) as unknown as { __setPageId: (id: string) => void };
		renderComponent(Page);
		try {
			const retry = await screen.findByRole('button', { name: 'Retry title read' });
			titles42 = 'pending';
			await fireEvent.click(retry);
			expect(await screen.findByRole('button', { name: 'Retry pending...' })).toBeDisabled();

			stores.__setPageId('job_43');
			await waitFor(() => expect(mockFetchJob).toHaveBeenCalledWith('job_43'));
			// No retry was asked on this job: its pending read blocks Start, and nothing reads "Retry pending...".
			expect(await screen.findByRole('button', { name: 'Start rip' })).toBeDisabled();
			expect(screen.queryByRole('button', { name: /Retry/ })).not.toBeInTheDocument();
		} finally {
			stores.__setPageId('job_42');
		}
	});

	it('Retry title read reloads the job once', async () => {
		mockFetchJob.mockResolvedValue(reviewJob({}, { titles_read: { state: 'failed' } }));
		renderComponent(Page);
		const retry = await screen.findByRole('button', { name: 'Retry title read' });
		await settle();
		const before = mockFetchJob.mock.calls.length;
		await fireEvent.click(retry);
		await waitFor(() => expect(retryTitlesRead).toHaveBeenCalledWith('job_42'));
		await settle();
		expect(mockFetchJob.mock.calls.length - before).toBe(1);
	});

	it('a ripped disc with no identity gets the warning banner, whose Search opens the Title tab', async () => {
		mockFetchJob.mockResolvedValue(
			reviewJob({
				status: 'ripped_awaiting_identify',
				title: 'MY_DISC',
				metadata_json: { flags: { unidentified: true } }
			})
		);
		renderComponent(Page);
		const banner = await screen.findByRole('region', { name: 'Ripped, but not identified' });
		expect(banner).toHaveClass('banner-warning');
		expect(banner).toHaveTextContent('Search for the title so the files can be named and filed.');
		expect(screen.getByRole('tab', { name: 'Disc' })).toHaveAttribute('aria-selected', 'true');
		await fireEvent.click(within(banner).getByRole('button', { name: 'Search' }));
		await waitFor(() => expect(screen.getByRole('tab', { name: 'Title' })).toHaveAttribute('aria-selected', 'true'));
	});

	it('Search again opens the Title tab', async () => {
		mockFetchJob.mockResolvedValue(reviewJob());
		renderComponent(Page);
		expect(await screen.findByRole('tab', { name: 'Disc' })).toHaveAttribute('aria-selected', 'true');
		await fireEvent.click(await screen.findByRole('button', { name: 'Search again' }));
		await waitFor(() => expect(screen.getByRole('tab', { name: 'Title' })).toHaveAttribute('aria-selected', 'true'));
	});

	it('the Versions switch saves the policy and reloads the job', async () => {
		mockFetchJob.mockResolvedValue(reviewJob({}, { tracks: bladeRunnerTracks() }));
		renderComponent(Page);
		const group = await screen.findByRole('radiogroup', { name: 'Versions to rip' });
		await settle();
		const before = mockFetchJob.mock.calls.length;
		await fireEvent.click(within(group).getByRole('radio', { name: 'Every version' }));
		await waitFor(() => expect(patchJob).toHaveBeenCalledWith('job_42', { tick_one_version: false }));
		await waitFor(() => expect(mockFetchJob.mock.calls.length).toBeGreaterThan(before));
	});

	it.each([
		['a picked method', 'Single titles', 'per_title'],
		['Use the settings', 'Use the settings', null]
	] as const)('the Rip line saves %s for this disc and reloads the job', async (_, control, method) => {
		const own = { flags: { rip_method_overridden: true } } as never;
		mockFetchJob.mockResolvedValue(reviewJob({ rip_plan: plan('mkv_all'), metadata_json: own }));
		renderComponent(Page);
		await fireEvent.click(await screen.findByRole('button', { name: 'Change how this disc rips' }));
		await settle();
		const before = mockFetchJob.mock.calls.length;
		await fireEvent.click(screen.getByRole(method ? 'radio' : 'button', { name: control }));
		await waitFor(() => expect(patchJob).toHaveBeenCalledWith('job_42', { rip_method: method }));
		await waitFor(() => expect(mockFetchJob.mock.calls.length).toBeGreaterThan(before));
	});

	it('a viewer who is not an admin sees the review facts and tables without the editors', async () => {
		const auth = authStore as unknown as { __setRole: (r: string | null) => void };
		auth.__setRole('guest');
		try {
			mockFetchJob.mockResolvedValue(reviewJob({ tick_one_version: true }, { tracks: bladeRunnerTracks() }));
			renderComponent(Page);
			const versions = await screen.findByTestId('versions-row');
			expect(versions).toHaveTextContent('One per film');
			expect(screen.getByTestId('session-row')).toBeInTheDocument();
			expect(screen.getAllByRole('columnheader', { name: 'Category' }).length).toBeGreaterThan(0);
			expect(screen.queryByRole('radiogroup', { name: 'Versions to rip' })).not.toBeInTheDocument();
			expect(screen.queryByRole('button', { name: 'Start rip' })).not.toBeInTheDocument();
			expect(screen.queryByRole('button', { name: 'Change' })).not.toBeInTheDocument();
			expect(screen.queryByTitle('Pause timer')).not.toBeInTheDocument();
		} finally {
			auth.__setRole('admin');
		}
	});

	it('pauses the countdown from the status bar, and shows and dismisses a failure', async () => {
		mockFetchJob.mockResolvedValue(reviewJob());
		renderComponent(Page);
		await fireEvent.click(await screen.findByRole('button', { name: 'Pause timer' }));
		await waitFor(() => expect(pauseWaitingJob).toHaveBeenCalledWith('job_42', true));
		vi.mocked(pauseWaitingJob).mockRejectedValueOnce(new Error('ripper is away'));
		await fireEvent.click(screen.getByRole('button', { name: 'Pause timer' }));
		const alert = await screen.findByRole('alert');
		expect(alert).toHaveTextContent('ripper is away');
		await fireEvent.click(within(alert).getByRole('button', { name: 'Dismiss error' }));
		expect(screen.queryByRole('alert')).not.toBeInTheDocument();
	});

	it('resumes a paused countdown from the status bar', async () => {
		mockFetchJob.mockResolvedValue(reviewJob({ manual_pause: true }));
		renderComponent(Page);
		await fireEvent.click(await screen.findByRole('button', { name: 'Resume timer' }));
		await waitFor(() => expect(pauseWaitingJob).toHaveBeenCalledWith('job_42', false));
	});

	it('gives a viewer who is not an admin no way to resume a paused countdown', async () => {
		const auth = authStore as unknown as { __setRole: (r: string | null) => void };
		auth.__setRole('guest');
		try {
			mockFetchJob.mockResolvedValue(reviewJob({ manual_pause: true }));
			renderComponent(Page);
			expect(await screen.findByRole('region', { name: /^Ready/ })).toBeInTheDocument();
			expect(screen.queryByRole('button', { name: /timer/ })).not.toBeInTheDocument();
		} finally {
			auth.__setRole('admin');
		}
	});

	it.each([
		['a running', {}],
		['a paused', { manual_pause: true }]
	])('offers no pause or resume on %s countdown while ripping is off for every disc', async (_name, job) => {
		dashboard.update((d) => ({ ...d, ripping_enabled: false }));
		try {
			mockFetchJob.mockResolvedValue(reviewJob(job));
			renderComponent(Page);
			expect(await screen.findByRole('region', { name: /^Ready/ })).toBeInTheDocument();
			expect(screen.queryByRole('button', { name: /timer/ })).not.toBeInTheDocument();
		} finally {
			dashboard.update((d) => ({ ...d, ripping_enabled: true }));
		}
	});

	it('says the earlier rip is gone when its job was deleted', async () => {
		mockFetchJob.mockResolvedValue(reviewJob({ metadata_json: { previously_ripped: { job_id: 'job_9' } } }));
		renderComponent(Page);
		expect(await screen.findByRole('region', { name: /Already ripped/ })).toHaveTextContent(
			'Ripped before, but that job has since been deleted.'
		);
	});

	it('notes the earlier rip of the disc', async () => {
		mockFetchJob.mockResolvedValue(
			reviewJob(
				{ metadata_json: { previously_ripped: { job_id: 'job_9' } } },
				{
					previous_rip: {
						job_id: 'job_9',
						title: 'Test Movie',
						year: 2024,
						status: 'ripped',
						ripped_at: null,
						outputs_present: true
					}
				}
			)
		);
		renderComponent(Page);
		const banner = await screen.findByRole('region', { name: /Already ripped/ });
		expect(banner).toHaveTextContent('Ripped as Test Movie.');
		expect(within(banner).getByRole('link')).toHaveAttribute('href', '/jobs/job_9');
	});

	it('reloads the job once a title rip is cancelled', async () => {
		mockFetchJob.mockResolvedValue(
			reviewJob(
				{ status: 'ripping' },
				{ tracks: [createTrack({ id: 'trk_1', index: 1, status: 'in_progress', can_cancel_rip: true })] }
			)
		);
		renderComponent(Page);
		await fireEvent.click(await screen.findByRole('button', { name: 'Cancel' }));
		const loads = mockFetchJob.mock.calls.length;
		await fireEvent.click(screen.getByRole('button', { name: 'Cancel rip' }));
		await waitFor(() => expect(cancelTrackRip).toHaveBeenCalledWith('job_42', 'trk_1'));
		await waitFor(() => expect(mockFetchJob.mock.calls.length).toBe(loads + 1));
	});

	it("the countdown runs for the dashboard's review wait", async () => {
		const original = get(dashboard).review_wait_seconds;
		dashboard.update((d) => ({ ...d, review_wait_seconds: 300 }));
		try {
			mockFetchJob.mockResolvedValue(reviewJob());
			renderComponent(Page);
			expect(await screen.findByText(/^(5m 00s|4m 5\ds)$/)).toBeInTheDocument();
		} finally {
			dashboard.update((d) => ({ ...d, review_wait_seconds: original }));
		}
	});
});
