import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { heldReport } from '$lib/__fixtures__/identify-report';
import { renderComponent, screen, cleanup, waitFor, fireEvent, within } from '$lib/testing/render';
import Page from '../[id]/+page.svelte';
import { createDecision, createJob, createTrack } from '$lib/__fixtures__/job';
import type {
	ApplySessionResponse,
	JobDetailView,
	JobView,
	NamingPreviewItem,
	SessionView,
	TrackView
} from '$lib/types/api.gen';

// --- Mocks, modelled on [id]/page.test.ts ---

const mockGoto = vi.fn();
vi.mock('$app/navigation', () => ({ goto: (...args: unknown[]) => mockGoto(...args) }));

vi.mock('$app/stores', async () => {
	const { writable } = await import('svelte/store');
	const _page = writable<{ params: { id?: string } }>({ params: { id: 'job_42' } });
	return {
		page: { subscribe: _page.subscribe },
		// Test-only helper: simulate client-side navigation to another job.
		__setPageId: (id: string | undefined) => _page.set({ params: id === undefined ? {} : { id } })
	};
});

vi.mock('$lib/stores/auth', async () => {
	const { derived, writable } = await import('svelte/store');
	const _role = writable<string | null>('admin');
	return {
		role: { subscribe: _role.subscribe },
		isAdmin: derived(_role, (r) => r === 'admin'),
		// Test-only helper - not part of the real module's public API.
		__setRole: (r: string | null) => _role.set(r)
	};
});

vi.mock('$lib/api/jobs', () => ({
	fetchMatchDetails: vi.fn(() => Promise.resolve({ candidates: [] })),
	fetchJob: vi.fn(),
	fetchNamingPreview: vi.fn(),
	updateTrack: vi.fn(),
	clearTrackTitle: vi.fn(),
	resolveJob: vi.fn(),
	acceptIdentitySuggestion: vi.fn(),
	applySession: vi.fn(),
	withdrawParkedSession: vi.fn(),
	searchMetadata: vi.fn(),
	fetchMediaDetail: vi.fn(),
	updateJobTitle: vi.fn(),
	searchMusicMetadata: vi.fn(),
	fetchMusicDetail: vi.fn(),
	setJobMediaType: vi.fn(),
	abandonJob: vi.fn(),
	deleteJob: vi.fn(),
	ripAgain: vi.fn()
}));

vi.mock('$lib/api/identity', () => ({
	fetchIdentity: vi.fn(() => new Promise(() => {})),
	matchIdentity: vi.fn(() => new Promise(() => {})),
	unpinIdentity: vi.fn(() => new Promise(() => {})),
	clearEpisodeMatch: vi.fn(() => new Promise(() => {})),
	fetchSeasons: vi.fn(() => new Promise(() => {})),
	fetchEpisodes: vi.fn(() => new Promise(() => {}))
}));

vi.mock('$lib/api/sessions', () => ({ fetchSessions: vi.fn() }));
vi.mock('$lib/api/rip-presets', () => ({ fetchRipPresets: vi.fn(() => Promise.resolve([])) }));
vi.mock('$lib/api/transcode-presets', () => ({ fetchTranscodePresets: vi.fn(() => Promise.resolve([])) }));

vi.mock('$lib/api/logs', () => ({
	fetchStructuredLogContent: vi.fn(() => Promise.resolve({ entries: [] })),
	fetchStructuredTranscoderLogContent: vi.fn(() => Promise.resolve({ entries: [] })),
	fetchTranscoderLogForArmJob: vi.fn(() => Promise.resolve({ found: false })),
	fetchLogContent: vi.fn(() => Promise.resolve({ content: '' })),
	fetchJobLog: vi.fn(() => Promise.resolve([])),
	jobLogDownloadUrl: (id: string) => `/api/logs/${id}.zip`
}));

vi.mock('$lib/api/ws', () => ({
	wsClient: { subscribe: vi.fn(() => vi.fn()), start: vi.fn(), stop: vi.fn() }
}));

vi.mock('$lib/api/settings', () => ({
	fetchSettings: vi.fn(() => Promise.resolve({ transcoder_config: { config: {} } }))
}));

type RipperListener = (jobIds: Set<string>, eventTypes: Map<string, Set<string>>) => void;
vi.mock('$lib/stores/ripper-events.svelte', () => ({
	startRipperEvents: vi.fn(),
	onRipperEvent: (fn: RipperListener) => {
		void fn;
		return () => {};
	}
}));

import {
	fetchJob,
	fetchNamingPreview,
	updateTrack,
	resolveJob,
	acceptIdentitySuggestion,
	applySession,
	withdrawParkedSession,
	searchMetadata,
	updateJobTitle,
	searchMusicMetadata,
	fetchMusicDetail,
	setJobMediaType,
	deleteJob,
	ripAgain
} from '$lib/api/jobs';
import { fetchSessions } from '$lib/api/sessions';
import { fetchIdentity, clearEpisodeMatch } from '$lib/api/identity';
import { wsClient } from '$lib/api/ws';
import { ApiError } from '$lib/api/client';
import * as authStore from '$lib/stores/auth';
import * as storesModule from '$app/stores';
import { jobProgress } from '$lib/jobs/progress';
import { EMPTY_LIVE } from '$lib/stores/job-live.svelte';

const mockFetchJob = vi.mocked(fetchJob);
const mockPreview = vi.mocked(fetchNamingPreview);
const mockUpdateTrack = vi.mocked(updateTrack);
const mockResolve = vi.mocked(resolveJob);

const setRole = (authStore as unknown as { __setRole: (r: string | null) => void }).__setRole;
const setPageId = (storesModule as unknown as { __setPageId: (id: string | undefined) => void }).__setPageId;

const JOB = 'job_42';

function detailOf(job: Partial<JobView> = {}, tracks?: TrackView[], extra: Partial<JobDetailView> = {}): JobDetailView {
	return {
		job: createJob({ id: JOB, title: 'Test Movie', year: 2024, status: 'ripped', disc_type: 'bluray', ...job }),
		tracks: tracks ?? [createTrack({ id: 'trk_1', status: 'done' })],
		fingerprints: [],
		titles_read: { state: 'ready' },
		decision: createDecision(),
		...extra
	};
}

function tvDetail(job: Partial<JobView> = {}, tracks?: TrackView[]): JobDetailView {
	return detailOf({ media_type: 'tv', has_series: true, ...job }, tracks);
}

function previewItem(trackId: string, outputName: string): NamingPreviewItem {
	return {
		track_id: trackId,
		track_number: 1,
		output_path: `Dir/${outputName}`,
		output_dir: 'Dir',
		output_name: outputName
	};
}

function previewOf(...items: NamingPreviewItem[]) {
	return { routed: true, job_output_dir: 'Dir', job_output_name: 'Dir', items };
}

function loadJobPage(detail: JobDetailView = detailOf()) {
	mockFetchJob.mockResolvedValue(detail);
	return renderComponent(Page);
}

// The title, followed by "not matched yet" on a job with no match.
const heading = (name: string) => screen.findByRole('heading', { name: new RegExp(`^${name}( not matched yet)?$`) });
const tab = (name: string) => screen.findByRole('tab', { name });
// A fact's value in the facts panel: the dd after the dt that names it.
const factValue = (label: string) =>
	Array.from(document.querySelectorAll('.fact-columns-row > dt')).find((dt) => dt.textContent === label)
		?.nextElementSibling as HTMLElement | undefined;

async function openTab(name: string) {
	await fireEvent.click(await tab(name));
}

function trackRows(): HTMLElement[] {
	return Array.from(document.querySelectorAll<HTMLElement>('tbody tr.table-row'));
}

function cellOf(row: HTMLElement, label: string): HTMLElement {
	return row.querySelector(`[data-label="${label}"]`) as HTMLElement;
}
const titleButtonOf = (row: HTMLElement) => within(cellOf(row, 'Title')).getByRole('button');
const ripBoxOf = (row: HTMLElement) => within(cellOf(row, 'Rip')).getByRole('checkbox') as HTMLInputElement;

// The category select's options and the playlist line are not part of a cell's own text.
const text = (el: HTMLElement) => {
	const copy = el.cloneNode(true) as HTMLElement;
	copy
		.querySelectorAll('[data-testid="track-category-select"], [data-testid="track-playlist"]')
		.forEach((n) => n.remove());
	return (copy.textContent ?? '').replace(/\s+/g, ' ').trim();
};

// A held identify suggestion: the banner's "Use this title" resolves the job.
function heldDetail(): JobDetailView {
	return detailOf({
		status: 'awaiting_review',
		title: 'MY_DISC',
		metadata_json: {
			identify_report: heldReport({ provider: 'tmdb', title: 'Iron Man', year: 2008, kind: 'movie', poster_url: null }),
			flags: { unidentified: true }
		} as never
	});
}

beforeEach(() => {
	vi.resetAllMocks();
	mockFetchJob.mockResolvedValue(detailOf());
	mockPreview.mockResolvedValue(previewOf());
	mockUpdateTrack.mockResolvedValue(undefined as never);
	mockResolve.mockResolvedValue({ job: createJob({ id: JOB }), fan_out: [] } as never);
	vi.mocked(acceptIdentitySuggestion).mockResolvedValue({ job: createJob({ id: JOB }), fan_out: [] } as never);
	vi.mocked(fetchSessions).mockResolvedValue([]);
	vi.mocked(wsClient.subscribe).mockImplementation(() => vi.fn());
});

afterEach(() => {
	cleanup();
	vi.useRealTimers();
	setRole('admin');
	setPageId(JOB);
});

