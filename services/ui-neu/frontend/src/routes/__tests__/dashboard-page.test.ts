// Open arms the coverage tool reports that are Svelte's, not the page's, each a
// text `{...}` compiled to `(...) ?? ''`: the backend error's message (inside an
// #if on the error), and the counts in the ACTIVE RIPS and TRANSCODING section
// labels (array lengths, always numbers).
import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest';
import { renderComponent, screen, cleanup, waitFor, fireEvent, within } from '$lib/testing/render';
import DashboardPage from '../+page.svelte';
import { createJob } from '$lib/__fixtures__/job';
import { dashboard } from '$lib/stores/dashboard';
import type { ResettablePollingStore } from '$lib/testing/resettable-polling-store';

vi.mock('$lib/stores/auth', async () => {
	const { derived, writable } = await import('svelte/store');
	const _role = writable<string | null>('admin');
	return {
		role: { subscribe: _role.subscribe },
		isAdmin: derived(_role, (r) => r === 'admin'),
		isGuest: derived(_role, (r) => r === null || r === 'guest'),
		// Test-only helper — not part of the real module's public API.
		__setRole: (r: string | null) => _role.set(r)
	};
});

// --- Shared mock job fixtures (v3 JobView shape) ---
const ACTIVE_JOB = createJob({
	id: 'job_1',
	title: 'Ripping Movie',
	status: 'ripping',
	year: 2024,
	disc_type: 'bluray'
});

const COMPLETED_JOB = createJob({
	id: 'job_2',
	title: 'Old Movie',
	status: 'ripped',
	year: 2023,
	disc_type: 'dvd'
});

// jsdom cannot run Web Animations, so an outro would keep the selection bar
// mounted forever; a transition with no duration finishes synchronously.
vi.mock('svelte/transition', () => ({
	fade: () => ({ duration: 0 }),
	slide: () => ({ duration: 0 })
}));

vi.mock('$lib/api/dashboard', () => ({
	fetchDashboardSnapshot: vi.fn(() =>
		Promise.resolve({
			db_available: true,
			arm_online: true,
			active_jobs: [ACTIVE_JOB],
			drives_online: 1,
			drives: { drv_1: { name: 'Main Drive', kind: 'optical', source: null, retired: false } },
			notification_count: 2,
			ripping_enabled: true,
			makemkv_key_valid: null,
			makemkv_key_checked_at: null,
			transcoder_online: false,
			transcoder_stats: null,
			active_transcodes: []
		})
	)
}));

// The page reads the layout's dashboard store; here it is a fresh store per
// test (reset in beforeEach) that reads the mocked fetchDashboardSnapshot.
vi.mock('$lib/stores/dashboard', async (importActual) => {
	const { emptyDashboard } = await importActual<typeof import('$lib/stores/dashboard')>();
	const { fetchDashboardSnapshot } = await import('$lib/api/dashboard');
	type DashboardData = import('$lib/api/dashboard').DashboardData;
	const { resettablePollingStore } = await import('$lib/testing/resettable-polling-store');
	return {
		dashboard: resettablePollingStore(() => fetchDashboardSnapshot() as Promise<DashboardData>, emptyDashboard)
	};
});

vi.mock('$lib/api/jobs', () => ({
	fetchJobs: vi.fn(() => Promise.resolve([COMPLETED_JOB])),
	fetchJobsPage: vi.fn(() => Promise.resolve({ jobs: [COMPLETED_JOB], total: 1 })),
	bulkDeleteJobs: vi.fn(() => Promise.resolve({ deleted_ids: [], skipped_non_terminal: [] })),
	abandonJob: vi.fn(),
	deleteJob: vi.fn()
}));

vi.mock('$lib/api/logs', () => ({
	fetchStructuredLogContent: vi.fn(() => Promise.resolve({ entries: [] }))
}));

/** Render dashboard and wait for initial data to load */
// The body (sections, idle panel, All Jobs) draws once the first dashboard
// load lands.
async function renderDashboard() {
	renderComponent(DashboardPage);
	await waitFor(() => expect(screen.getByText('All Jobs')).toBeInTheDocument());
}

/** Render dashboard, wait for jobs, then switch to table view */
async function renderDashboardTable() {
	await renderDashboard();
	await fireEvent.click(screen.getByText('Table'));
	await waitFor(() => expect(screen.getByText('Title')).toBeInTheDocument());
}

