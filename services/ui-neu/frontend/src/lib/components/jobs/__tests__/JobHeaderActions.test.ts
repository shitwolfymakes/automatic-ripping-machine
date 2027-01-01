import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { renderComponent, screen, fireEvent, waitFor, cleanup, within } from '$lib/testing/render';
import JobHeaderActions from '../JobHeaderActions.svelte';
import { actionsFor, createJob, createJobDetail, createTrack } from '$lib/__fixtures__/job';
import { JobDetail } from '$lib/stores/job-detail.svelte';
import { DiscReviewJobActions } from '$lib/stores/disc-review-job-actions.svelte';
import { reviewGateOf } from '$lib/jobs/review-gate';
import * as authStore from '$lib/stores/auth';
import { abandonJob, deleteJob, ripWholeDisc, setJobMediaType } from '$lib/api/jobs';
import type { JobView, TitlesReadView, TrackView } from '$lib/types/api.gen';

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
	setJobMediaType: vi.fn(),
	abandonJob: vi.fn(),
	deleteJob: vi.fn(),
	ripAgain: vi.fn(),
	startWaitingJob: vi.fn(),
	ripWholeDisc: vi.fn()
}));

const setRole = (authStore as unknown as { __setRole: (r: string | null) => void }).__setRole;

function render(job: JobView, tracks: TrackView[] = [], titles_read: TitlesReadView = { state: 'ready' }) {
	const jobDetail = new JobDetail(() => 'job_1');
	jobDetail.detail = createJobDetail({ ...job, tracks, titles_read });
	const load = vi.spyOn(jobDetail, 'load').mockResolvedValue(undefined);
	const handlers = {
		onmediatypechanged: vi.fn(),
		onapply: vi.fn(),
		ondelete: vi.fn()
	};
	const actions = new DiscReviewJobActions({ dismiss: () => jobDetail.load(), refresh: () => jobDetail.load() });
	const gate = reviewGateOf(jobDetail.detail.job, jobDetail.detail.titles_read, actions.titlesRetryPending);
	renderComponent(JobHeaderActions, { job: jobDetail.detail.job, jobDetail, gate, actions, ...handlers });
	return { ...handlers, load };
}

beforeEach(() => {
	setRole('admin');
	vi.mocked(setJobMediaType).mockResolvedValue(undefined as never);
});
afterEach(cleanup);