describe('loading', () => {
	it('shows the skeleton on the first load and the detail once it arrives', async () => {
		let resolve!: (d: JobDetailView) => void;
		mockFetchJob.mockReturnValue(new Promise((r) => (resolve = r)));
		renderComponent(Page);
		expect(document.querySelector('.skeleton-card-lines')).not.toBeNull();
		expect(screen.queryByRole('heading', { name: 'Test Movie' })).not.toBeInTheDocument();
		resolve(detailOf());
		await heading('Test Movie');
		expect(document.querySelector('.skeleton-card-lines')).toBeNull();
	});

	it('swaps a poll refresh in place without showing the skeleton again', async () => {
		vi.useFakeTimers({ shouldAdvanceTime: true });
		mockFetchJob.mockResolvedValueOnce(detailOf({ status: 'ripping' }));
		let resolve!: (d: JobDetailView) => void;
		mockFetchJob.mockReturnValueOnce(new Promise((r) => (resolve = r)));
		renderComponent(Page);
		await heading('Test Movie');
		await vi.advanceTimersByTimeAsync(5000);
		await waitFor(() => expect(mockFetchJob).toHaveBeenCalledTimes(2));
		expect(screen.getByRole('heading', { name: 'Test Movie' })).toBeInTheDocument();
		expect(document.querySelector('.skeleton-card-lines')).toBeNull();
		resolve(detailOf({ status: 'ripping', title: 'Renamed' }));
		await heading('Renamed');
		expect(document.querySelector('.skeleton-card-lines')).toBeNull();
	});

	it('shows the message of an Error the load fails with', async () => {
		mockFetchJob.mockRejectedValue(new Error('boom'));
		renderComponent(Page);
		expect(await screen.findByText('Failed to load: boom')).toBeInTheDocument();
		expect(mockGoto).not.toHaveBeenCalled();
	});

	it('shows a generic message when the load fails with something that is not an Error', async () => {
		mockFetchJob.mockRejectedValue('nope');
		renderComponent(Page);
		expect(await screen.findByText('Failed to load: Failed to load job')).toBeInTheDocument();
	});

	it('redirects home when the Backend answers 404 for the job', async () => {
		mockFetchJob.mockRejectedValue(new ApiError(404, 'unknown job_id: job_1', null));
		renderComponent(Page);
		await waitFor(() => expect(mockGoto).toHaveBeenCalledWith('/'));
	});

	it('shows a plain Error whose message mentions 404 instead of redirecting', async () => {
		mockFetchJob.mockRejectedValue(new Error('Request for job failed (404)'));
		renderComponent(Page);
		expect(await screen.findByText('Failed to load: Request for job failed (404)')).toBeInTheDocument();
		expect(mockGoto).not.toHaveBeenCalled();
	});

	it('does not redirect for a 404 that is not an Error object', async () => {
		mockFetchJob.mockRejectedValue('404 Not Found');
		renderComponent(Page);
		expect(await screen.findByText('Failed to load: Failed to load job')).toBeInTheDocument();
		expect(mockGoto).not.toHaveBeenCalled();
	});
});

describe('naming preview', () => {
	it('shows the previewed output name against its track', async () => {
		mockPreview.mockResolvedValue(previewOf(previewItem('trk_1', 'Test Movie (2024).mkv')));
		loadJobPage();
		await screen.findByText(/^1 title on the disc/);
		const cell = cellOf(trackRows()[0], 'Filename');
		expect(text(cell)).toBe('Test Movie (2024).mkv');
		expect(cell).toHaveAttribute('title', 'Test Movie (2024).mkv');
	});

	it('no routed session marks the job unrouted: the next five polls skip the preview and the sixth asks again', async () => {
		vi.useFakeTimers({ shouldAdvanceTime: true });
		mockFetchJob.mockResolvedValue(detailOf({ status: 'ripping' }));
		mockPreview.mockResolvedValue({ routed: false, job_output_dir: '', job_output_name: '', items: [] });
		renderComponent(Page);
		await waitFor(() => expect(mockPreview).toHaveBeenCalledTimes(1));
		await vi.advanceTimersByTimeAsync(25_000);
		expect(mockFetchJob).toHaveBeenCalledTimes(6);
		expect(mockPreview).toHaveBeenCalledTimes(1);
		await vi.advanceTimersByTimeAsync(5_000);
		expect(mockFetchJob).toHaveBeenCalledTimes(7);
		expect(mockPreview).toHaveBeenCalledTimes(2);
	});

	it('no routed session shows a note above the tracks, not an error', async () => {
		mockPreview.mockResolvedValue({ routed: false, job_output_dir: '', job_output_name: '', items: [] });
		loadJobPage();
		await screen.findByText(/^1 title on the disc/);
		const note = (await screen.findByText(/No session is routed to this job yet/)).closest('.alert')!;
		expect(note).toHaveClass('alert', 'alert-info');
		expect(screen.queryByRole('alert')).not.toBeInTheDocument();
	});

	it('a failure clears the items and the next poll asks again', async () => {
		vi.useFakeTimers({ shouldAdvanceTime: true });
		mockFetchJob.mockResolvedValue(detailOf({ status: 'ripping' }));
		mockPreview.mockResolvedValueOnce(previewOf(previewItem('trk_1', 'Named.mkv')));
		mockPreview.mockRejectedValue(new Error('preview blip'));
		renderComponent(Page);
		await screen.findByText('Named.mkv');
		await vi.advanceTimersByTimeAsync(5_000);
		await waitFor(() => expect(mockPreview).toHaveBeenCalledTimes(2));
		await waitFor(() => expect(screen.queryByText('Named.mkv')).not.toBeInTheDocument());
		expect(text(cellOf(trackRows()[0], 'Filename'))).toBe('-');
		await vi.advanceTimersByTimeAsync(5_000);
		expect(mockPreview).toHaveBeenCalledTimes(3);
	});

	it('an explicit reload asks even while the job is marked unrouted', async () => {
		mockPreview.mockResolvedValue({ routed: false, job_output_dir: '', job_output_name: '', items: [] });
		loadJobPage();
		await screen.findByText(/^1 title on the disc/);
		expect(mockPreview).toHaveBeenCalledTimes(1);
		await fireEvent.click(ripBoxOf(trackRows()[0]));
		await waitFor(() => expect(mockPreview).toHaveBeenCalledTimes(2));
	});
});

describe('header', () => {
	it('shows the year in the facts, and no status badge in the title row', async () => {
		loadJobPage();
		await heading('Test Movie');
		expect(factValue('Year')).toHaveTextContent('2024');
		expect(document.querySelector('.job-title-row .badge')).toBeNull();
	});

	it('omits the year when the job has none', async () => {
		loadJobPage(detailOf({ year: null }));
		await heading('Test Movie');
		expect(document.querySelector('.job-detail-year')).toBeNull();
	});

	it('links the IMDb id in the facts for a video disc but not for a CD', async () => {
		const md = { identity: { external_ids: { imdb: 'tt1234567' } } };
		loadJobPage(detailOf({ metadata_json: md as never }));
		await heading('Test Movie');
		const link = factValue('IMDb')!.querySelector('a')!;
		expect(link).toHaveAttribute('href', 'https://www.imdb.com/title/tt1234567/');
		expect(link).toHaveAttribute('target', '_blank');
		cleanup();
		loadJobPage(detailOf({ disc_type: 'cd', metadata_json: md as never }));
		await heading('Test Movie');
		expect(factValue('IMDb')).toBeUndefined();
	});

	it('renders no Multi-Title or source badge, whatever provider_raw carries', async () => {
		loadJobPage(
			detailOf({ metadata_json: { provider_raw: { arm_server: { multi_title: true, source_type: 'iso' } } } as never })
		);
		await heading('Test Movie');
		expect(screen.queryByText('Multi-Title')).not.toBeInTheDocument();
		expect(document.querySelector('.job-detail-source-badge')).toBeNull();
	});

	it('shows an admin the Movie | TV switch, Apply session and the job actions', async () => {
		loadJobPage();
		expect(await screen.findByRole('radiogroup', { name: 'Media type' })).toBeInTheDocument();
		// Apply session sits in the Ripped banner, not the heading
		expect(screen.getByRole('button', { name: 'Apply session' })).toBeInTheDocument();
		expect(screen.queryByTestId('apply-open')).toBeNull();
		expect(screen.getByRole('button', { name: 'Delete' })).toBeInTheDocument();
		expect(screen.queryByTestId('media-type-text')).not.toBeInTheDocument();
	});

	it('shows a non-admin the type as text and none of the write controls', async () => {
		setRole('guest');
		loadJobPage();
		await heading('Test Movie');
		expect(factValue('Type')).toHaveTextContent('Movie');
		expect(screen.queryByRole('radiogroup', { name: 'Media type' })).not.toBeInTheDocument();
		expect(screen.queryByTestId('apply-open')).not.toBeInTheDocument();
		expect(screen.queryByRole('button', { name: 'Delete' })).not.toBeInTheDocument();
		expect(screen.queryByRole('button', { name: 'Edit Title' })).not.toBeInTheDocument();
	});

	it('does not show the media type text for a CD', async () => {
		setRole('guest');
		loadJobPage(detailOf({ disc_type: 'cd' }));
		await heading('Test Movie');
		expect(screen.queryByTestId('media-type-text')).not.toBeInTheDocument();
	});

	it.each([
		['a CD that already has an identity', { disc_type: 'cd' }],
		['a disc awaiting an identity', { status: 'awaiting_user_id' }]
	] as const)('has no identify dialog button on %s', async (_label, job) => {
		loadJobPage(detailOf(job));
		await heading('Test Movie');
		expect(screen.queryByTestId('identify-open')).not.toBeInTheDocument();
	});

	it('hides Apply session and Identify when the job cannot be applied or resolved', async () => {
		loadJobPage(detailOf({ status: 'ripping' }));
		await heading('Test Movie');
		expect(screen.queryByTestId('apply-open')).not.toBeInTheDocument();
		expect(screen.queryByTestId('identify-open')).not.toBeInTheDocument();
	});

	it('does not show the identity suggestion banner without a held suggestion', async () => {
		loadJobPage();
		await heading('Test Movie');
		expect(screen.queryByTestId('identity-suggestion')).not.toBeInTheDocument();
	});

	it('shows the identity suggestion banner in the header', async () => {
		loadJobPage(heldDetail());
		const banner = await screen.findByTestId('identity-suggestion');
		expect(banner.closest('.job-detail-header-card')).not.toBeNull();
		expect(screen.getByText('Iron Man (2008), from TMDb')).toBeInTheDocument();
	});

	it('shows Untitled for a job with no title', async () => {
		loadJobPage(detailOf({ title: null }));
		expect(await screen.findByRole('heading', { name: /^Untitled/ })).toBeInTheDocument();
		expect(document.querySelector('.job-detail-breadcrumb-current')).toHaveTextContent('Untitled');
	});

	it('closes the apply session dialog from its backdrop', async () => {
		loadJobPage();
		await fireEvent.click(await screen.findByRole('button', { name: 'Apply session' }));
		await screen.findByTestId('apply-session-select');
		await fireEvent.click(screen.getByRole('button', { name: 'Close dialog' }));
		await waitFor(() => expect(screen.queryByTestId('apply-session-select')).not.toBeInTheDocument());
	});
});

