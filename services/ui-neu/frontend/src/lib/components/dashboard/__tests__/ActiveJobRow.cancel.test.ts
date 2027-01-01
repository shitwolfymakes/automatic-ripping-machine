import { describe, it, expect, vi, afterEach } from 'vitest';
import { renderComponent, screen, fireEvent, cleanup, waitFor, within } from '$lib/testing/render';
import ActiveJobRow from '../ActiveJobRow.svelte';
import { createJob, actionsFor } from '../../../__fixtures__/job';

// The row's Cancel rip and Cancel transcode: every branch of their code is forced here, including the
// dialog's own Cancel and the job-id fallback of a title-less job's confirm message for both kinds. The open
// arms the coverage tool still reports on the row are Svelte's compiled `?? ''` text fallbacks, named in
// ActiveJobRow.branches.test.ts.

vi.mock('$lib/stores/job-live.svelte', () => ({
	jobLive: { watch: vi.fn(() => () => {}), get: vi.fn(() => ({ rip: null, transcode: null })) }
}));
vi.mock('$lib/stores/auth', async () => {
	const { derived, writable } = await import('svelte/store');
	const _role = writable<string | null>('admin');
	return { role: { subscribe: _role.subscribe }, isAdmin: derived(_role, (r) => r === 'admin') };
});
vi.mock('$lib/api/iso', () => ({ cancelIsoRip: vi.fn(() => Promise.resolve()) }));
vi.mock('$lib/api/jobs', () => ({
	abandonJob: vi.fn(() => Promise.resolve()),
	cancelJobTranscodes: vi.fn(() => Promise.resolve())
}));
vi.mock('$lib/stores/toast.svelte', () => ({ addToast: vi.fn() }));

import { abandonJob, cancelJobTranscodes } from '$lib/api/jobs';
import { addToast } from '$lib/stores/toast.svelte';

const TRANSCODING = { ...actionsFor('ripped'), can_cancel_transcode: true, can_delete: false };

describe('ActiveJobRow cancel', () => {
	afterEach(() => {
		cleanup();
		vi.clearAllMocks();
	});

	it('offers Cancel rip on a ripping job and abandons it after the confirm', async () => {
		const onrefresh = vi.fn();
		renderComponent(ActiveJobRow, { props: { job: createJob({ id: 'job_r', status: 'ripping' }), onrefresh } });
		await fireEvent.click(screen.getByRole('button', { name: 'Cancel rip' }));
		expect(abandonJob).not.toHaveBeenCalled();
		await fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Cancel rip' }));
		await waitFor(() => expect(abandonJob).toHaveBeenCalledWith('job_r', null));
		expect(onrefresh).toHaveBeenCalled();
	});

	it('offers Cancel transcode on a transcoding job and cancels its transcodes after the confirm', async () => {
		const onrefresh = vi.fn();
		renderComponent(ActiveJobRow, {
			props: { job: createJob({ id: 'job_t', status: 'ripped', actions: TRANSCODING }), onrefresh }
		});
		expect(screen.queryByRole('button', { name: 'Cancel rip' })).toBeNull();
		await fireEvent.click(screen.getByRole('button', { name: 'Cancel transcode' }));
		await fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Cancel transcode' }));
		await waitFor(() => expect(cancelJobTranscodes).toHaveBeenCalledWith('job_t'));
		expect(onrefresh).toHaveBeenCalled();
	});

	it('keeps the job when the dialog is dismissed', async () => {
		renderComponent(ActiveJobRow, { props: { job: createJob({ id: 'job_k', status: 'ripping' }) } });
		await fireEvent.click(screen.getByRole('button', { name: 'Cancel rip' }));
		await fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Cancel' }));
		await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
		expect(abandonJob).not.toHaveBeenCalled();
	});

	it.each([
		['ripping', actionsFor('ripping'), 'Cancel rip', 'Cancel the rip of "job_untitled"?'],
		['ripped', TRANSCODING, 'Cancel transcode', 'Cancel the transcodes of job "job_untitled"?']
	] as const)('names a title-less %s job by its id in the confirm', async (status, actions, button, message) => {
		renderComponent(ActiveJobRow, {
			props: { job: createJob({ id: 'job_untitled', status, title: '', actions }) }
		});
		await fireEvent.click(screen.getByRole('button', { name: button }));
		expect(within(screen.getByRole('dialog')).getByText(message)).toBeInTheDocument();
	});

	it('shows no cancel on a job that is neither ripping nor transcoding', () => {
		renderComponent(ActiveJobRow, { props: { job: createJob({ status: 'ripped' }) } });
		expect(screen.queryByRole('button', { name: 'Cancel rip' })).toBeNull();
		expect(screen.queryByRole('button', { name: 'Cancel transcode' })).toBeNull();
	});

	it('toasts when the cancel fails', async () => {
		vi.mocked(abandonJob).mockRejectedValueOnce(new Error('nope'));
		renderComponent(ActiveJobRow, { props: { job: createJob({ status: 'ripping' }) } });
		await fireEvent.click(screen.getByRole('button', { name: 'Cancel rip' }));
		await fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Cancel rip' }));
		await waitFor(() => expect(addToast).toHaveBeenCalledWith(expect.objectContaining({ tone: 'error' })));
	});
});