describe('JobHeaderActions', () => {
	it('shows the media type switch on a DVD or Blu-ray job and reports a change', async () => {
		const { onmediatypechanged } = render(createJob({ disc_type: 'dvd', status: 'ripped' }));
		await fireEvent.click(screen.getByRole('radio', { name: 'TV' }));
		await waitFor(() => expect(onmediatypechanged).toHaveBeenCalledWith('tv'));
	});

	it('hides the media type switch on a CD', () => {
		render(createJob({ disc_type: 'cd', status: 'ripped' }));
		expect(screen.queryByRole('radiogroup', { name: 'Media type' })).toBeNull();
	});

	it.each([
		['a CD with an identity', { disc_type: 'cd', status: 'ripped' }],
		['a disc awaiting an identity', { disc_type: 'dvd', status: 'awaiting_user_id' }]
	] as const)('has no identify button on %s: identity is edited in place', (_label, job) => {
		render(createJob(job));
		expect(screen.queryByTestId('identify-open')).toBeNull();
		expect(screen.queryByRole('button', { name: /Identify disc|Edit identity/ })).toBeNull();
	});

	it('shows the apply button when the job can be applied and reports a click', async () => {
		const { onapply } = render(createJob({ status: 'ripped' }));
		await fireEvent.click(screen.getByTestId('apply-open'));
		expect(onapply).toHaveBeenCalledTimes(1);
	});

	it('hides the apply button when the job cannot be applied', () => {
		render(createJob({ status: 'ripping' }));
		expect(screen.queryByTestId('apply-open')).toBeNull();
	});

	it('shows Start rip at awaiting_review for an admin', () => {
		render(createJob({ status: 'awaiting_review' }));
		expect(screen.getByRole('button', { name: 'Start rip' })).toBeInTheDocument();
	});

	it.each([
		['Rip as data disc', 'data'],
		['ISO dump', 'iso']
	] as const)('%s copies the whole disc of a job whose titles MakeMKV could not read', async (name, copyAs) => {
		vi.mocked(ripWholeDisc).mockResolvedValue(undefined as never);
		const job = createJob({ status: 'awaiting_review' });
		const { load } = render(job, [], { state: 'failed' });
		await fireEvent.click(screen.getByRole('button', { name }));
		await waitFor(() => expect(ripWholeDisc).toHaveBeenCalledWith(job.id, copyAs));
		await waitFor(() => expect(load).toHaveBeenCalled());
	});

	it('hides Start rip once ripping', () => {
		render(createJob({ status: 'ripping' }));
		expect(screen.queryByRole('button', { name: 'Start rip' })).toBeNull();
	});

	it('shows Apply session & transcode after the rip when a session can apply', async () => {
		const { onapply } = render(createJob({ status: 'ripped' }));
		await fireEvent.click(screen.getByRole('button', { name: 'Apply session & transcode' }));
		expect(onapply).toHaveBeenCalledTimes(1);
	});

	it('shows Apply session & transcode instead of Apply session after the rip', () => {
		render(createJob({ status: 'ripped' }));
		expect(screen.getByRole('button', { name: 'Apply session & transcode' })).toBeInTheDocument();
		expect(screen.queryByRole('button', { name: 'Apply session' })).toBeNull();
	});

	it('no longer shows a plain Apply session button before the rip', () => {
		render(createJob({ status: 'awaiting_review', actions: { ...actionsFor('awaiting_review'), can_apply: true } }));
		expect(screen.queryByTestId('apply-open')).toBeNull();
		expect(screen.queryByRole('button', { name: /Apply session/ })).toBeNull();
	});

	it('keeps the JobActions buttons', () => {
		render(createJob({ status: 'ripped' }));
		expect(screen.getByRole('button', { name: 'Rip again' })).toBeInTheDocument();
		expect(screen.getByRole('button', { name: 'Delete' })).toBeInTheDocument();
	});

	it('shows the job actions to an admin', () => {
		render(createJob({ status: 'ripping' }));
		expect(screen.getByRole('button', { name: /abandon/i })).toBeInTheDocument();
	});

	it('reloads the job after an action', async () => {
		vi.mocked(abandonJob).mockResolvedValue(undefined as never);
		const { load } = render(createJob({ status: 'ripping' }));
		await fireEvent.click(screen.getByRole('button', { name: 'Abandon' }));
		await fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Abandon' }));
		await waitFor(() => expect(load).toHaveBeenCalledTimes(1));
	});

	it('reports a delete', async () => {
		vi.mocked(deleteJob).mockResolvedValue(undefined as never);
		const { ondelete } = render(createJob({ status: 'ripped' }));
		await fireEvent.click(screen.getByRole('button', { name: 'Delete' }));
		await fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Delete' }));
		await waitFor(() => expect(ondelete).toHaveBeenCalledTimes(1));
	});

	it('passes the hand-set track count to the media type switch confirmation', async () => {
		const track = createTrack({ identity_provenance: { episode_number: 'manual' } });
		render(createJob({ disc_type: 'dvd', status: 'ripped', media_type: 'tv' }), [track]);
		await fireEvent.click(screen.getByRole('radio', { name: 'Movie' }));
		expect(screen.getByText(/1 track has episodes you set by hand/)).toBeInTheDocument();
	});

	it('shows a guest none of the actions', () => {
		setRole('guest');
		render(createJob({ disc_type: 'dvd', status: 'awaiting_user_id' }));
		expect(screen.queryByRole('radiogroup', { name: 'Media type' })).toBeNull();
		expect(screen.queryByTestId('identify-open')).toBeNull();
		expect(screen.queryByTestId('apply-open')).toBeNull();
		expect(screen.queryByRole('button')).toBeNull();
	});

	it('sizes the type switch and Start rip to the full control height, like the other header buttons', () => {
		render(createJob({ status: 'awaiting_review', disc_type: 'dvd' }));
		expect(screen.getByRole('radiogroup', { name: 'Media type' })).toHaveAttribute('data-size', 'md');
		expect(screen.getByRole('button', { name: 'Start rip' })).toHaveAttribute('data-size', 'md');
	});
});