describe('job actions', () => {
	it('Delete sends the user home', async () => {
		vi.mocked(deleteJob).mockResolvedValue(undefined as never);
		loadJobPage();
		await fireEvent.click(await screen.findByRole('button', { name: 'Delete' }));
		await fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Delete' }));
		await waitFor(() => expect(mockGoto).toHaveBeenCalledWith('/'));
		expect(deleteJob).toHaveBeenCalledWith(JOB, null);
	});

	it('Rip again reloads the job', async () => {
		vi.mocked(ripAgain).mockResolvedValue({ started_job_id: null } as never);
		loadJobPage();
		await fireEvent.click(await screen.findByRole('button', { name: 'Rip again' }));
		await waitFor(() => expect(mockFetchJob).toHaveBeenCalledTimes(2));
	});
});

describe('metadata grid', () => {
	it('renders an external id as a link and the other facts as plain values', async () => {
		loadJobPage(
			detailOf({ metadata_json: { identity: { external_ids: { tmdb: '603', tmdb_kind: 'movie' } } } as never })
		);
		await heading('Test Movie');
		const link = screen.getByRole('link', { name: '603' });
		expect(link).toHaveAttribute('href', 'https://www.themoviedb.org/movie/603');
		expect(link).toHaveAttribute('target', '_blank');
		const discType = factValue('Disc Type')!;
		expect(discType).toHaveTextContent('Blu-ray');
		expect(discType.querySelector('a')).toBeNull();
	});

	it('titles a monospaced plain value with itself', async () => {
		loadJobPage();
		await heading('Test Movie');
		const mono = document.querySelector('.fact-columns-row .truncate') as HTMLElement;
		expect(mono).not.toBeNull();
		expect(mono.getAttribute('title')).toBe(text(mono));
	});

	it('lays the facts out in columns with no empty rows', async () => {
		loadJobPage();
		await heading('Test Movie');
		expect(document.querySelectorAll('dl.fact-columns-group').length).toBeGreaterThanOrEqual(2);
		const terms = Array.from(document.querySelectorAll('.fact-columns-row > dt'));
		expect(terms.every((dt) => dt.textContent!.trim() !== '')).toBe(true);
	});

	it("shows the job's poster under its title, or under Poster for a job with no title", async () => {
		loadJobPage(detailOf({ poster_url: 'https://example.test/p.jpg' }));
		await heading('Test Movie');
		expect(screen.getByRole('img', { name: 'Test Movie' })).toHaveClass('fact-columns-poster');
		expect(screen.queryByText('No poster yet')).toBeNull();
		cleanup();
		loadJobPage(detailOf({ poster_url: 'https://example.test/p.jpg', title: null }));
		expect(await screen.findByRole('img', { name: 'Poster' })).toHaveClass('fact-columns-poster');
	});

	it('says No poster yet when the job has no poster', async () => {
		loadJobPage(detailOf({ poster_url: null, poster_url_manual: null, poster_url_auto: null } as never));
		await heading('Test Movie');
		expect(screen.getByText('No poster yet')).toHaveClass('fact-columns-poster');
	});

	it('edits Year, Season, Disc # and Disc total in place for an admin, as number inputs', async () => {
		loadJobPage(tvDetail());
		await heading('Test Movie');
		for (const label of ['Year', 'Season', 'Disc #', 'Disc total']) {
			await fireEvent.click(screen.getByRole('button', { name: `Edit ${label}` }));
			expect(screen.getByLabelText(label)).toHaveAttribute('type', 'number');
			await fireEvent.keyDown(screen.getByLabelText(label), { key: 'Escape' });
		}
		await fireEvent.click(screen.getByRole('button', { name: 'Edit Title' }));
		expect(screen.getByLabelText('Title')).toHaveAttribute('type', 'text');
	});

	it('shows the editable facts as plain text to a non-admin', async () => {
		setRole('guest');
		loadJobPage(tvDetail());
		await heading('Test Movie');
		expect(screen.queryByRole('button', { name: 'Edit Year' })).not.toBeInTheDocument();
		expect(within(screen.getByTestId('fact-year')).getByText('2024')).toBeInTheDocument();
	});

	it('does not let a job that cannot be resolved edit its facts', async () => {
		loadJobPage(detailOf({ status: 'ripping' }));
		await heading('Test Movie');
		expect(screen.queryByRole('button', { name: 'Edit Year' })).not.toBeInTheDocument();
		expect(screen.queryByRole('button', { name: 'Edit Title' })).not.toBeInTheDocument();
	});

	describe('saving a fact', () => {
		async function typeAndEnter(label: string, value: string) {
			await fireEvent.click(screen.getByRole('button', { name: `Edit ${label}` }));
			const input = screen.getByLabelText(label);
			await fireEvent.input(input, { target: { value } });
			await fireEvent.keyDown(input, { key: 'Enter' });
		}

		it('requires a title and does not call resolve without one', async () => {
			loadJobPage();
			await heading('Test Movie');
			await typeAndEnter('Title', '   ');
			expect(await screen.findByText('A title is required')).toBeInTheDocument();
			expect(mockResolve).not.toHaveBeenCalled();
		});

		it('restates the identity when the title changes, trimming it and keeping the year', async () => {
			loadJobPage();
			await heading('Test Movie');
			await typeAndEnter('Title', '  Renamed  ');
			await waitFor(() => expect(mockResolve).toHaveBeenCalledWith(JOB, { title: 'Renamed', year: 2024 }));
			await waitFor(() => expect(mockFetchJob).toHaveBeenCalledTimes(2));
		});

		it('restates the identity when the year changes, keeping the title', async () => {
			loadJobPage();
			await heading('Test Movie');
			await typeAndEnter('Year', '2020');
			await waitFor(() => expect(mockResolve).toHaveBeenCalledWith(JOB, { title: 'Test Movie', year: 2020 }));
		});

		it('clears the year when it is blanked', async () => {
			loadJobPage();
			await heading('Test Movie');
			await typeAndEnter('Year', '');
			await waitFor(() => expect(mockResolve).toHaveBeenCalledWith(JOB, { title: 'Test Movie', year: null }));
		});

		it('sends an empty title and a null year for a job that has neither', async () => {
			loadJobPage(tvDetail({ title: null, year: null }));
			await heading('Untitled');
			await typeAndEnter('Disc total', '2');
			await waitFor(() => expect(mockResolve).toHaveBeenCalledWith(JOB, { title: '', year: null, disc_total: 2 }));
		});

		it('clears a classification when a number is blanked', async () => {
			loadJobPage(tvDetail({ season: 2 }));
			await heading('Test Movie');
			await typeAndEnter('Season', '');
			await waitFor(() =>
				expect(mockResolve).toHaveBeenCalledWith(JOB, { title: 'Test Movie', year: 2024, season: null })
			);
		});

		it('starts the episode match when a TV season changes', async () => {
			mockResolve.mockResolvedValue({ job: createJob({ id: JOB, media_type: 'tv', season: 3 }) } as never);
			loadJobPage(tvDetail());
			await openTab('Episodes');
			await typeAndEnter('Season', '3');
			await waitFor(() =>
				expect(mockResolve).toHaveBeenCalledWith(JOB, { title: 'Test Movie', year: 2024, season: 3 })
			);
			expect(await screen.findByText('Matching episodes...')).toBeInTheDocument();
		});

		it('starts the episode match when a TV disc number changes', async () => {
			mockResolve.mockResolvedValue({ job: createJob({ id: JOB, media_type: 'tv', disc_number: 2 }) } as never);
			loadJobPage(tvDetail());
			await openTab('Episodes');
			await typeAndEnter('Disc #', '2');
			expect(await screen.findByText('Matching episodes...')).toBeInTheDocument();
		});

		it('does not start the episode match when a TV season stays the same', async () => {
			mockResolve.mockResolvedValue({ job: createJob({ id: JOB, media_type: 'tv', season: 2 }) } as never);
			loadJobPage(tvDetail({ season: 2 }));
			await openTab('Episodes');
			await typeAndEnter('Year', '2020');
			await waitFor(() => expect(mockFetchJob).toHaveBeenCalledTimes(2));
			expect(screen.queryByText('Matching episodes...')).not.toBeInTheDocument();
		});

		it('does not start the episode match when the response carries no job', async () => {
			mockResolve.mockResolvedValue(undefined as never);
			loadJobPage(tvDetail());
			await openTab('Episodes');
			await typeAndEnter('Season', '3');
			await waitFor(() => expect(mockFetchJob).toHaveBeenCalledTimes(2));
			expect(screen.queryByText('Matching episodes...')).not.toBeInTheDocument();
		});

		it('does not start the episode match for a movie, even if the season moved', async () => {
			mockResolve.mockResolvedValue({ job: createJob({ id: JOB, media_type: 'movie', season: 5 }) } as never);
			mockFetchJob.mockResolvedValueOnce(detailOf());
			mockFetchJob.mockResolvedValue(tvDetail());
			renderComponent(Page);
			await heading('Test Movie');
			await typeAndEnter('Year', '2020');
			await openTab('Episodes');
			expect(screen.queryByText('Matching episodes...')).not.toBeInTheDocument();
		});
	});
});

