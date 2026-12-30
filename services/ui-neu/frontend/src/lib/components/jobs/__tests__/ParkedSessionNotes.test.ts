import { describe, it, expect, vi, afterEach } from 'vitest';
import { renderComponent, screen, fireEvent, cleanup, waitFor } from '$lib/testing/render';
import ParkedSessionNotes from '../ParkedSessionNotes.svelte';
import { createJob } from '../../../__fixtures__/job';
import { ApiError } from '$lib/api/client';
import type { CollisionInfo, JobView, ParkedApplicationView } from '$lib/types/api.gen';

vi.mock('$lib/api/jobs', () => ({
	applySession: vi.fn()
}));

import { applySession } from '$lib/api/jobs';
const mockApply = vi.mocked(applySession);

const NAMES = new Map([['ses_tv', 'TV Plex 1080p']]);

function collision(over: Partial<CollisionInfo> = {}): CollisionInfo {
	return {
		output_path: 'TV/Kolchak/S01D01T01.mkv',
		existing_task_id: null,
		on_filesystem: true,
		reason: 'on_disk',
		existing_job_id: null,
		...over
	};
}

function ripped(parked: ParkedApplicationView[]): JobView {
	return createJob({ id: 'job_me', status: 'ripped', parked_applications: parked });
}

function renderNotes(job: JobView, canAct = true) {
	const onapplied = vi.fn();
	renderComponent(ParkedSessionNotes, { props: { job, sessionNames: NAMES, canAct, onapplied } });
	return { onapplied };
}

afterEach(() => {
	cleanup();
	mockApply.mockReset();
});

describe('ParkedSessionNotes', () => {
	it('renders nothing without a reason to act on', () => {
		renderNotes(ripped([{ id: 'sap_1', session_id: 'ses_tv', reason: null }]));
		expect(screen.queryByTestId('parked-note')).toBeNull();
	});

	it('transcoding off: names the session and links to Settings > Transcoding', () => {
		renderNotes(ripped([{ id: 'sap_1', session_id: 'ses_tv', reason: 'transcode_disabled' }]));
		expect(screen.getByTestId('parked-note')).toHaveClass('alert', 'alert-warning');
		expect(screen.getByText('TV Plex 1080p is held: transcoding is off')).toBeTruthy();
		expect(screen.getByRole('link', { name: 'Settings > Transcoding' })).toHaveAttribute(
			'href',
			'/settings#transcoding'
		);
		expect(screen.queryByTestId('parked-note-overwrite')).toBeNull();
	});

	it('encoder unavailable: names the encoder and links to Transcode GPUs', () => {
		renderNotes(ripped([{ id: 'sap_1', session_id: 'ses_tv', reason: 'encoder_unavailable', encoder: 'qsv_h265' }]));
		expect(screen.getByText('TV Plex 1080p is held: no GPU can run qsv_h265')).toBeTruthy();
		expect(screen.getByRole('link', { name: 'Transcode GPUs' })).toHaveAttribute('href', '/settings#transcoding');
	});

	it('collisions: lists the existing path and offers overwrite', () => {
		renderNotes(ripped([{ id: 'sap_1', session_id: 'ses_tv', reason: 'collisions', collisions: [collision()] }]));
		expect(screen.getByText('TV Plex 1080p is held: its output already exists')).toBeTruthy();
		expect(screen.getByText('TV/Kolchak/S01D01T01.mkv').tagName).toBe('CODE');
		expect(screen.getByText('(exists on disk)')).toBeTruthy();
		expect(screen.queryByRole('link')).toBeNull();
		expect(screen.getByTestId('parked-note-overwrite')).toHaveTextContent('Apply and overwrite');
	});

	it('collisions held by another job: names it and offers no overwrite', () => {
		const held = collision({ reason: 'existing_task', on_filesystem: false, existing_job_id: 'job_other_12345678' });
		renderNotes(ripped([{ id: 'sap_1', session_id: 'ses_tv', reason: 'collisions', collisions: [held] }]));
		expect(screen.getByText('(queued/done in DB in job 12345678)')).toBeTruthy();
		expect(screen.queryByTestId('parked-note-overwrite')).toBeNull();
	});

	it('hides overwrite from a viewer who cannot apply', () => {
		renderNotes(
			ripped([{ id: 'sap_1', session_id: 'ses_tv', reason: 'collisions', collisions: [collision()] }]),
			false
		);
		expect(screen.queryByTestId('parked-note-overwrite')).toBeNull();
	});

	it('overwrite re-applies the session with overwrite and reports the result', async () => {
		const resp = { session_application: {}, tasks: [], collisions: [], idempotent: false } as never;
		mockApply.mockResolvedValueOnce(resp);
		const { onapplied } = renderNotes(
			ripped([{ id: 'sap_1', session_id: 'ses_tv', reason: 'collisions', collisions: [collision()] }])
		);
		await fireEvent.click(screen.getByTestId('parked-note-overwrite'));
		expect(mockApply).toHaveBeenCalledWith('job_me', { session_id: 'ses_tv', overwrite: true });
		await waitFor(() => expect(onapplied).toHaveBeenCalledWith(resp));
	});

	it('a refused overwrite lists the paths that still collide in place of the recorded ones', async () => {
		const held = collision({ reason: 'existing_task', on_filesystem: false, existing_job_id: 'job_other_12345678' });
		mockApply.mockRejectedValueOnce(new ApiError(409, 'API 409: Conflict', { detail: { collisions: [held] } }));
		renderNotes(ripped([{ id: 'sap_1', session_id: 'ses_tv', reason: 'collisions', collisions: [collision()] }]));
		expect(screen.getByText('(exists on disk)')).toBeTruthy();
		await fireEvent.click(screen.getByTestId('parked-note-overwrite'));
		await waitFor(() =>
			expect(screen.getByTestId('parked-note-error')).toHaveTextContent('Overwrite refused: these paths still collide.')
		);
		expect(screen.getByText('(queued/done in DB in job 12345678)')).toBeTruthy();
		expect(screen.queryByText('(exists on disk)')).toBeNull();
	});

	it('shows why an overwrite failed and lets it be tried again', async () => {
		mockApply.mockRejectedValueOnce(new ApiError(409, 'Conflict', { detail: 'in progress' }));
		const { onapplied } = renderNotes(
			ripped([{ id: 'sap_1', session_id: 'ses_tv', reason: 'collisions', collisions: [collision()] }])
		);
		await fireEvent.click(screen.getByTestId('parked-note-overwrite'));
		await waitFor(() => expect(screen.getByTestId('parked-note-error')).toBeTruthy());
		expect(onapplied).not.toHaveBeenCalled();
		expect(screen.getByTestId('parked-note-overwrite')).not.toBeDisabled();
	});
});
