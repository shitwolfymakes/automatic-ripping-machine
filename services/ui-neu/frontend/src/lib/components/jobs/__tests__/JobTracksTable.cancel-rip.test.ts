import { describe, it, expect, vi, afterEach } from 'vitest';
import { renderComponent, screen, fireEvent, cleanup, waitFor, within } from '$lib/testing/render';
import JobTracksTable from '../JobTracksTable.svelte';
import { reviewGateOf } from '$lib/jobs/review-gate';
import { createJob, createTrack } from '$lib/__fixtures__/job';
import type { TrackView } from '$lib/types/api.gen';

vi.mock('$lib/stores/auth', async () => {
	const { derived, writable } = await import('svelte/store');
	const _role = writable<string | null>('admin');
	return {
		role: { subscribe: _role.subscribe },
		isAdmin: derived(_role, (r) => r === 'admin'),
		__setRole: (r: string | null) => _role.set(r)
	};
});
vi.mock('$lib/api/jobs', () => ({
	cancelTrackRip: vi.fn(() => Promise.resolve()),
	searchMetadata: vi.fn(),
	fetchMediaDetail: vi.fn(),
	clearTrackTitle: vi.fn(),
	updateTrack: vi.fn()
}));
vi.mock('$lib/stores/toast.svelte', () => ({ addToast: vi.fn() }));

import { cancelTrackRip } from '$lib/api/jobs';
import { addToast } from '$lib/stores/toast.svelte';
import * as authStore from '$lib/stores/auth';

const setRole = (authStore as unknown as { __setRole: (r: string | null) => void }).__setRole;

function renderTable(tracks: TrackView[], onripcancelled = vi.fn()) {
	const job = createJob({ id: 'job_r', status: 'ripping' });
	renderComponent(JobTracksTable, {
		job,
		gate: reviewGateOf(job, undefined, false),
		tracks,
		previewByTrack: new Map(),
		onexcludedchange: vi.fn(),
		ontitleapplied: vi.fn(),
		onstageretried: vi.fn(),
		onripcancelled
	});
	return onripcancelled;
}

const ripping = () => [
	createTrack({ id: 'trk_1', index: 1, status: 'done', can_cancel_rip: false }),
	createTrack({ id: 'trk_2', index: 2, status: 'in_progress', can_cancel_rip: true }),
	createTrack({ id: 'trk_3', index: 3, status: 'queued', can_cancel_rip: true })
];

const cancelButtons = () => screen.queryAllByRole('button', { name: 'Cancel' });

describe('JobTracksTable per-title rip cancel', () => {
	afterEach(() => {
		cleanup();
		setRole('admin');
		vi.clearAllMocks();
	});

	it('shows a Cancel on each title still to rip', () => {
		renderTable(ripping());
		const rows = Array.from(document.querySelectorAll<HTMLElement>('tr.table-row'));
		expect(rows.map((row) => within(row).queryByRole('button', { name: 'Cancel' }) !== null)).toEqual([
			false,
			true,
			true
		]);
	});

	it('cancels the title after the confirm and asks for a reload', async () => {
		const onripcancelled = renderTable(ripping());
		await fireEvent.click(cancelButtons()[1]);
		expect(cancelTrackRip).not.toHaveBeenCalled();
		await fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Cancel rip' }));
		await waitFor(() => expect(cancelTrackRip).toHaveBeenCalledWith('job_r', 'trk_3'));
		expect(onripcancelled).toHaveBeenCalled();
	});

	it('disables the Cancel and says Cancelling while the request is out', async () => {
		let settle!: () => void;
		vi.mocked(cancelTrackRip).mockImplementationOnce(
			() => new Promise<TrackView>((resolve) => (settle = () => resolve(createTrack({ id: 'trk_3' }))))
		);
		renderTable(ripping());
		await fireEvent.click(cancelButtons()[1]);
		await fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Cancel rip' }));
		const cancelling = await screen.findByRole('button', { name: 'Cancelling...' });
		expect(cancelling).toBeDisabled();
		expect(cancelButtons()).toHaveLength(1);
		settle();
		await waitFor(() => expect(screen.queryByRole('button', { name: 'Cancelling...' })).toBeNull());
	});

	it('leaves the title alone when the confirm is dismissed', async () => {
		renderTable(ripping());
		await fireEvent.click(cancelButtons()[0]);
		await fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Cancel' }));
		expect(screen.queryByRole('dialog')).toBeNull();
		expect(cancelTrackRip).not.toHaveBeenCalled();
	});

	it('toasts when the cancel is refused', async () => {
		vi.mocked(cancelTrackRip).mockRejectedValueOnce(new Error('the title already finished'));
		const onripcancelled = renderTable(ripping());
		await fireEvent.click(cancelButtons()[0]);
		await fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Cancel rip' }));
		await waitFor(() => expect(addToast).toHaveBeenCalledWith(expect.objectContaining({ title: 'Cancel failed' })));
		expect(onripcancelled).not.toHaveBeenCalled();
	});

	it('offers no Cancel to a guest', () => {
		setRole('guest');
		renderTable(ripping());
		expect(cancelButtons()).toEqual([]);
	});
});