describe('title and episodes tabs', () => {
	it('shows the title search on a film job, with no Episodes tab', async () => {
		loadJobPage();
		await openTab('Title');
		expect(await tab('Title')).toHaveAttribute('aria-selected', 'true');
		expect(screen.getByRole('button', { name: 'Search' })).toBeInTheDocument();
		expect(screen.queryByRole('tab', { name: 'Episodes' })).not.toBeInTheDocument();
		await fireEvent.click(await tab('Disc'));
		expect(screen.queryByRole('button', { name: 'Search' })).not.toBeInTheDocument();
	});

	it('opens the title search on the movie sources for a movie job', async () => {
		loadJobPage();
		await openTab('Title');
		const select = screen.getByRole('combobox', { name: 'Search with' }) as HTMLSelectElement;
		expect(Array.from(select.options).map((o) => o.value)).toEqual(['tmdb', 'omdb']);
	});

	it('switches a TV job between the Title and Episodes tabs', async () => {
		loadJobPage(tvDetail());
		await openTab('Title');
		expect(await tab('Title')).toHaveAttribute('aria-selected', 'true');
		expect(screen.getByRole('combobox', { name: 'Search with' })).toBeInTheDocument();
		await openTab('Episodes');
		expect(await tab('Episodes')).toHaveAttribute('aria-selected', 'true');
		expect(screen.getByRole('region', { name: 'Match episodes' })).toBeInTheDocument();
		expect(screen.queryByRole('combobox', { name: 'Search with' })).not.toBeInTheDocument();
		await openTab('Title');
		expect(screen.queryByRole('region', { name: 'Match episodes' })).not.toBeInTheDocument();
	});

	it('opens the title search on the TV sources when the episode panel asks to search for the series', async () => {
		loadJobPage(detailOf({ media_type: 'tv', has_series: false }));
		await openTab('Episodes');
		await fireEvent.click(await screen.findByRole('button', { name: 'Search for the series' }));
		const select = screen.getByRole('combobox', { name: 'Search with' }) as HTMLSelectElement;
		expect(Array.from(select.options).map((o) => o.value)).toEqual(['tmdb', 'omdb', 'tvmaze', 'tvdb']);
		expect(await tab('Title')).toHaveAttribute('aria-selected', 'true');
	});

	it('reloads the job when the episode panel reports a change', async () => {
		vi.mocked(fetchIdentity).mockResolvedValue({
			sources: { 'placement:episode_runtime:tmdb': { status: 'ok' } },
			pin: {},
			tracks: [
				{
					track_id: 'trk_1',
					source_ref: 't00.mkv',
					role: 'episode',
					season: 1,
					episode_number: 1,
					episode_name: 'Ep 1',
					identity_provenance: { episode_number: 'placement:episode_runtime:tmdb' },
					proposals: { 'placement:episode_runtime:tmdb': { episode: 1, confidence: 0.9 } }
				}
			]
		} as never);
		vi.mocked(clearEpisodeMatch).mockResolvedValue({ sources: {}, pin: {}, tracks: [] });
		loadJobPage(tvDetail());
		await openTab('Episodes');
		await fireEvent.click(await screen.findByRole('button', { name: 'Clear episodes' }));
		await waitFor(() => expect(clearEpisodeMatch).toHaveBeenCalledWith(JOB));
		await waitFor(() => expect(mockFetchJob).toHaveBeenCalledTimes(2));
	});

	it('shows the music search on a CD', async () => {
		loadJobPage(detailOf({ disc_type: 'cd' }));
		await openTab('Title');
		expect(screen.getByPlaceholderText('Album or title...')).toBeInTheDocument();
		await fireEvent.click(await tab('Disc'));
		expect(screen.queryByPlaceholderText('Album or title...')).not.toBeInTheDocument();
	});

	it('offers no Episodes tab on a CD', async () => {
		loadJobPage(detailOf({ disc_type: 'cd', media_type: 'tv' }));
		expect(await tab('Title')).toBeInTheDocument();
		expect(screen.queryByRole('tab', { name: 'Episodes' })).not.toBeInTheDocument();
	});

	it('offers no Title or Episodes tab for a data disc', async () => {
		loadJobPage(detailOf({ disc_type: 'data' }));
		await heading('Test Movie');
		expect(screen.queryByRole('tab', { name: 'Title' })).not.toBeInTheDocument();
		expect(screen.queryByRole('tab', { name: 'Episodes' })).not.toBeInTheDocument();
	});

	it('offers no Title or Episodes tab while the job cannot be re-identified', async () => {
		loadJobPage(tvDetail({ status: 'ripping' }));
		await heading('Test Movie');
		expect(screen.queryByRole('tab', { name: 'Title' })).not.toBeInTheDocument();
		expect(screen.queryByRole('tab', { name: 'Episodes' })).not.toBeInTheDocument();
	});

	it('falls back to Disc when the job stops offering Title, and stays there when Title returns', async () => {
		vi.useFakeTimers({ shouldAdvanceTime: true });
		mockFetchJob.mockResolvedValueOnce(detailOf({ status: 'awaiting_review' }));
		mockFetchJob.mockResolvedValueOnce(detailOf({ status: 'ripping' }));
		mockFetchJob.mockResolvedValue(detailOf({ status: 'ripped' }));
		renderComponent(Page);
		await openTab('Title');
		await vi.advanceTimersByTimeAsync(5000);
		await waitFor(() => expect(screen.queryByRole('tab', { name: 'Title' })).not.toBeInTheDocument());
		expect(screen.getByRole('tab', { name: 'Disc' })).toHaveAttribute('aria-selected', 'true');
		await vi.advanceTimersByTimeAsync(5000);
		expect(await tab('Title')).toHaveAttribute('aria-selected', 'false');
		expect(screen.getByRole('tab', { name: 'Disc' })).toHaveAttribute('aria-selected', 'true');
	});

	describe('applying', () => {
		const matrix = { title: 'The Matrix', year: 1999, kind: 'movie', poster_url: null, provider_id: 'tt0133093' };

		async function searchAndUse() {
			await openTab('Title');
			await fireEvent.click(screen.getByRole('button', { name: 'Search' }));
			await screen.findByRole('heading', { name: 'The Matrix' });
			await fireEvent.click(screen.getByRole('button', { name: 'Use this match' }));
		}

		it('a movie match from the title search goes back to Disc and reloads the job', async () => {
			vi.mocked(searchMetadata).mockResolvedValue({ candidates: [matrix] });
			vi.mocked(updateJobTitle).mockResolvedValue(undefined as never);
			loadJobPage();
			await searchAndUse();
			await waitFor(() => expect(mockResolve).toHaveBeenCalled());
			await waitFor(async () => expect(await tab('Disc')).toHaveAttribute('aria-selected', 'true'));
			await waitFor(() => expect(mockFetchJob).toHaveBeenCalledTimes(2));
		});

		it('a series match opens episode matching, starts matching and reloads the job', async () => {
			vi.mocked(searchMetadata).mockResolvedValue({ candidates: [{ ...matrix, title: 'The Matrix', kind: 'tv' }] });
			vi.mocked(updateJobTitle).mockResolvedValue(undefined as never);
			mockFetchJob.mockResolvedValueOnce(detailOf());
			mockFetchJob.mockResolvedValue(tvDetail());
			renderComponent(Page);
			await searchAndUse();
			await waitFor(async () => expect(await tab('Episodes')).toHaveAttribute('aria-selected', 'true'));
			expect(screen.getByRole('region', { name: 'Match episodes' })).toBeInTheDocument();
			expect(await screen.findByText('Matching episodes...')).toBeInTheDocument();
			expect(mockFetchJob).toHaveBeenCalledTimes(2);
		});

		it('a CD match from the music search goes back to Disc and reloads the job', async () => {
			vi.mocked(searchMusicMetadata).mockResolvedValue({
				candidates: [{ title: 'Wall Remaster', year: 1979, kind: 'music', poster_url: null, provider_id: 'rel-1' }]
			});
			vi.mocked(fetchMusicDetail).mockResolvedValue({
				release_id: 'rel-1',
				title: 'The Wall',
				artist: 'Pink Floyd',
				year: 1979,
				poster_url: null,
				disc_count: 1,
				track_count: 1,
				tracks: [{ position: 1, title: 'In the Flesh?', length_ms: 213000, disc_number: 1 }]
			} as never);
			loadJobPage(detailOf({ disc_type: 'cd', title: 'The Wall' }));
			await openTab('Title');
			await fireEvent.click(screen.getByRole('button', { name: 'Search' }));
			await fireEvent.click(await screen.findByText('Wall Remaster'));
			await screen.findByText('In the Flesh?');
			await fireEvent.click(screen.getByRole('button', { name: 'Apply' }));
			await waitFor(() => expect(mockResolve).toHaveBeenCalled());
			await waitFor(() => expect(screen.queryByPlaceholderText('Album or title...')).not.toBeInTheDocument());
			expect(await tab('Disc')).toHaveAttribute('aria-selected', 'true');
			await waitFor(() => expect(mockFetchJob).toHaveBeenCalledTimes(2));
		});
	});

	describe('media type switch', () => {
		it('switching a movie job to TV starts matching and ends on the Episodes tab once the job reloads', async () => {
			vi.mocked(setJobMediaType).mockResolvedValue(createJob({ id: JOB, media_type: 'tv' }));
			mockFetchJob.mockResolvedValueOnce(detailOf());
			mockFetchJob.mockResolvedValue(tvDetail());
			renderComponent(Page);
			expect(screen.queryByRole('tab', { name: 'Episodes' })).not.toBeInTheDocument();
			await fireEvent.click(await screen.findByRole('radio', { name: 'TV' }));
			await waitFor(() => expect(screen.getByRole('region', { name: 'Match episodes' })).toBeInTheDocument());
			expect(await tab('Episodes')).toHaveAttribute('aria-selected', 'true');
			expect(screen.getByRole('tab', { name: 'Disc' })).toHaveAttribute('aria-selected', 'false');
			expect(await screen.findByText('Matching episodes...')).toBeInTheDocument();
		});

		it('switching to Movie stops matching, goes back to Disc and reloads the job', async () => {
			vi.mocked(setJobMediaType).mockResolvedValue(createJob({ id: JOB, media_type: 'movie' }));
			mockFetchJob.mockResolvedValueOnce(tvDetail());
			mockFetchJob.mockResolvedValue(detailOf());
			renderComponent(Page);
			await openTab('Episodes');
			await fireEvent.click(await screen.findByRole('radio', { name: 'Movie' }));
			await waitFor(async () => expect(await tab('Disc')).toHaveAttribute('aria-selected', 'true'));
			expect(screen.queryByRole('region', { name: 'Match episodes' })).not.toBeInTheDocument();
			expect(mockFetchJob).toHaveBeenCalledTimes(2);
		});
	});
});

