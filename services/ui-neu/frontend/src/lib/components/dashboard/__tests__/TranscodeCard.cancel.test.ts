import { describe, it, expect, vi, afterEach } from 'vitest';
import { renderComponent, screen, fireEvent, cleanup, waitFor, within } from '$lib/testing/render';
import TranscodeCard from '../TranscodeCard.svelte';
import type { TranscodeTaskView } from '$lib/types/api.gen';

vi.mock('$lib/stores/job-live.svelte', () => ({
	jobLive: { followTask: vi.fn(() => () => {}), task: vi.fn(() => null) }
}));
vi.mock('$lib/stores/auth', async () => {
	const { derived, writable } = await import('svelte/store');
	const _role = writable<string | null>('admin');
	return { role: { subscribe: _role.subscribe }, isAdmin: derived(_role, (r) => r === 'admin') };
});
vi.mock('$lib/api/transcoder', () => ({
	deleteTranscoderJob: vi.fn(() => Promise.resolve()),
	stopTranscoderJob: vi.fn(() => Promise.resolve())
}));
vi.mock('$lib/stores/toast.svelte', () => ({ addToast: vi.fn() }));

import { deleteTranscoderJob, stopTranscoderJob } from '$lib/api/transcoder';
import { addToast } from '$lib/stores/toast.svelte';

function task(overrides: Partial<TranscodeTaskView> = {}): TranscodeTaskView {
	return {
		id: 't-9',
		session_application_id: 'sap-1',
		job_id: 'job-1',
		source_track_id: 'track-1',
		status: 'in_progress',
		output_path: '/media/a.mkv',
		progress_pct: 10,
		attempts: 1,
		claimed_by: null,
		claim_heartbeat_at: null,
		last_error: null,
		created_at: '2025-06-15T10:05:00Z',
		updated_at: '2025-06-15T11:00:00Z',
		...overrides
	};
}

describe('TranscodeCard cancel', () => {
	afterEach(() => {
		cleanup();
		vi.clearAllMocks();
	});

	it.each([
		['in_progress', null],
		['queued', 'gpu']
	] as const)('stops a running %s task after the confirm', async (status, pool) => {
		const onrefresh = vi.fn();
		renderComponent(TranscodeCard, { props: { job: task({ status, pool }), onrefresh } });
		await fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
		expect(stopTranscoderJob).not.toHaveBeenCalled();
		await fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Cancel task' }));
		await waitFor(() => expect(stopTranscoderJob).toHaveBeenCalledWith('t-9'));
		expect(deleteTranscoderJob).not.toHaveBeenCalled();
		expect(onrefresh).toHaveBeenCalled();
	});

	it('removes a queued task the dispatcher holds after the confirm', async () => {
		renderComponent(TranscodeCard, { props: { job: task({ status: 'queued', pool: null }) } });
		await fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
		await fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Cancel task' }));
		await waitFor(() => expect(deleteTranscoderJob).toHaveBeenCalledWith('t-9'));
		expect(stopTranscoderJob).not.toHaveBeenCalled();
	});

	it('keeps the task when the dialog is dismissed', async () => {
		renderComponent(TranscodeCard, { props: { job: task() } });
		await fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
		await fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Cancel' }));
		await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
		expect(stopTranscoderJob).not.toHaveBeenCalled();
	});

	it('offers no Cancel on a finished task', () => {
		renderComponent(TranscodeCard, { props: { job: task({ status: 'done' }) } });
		expect(screen.queryByRole('button', { name: 'Cancel' })).toBeNull();
	});

	it('toasts when the cancel fails', async () => {
		vi.mocked(stopTranscoderJob).mockRejectedValueOnce(new Error('dispatcher unavailable'));
		renderComponent(TranscodeCard, { props: { job: task() } });
		await fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
		await fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Cancel task' }));
		await waitFor(() => expect(addToast).toHaveBeenCalledWith(expect.objectContaining({ tone: 'error' })));
	});
});