describe('Dashboard Page', () => {
	beforeEach(() => (dashboard as ResettablePollingStore<unknown>).reset());
	afterEach(() => cleanup());

	describe('rendering', () => {
		it.each([
			['Dashboard', 'dashboard heading'],
			['Ripping Movie', 'active jobs'],
			['Old Movie', 'completed jobs'],
			['All Jobs', 'All Jobs heading']
		])('renders "%s" (%s)', async (text) => {
			await renderDashboard();
			await waitFor(() => expect(screen.getByText(text)).toBeInTheDocument());
		});
	});

	describe('view mode toggle', () => {
		afterEach(() => cleanup());

		it('opens in the default layout from Settings > Interface; toggling on the page does not change it', async () => {
			const { setUiPref, uiPrefs } = await import('$lib/stores/ui-prefs');
			const { get } = await import('svelte/store');
			setUiPref('dashboardView', 'table');
			await renderDashboard();
			await waitFor(() => expect(screen.getByText('Title')).toBeInTheDocument());
			await fireEvent.click(screen.getByText('Cards'));
			await waitFor(() => expect(screen.queryByText('Title')).toBeNull());
			expect(get(uiPrefs).dashboardView).toBe('table');
			setUiPref('dashboardView', 'card');
		});

		it('renders Cards and Table toggle buttons', async () => {
			await renderDashboard();
			expect(screen.getByText('Cards')).toBeInTheDocument();
			expect(screen.getByText('Table')).toBeInTheDocument();
		});

		it.each(['Title', 'Year', 'Rip', 'Transcode', 'Type', 'Disc'])(
			'table view shows %s column header',
			async (header) => {
				await renderDashboardTable();
				expect(screen.getByText(header)).toBeInTheDocument();
			}
		);
	});

	it('renders the All Jobs list from the flat fetchJobs array', async () => {
		await renderDashboard();
		await waitFor(() => expect(screen.getByText('Old Movie')).toBeInTheDocument());
	});

	it('shows active rips section when ripping jobs exist', async () => {
		await renderDashboard();
		await waitFor(() => expect(screen.getByText('Ripping Movie')).toBeInTheDocument());
	});

	it('shows no jobs found when job list is empty', async () => {
		const { fetchJobsPage } = await import('$lib/api/jobs');
		(fetchJobsPage as ReturnType<typeof vi.fn>).mockResolvedValueOnce({ jobs: [], total: 0 });
		renderComponent(DashboardPage);
		await waitFor(() => expect(screen.getByText('No jobs found.')).toBeInTheDocument());
	});

	it('loads the first page of 48 jobs', async () => {
		const { fetchJobsPage } = await import('$lib/api/jobs');
		await renderDashboard();
		await waitFor(() => expect(fetchJobsPage).toHaveBeenCalled());
		expect((fetchJobsPage as ReturnType<typeof vi.fn>).mock.calls[0][0]).toEqual({
			status: undefined,
			limit: 48,
			offset: 0
		});
	});

	describe('one jobs panel', () => {
		afterEach(async () => {
			const { fetchJobsPage } = await import('$lib/api/jobs');
			(fetchJobsPage as ReturnType<typeof vi.fn>).mockImplementation(() =>
				Promise.resolve({ jobs: [COMPLETED_JOB], total: 1 })
			);
			vi.restoreAllMocks();
		});

		it('shows the job count beside the title and the page summary in the footer', async () => {
			await renderDashboard();
			await waitFor(() => expect(screen.getByText('1 job')).toBeInTheDocument());
			expect(screen.getByTestId('jobs-pagination')).toHaveTextContent('Showing 1-1 of 1');
			expect(screen.queryByText('Next')).toBeNull();
		});

		it('opens the selection bar while jobs are checked and clears it again', async () => {
			await renderDashboardTable();
			expect(screen.queryByTestId('jobs-selection-bar')).toBeNull();
			const [, rowCheckbox] = screen.getAllByRole('checkbox');
			await fireEvent.click(rowCheckbox);
			const bar = await screen.findByTestId('jobs-selection-bar');
			expect(bar).toHaveTextContent('1 selected');
			expect(screen.getAllByText('1 selected')).toHaveLength(1);
			await fireEvent.click(screen.getByText('Clear selection'));
			await waitFor(() => expect(screen.queryByTestId('jobs-selection-bar')).toBeNull());
		});

		it('Delete selected in the bar bulk-deletes the checked jobs', async () => {
			const { bulkDeleteJobs } = await import('$lib/api/jobs');
			await renderDashboardTable();
			const [, rowCheckbox] = screen.getAllByRole('checkbox');
			await fireEvent.click(rowCheckbox);
			await fireEvent.click(await screen.findByText('Delete selected'));
			await fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Delete' }));
			await waitFor(() => expect(bulkDeleteJobs).toHaveBeenCalledWith({ job_ids: ['job_2'] }, null));
		});

		it('pages through the API and resets to page 1 on a filter change', async () => {
			const { fetchJobsPage } = await import('$lib/api/jobs');
			const mock = fetchJobsPage as ReturnType<typeof vi.fn>;
			mock.mockImplementation(() => Promise.resolve({ jobs: [COMPLETED_JOB], total: 100 }));
			await renderDashboard();
			await waitFor(() => expect(screen.getByTestId('jobs-pagination')).toHaveTextContent('Showing 1-48 of 100'));
			await fireEvent.click(screen.getByText('2'));
			await waitFor(() => expect(mock).toHaveBeenLastCalledWith({ status: undefined, limit: 48, offset: 48 }));
			await waitFor(() => expect(screen.getByTestId('jobs-pagination')).toHaveTextContent('Showing 49-96 of 100'));
			await fireEvent.change(screen.getByDisplayValue('All Status'), { target: { value: 'failed' } });
			await waitFor(() => expect(mock).toHaveBeenLastCalledWith({ status: 'failed', limit: 48, offset: 0 }));
		});

		it('drops a slower, older jobs response that lands after a newer page', async () => {
			const { fetchJobsPage } = await import('$lib/api/jobs');
			const mock = fetchJobsPage as ReturnType<typeof vi.fn>;
			mock.mockImplementation(() => Promise.resolve({ jobs: [COMPLETED_JOB], total: 100 }));
			await renderDashboardTable();
			await waitFor(() => expect(screen.getByTestId('jobs-pagination')).toHaveTextContent('Showing 1-48 of 100'));

			// a page-1 reload (the poll) hangs; page 2 is asked for and answers first
			let resolveStale!: (v: unknown) => void;
			mock.mockImplementationOnce(() => new Promise((r) => (resolveStale = r)));
			await fireEvent.change(screen.getByDisplayValue('All Status'), { target: { value: '' } });
			mock.mockImplementationOnce(() =>
				Promise.resolve({ jobs: [{ ...COMPLETED_JOB, id: 'job_page2', title: 'Page Two' }], total: 100 })
			);
			await fireEvent.click(screen.getByText('2'));
			await waitFor(() => expect(screen.getByText('Page Two')).toBeInTheDocument());

			resolveStale({ jobs: [{ ...COMPLETED_JOB, id: 'job_stale', title: 'Stale Page' }], total: 100 });
			await new Promise((r) => setTimeout(r, 0));
			expect(screen.queryByText('Stale Page')).toBeNull();
			expect(screen.getByText('Page Two')).toBeInTheDocument();
		});
	});

	describe('guest write-control gating', () => {
		afterEach(async () => {
			const auth = (await import('$lib/stores/auth')) as unknown as {
				__setRole: (r: string | null) => void;
			};
			auth.__setRole('admin');
		});

		it('hides the bulk actions menu and selection checkboxes for guests', async () => {
			const auth = (await import('$lib/stores/auth')) as unknown as {
				__setRole: (r: string | null) => void;
			};
			auth.__setRole('guest');
			await renderDashboardTable();
			expect(screen.queryByText(/Actions/)).not.toBeInTheDocument();
			expect(screen.queryAllByRole('checkbox')).toHaveLength(0);
		});

		it('shows the bulk actions menu and selection checkboxes for admins', async () => {
			await renderDashboardTable();
			expect(screen.getByText(/Actions/)).toBeInTheDocument();
			expect(screen.queryAllByRole('checkbox').length).toBeGreaterThan(0);
		});
	});

	describe('pause banner', () => {
		async function renderPaused(holdForReview: boolean) {
			const { fetchDashboardSnapshot } = await import('$lib/api/dashboard');
			const snapshot = await vi.mocked(fetchDashboardSnapshot).getMockImplementation()!();
			vi.mocked(fetchDashboardSnapshot).mockResolvedValueOnce({
				...snapshot,
				ripping_enabled: false,
				hold_for_review: holdForReview
			});
			await renderDashboard();
		}

		it('Hold for review links to the disc handling setting', async () => {
			await renderPaused(true);
			const link = screen.getByRole('link', { name: 'Set to automatic' });
			expect(link).toHaveAttribute('href', '/settings#Ripping/auto_rip_on_insert');
			// one row: the body and the link are siblings in the alert content, so the link can sit at the far edge
			expect(link.parentElement).toHaveClass('alert-content');
			expect(link.previousElementSibling).toHaveClass('alert-body');
			expect(screen.getByText('Hold for review')).toBeInTheDocument();
		});

		it('a guest gets the banner without the link: Settings bounces a guest', async () => {
			const auth = (await import('$lib/stores/auth')) as unknown as { __setRole: (r: string | null) => void };
			auth.__setRole(null);
			await renderPaused(true);
			expect(screen.getByText('Hold for review')).toBeInTheDocument();
			expect(screen.queryByRole('link', { name: 'Set to automatic' })).toBeNull();
			auth.__setRole('admin');
		});

		it('Ripping Paused has no settings link: the header toggle resumes it', async () => {
			await renderPaused(false);
			expect(screen.getByText('Ripping Paused')).toBeInTheDocument();
			expect(screen.queryByRole('link', { name: 'Set to automatic' })).toBeNull();
		});
	});
});
