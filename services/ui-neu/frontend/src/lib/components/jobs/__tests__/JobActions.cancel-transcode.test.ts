import { describe, it, expect, vi, afterEach } from 'vitest';
import { renderComponent, screen, fireEvent, cleanup, waitFor, within } from '$lib/testing/render';
import JobActions from '../JobActions.svelte';
import { createJob } from '../../../__fixtures__/job';

vi.mock('$lib/api/jobs', () => ({
	abandonJob: vi.fn(() => Promise.resolve()),
	cancelJobTranscodes: vi.fn(() => Promise.resolve()),
	deleteJob: vi.fn(() => Promise.resolve()),
	ripAgain: vi.fn(() => Promise.resolve({ started_job_id: null, armed: true }))
}));

import { cancelJobTranscodes } from '$lib/api/jobs';

const TRANSCODING = {
	can_resolve: true,
	can_apply: true,
	can_abandon: false,
	can_cancel_transcode: true,
	can_delete: false
};

describe('JobActions cancel transcode', () => {
	afterEach(() => {
		cleanup();
		vi.clearAllMocks();
	});

	it('replaces Delete while a transcode is running', () => {
		renderComponent(JobActions, { props: { job: createJob({ status: 'ripped', actions: TRANSCODING }) } });
		expect(screen.getByRole('button', { name: 'Cancel transcode' })).toBeInTheDocument();
		expect(screen.queryByRole('button', { name: 'Delete' })).toBeNull();
	});

	it('offers Delete, not Cancel transcode, once nothing is transcoding', () => {
		renderComponent(JobActions, { props: { job: createJob({ status: 'ripped' }) } });
		expect(screen.getByRole('button', { name: 'Delete' })).toBeInTheDocument();
		expect(screen.queryByRole('button', { name: 'Cancel transcode' })).toBeNull();
	});

	it('asks first, then cancels the job transcodes and reports it', async () => {
		const onaction = vi.fn();
		renderComponent(JobActions, {
			props: { job: createJob({ id: 'job_t', status: 'ripped', actions: TRANSCODING }), onaction }
		});
		await fireEvent.click(screen.getByRole('button', { name: 'Cancel transcode' }));
		expect(cancelJobTranscodes).not.toHaveBeenCalled();
		await fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Cancel transcode' }));
		expect(cancelJobTranscodes).toHaveBeenCalledWith('job_t');
		await waitFor(() => expect(screen.getByText('Transcode cancelled')).toBeInTheDocument());
		expect(onaction).toHaveBeenCalled();
	});
});
