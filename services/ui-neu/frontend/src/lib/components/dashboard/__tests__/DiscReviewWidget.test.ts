// Open arms the coverage tool reports that are Svelte's, not the component's:
// the title `{displayTitle}` (always a string) and `{displayJob.year}` (inside
// an #if on it) each compile to `(...) ?? ''`.
import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest';
import { heldReport, report } from '$lib/__fixtures__/identify-report';
import { renderComponent, screen, fireEvent, cleanup, waitFor, within } from '$lib/testing/render';
import DiscReviewWidget from '../DiscReviewWidget.svelte';
import { createJob, createJobDetail, createTrack } from '../../../__fixtures__/job';
import { createIsoDrive } from '$lib/__fixtures__/drive';
import { setRemoveRawOnAbandon, setRemoveRawOnDelete } from '$lib/stores/config';
import type { DriveSummary } from '$lib/api/dashboard';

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
			...createJobDetail({ tracks: [createTrack({ id: 'trk_1', index: 0, source_ref: 't00.mkv', title: 'Main' })] }),
			job: createJob({ title: 'Test Movie', disc_type: 'bluray' })
		})
	),
	abandonJob: vi.fn(() => Promise.resolve(createJob())),
	deleteJob: vi.fn(() => Promise.resolve()),
	startWaitingJob: vi.fn(() => Promise.resolve(createJob())),
	resolveJob: vi.fn(() => Promise.resolve({})),
	acceptIdentitySuggestion: vi.fn(() => Promise.resolve({ job: {}, fan_out: [] })),
	updateTrack: vi.fn(() => Promise.resolve(createJob())),
	updateJobTitle: vi.fn(() => Promise.resolve(createJob())),
	clearTrackTitle: vi.fn(() => Promise.resolve(createJob())),
	searchMetadata: vi.fn(),
	fetchMediaDetail: vi.fn(),
	searchMusicMetadata: vi.fn(),
	fetchMusicDetail: vi.fn(),
	fetchNamingVariables: vi.fn(() => Promise.resolve({ variables: {} })),
	namingPreview: vi.fn(() => Promise.resolve({ rendered: '' })),
	validatePattern: vi.fn(() => Promise.resolve({ valid: true }))
}));

vi.mock('$lib/api/sessions', () => ({
	fetchSessions: vi.fn(() => Promise.resolve([]))
}));

vi.mock('$lib/api/iso', () => ({
	cancelIsoRip: vi.fn(() => Promise.resolve())
}));

function renderWidget(overrides = {}, drive: DriveSummary | null = null) {
	return renderComponent(DiscReviewWidget, {
		props: {
			job: createJob({ status: 'identified', ...overrides }),
			paused: false,
			drive
		}
	});
}

// The raw-files settings are module-level store state: each test starts with
// both unknown, whatever an earlier test set.
beforeEach(() => {
	setRemoveRawOnDelete(null);
	setRemoveRawOnAbandon(null);
});