describe('tabs', () => {
	it('opens on the Disc tab with the tracks', async () => {
		loadJobPage();
		expect(await tab('Disc')).toHaveAttribute('aria-selected', 'true');
		expect(screen.getByText(/^1 title on the disc/)).toBeInTheDocument();
		expect(screen.queryByText('Disc fingerprints')).not.toBeInTheDocument();
		expect(screen.queryByRole('button', { name: /^Log/ })).not.toBeInTheDocument();
	});

	it('puts the stage rail above the tab bar and the tab panel directly under it, labelled by the active tab', async () => {
		loadJobPage();
		await fireEvent.click(await tab('Log'));
		const tablist = screen.getByRole('tablist', { name: 'Job sections' });
		const panel = screen.getByRole('tabpanel');
		expect(tablist.nextElementSibling).toBe(panel);
		const rail = document.querySelector('.job-detail-lifecycle-card')!;
		expect(rail.compareDocumentPosition(tablist) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
		expect(panel).toHaveAccessibleName('Log');
		expect(screen.getByRole('tab', { name: 'Log' })).toHaveAttribute('aria-controls', panel.id);
	});

	it("puts the now panel under the stage rail, in place of the rail's readout line", async () => {
		loadJobPage();
		await heading('Test Movie');
		const card = document.querySelector('.job-detail-lifecycle-card')!;
		expect(card.querySelector('.stage-rail-readout')).toBeNull();
		const panel = within(card as HTMLElement).getByRole('status');
		expect(panel).toHaveClass('now-panel');
		expect(within(panel).getByText('Current step')).toBeInTheDocument();
	});

	it('Metadata tab shows fingerprints above the raw metadata', async () => {
		loadJobPage(
			detailOf({ metadata_json: { custom_key: 'custom value' } as never }, undefined, {
				fingerprints: [{ algo: 'crc64', value: 'ABCDEF0123456789' }]
			})
		);
		await fireEvent.click(await tab('Metadata'));
		const fingerprints = screen.getByText('Disc fingerprints');
		const raw = screen.getByRole('button', { name: 'Raw metadata' });
		expect(raw).toHaveAttribute('aria-expanded', 'true');
		expect(screen.getByText('custom_key')).toBeInTheDocument();
		expect(fingerprints.compareDocumentPosition(raw) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
		expect(screen.queryByText('Tracks (1)')).not.toBeInTheDocument();
	});

	it('Log tab shows the job log open', async () => {
		loadJobPage();
		await fireEvent.click(await tab('Log'));
		expect(screen.getByRole('button', { name: /^Log/ })).toHaveAttribute('aria-expanded', 'true');
		expect(screen.queryByText('Tracks (1)')).not.toBeInTheDocument();
	});

	it('Episodes tab on a TV job shows episode matching', async () => {
		loadJobPage(tvDetail());
		await openTab('Episodes');
		expect(screen.getByRole('region', { name: 'Match episodes' })).toBeInTheDocument();
		expect(screen.queryByRole('combobox', { name: 'Search with' })).not.toBeInTheDocument();
	});
});

describe('action note', () => {
	const session: SessionView = {
		id: 'ses_1',
		name: 'My Plex',
		media_type: 'movie',
		is_builtin: false,
		rip_preset_id: 'rpr_1',
		transcode_preset_id: null,
		output_path_template: '{title}/{title}.mkv',
		extras_templates: null,
		tick_one_version: true,
		overrides_json: null,
		music_tag_fields: [],
		music_cover_size: '500',
		music_cover_max_size: '2mb',
		music_genre_limit: '5',
		music_genre_min_usage: 90,
		remove_raw_on_complete: true,
		created_by_user_id: null,
		created_at: null,
		updated_at: null
	};

	// The fixtures below are partial responses; a parked apply lists its collisions (none here).
	async function applyVia(resp: object) {
		vi.mocked(fetchSessions).mockResolvedValue([session]);
		vi.mocked(applySession).mockResolvedValue({ collisions: [], ...resp } as unknown as ApplySessionResponse);
		await fireEvent.click(within(await screen.findByTestId('session-row')).getByRole('button', { name: 'Change' }));
		const select = await screen.findByTestId('apply-session-select');
		await waitFor(() => expect(select.querySelector('option[value="ses_1"]')).not.toBeNull());
		await fireEvent.change(select, { target: { value: 'ses_1' } });
		await waitFor(() => expect(screen.getByTestId('apply-session-apply')).not.toBeDisabled());
		await fireEvent.click(screen.getByTestId('apply-session-apply'));
	}

	const accept = async () => fireEvent.click(await screen.findByRole('button', { name: 'Use this title' }));
	const resumed = (n: number) =>
		vi.mocked(acceptIdentitySuggestion).mockResolvedValueOnce({
			job: createJob({ id: JOB }),
			fan_out: Array.from({ length: n }, () => ({ status: 'queued' }))
		} as never);

	it('says one session queued after identify', async () => {
		resumed(1);
		loadJobPage(heldDetail());
		await accept();
		expect(await screen.findByTestId('action-note')).toHaveTextContent('1 session queued');
		expect(screen.getByTestId('action-note').textContent).not.toContain('sessions');
	});

	it('says several sessions queued after identify', async () => {
		resumed(3);
		loadJobPage(heldDetail());
		await accept();
		expect(await screen.findByTestId('action-note')).toHaveTextContent('3 sessions queued');
	});

	it('shows no note after identify when no session was parked', async () => {
		resumed(0);
		loadJobPage(heldDetail());
		await accept();
		await waitFor(() => expect(acceptIdentitySuggestion).toHaveBeenCalled());
		await waitFor(() => expect(mockFetchJob).toHaveBeenCalledTimes(2));
		expect(screen.queryByTestId('action-note')).not.toBeInTheDocument();
	});

	it('shows no note after identify when the response has no fan_out', async () => {
		vi.mocked(acceptIdentitySuggestion).mockResolvedValueOnce({ job: createJob({ id: JOB }) } as never);
		loadJobPage(heldDetail());
		await accept();
		await waitFor(() => expect(mockFetchJob).toHaveBeenCalledTimes(2));
		expect(screen.queryByTestId('action-note')).not.toBeInTheDocument();
	});

	it('says a pre-rip apply is parked until the rip finishes', async () => {
		loadJobPage(detailOf({ status: 'awaiting_review' }));
		await applyVia({
			session_application: { status: 'waiting_identify' },
			tasks: []
		} as unknown as ApplySessionResponse);
		expect(await screen.findByTestId('action-note')).toHaveTextContent('Session parked; applies when the rip finishes');
		expect(screen.queryByTestId('apply-session-select')).not.toBeInTheDocument();
	});

	it('reloads the job once a parked session is withdrawn', async () => {
		vi.mocked(withdrawParkedSession).mockResolvedValue(undefined as never);
		const parked = [{ id: 'sap_1', session_id: 'ses_tv', reason: 'transcode_disabled' }] as never;
		loadJobPage(detailOf({ parked_applications: parked }));
		const withdraw = await screen.findByRole('button', { name: 'Withdraw' });
		mockFetchJob.mockClear();
		mockFetchJob.mockResolvedValue(detailOf({ parked_applications: [] }));

		await fireEvent.click(withdraw);

		await waitFor(() => expect(screen.queryByTestId('parked-note')).not.toBeInTheDocument());
		expect(withdrawParkedSession).toHaveBeenCalledWith(JOB, 'sap_1');
		expect(mockFetchJob).toHaveBeenCalledWith(JOB);
	});

	it('says a post-rip apply is parked and waiting', async () => {
		loadJobPage(detailOf({ status: 'ripped_awaiting_identify' }));
		await applyVia({
			session_application: { status: 'waiting_identify' },
			tasks: []
		} as unknown as ApplySessionResponse);
		expect(await screen.findByTestId('action-note')).toHaveTextContent('Session parked; waiting');
	});

	it('says one transcode task was queued', async () => {
		loadJobPage();
		await applyVia({
			session_application: { status: 'queued' },
			tasks: [{ id: 'tsk_1' }]
		} as unknown as ApplySessionResponse);
		const note = await screen.findByTestId('action-note');
		expect(note).toHaveTextContent('1 transcode task queued');
		expect(note.textContent).not.toContain('tasks');
	});

	it('says several transcode tasks were queued', async () => {
		loadJobPage();
		await applyVia({
			session_application: { status: 'queued' },
			tasks: [{ id: 'tsk_1' }, { id: 'tsk_2' }]
		} as unknown as ApplySessionResponse);
		expect(await screen.findByTestId('action-note')).toHaveTextContent('2 transcode tasks queued');
	});

	it('says no tasks were queued when the response lists none', async () => {
		loadJobPage();
		await applyVia({ session_application: { status: 'queued' } } as unknown as ApplySessionResponse);
		expect(await screen.findByTestId('action-note')).toHaveTextContent('0 transcode tasks queued');
	});

	it('says tasks were queued when the response has no session application', async () => {
		loadJobPage();
		await applyVia({ tasks: [{ id: 'tsk_1' }] } as unknown as ApplySessionResponse);
		expect(await screen.findByTestId('action-note')).toHaveTextContent('1 transcode task queued');
	});

	describe('timer', () => {
		it('clears the note after 6 seconds', async () => {
			vi.useFakeTimers({ shouldAdvanceTime: true });
			resumed(2);
			loadJobPage(heldDetail());
			await accept();
			expect(await screen.findByTestId('action-note')).toBeInTheDocument();
			await vi.advanceTimersByTimeAsync(5900);
			expect(screen.getByTestId('action-note')).toBeInTheDocument();
			await vi.advanceTimersByTimeAsync(200);
			await waitFor(() => expect(screen.queryByTestId('action-note')).not.toBeInTheDocument());
		});

		it('restarts the 6 second timer when a second note replaces the first', async () => {
			vi.useFakeTimers({ shouldAdvanceTime: true });
			resumed(2);
			resumed(1);
			loadJobPage(heldDetail());
			await accept();
			expect(await screen.findByTestId('action-note')).toHaveTextContent('2 sessions queued');
			await vi.advanceTimersByTimeAsync(4000);
			await accept();
			await waitFor(() => expect(screen.getByTestId('action-note')).toHaveTextContent('1 session queued'));
			// 6.5s after the first note, 2.5s after the second: still shown.
			await vi.advanceTimersByTimeAsync(2500);
			expect(screen.getByTestId('action-note')).toBeInTheDocument();
			await vi.advanceTimersByTimeAsync(3700);
			await waitFor(() => expect(screen.queryByTestId('action-note')).not.toBeInTheDocument());
		});
	});
});

describe('rip progress', () => {
	const ripping = () => detailOf({ status: 'ripping' });
	const subscribedTopics = () => vi.mocked(wsClient.subscribe).mock.calls.map(([topic]) => topic);
	// Deliver a ripper.progress message through the handler the job-live store registered.
	function emitRip(payload: Record<string, unknown>) {
		const call = vi.mocked(wsClient.subscribe).mock.calls.find(([topic]) => topic === `ripper.progress.${JOB}`);
		(call?.[1] as (env: { payload: Record<string, unknown> }) => void)({ payload });
	}

	const ripTracks = () => [
		createTrack({ id: 'trk_1', index: 1, status: 'done' }),
		createTrack({ id: 'trk_2', index: 2, status: 'in_progress', attempts: 1 }),
		createTrack({ id: 'trk_3', index: 3, status: 'queued' })
	];

	it('has no overall rip card while ripping, and the stage rail subscribes to this job', async () => {
		loadJobPage(detailOf({ status: 'ripping' }, ripTracks()));
		expect(await screen.findByTestId('track-rip-row')).toBeInTheDocument();
		expect(screen.queryByTestId('job-rip-progress')).not.toBeInTheDocument();
		expect(subscribedTopics()).toContain(`ripper.progress.${JOB}`);
	});

	it('waits for MakeMKV on the active title until its first report, then shows its figures', async () => {
		loadJobPage(detailOf({ status: 'ripping' }, ripTracks()));
		const rows = await screen.findAllByTestId('track-rip-row');
		expect(rows).toHaveLength(1);
		expect(within(rows[0]).getByText('Waiting for MakeMKV')).toBeInTheDocument();
		emitRip({
			progress_pct: 10,
			track_id: 'trk_2',
			track_pct: 42,
			track_attempts: 1,
			track_bytes_done: 420_000_000,
			track_bytes_total: 1_000_000_000,
			track_eta_seconds: 600,
			track_rate_bps: 1_000_000
		});
		expect(await within(rows[0]).findByText('10m left')).toBeInTheDocument();
		expect(within(rows[0]).getByText('42%')).toBeInTheDocument();
		expect(within(rows[0]).getByText(/\/s/)).toBeInTheDocument();
	});

	it('shows no rip row when the job is not ripping', async () => {
		loadJobPage(detailOf({ status: 'ripped' }, ripTracks()));
		await heading('Test Movie');
		expect(screen.queryByTestId('track-rip-row')).not.toBeInTheDocument();
	});

	it('shows no rip section and does not subscribe when the job is not ripping', async () => {
		loadJobPage();
		await heading('Test Movie');
		expect(screen.queryByTestId('job-rip-progress')).not.toBeInTheDocument();
		expect(subscribedTopics()).not.toContain(`ripper.progress.${JOB}`);
	});

	it('unsubscribes once the job stops ripping', async () => {
		vi.useFakeTimers({ shouldAdvanceTime: true });
		const unsubscribe = vi.fn();
		vi.mocked(wsClient.subscribe).mockImplementation(() => unsubscribe);
		mockFetchJob.mockResolvedValueOnce(ripping());
		mockFetchJob.mockResolvedValue(detailOf());
		renderComponent(Page);
		await waitFor(() => expect(subscribedTopics()).toContain(`ripper.progress.${JOB}`));
		await vi.advanceTimersByTimeAsync(5000);
		await waitFor(() => expect(unsubscribe).toHaveBeenCalled());
		expect(unsubscribe).toHaveBeenCalled();
	});
});

describe('stage rail', () => {
	it('the job page rail shows the same stage and title count as the dashboard for a ripping job', async () => {
		loadJobPage(
			detailOf({ status: 'ripping', rip_progress: null }, [
				createTrack({ id: 'trk_1', index: 1, status: 'done' }),
				createTrack({ id: 'trk_2', index: 2, status: 'in_progress', attempts: 1 }),
				createTrack({ id: 'trk_3', index: 3, status: 'queued' })
			])
		);
		expect(await screen.findByText('title 2 of 3')).toBeInTheDocument();
	});

	it('the now panel counts the titles done for a ripping job, as the rail does', async () => {
		const { container } = loadJobPage(
			detailOf({ status: 'ripping', rip_progress: null }, [
				createTrack({ id: 'trk_1', index: 1, status: 'done' }),
				createTrack({ id: 'trk_2', index: 2, status: 'in_progress', attempts: 1 }),
				createTrack({ id: 'trk_3', index: 3, status: 'queued' })
			])
		);
		await waitFor(() => expect(container.querySelector('.now-panel')).not.toBeNull());
		const titles = [...container.querySelectorAll('.now-panel-item')].find(
			(i) => i.querySelector('.now-panel-label')?.textContent === 'Titles'
		);
		expect(titles?.querySelector('.now-panel-value')).toHaveTextContent('1 of 3 done');
	});

	it('a failed job with started tracks shows the same readout as the dashboard card', async () => {
		// The backend sends no rip_progress outside ripping, so the page must not
		// rebuild one from the tracks: both screens read the same JobView.
		const detail = detailOf({ status: 'failed', rip_progress: null }, [
			createTrack({ id: 'trk_1', index: 1, status: 'done' }),
			createTrack({ id: 'trk_2', index: 2, status: 'failed' })
		]);
		const card = jobProgress(detail.job, EMPTY_LIVE, { now: 0, reviewWaitSeconds: 60, rippingPaused: false });
		const { container } = loadJobPage(detail);
		await waitFor(() => expect(container.querySelector('.now-panel')).not.toBeNull());
		const now = [...container.querySelectorAll('.now-panel-item')].find(
			(i) => i.querySelector('.now-panel-label')?.textContent === 'Now'
		)!;
		expect(now.querySelector('.now-panel-value')).toHaveTextContent(card.readout.label);
		expect(card.readout.label).toBe('Failed');
		expect(screen.queryByText('Failed during rip')).not.toBeInTheDocument();
	});
});

describe('tracks table', () => {
	const series = () => [
		createTrack({
			id: 'trk_1',
			index: 1,
			kind: 'video_title',
			title: 'Pilot',
			year: 2008,
			imdb_id: 'tt0959621',
			edition: 'Extended',
			role: 'episode',
			category: 'episode',
			poster_url: 'https://example.test/p.jpg',
			episode_number: 1,
			episode_name: 'First',
			duration_seconds: 2750,
			size_bytes: 1_000_000_000,
			status: 'done',
			attempts: 2,
			custom_filename: 'my-pilot',
			transcode_status: 'in_progress',
			transcode_fps: 12.5,
			transcode_avg_fps: 10
		}),
		createTrack({
			id: 'trk_2',
			index: 2,
			title: null,
			episode_number: 2,
			episode_name: null,
			duration_seconds: null,
			expected_duration_seconds: 600,
			excluded: true,
			status: 'failed',
			last_error: 'MakeMKV exited 1',
			attempts: 1
		}),
		createTrack({
			id: 'trk_3',
			index: 3,
			title: null,
			episode_number: null,
			duration_seconds: null,
			expected_duration_seconds: null,
			role: 'episode',
			status: 'done'
		})
	];

	it('has the Episode column, before Category, only on a TV disc', async () => {
		loadJobPage(tvDetail({}, series()));
		await screen.findByText('Tracks (3)');
		const headers = screen.getAllByRole('columnheader').map((h) => h.textContent?.trim());
		expect(headers.slice(0, 5)).toEqual(['#', 'Title', 'Episode', 'Category', 'Filename']);
		cleanup();
		loadJobPage(detailOf({}, [createTrack({ id: 'trk_1', status: 'done' })]));
		await screen.findByText(/^1 title on the disc/);
		expect(screen.queryByRole('columnheader', { name: 'Episode' })).not.toBeInTheDocument();
	});

	it('shows a titled track with its poster, year, IMDb link and edition', async () => {
		loadJobPage(tvDetail({}, series()));
		await screen.findByText('Tracks (3)');
		const cell = cellOf(trackRows()[0], 'Title');
		expect(text(cell)).toContain('Pilot (2008)');
		expect(cell.querySelector('img[data-poster]')).not.toBeNull();
		expect(within(cell).getByRole('link', { name: 'IMDb' })).toHaveAttribute(
			'href',
			'https://www.imdb.com/title/tt0959621/'
		);
		expect(within(cell).getByRole('textbox', { name: 'Edition name' })).toHaveValue('Extended');
	});

	it('swaps a broken track poster for the poster fallback', async () => {
		loadJobPage(tvDetail({}, series()));
		await screen.findByText('Tracks (3)');
		const cell = cellOf(trackRows()[0], 'Title');
		await fireEvent.error(cell.querySelector('img[data-poster]') as HTMLImageElement);
		expect(cell.querySelector('img[data-poster]')).toBeNull();
		expect(cell.querySelector('.poster-image-fallback')).not.toBeNull();
	});

	it('shows an untitled track under the job title and year', async () => {
		loadJobPage(tvDetail({}, series()));
		await screen.findByText('Tracks (3)');
		const cell = cellOf(trackRows()[1], 'Title');
		expect(text(cell)).toBe('Test Movie (2024)');
		expect(cell.querySelector('img')).toBeNull();
	});

	it('shows an untitled track under Untitled when the job has no title or year', async () => {
		loadJobPage(detailOf({ title: null, year: null }, [createTrack({ id: 'trk_1', status: 'done' })]));
		await screen.findByText(/^1 title on the disc/);
		expect(text(cellOf(trackRows()[0], 'Title'))).toBe('Untitled');
	});

	it('shows a titled track without a poster, year, IMDb id, edition or role as just its title', async () => {
		loadJobPage(detailOf({}, [createTrack({ id: 'trk_1', status: 'done', title: 'Bare' })]));
		await screen.findByText(/^1 title on the disc/);
		const cell = cellOf(trackRows()[0], 'Title');
		expect(text(cell)).toBe('Bare');
		expect(cell.querySelector('img')).toBeNull();
		expect(cell.querySelector('a')).toBeNull();
	});

	it('clicking a track IMDb link does not open the title search', async () => {
		loadJobPage(tvDetail({}, series()));
		await screen.findByText('Tracks (3)');
		const link = within(cellOf(trackRows()[0], 'Title')).getByRole('link', { name: 'IMDb' });
		link.addEventListener('click', (e) => e.preventDefault());
		await fireEvent.click(link);
		expect(screen.queryByRole('button', { name: 'Search' })).not.toBeInTheDocument();
	});

	it('names the episode from the preview, else by number and name, else a dash', async () => {
		mockPreview.mockResolvedValue(previewOf(previewItem('trk_1', 'Show - S01E01.mkv')));
		const tracks = [...series(), createTrack({ id: 'trk_4', index: 4, episode_number: 4, episode_name: 'Fourth' })];
		loadJobPage(tvDetail({}, tracks));
		await screen.findByText('Tracks (4)');
		const rows = trackRows();
		expect(text(cellOf(rows[0], 'Episode'))).toBe('Show - S01E01.mkv');
		expect(text(cellOf(rows[1], 'Episode'))).toBe('2');
		// In episode order: the title with no episode is last.
		expect(text(cellOf(rows[2], 'Episode'))).toBe('4 Fourth');
		expect(text(cellOf(rows[3], 'Episode'))).toBe('-');
	});

	it('shows the preview name with a custom badge, else excluded, else a dash, in Filename', async () => {
		mockPreview.mockResolvedValue(
			previewOf(previewItem('trk_1', 'Show - S01E01.mkv'), previewItem('trk_3', 'Show - S01E03.mkv'))
		);
		loadJobPage(tvDetail({}, series()));
		await screen.findByText('Tracks (3)');
		const rows = trackRows();
		expect(text(cellOf(rows[0], 'Filename'))).toBe('Show - S01E01.mkv custom');
		expect(text(cellOf(rows[2], 'Filename'))).toBe('Show - S01E03.mkv');
		expect(within(cellOf(rows[2], 'Filename')).queryByText('custom')).not.toBeInTheDocument();
		expect(text(cellOf(rows[1], 'Filename'))).toBe('excluded');
	});

	it('shows a dash in Filename for a track the preview does not name and that is included', async () => {
		loadJobPage(tvDetail({}, series()));
		await screen.findByText('Tracks (3)');
		expect(text(cellOf(trackRows()[2], 'Filename'))).toBe('-');
	});

	it('shows the duration, else the expected duration with a tilde, else a dash', async () => {
		loadJobPage(tvDetail({}, series()));
		await screen.findByText('Tracks (3)');
		const rows = trackRows();
		expect(text(cellOf(rows[0], 'Length'))).toBe('45:50');
		expect(text(cellOf(rows[1], 'Length'))).toBe('~10:00');
		expect(text(cellOf(rows[2], 'Length'))).toBe('-');
	});

	it('pads the seconds of a duration to two digits', async () => {
		loadJobPage(detailOf({}, [createTrack({ id: 'trk_1', status: 'done', duration_seconds: 65 })]));
		await screen.findByText(/^1 title on the disc/);
		expect(text(cellOf(trackRows()[0], 'Length'))).toBe('1:05');
	});

	it('shows rip status, with the attempt count only after a retry', async () => {
		loadJobPage(tvDetail({}, series()));
		await screen.findByText('Tracks (3)');
		const rows = trackRows();
		expect(text(cellOf(rows[0], 'Rip status'))).toContain('x2');
		expect(text(cellOf(rows[1], 'Rip status'))).not.toContain('x1');
		expect(text(cellOf(rows[1], 'Rip status'))).toContain('Failed');
	});

	it('shows transcode status with the encoder fps only while in progress, else a dash', async () => {
		loadJobPage(tvDetail({}, series()));
		await screen.findByText('Tracks (3)');
		const rows = trackRows();
		expect(text(cellOf(rows[0], 'Transcode'))).toContain('12.5 fps (avg 10.0)');
		expect(text(cellOf(rows[1], 'Transcode'))).toBe('-');
	});

	it('shows transcode status without fps when the encoder has not reported a rate', async () => {
		loadJobPage(
			detailOf({}, [
				createTrack({ id: 'trk_1', status: 'done', transcode_status: 'in_progress', transcode_fps: null }),
				createTrack({ id: 'trk_2', index: 1, status: 'done', transcode_status: 'done', transcode_fps: 30 })
			])
		);
		await screen.findByText(/^2 titles on the disc/);
		const rows = trackRows();
		expect(text(cellOf(rows[0], 'Transcode'))).not.toContain('fps');
		expect(text(cellOf(rows[1], 'Transcode'))).not.toContain('fps');
	});

	it("shows a failed track's last error under its row, and nothing for other failures or errors", async () => {
		loadJobPage(
			tvDetail({}, [
				...series(),
				createTrack({ id: 'trk_4', index: 4, status: 'failed', last_error: null }),
				createTrack({ id: 'trk_5', index: 5, status: 'done', last_error: 'stale error' })
			])
		);
		await screen.findByText('Tracks (5)');
		expect(screen.getByText('MakeMKV exited 1')).toBeInTheDocument();
		expect(screen.getAllByText('Error:')).toHaveLength(1);
		expect(screen.queryByText('stale error')).not.toBeInTheDocument();
	});

	describe('the Rip column', () => {
		it('lets an admin exclude a track and reloads the job', async () => {
			loadJobPage(tvDetail({}, series()));
			await screen.findByText('Tracks (3)');
			// The first box is the header's, for every title.
			const boxes = (screen.getAllByRole('checkbox') as HTMLInputElement[]).slice(1);
			expect(boxes.map((b) => b.checked)).toEqual([true, false, true]);
			await fireEvent.click(boxes[0]);
			await waitFor(() => expect(mockUpdateTrack).toHaveBeenCalledWith(JOB, 'trk_1', { excluded: true }));
			await waitFor(() => expect(mockFetchJob).toHaveBeenCalledTimes(2));
		});

		it('includes an excluded track again', async () => {
			loadJobPage(tvDetail({}, series()));
			await screen.findByText('Tracks (3)');
			await fireEvent.click(screen.getAllByRole('checkbox')[2]);
			await waitFor(() => expect(mockUpdateTrack).toHaveBeenCalledWith(JOB, 'trk_2', { excluded: false }));
		});

		// The test swaps in its own listener so a rejection that escaped would
		// be counted instead of failing the run, and puts vitest's back afterwards.
		it('reloads the job when the update fails and shows the failure on the row, handled', async () => {
			const rejections: unknown[] = [];
			const previous = process.listeners('unhandledRejection');
			process.removeAllListeners('unhandledRejection');
			process.on('unhandledRejection', (r) => rejections.push(r));
			try {
				mockUpdateTrack.mockRejectedValue(new Error('update failed'));
				loadJobPage();
				await screen.findByText(/^1 title on the disc/);
				const box = ripBoxOf(trackRows()[0]);
				expect(box.checked).toBe(true);
				await fireEvent.click(box);
				await waitFor(() => expect(mockFetchJob).toHaveBeenCalledTimes(2));
				expect(await screen.findByRole('alert')).toHaveTextContent('update failed');
				// the reloaded track is still included, and the box shows it again
				await waitFor(() => expect(box.checked).toBe(true));
				expect(rejections).toEqual([]);
			} finally {
				process.removeAllListeners('unhandledRejection');
				previous.forEach((l) => process.on('unhandledRejection', l));
			}
		});

		it('shows a non-admin Included or Excluded as text', async () => {
			setRole('guest');
			loadJobPage(tvDetail({}, series()));
			await screen.findByText('Tracks (3)');
			expect(screen.queryByRole('checkbox')).not.toBeInTheDocument();
			const rows = trackRows();
			expect(text(cellOf(rows[0], 'Rip'))).toBe('Included');
			expect(text(cellOf(rows[1], 'Rip'))).toBe('Excluded');
		});
	});

	describe('per-track title search', () => {
		const picked = { title: 'Picked', year: 2001, kind: 'movie', poster_url: null, provider_id: 'tt3333' };

		it('opens under the row when an admin clicks the title cell and closes on the next click', async () => {
			loadJobPage();
			await screen.findByText(/^1 title on the disc/);
			const cell = titleButtonOf(trackRows()[0]);
			await fireEvent.click(cell);
			expect(screen.getByRole('button', { name: 'Search' })).toBeInTheDocument();
			await fireEvent.click(cell);
			expect(screen.queryByRole('button', { name: 'Search' })).not.toBeInTheDocument();
		});

		it('moves from one track to another when a second title cell is clicked', async () => {
			loadJobPage(detailOf({}, [createTrack({ id: 'trk_1', status: 'done' }), createTrack({ id: 'trk_2', index: 1 })]));
			await screen.findByText(/^2 titles on the disc/);
			const rows = trackRows();
			await fireEvent.click(titleButtonOf(rows[0]));
			await fireEvent.click(titleButtonOf(rows[1]));
			expect(screen.getAllByRole('button', { name: 'Search' })).toHaveLength(1);
		});

		it('closes from its close button', async () => {
			loadJobPage();
			await screen.findByText(/^1 title on the disc/);
			await fireEvent.click(titleButtonOf(trackRows()[0]));
			await fireEvent.click(screen.getByTitle('Close'));
			expect(screen.queryByRole('button', { name: 'Search' })).not.toBeInTheDocument();
		});

		it('applying a match closes it and reloads the job', async () => {
			vi.mocked(searchMetadata).mockResolvedValue({ candidates: [picked] });
			mockUpdateTrack.mockResolvedValue(undefined as never);
			loadJobPage();
			await screen.findByText(/^1 title on the disc/);
			await fireEvent.click(titleButtonOf(trackRows()[0]));
			await fireEvent.input(screen.getByRole('textbox', { name: 'Title' }), { target: { value: 'query' } });
			await fireEvent.click(screen.getByRole('button', { name: 'Search' }));
			await fireEvent.click(await screen.findByRole('button', { name: 'Use this match' }));
			await waitFor(() => expect(mockUpdateTrack).toHaveBeenCalled());
			await waitFor(() => expect(screen.queryByRole('button', { name: 'Use this match' })).not.toBeInTheDocument());
			await waitFor(() => expect(mockFetchJob).toHaveBeenCalledTimes(2));
		});

		it('does nothing when a non-admin clicks the title cell', async () => {
			setRole('guest');
			loadJobPage();
			await screen.findByText(/^1 title on the disc/);
			const cell = cellOf(trackRows()[0], 'Title');
			expect(cell).not.toHaveClass('job-detail-track-title-cell');
			await fireEvent.click(cell);
			expect(screen.queryByRole('button', { name: 'Search' })).not.toBeInTheDocument();
		});
	});
});

describe('disc and metadata sections', () => {
	it('lists the disc fingerprints on the Metadata tab', async () => {
		loadJobPage(detailOf({}, undefined, { fingerprints: [{ algo: 'crc64', value: 'ABCDEF0123456789' }] }));
		await fireEvent.click(await tab('Metadata'));
		expect(screen.getByText('Disc fingerprints')).toBeInTheDocument();
		expect(screen.getByText('crc64')).toBeInTheDocument();
		expect(screen.getByText('ABCDEF0123456789')).toHaveClass('table-cell-wrap');
	});

	it('omits the fingerprints section when there are none', async () => {
		loadJobPage();
		await fireEvent.click(await tab('Metadata'));
		expect(screen.queryByText('Disc fingerprints')).not.toBeInTheDocument();
	});

	it('omits the fingerprints section when the response has none at all', async () => {
		loadJobPage(detailOf({}, undefined, { fingerprints: undefined }));
		await fireEvent.click(await tab('Metadata'));
		expect(screen.queryByText('Disc fingerprints')).not.toBeInTheDocument();
	});

	const cdWithMusic = (tracks: TrackView[]) =>
		detailOf(
			{
				disc_type: 'cd',
				title: 'Test Album',
				metadata_json: { music: { tracks: [{ title: 'Opening', length_ms: 95000 }] } } as never
			},
			tracks
		);

	it('shows the CD tracklist when there are no track rows', async () => {
		loadJobPage(cdWithMusic([]));
		expect(await screen.findByText('Tracklist')).toBeInTheDocument();
		expect(screen.getByText('(1 tracks)')).toBeInTheDocument();
		expect(screen.getByText('Opening')).toBeInTheDocument();
		expect(screen.queryByText(/^Tracks \(/)).not.toBeInTheDocument();
	});

	it('hides the CD tracklist once track rows exist', async () => {
		loadJobPage(cdWithMusic([createTrack({ id: 'trk_1', kind: 'audio_track', status: 'done' })]));
		await screen.findByText('Tracks (1)');
		expect(screen.queryByText('Tracklist')).not.toBeInTheDocument();
	});

	it('shows neither table for a job with no tracks and no tracklist', async () => {
		loadJobPage(detailOf({}, []));
		await heading('Test Movie');
		expect(screen.queryByText('Tracklist')).not.toBeInTheDocument();
		expect(screen.queryByText(/^Tracks \(/)).not.toBeInTheDocument();
	});

	it('folds the raw metadata tree from its button on the Metadata tab', async () => {
		loadJobPage(detailOf({ metadata_json: { custom_key: 'custom value' } as never }));
		await fireEvent.click(await tab('Metadata'));
		const toggle = screen.getByRole('button', { name: 'Raw metadata' });
		expect(screen.getByText('custom_key')).toBeInTheDocument();
		await fireEvent.click(toggle);
		expect(toggle).toHaveAttribute('aria-expanded', 'false');
		expect(screen.queryByText('custom_key')).not.toBeInTheDocument();
	});
});

describe('navigation between jobs', () => {
	it('reloads the page for the new job when the route id changes under the mounted page', async () => {
		loadJobPage();
		await heading('Test Movie');
		mockFetchJob.mockResolvedValue(detailOf({ id: 'job_43', title: 'Other Movie' }));
		setPageId('job_43');
		await heading('Other Movie');
		expect(mockFetchJob).toHaveBeenLastCalledWith('job_43');
	});

	it('does not reload when the route id stays the same', async () => {
		loadJobPage();
		await heading('Test Movie');
		setPageId(JOB);
		await new Promise((r) => setTimeout(r, 20));
		expect(mockFetchJob).toHaveBeenCalledTimes(1);
	});

	it('does not reload when the route loses its id', async () => {
		loadJobPage();
		await heading('Test Movie');
		setPageId(undefined);
		await new Promise((r) => setTimeout(r, 20));
		expect(mockFetchJob).toHaveBeenCalledTimes(1);
	});

	it('loads with an empty id when the route has none', async () => {
		setPageId(undefined);
		loadJobPage();
		await heading('Test Movie');
		expect(mockFetchJob).toHaveBeenCalledWith('');
	});

	it('updates a track against an empty id when the route has none', async () => {
		setPageId(undefined);
		loadJobPage();
		await screen.findByText(/^1 title on the disc/);
		await fireEvent.click(ripBoxOf(trackRows()[0]));
		await waitFor(() => expect(mockUpdateTrack).toHaveBeenCalledWith('', 'trk_1', { excluded: true }));
	});
});

describe('session names', () => {
	it('still loads the page when the session list cannot be read', async () => {
		vi.mocked(fetchSessions).mockRejectedValueOnce(new Error('sessions down'));
		loadJobPage();
		expect(await screen.findByText(/^1 title on the disc/)).toBeInTheDocument();
		expect(fetchSessions).toHaveBeenCalledTimes(1);
	});
});