describe('DiscReviewWidget', () => {
	afterEach(() => {
		cleanup();
		vi.clearAllMocks();
	});

	describe('tracks', () => {
		it('renders the v3 tracks table from data.tracks', async () => {
			renderWidget();
			// The tracks table lives in the Titles panel — open it first.
			await waitFor(() => expect(screen.getByRole('button', { name: 'Titles' })).toBeInTheDocument());
			await fireEvent.click(screen.getByRole('button', { name: 'Titles' }));
			await waitFor(() => {
				expect(screen.getByText('Main')).toBeInTheDocument();
				expect(screen.getByText('t00.mkv')).toBeInTheDocument();
			});
		});
	});

	describe('action buttons', () => {
		it('puts the (enabled) Start rip control in the Ready banner above the row, and Cancel in the row', async () => {
			renderWidget({ status: 'awaiting_review' });
			await waitFor(() => expect(screen.getByText('Start rip')).toBeInTheDocument());
			const cancelBtn = screen.getByText('Cancel');
			const startBtn = screen.getByText('Start rip');
			const banner = screen.getByRole('region', { name: /^Ready/ });
			expect(banner).toContainElement(startBtn);
			expect(banner).not.toContainElement(cancelBtn);
			expect(cancelBtn.closest('.disc-review-widget-actions')).not.toBeNull();
			expect(startBtn).not.toBeDisabled();
		});

		it('offers Delete instead of Cancel once the rip has finished', async () => {
			const { deleteJob, fetchJob } = await import('$lib/api/jobs');
			const done = createJob({ status: 'ripped_awaiting_identify' });
			const original = vi.mocked(fetchJob).getMockImplementation();
			vi.mocked(fetchJob).mockResolvedValue({ ...createJobDetail(), job: done });
			try {
				const ondismiss = vi.fn();
				renderComponent(DiscReviewWidget, { props: { job: done, paused: false, ondismiss } });
				const deleteBtn = await screen.findByRole('button', { name: 'Delete' });
				expect(screen.queryByRole('button', { name: 'Cancel' })).not.toBeInTheDocument();
				await fireEvent.click(deleteBtn);
				expect(
					screen.getByText(
						'Delete this job? Files already in your library are kept. The raw rip folder is removed too, unless Settings > Ripping > Raw files says to keep it. This cannot be undone.'
					)
				).toBeInTheDocument();
				const buttons = screen.getAllByRole('button', { name: 'Delete' });
				await fireEvent.click(buttons[buttons.length - 1]);
				await waitFor(() => expect(deleteJob).toHaveBeenCalledWith('job_1', null));
				await waitFor(() => expect(ondismiss).toHaveBeenCalled());
			} finally {
				vi.mocked(fetchJob).mockImplementation(original!);
			}
		});

		it('keeps the card and shows the error when Cancel fails', async () => {
			const { abandonJob } = await import('$lib/api/jobs');
			vi.mocked(abandonJob).mockRejectedValueOnce(new Error('409 job cannot be abandoned'));
			const ondismiss = vi.fn();
			renderComponent(DiscReviewWidget, {
				props: { job: createJob({ status: 'awaiting_review' }), paused: false, ondismiss }
			});
			await fireEvent.click(await screen.findByRole('button', { name: 'Cancel' }));
			await fireEvent.click(screen.getByRole('button', { name: 'Cancel job' }));
			expect(await screen.findByText('409 job cannot be abandoned')).toBeInTheDocument();
			expect(ondismiss).not.toHaveBeenCalled();
		});
	});

	describe('sections', () => {
		it('opens the Info section (replaces the removed Disc info panel)', async () => {
			renderWidget();
			// Info is the first action button; there is no separate "Disc info" panel (disc number/total are
			// in the Info form).
			await waitFor(() => expect(screen.getByText('Info')).toBeInTheDocument());
			expect(screen.queryByText('Disc info')).not.toBeInTheDocument();
			await fireEvent.click(screen.getByText('Info'));
			await waitFor(() => {
				expect(screen.getByLabelText('Title')).toBeInTheDocument();
			});
		});
	});

	describe('titles panel', () => {
		it('opens Titles by default at review for a movie', async () => {
			renderWidget({ status: 'awaiting_review', media_type: 'movie' });
			const btn = await screen.findByRole('button', { name: 'Titles' });
			expect(btn).toHaveAttribute('aria-pressed', 'true');
			expect(await screen.findByText('Main')).toBeInTheDocument();
		});

		it('does not open Titles by default for a movie that is not awaiting review', async () => {
			renderWidget({ status: 'identified', media_type: 'movie' });
			const btn = await screen.findByRole('button', { name: 'Titles' });
			expect(btn).toHaveAttribute('aria-pressed', 'false');
		});

		it('opens Titles when a disc that was scanning reaches review as a movie', async () => {
			const { rerender } = renderWidget({ status: 'identifying', media_type: 'movie' });
			const btn = await screen.findByRole('button', { name: 'Titles' });
			expect(btn).toHaveAttribute('aria-pressed', 'false');
			await rerender({
				job: createJob({ status: 'awaiting_review', media_type: 'movie' }),
				paused: false,
				drive: null
			});
			await waitFor(() =>
				expect(screen.getByRole('button', { name: 'Titles' })).toHaveAttribute('aria-pressed', 'true')
			);
		});

		it('keeps Info when the operator opened it before the disc reached review', async () => {
			const { rerender } = renderWidget({ status: 'identifying', media_type: 'movie' });
			await fireEvent.click(await screen.findByRole('button', { name: 'Info' }));
			await rerender({
				job: createJob({ status: 'awaiting_review', media_type: 'movie' }),
				paused: false,
				drive: null
			});
			await waitFor(() => expect(screen.getByRole('button', { name: 'Info' })).toHaveAttribute('aria-pressed', 'true'));
			expect(screen.getByRole('button', { name: 'Titles' })).toHaveAttribute('aria-pressed', 'false');
		});

		it('does not reopen Titles after the operator closes it', async () => {
			const { rerender } = renderWidget({ status: 'awaiting_review', media_type: 'movie' });
			await fireEvent.click(await screen.findByRole('button', { name: 'Titles' }));
			await rerender({
				job: createJob({ status: 'awaiting_review', media_type: 'movie', title: 'Other' }),
				paused: false,
				drive: null
			});
			expect(screen.getByRole('button', { name: 'Titles' })).toHaveAttribute('aria-pressed', 'false');
		});

		it('Info no longer shows the tracks table', async () => {
			renderWidget({ status: 'awaiting_review', media_type: 'movie' });
			await fireEvent.click(await screen.findByRole('button', { name: 'Info' }));
			await waitFor(() => expect(screen.getByLabelText('Title')).toBeInTheDocument());
			expect(screen.queryByText('Main')).not.toBeInTheDocument();
			expect(screen.queryByText('t00.mkv')).not.toBeInTheDocument();
		});

		it('a TV job shows the plain tracks table in Titles', async () => {
			renderWidget({ status: 'awaiting_review', media_type: 'tv' });
			const btn = await screen.findByRole('button', { name: 'Titles' });
			expect(btn).toHaveAttribute('aria-pressed', 'false');
			await fireEvent.click(btn);
			expect(await screen.findByText('Main')).toBeInTheDocument();
		});
	});

	describe('guest write-control gating', () => {
		afterEach(async () => {
			const auth = (await import('$lib/stores/auth')) as unknown as {
				__setRole: (r: string | null) => void;
			};
			auth.__setRole('admin');
		});

		it('hides Start rip, Apply session, Cancel for guests but keeps Info and View details', async () => {
			const auth = (await import('$lib/stores/auth')) as unknown as {
				__setRole: (r: string | null) => void;
			};
			auth.__setRole('guest');
			renderWidget({ status: 'awaiting_review' });
			await waitFor(() => expect(screen.getByText('Info')).toBeInTheDocument());
			expect(screen.queryByText('Start rip')).not.toBeInTheDocument();
			expect(screen.queryByText(/Apply session/)).not.toBeInTheDocument();
			expect(screen.queryByText('Cancel')).not.toBeInTheDocument();
			expect(screen.getByText('View details')).toBeInTheDocument();
		});

		it('shows Start rip and Cancel for admins (Apply session follows job.actions.can_apply)', async () => {
			renderWidget({ status: 'awaiting_review' });
			await waitFor(() => expect(screen.getByText('Start rip')).toBeInTheDocument());
			expect(screen.getByText('Cancel')).toBeInTheDocument();
			expect(screen.getByText(/Apply session/)).toBeInTheDocument();
		});
	});

	describe('ISO rip', () => {
		it('shows the ISO chip instead of the drive pill for an ISO rip', async () => {
			renderWidget({ status: 'awaiting_review', drive_id: 'drv_iso_1' }, createIsoDrive('Paddington_2.iso'));
			await waitFor(() => expect(screen.getByText('Start rip')).toBeInTheDocument());
			expect(screen.getByText('ISO')).toBeInTheDocument();
			expect(screen.getAllByText('Paddington_2.iso').length).toBeGreaterThan(0);
			expect(screen.queryByText('drv_iso_1')).not.toBeInTheDocument();
		});

		it('keeps the drive pill for a physical-drive rip', async () => {
			renderWidget({ status: 'awaiting_review', drive_id: 'drv_1' }, null);
			await waitFor(() => expect(screen.getByText('Start rip')).toBeInTheDocument());
			expect(screen.queryByText('ISO')).not.toBeInTheDocument();
			expect(screen.getByText('drv_1')).toBeInTheDocument();
		});

		it('marks the card root data-source="iso" for an ISO rip', async () => {
			const { container } = renderWidget({ status: 'awaiting_review', drive_id: 'drv_iso_1' }, createIsoDrive('a.iso'));
			await waitFor(() => expect(screen.getByText('Start rip')).toBeInTheDocument());
			expect(container.querySelector('.disc-review-widget')).toHaveAttribute('data-source', 'iso');
		});

		it('titles Cancel for an ISO rip and cancels through cancelIsoRip', async () => {
			const { cancelIsoRip } = await import('$lib/api/iso');
			renderWidget({ status: 'awaiting_review', drive_id: 'drv_iso_1' }, createIsoDrive('a.iso'));
			await waitFor(() => expect(screen.getByText('Cancel')).toBeInTheDocument());
			const cancelBtn = screen.getByText('Cancel');
			expect(cancelBtn).toHaveAttribute('title', 'Cancel the rip and remove the virtual drive');
			await fireEvent.click(cancelBtn);
			expect(
				screen.getByText(
					`Cancel this rip and remove the virtual drive? Any partial rip in the raw folder is removed too, unless Settings > Ripping > Raw files says to keep it.`
				)
			).toBeInTheDocument();
			await fireEvent.click(screen.getByRole('button', { name: 'Cancel job' }));
			await waitFor(() => expect(cancelIsoRip).toHaveBeenCalledWith('drv_iso_1', null));
			const { abandonJob } = await import('$lib/api/jobs');
			expect(abandonJob).not.toHaveBeenCalled();
		});

		it('an ISO rip cancels nothing when its confirmation is dismissed', async () => {
			const { cancelIsoRip } = await import('$lib/api/iso');
			const { abandonJob } = await import('$lib/api/jobs');
			renderWidget({ status: 'awaiting_review', drive_id: 'drv_iso_1' }, createIsoDrive('a.iso'));
			await fireEvent.click(await screen.findByText('Cancel'));
			await fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Cancel' }));
			expect(screen.queryByRole('dialog')).toBeNull();
			expect(cancelIsoRip).not.toHaveBeenCalled();
			expect(abandonJob).not.toHaveBeenCalled();
		});

		it.each([
			[true, 'Any partial rip in the raw folder is removed too (Settings > Ripping > Raw files).'],
			[false, 'Any partial rip in the raw folder is kept (Settings > Ripping > Raw files).']
		])(
			"remove_raw_on_abandon=%s: an ISO rip's confirmation says what happens to the partial rip",
			async (removeRaw, note) => {
				setRemoveRawOnAbandon(removeRaw);
				renderWidget({ status: 'awaiting_review', drive_id: 'drv_iso_1' }, createIsoDrive('a.iso'));
				await fireEvent.click(await screen.findByText('Cancel'));
				expect(screen.getByText(`Cancel this rip and remove the virtual drive? ${note}`)).toBeInTheDocument();
				await fireEvent.click(screen.getByRole('button', { name: 'Cancel job' }));
				const { cancelIsoRip } = await import('$lib/api/iso');
				expect(cancelIsoRip).toHaveBeenLastCalledWith('drv_iso_1', removeRaw);
			}
		);

		it('treats a retired virtual drive as a plain drive', async () => {
			const { cancelIsoRip } = await import('$lib/api/iso');
			const { abandonJob } = await import('$lib/api/jobs');
			const { container } = renderWidget(
				{ id: 'job_r', status: 'awaiting_review', drive_id: 'drv_iso_1' },
				createIsoDrive('Done.iso', 'iso', { retired: true })
			);
			await waitFor(() => expect(screen.getByText('Cancel')).toBeInTheDocument());
			expect(screen.queryByText('ISO')).not.toBeInTheDocument();
			expect(screen.getByText('Done.iso')).toBeInTheDocument();
			expect(container.querySelector('.disc-review-widget')).toHaveAttribute('data-source', 'disc');
			await fireEvent.click(screen.getByText('Cancel'));
			await fireEvent.click(screen.getByRole('button', { name: 'Cancel job' }));
			await waitFor(() => expect(abandonJob).toHaveBeenCalledWith('job_r', null));
			expect(cancelIsoRip).not.toHaveBeenCalled();
		});
	});

	describe('already ripped', () => {
		const held = createJob({
			status: 'awaiting_review',
			title: 'Resident Evil: Retribution',
			wait_start_time: null,
			metadata_json: { previously_ripped: { job_id: 'job_old' } } as never
		});
		const previous = {
			job_id: 'job_old',
			title: 'Resident Evil: Retribution',
			year: 2012,
			status: 'ripped' as const,
			ripped_at: '2026-10-12T06:35:00Z',
			outputs_present: true
		};

		async function renderHeld(previousRip: typeof previous | null) {
			const { fetchJob } = await import('$lib/api/jobs');
			const original = vi.mocked(fetchJob).getMockImplementation();
			vi.mocked(fetchJob).mockResolvedValue({ ...createJobDetail(), job: held, previous_rip: previousRip });
			const ondismiss = vi.fn();
			renderComponent(DiscReviewWidget, { props: { job: held, paused: false, ondismiss } });
			return { ondismiss, restore: () => vi.mocked(fetchJob).mockImplementation(original!) };
		}

		it('names the earlier rip and offers Rip again or Abandon', async () => {
			const { restore } = await renderHeld(previous);
			try {
				const banner = await screen.findByRole('region', { name: 'Already ripped. Rip it again, or abandon?' });
				expect(banner).toHaveClass('banner-warning');
				expect(screen.getByText('ALREADY RIPPED')).toBeInTheDocument();
				const link = await screen.findByRole('link', { name: 'Resident Evil: Retribution' });
				expect(banner).toContainElement(link);
				expect(banner).toContainElement(screen.getByRole('button', { name: 'Rip again' }));
				expect(banner).toContainElement(screen.getByRole('button', { name: 'Abandon' }));
				expect(screen.queryByText('Cancel')).toBeNull();
				expect(link).toHaveAttribute('href', '/jobs/job_old');
				expect(screen.getByText('Its files are still in the library.')).toBeInTheDocument();
				expect(screen.getByRole('button', { name: 'Rip again' })).toBeInTheDocument();
				expect(screen.getByRole('button', { name: 'Abandon' })).toBeInTheDocument();
				expect(screen.queryByRole('button', { name: 'Start rip' })).toBeNull();
			} finally {
				restore();
			}
		});

		it('Abandon asks first, titled and labelled Abandon, and abandons on confirm', async () => {
			const { abandonJob } = await import('$lib/api/jobs');
			const { restore } = await renderHeld(previous);
			try {
				await fireEvent.click(await screen.findByRole('button', { name: 'Abandon' }));
				expect(screen.getByText('Abandon job')).toBeInTheDocument();
				expect(
					screen.getByText(
						'Abandon this job? Any partial rip in the raw folder is removed too, unless Settings > Ripping > Raw files says to keep it.'
					)
				).toBeInTheDocument();
				expect(abandonJob).not.toHaveBeenCalled();
				const buttons = screen.getAllByRole('button', { name: 'Abandon' });
				await fireEvent.click(buttons[buttons.length - 1]);
				await waitFor(() => expect(abandonJob).toHaveBeenCalledWith('job_1', null));
			} finally {
				restore();
			}
		});

		it('Abandon abandons nothing when its confirmation is dismissed', async () => {
			const { abandonJob } = await import('$lib/api/jobs');
			const { ondismiss, restore } = await renderHeld(previous);
			try {
				await fireEvent.click(await screen.findByRole('button', { name: 'Abandon' }));
				await fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Cancel' }));
				expect(screen.queryByRole('dialog')).toBeNull();
				expect(abandonJob).not.toHaveBeenCalled();
				expect(ondismiss).not.toHaveBeenCalled();
			} finally {
				restore();
			}
		});

		it('Rip again starts the held disc', async () => {
			const { startWaitingJob } = await import('$lib/api/jobs');
			const { ondismiss, restore } = await renderHeld(previous);
			try {
				await fireEvent.click(await screen.findByRole('button', { name: 'Rip again' }));
				await waitFor(() => expect(startWaitingJob).toHaveBeenCalledWith('job_1'));
				await waitFor(() => expect(ondismiss).toHaveBeenCalled());
			} finally {
				restore();
			}
		});

		it('says so when the earlier job has since been deleted', async () => {
			const { restore } = await renderHeld(null);
			try {
				expect(await screen.findByText('Ripped before, but that job has since been deleted.')).toBeInTheDocument();
			} finally {
				restore();
			}
		});
	});

	describe('ripped, awaiting identity', () => {
		const ripped = createJob({ status: 'ripped_awaiting_identify', title: 'Iron Man', year: 2008 });

		async function renderRipped() {
			const { fetchJob } = await import('$lib/api/jobs');
			const original = vi.mocked(fetchJob).getMockImplementation();
			vi.mocked(fetchJob).mockResolvedValue({ ...createJobDetail(), job: ripped });
			const ondismiss = vi.fn();
			renderComponent(DiscReviewWidget, { props: { job: ripped, paused: false, ondismiss } });
			return { ondismiss, restore: () => vi.mocked(fetchJob).mockImplementation(original!) };
		}

		it('offers Start, not Start rip, and says the disc is ripped', async () => {
			const { restore } = await renderRipped();
			try {
				const save = await screen.findByRole('button', { name: 'Start' });
				expect(save).toHaveAttribute('title', 'Save the identity and send the ripped files on to their session');
				expect(screen.queryByRole('button', { name: 'Start rip' })).toBeNull();
				const banner = screen.getByRole('region', { name: 'Ripped, but not identified' });
				expect(banner).toHaveClass('banner-warning');
				expect(banner).toHaveTextContent('Search for the title so the files can be named and filed.');
				expect(screen.queryByText('Awaiting review')).toBeNull();
			} finally {
				restore();
			}
		});

		it('Start resolves the job without starting a rip', async () => {
			const { resolveJob, startWaitingJob } = await import('$lib/api/jobs');
			const { ondismiss, restore } = await renderRipped();
			try {
				await fireEvent.click(await screen.findByRole('button', { name: 'Start' }));
				await waitFor(() =>
					expect(resolveJob).toHaveBeenCalledWith('job_1', {
						title: 'Iron Man',
						year: 2008,
						disc_number: null,
						disc_total: null
					})
				);
				await waitFor(() => expect(ondismiss).toHaveBeenCalled());
				expect(startWaitingJob).not.toHaveBeenCalled();
			} finally {
				restore();
			}
		});
	});

	describe('partial rip, still unidentified', () => {
		const partial = createJob({
			status: 'ripped_partial',
			title: 'MY_DISC',
			metadata_json: { flags: { unidentified: true } }
		});

		async function renderPartial() {
			const { fetchJob } = await import('$lib/api/jobs');
			const original = vi.mocked(fetchJob).getMockImplementation();
			vi.mocked(fetchJob).mockResolvedValue({ ...createJobDetail(), job: partial });
			const ondismiss = vi.fn();
			renderComponent(DiscReviewWidget, { props: { job: partial, paused: false, ondismiss } });
			return { ondismiss, restore: () => vi.mocked(fetchJob).mockImplementation(original!) };
		}

		it('asks for the identity, not a session', async () => {
			const { restore } = await renderPartial();
			try {
				await screen.findByRole('button', { name: 'Start' });
				expect(screen.getByText('Ripped, but not identified')).toBeInTheDocument();
				expect(screen.getByText('IDENTIFY')).toBeInTheDocument();
				expect(screen.queryByText('RIPPED | NEEDS SESSION')).toBeNull();
				expect(screen.queryByText('Ripped. Choose a session to transcode with')).toBeNull();
				expect(screen.queryByRole('button', { name: 'Apply session & transcode' })).toBeNull();
			} finally {
				restore();
			}
		});

		it('Start resolves the job without starting a rip', async () => {
			const { resolveJob, startWaitingJob } = await import('$lib/api/jobs');
			const { ondismiss, restore } = await renderPartial();
			try {
				await fireEvent.click(await screen.findByRole('button', { name: 'Start' }));
				await waitFor(() =>
					expect(resolveJob).toHaveBeenCalledWith('job_1', {
						title: 'MY_DISC',
						year: 2024,
						disc_number: null,
						disc_total: null
					})
				);
				await waitFor(() => expect(ondismiss).toHaveBeenCalled());
				expect(startWaitingJob).not.toHaveBeenCalled();
			} finally {
				restore();
			}
		});
	});

	describe('held identity suggestion', () => {
		const suggestionMeta = {
			identify_report: heldReport({
				provider: 'tmdb',
				title: 'Iron Man',
				year: 2008,
				kind: 'movie',
				poster_url: 'https://image.tmdb.org/t/p/w500/abc.jpg'
			}),
			flags: { unidentified: true }
		};
		const heldFor = (disc_type: 'bluray' | 'cd' = 'bluray', extraMeta: Record<string, unknown> = {}) =>
			createJob({
				status: 'awaiting_review',
				title: 'MY_DISC',
				disc_type,
				wait_start_time: null,
				metadata_json: { ...suggestionMeta, ...extraMeta } as never
			});

		async function renderSuggested(disc_type: 'bluray' | 'cd' = 'bluray', extraMeta: Record<string, unknown> = {}) {
			const held = heldFor(disc_type, extraMeta);
			const { fetchJob } = await import('$lib/api/jobs');
			const original = vi.mocked(fetchJob).getMockImplementation();
			vi.mocked(fetchJob).mockResolvedValue({ ...createJobDetail(), job: held });
			const onrefresh = vi.fn();
			renderComponent(DiscReviewWidget, { props: { job: held, paused: false, onrefresh } });
			return { onrefresh, restore: () => vi.mocked(fetchJob).mockImplementation(original!) };
		}

		it('shows the match banner alone, with the match line, and keeps Start rip in the row', async () => {
			const { restore } = await renderSuggested();
			try {
				const banner = await screen.findByRole('region', { name: 'ARM found a match. Use it, or search?' });
				expect(screen.getByText('CONFIRM TITLE')).toBeInTheDocument();
				expect(screen.getByTestId('identity-suggestion')).toBeInTheDocument();
				expect(banner).toHaveTextContent('Iron Man (2008)');
				expect(screen.getAllByRole('region')).toHaveLength(1);
				const start = screen.getByRole('button', { name: 'Start rip' });
				expect(start.closest('.disc-review-widget-actions')).not.toBeNull();
			} finally {
				restore();
			}
		});

		it('Use this title accepts, reloads the detail and refreshes the parent', async () => {
			const { acceptIdentitySuggestion, fetchJob } = await import('$lib/api/jobs');
			const { onrefresh, restore } = await renderSuggested();
			try {
				await waitFor(() => expect(fetchJob).toHaveBeenCalledTimes(1));
				await fireEvent.click(await screen.findByRole('button', { name: 'Use this title' }));
				await waitFor(() => expect(acceptIdentitySuggestion).toHaveBeenCalledWith('job_1'));
				await waitFor(() => expect(onrefresh).toHaveBeenCalled());
				await waitFor(() => expect(fetchJob).toHaveBeenCalledTimes(2));
			} finally {
				restore();
			}
		});

		it('Search instead opens the title search for a video disc', async () => {
			const { restore } = await renderSuggested();
			try {
				expect(screen.queryByPlaceholderText('Title...')).toBeNull();
				await fireEvent.click(await screen.findByRole('button', { name: 'Search instead' }));
				expect(await screen.findByPlaceholderText('Title...')).toBeInTheDocument();
			} finally {
				restore();
			}
		});

		it('Search instead opens the music search for a CD', async () => {
			const { restore } = await renderSuggested('cd');
			try {
				expect(screen.queryByPlaceholderText('Album or title...')).toBeNull();
				await fireEvent.click(await screen.findByRole('button', { name: 'Search instead' }));
				expect(await screen.findByPlaceholderText('Album or title...')).toBeInTheDocument();
			} finally {
				restore();
			}
		});

		it('on a previously-ripped hold, keeps the hold label and badge and still offers the banner', async () => {
			const { acceptIdentitySuggestion } = await import('$lib/api/jobs');
			const { onrefresh, restore } = await renderSuggested('bluray', { previously_ripped: { job_id: 'job_old' } });
			try {
				expect(
					await screen.findByRole('region', { name: 'Already ripped. Rip it again, or abandon?' })
				).toBeInTheDocument();
				expect(screen.getByText('ALREADY RIPPED')).toBeInTheDocument();
				expect(screen.queryByText('CONFIRM TITLE')).toBeNull();
				expect(screen.getByRole('region', { name: 'ARM found a match. Use it, or search?' })).toBeInTheDocument();
				expect(screen.getByTestId('identity-suggestion')).toBeInTheDocument();
				await fireEvent.click(screen.getByRole('button', { name: 'Use this title' }));
				await waitFor(() => expect(acceptIdentitySuggestion).toHaveBeenCalledWith('job_1'));
				await waitFor(() => expect(onrefresh).toHaveBeenCalled());
			} finally {
				restore();
			}
		});

		it('a guest sees the banner without its buttons', async () => {
			const auth = (await import('$lib/stores/auth')) as unknown as { __setRole: (r: string | null) => void };
			auth.__setRole('guest');
			const { restore } = await renderSuggested();
			try {
				expect(await screen.findByTestId('identity-suggestion')).toBeInTheDocument();
				expect(screen.queryByRole('button', { name: 'Use this title' })).toBeNull();
				expect(screen.queryByRole('button', { name: 'Search instead' })).toBeNull();
			} finally {
				auth.__setRole('admin');
				restore();
			}
		});
	});

	describe('footer wrap', () => {
		it('wraps the footer actions', async () => {
			const { container } = renderWidget({ status: 'awaiting_review' });
			await waitFor(() => expect(screen.getByText('Start rip')).toBeInTheDocument());
			expect(container.querySelector('.disc-review-widget-actions')).toHaveClass('flex-wrap');
		});
	});

	describe('why the automatic match missed', () => {
		async function renderMissed(meta: Record<string, unknown>) {
			const missed = createJob({
				status: 'awaiting_user_id',
				title: 'MY_DISC',
				disc_type: 'dvd',
				metadata_json: meta as never
			});
			const { fetchJob } = await import('$lib/api/jobs');
			const original = vi.mocked(fetchJob).getMockImplementation();
			vi.mocked(fetchJob).mockResolvedValue({ ...createJobDetail(), job: missed });
			renderComponent(DiscReviewWidget, { props: { job: missed, paused: false } });
			return () => vi.mocked(fetchJob).mockImplementation(original!);
		}

		it('says which title no source matched', async () => {
			const restore = await renderMissed({
				flags: {},
				identify_report: report({
					queries: ['MY DISC'],
					attempts: [{ provider: 'tmdb', capability: 'search', query: 'MY DISC', status: 'miss', count: 0, ms: 50 }]
				})
			});
			try {
				expect(await screen.findByTestId('identify-miss-reason')).toHaveTextContent(
					'No close match for "MY DISC". Try another source in the search below.'
				);
			} finally {
				restore();
			}
		});

		it('shows no line for an older job with no attempts', async () => {
			const { fetchJob } = await import('$lib/api/jobs');
			const restore = await renderMissed({ flags: {} });
			try {
				await waitFor(() => expect(fetchJob).toHaveBeenCalled());
				expect(await screen.findByText('MY_DISC')).toBeInTheDocument();
				expect(screen.queryByTestId('identify-miss-reason')).toBeNull();
			} finally {
				restore();
			}
		});
	});
});
