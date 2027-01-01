// The open arm the coverage tool reports in ParkedSessionNotes.svelte is the compiler's `?? ''` fallback of
// `Withdraw {parked.name}`; the name is never null.
import { describe, it, expect, vi, afterEach } from 'vitest';
import { renderComponent, screen, fireEvent, cleanup, waitFor } from '$lib/testing/render';
import ParkedSessionNotes from '../ParkedSessionNotes.svelte';
import { createJob } from '../../../__fixtures__/job';
import { ApiError } from '$lib/api/client';
import type {
	ApplySessionResponse,
	CollisionInfo,
	CollisionJob,
	JobView,
	ParkedApplicationView
} from '$lib/types/api.gen';
import { formatShortDateTime } from '$lib/utils/format';

vi.mock('$lib/api/jobs', () => ({
	applySession: vi.fn(),
	withdrawParkedSession: vi.fn()
}));

import { applySession, withdrawParkedSession } from '$lib/api/jobs';
const mockApply = vi.mocked(applySession);
const mockWithdraw = vi.mocked(withdrawParkedSession);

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

function renderNotes(job: JobView, canAct = true, tracks?: { id: string; index: number }[]) {
	const onapplied = vi.fn();
	const onwithdrawn = vi.fn();
	renderComponent(ParkedSessionNotes, {
		props: { job, sessionNames: NAMES, canAct, onapplied, onwithdrawn, tracks }
	});
	return { onapplied, onwithdrawn };
}

function shared(over: Partial<CollisionInfo> = {}): CollisionInfo {
	return collision({
		output_path: 'TV/Kolchak/Kolchak Disc 1.mkv',
		on_filesystem: false,
		reason: 'duplicate_in_request',
		track_ids: ['trk_1', 'trk_2'],
		cause: {
			field: 'custom_filename',
			source: 'manual',
			value: 'Kolchak Disc 1',
			cleared_example: 'TV/Kolchak/S01E01.mkv'
		},
		...over
	});
}

afterEach(() => {
	cleanup();
	mockApply.mockReset();
	mockWithdraw.mockReset();
});

describe('ParkedSessionNotes', () => {
	it('shows nothing for a session parked with nothing wrong', () => {
		renderNotes(ripped([{ id: 'sap_1', session_id: 'ses_tv', reason: null }]));
		expect(screen.queryByTestId('parked-note')).toBeNull();
		cleanup();
		renderNotes(
			createJob({
				id: 'job_me',
				status: 'identified',
				parked_applications: [{ id: 'sap_1', session_id: 'ses_tv', reason: null }]
			})
		);
		expect(screen.queryByTestId('parked-note')).toBeNull();
		expect(screen.queryByText(/is held until the rip finishes/)).toBeNull();
	});

	it('a session parked with nothing wrong can be withdrawn: the job is refreshed', async () => {
		mockWithdraw.mockResolvedValueOnce({ id: 'sap_1', status: 'cancelled' } as never);
		const { onwithdrawn } = renderNotes(
			createJob({
				id: 'job_me',
				status: 'awaiting_review',
				parked_applications: [{ id: 'sap_1', session_id: 'ses_tv', reason: null }]
			})
		);
		const button = screen.getByRole('button', { name: 'Withdraw TV Plex 1080p' });
		expect(button).toHaveClass('btn', 'btn-ghost', 'btn-sm');
		await fireEvent.click(button);
		expect(mockWithdraw).toHaveBeenCalledWith('job_me', 'sap_1');
		await waitFor(() => expect(onwithdrawn).toHaveBeenCalledTimes(1));
	});

	it('shows why withdrawing a session parked with nothing wrong failed, under its own button', async () => {
		mockWithdraw.mockRejectedValueOnce(new ApiError(409, 'too late', { detail: 'too late' }));
		const { onwithdrawn } = renderNotes(
			ripped([
				{ id: 'sap_1', session_id: 'ses_tv', reason: null },
				{ id: 'sap_2', session_id: 'ses_other', reason: null }
			])
		);
		const rows = screen.getAllByTestId('parked-plain');
		expect(rows).toHaveLength(2);
		await fireEvent.click(screen.getByRole('button', { name: 'Withdraw ses_other' }));
		expect(mockWithdraw).toHaveBeenCalledWith('job_me', 'sap_2');
		await waitFor(() => expect(screen.getByTestId('parked-note-error')).toHaveTextContent('too late'));
		expect(rows[1]).toContainElement(screen.getByTestId('parked-note-error'));
		expect(onwithdrawn).not.toHaveBeenCalled();
		expect(screen.getByRole('button', { name: 'Withdraw ses_other' })).not.toBeDisabled();
	});

	it('the Withdraw buttons wait while one withdraw runs', async () => {
		mockWithdraw.mockImplementationOnce(() => new Promise(() => {}));
		renderNotes(
			ripped([
				{ id: 'sap_1', session_id: 'ses_tv', reason: null },
				{ id: 'sap_2', session_id: 'ses_tv', reason: 'transcode_disabled' }
			])
		);
		await fireEvent.click(screen.getByTestId('parked-plain-withdraw'));
		expect(screen.getByTestId('parked-plain-withdraw')).toBeDisabled();
		expect(screen.getByTestId('parked-note-withdraw')).toBeDisabled();
	});

	it('offers a viewer who cannot act no Withdraw for a session parked with nothing wrong', () => {
		renderNotes(ripped([{ id: 'sap_1', session_id: 'ses_tv', reason: null }]), false);
		expect(screen.queryByTestId('parked-plain')).toBeNull();
		expect(screen.queryByRole('button')).toBeNull();
	});

	it.each([
		{ reason: 'transcode_disabled' },
		{ reason: 'encoder_unavailable', encoder: 'qsv_h265' },
		{ reason: 'schema_pending' },
		{ reason: 'ten_bit_unavailable', encoder: 'nvenc_h265' },
		{ reason: 'collisions', collisions: [collision()] },
		{ reason: 'no_outputs', excluded_count: 1, unrouted_count: 0 },
		{ reason: 'template', template_error: 'token {year} resolved empty' },
		{ reason: 'media_mismatch', job_media_type: 'music', session_media_type: 'tv' },
		{ reason: 'session_missing', missing: 'session' }
	] as Partial<ParkedApplicationView>[])('every parked note offers Withdraw ($reason)', (over) => {
		renderNotes(ripped([{ id: 'sap_1', session_id: 'ses_tv', ...over }]));
		expect(screen.getByTestId('parked-note-withdraw')).toHaveClass('btn', 'btn-sm');
	});

	it('no outputs: says how many tracks are excluded and how to fix it', () => {
		renderNotes(
			ripped([
				{
					id: 'sap_1',
					session_id: 'ses_tv',
					reason: 'no_outputs',
					excluded_count: 2,
					unrouted_count: 1,
					session_media_type: 'tv'
				}
			])
		);
		expect(screen.getByText('TV Plex 1080p is held: no track gives it an output')).toBeTruthy();
		expect(
			screen.getByText(
				"2 tracks are excluded. 1 track doesn't fit a TV session. Include a track, or choose another session."
			)
		).toBeTruthy();
	});

	it('hides Withdraw from a viewer who cannot act', () => {
		renderNotes(ripped([{ id: 'sap_1', session_id: 'ses_tv', reason: 'session_missing', missing: 'session' }]), false);
		expect(screen.getByTestId('parked-note')).toBeTruthy();
		expect(screen.queryByTestId('parked-note-withdraw')).toBeNull();
	});

	it('Withdraw cancels the parked application and refreshes the job', async () => {
		mockWithdraw.mockResolvedValueOnce({ id: 'sap_1', status: 'cancelled' } as never);
		const { onwithdrawn, onapplied } = renderNotes(
			ripped([{ id: 'sap_1', session_id: 'ses_tv', reason: 'session_missing', missing: 'session' }])
		);
		await fireEvent.click(screen.getByTestId('parked-note-withdraw'));
		expect(mockWithdraw).toHaveBeenCalledWith('job_me', 'sap_1');
		await waitFor(() => expect(onwithdrawn).toHaveBeenCalledTimes(1));
		expect(onapplied).not.toHaveBeenCalled();
	});

	it('shows why a withdraw failed and lets it be tried again', async () => {
		const detail = 'session application already has transcode tasks';
		mockWithdraw.mockRejectedValueOnce(new ApiError(409, detail, { detail }));
		const { onwithdrawn } = renderNotes(ripped([{ id: 'sap_1', session_id: 'ses_tv', reason: 'transcode_disabled' }]));
		await fireEvent.click(screen.getByTestId('parked-note-withdraw'));
		await waitFor(() => expect(screen.getByTestId('parked-note-error')).toHaveTextContent(detail));
		expect(onwithdrawn).not.toHaveBeenCalled();
		expect(screen.getByTestId('parked-note-withdraw')).not.toBeDisabled();
	});

	it('transcoding off: names the session and links to Settings > Transcoding', () => {
		renderNotes(ripped([{ id: 'sap_1', session_id: 'ses_tv', reason: 'transcode_disabled' }]));
		expect(screen.getByTestId('parked-note')).toHaveClass('alert', 'alert-warning');
		expect(screen.getByTestId('parked-note').querySelector('svg')).toHaveAttribute('data-icon', 'warning');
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

	it('schema pending: says it queues on its own, with no link', () => {
		renderNotes(ripped([{ id: 'sap_1', session_id: 'ses_tv', reason: 'schema_pending' }]));
		expect(screen.getByText("TV Plex 1080p is held: waiting for the transcoder's HandBrake options")).toBeTruthy();
		expect(screen.getByText('It queues on its own once a transcoder reports them.')).toBeTruthy();
		expect(screen.queryByRole('link')).toBeNull();
	});

	it('ten-bit unavailable: names the encoder and links to Transcode GPUs', () => {
		renderNotes(ripped([{ id: 'sap_1', session_id: 'ses_tv', reason: 'ten_bit_unavailable', encoder: 'nvenc_h265' }]));
		expect(screen.getByText('TV Plex 1080p is held: no GPU has verified 10-bit nvenc_h265')).toBeTruthy();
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

	it('collisions held by another job, recorded without it: the generic copy and no action', () => {
		const held = collision({ reason: 'existing_task', on_filesystem: false, existing_job_id: 'job_other_12345678' });
		renderNotes(ripped([{ id: 'sap_1', session_id: 'ses_tv', reason: 'collisions', collisions: [held] }]));
		expect(screen.getByText('(queued/done in DB)')).toBeTruthy();
		expect(
			screen.getByText("Another job holds this output. Remove that job's output, then apply the session again.")
		).toBeTruthy();
		expect(screen.queryByTestId('parked-note-overwrite')).toBeNull();
		expect(screen.queryByTestId('parked-note-replace')).toBeNull();
	});

	describe('collisions held by an earlier rip of this disc', () => {
		const RIPPED = '2026-12-12T20:00:00Z';
		function earlier(over: Partial<CollisionJob> = {}): CollisionInfo {
			return collision({
				reason: 'existing_task',
				existing_task_id: 'txt_1',
				existing_job_id: 'job_earlier',
				existing_job: {
					id: 'job_earlier',
					title: 'Kolchak S1D1',
					ripped_at: RIPPED,
					same_disc: true,
					earlier_rip_of_this_disc: true,
					finished: true,
					replaceable: true,
					...over
				}
			});
		}

		it('names the earlier rip, links it, and Replace re-applies naming it', async () => {
			const resp = { session_application: { id: 'sap_1' } } as ApplySessionResponse;
			mockApply.mockResolvedValue(resp);
			const { onapplied } = renderNotes(
				ripped([{ id: 'sap_1', session_id: 'ses_tv', reason: 'collisions', collisions: [earlier()] }])
			);
			expect(screen.getByText('TV Plex 1080p is held: an earlier rip of this disc made these files')).toBeTruthy();
			expect(screen.getByText('(made by Kolchak S1D1)')).toBeTruthy();
			expect(screen.getByText('(file on disk)')).toBeTruthy();
			expect(screen.getByRole('link', { name: 'Kolchak S1D1' })).toHaveAttribute('href', '/jobs/job_earlier');
			expect(screen.getByTestId('holding-job')).toHaveTextContent(
				`Kolchak S1D1 (ripped ${formatShortDateTime(RIPPED)}) already made these files.`
			);
			expect(screen.queryByTestId('parked-note-overwrite')).toBeNull();
			const replace = screen.getByTestId('parked-note-replace');
			expect(replace).toHaveTextContent("Replace the earlier rip's output");
			await fireEvent.click(replace);
			expect(mockApply).toHaveBeenCalledWith('job_me', {
				session_id: 'ses_tv',
				overwrite: true,
				replace_job_ids: ['job_earlier']
			});
			await waitFor(() => expect(onapplied).toHaveBeenCalledWith(resp));
		});

		it('shows why Replace failed', async () => {
			mockApply.mockRejectedValue(new ApiError(409, 'Conflict', { detail: 'refused' }));
			renderNotes(ripped([{ id: 'sap_1', session_id: 'ses_tv', reason: 'collisions', collisions: [earlier()] }]));
			await fireEvent.click(screen.getByTestId('parked-note-replace'));
			await waitFor(() => expect(screen.getByTestId('parked-note-error')).toBeTruthy());
		});

		it('a Replace refused because the earlier rip is transcoding again says so and withdraws the offer', async () => {
			const busy = earlier({ finished: false, transcoding: true, replaceable: false });
			mockApply.mockRejectedValueOnce(new ApiError(409, 'Conflict', { detail: { collisions: [busy] } }));
			renderNotes(ripped([{ id: 'sap_1', session_id: 'ses_tv', reason: 'collisions', collisions: [earlier()] }]));
			await fireEvent.click(screen.getByTestId('parked-note-replace'));
			await waitFor(() =>
				expect(screen.getByTestId('parked-note-error')).toHaveTextContent('Replace refused: these paths still collide.')
			);
			expect(screen.getByText('TV Plex 1080p is held: its output already exists')).toBeTruthy();
			expect(screen.getByTestId('holding-job')).toHaveTextContent('holds these paths: it is still transcoding.');
			expect(screen.getByTestId('holding-job')).not.toHaveTextContent('already made these files');
			expect(screen.queryByTestId('parked-note-replace')).toBeNull();
		});

		it('a Replace refused because another earlier rip holds the path now names that rip on the next try', async () => {
			const other = earlier({ id: 'job_other', title: 'Kolchak again' });
			other.existing_job_id = 'job_other';
			mockApply.mockRejectedValueOnce(new ApiError(409, 'Conflict', { detail: { collisions: [other] } }));
			mockApply.mockResolvedValueOnce({ session_application: { id: 'sap_1' } } as ApplySessionResponse);
			renderNotes(ripped([{ id: 'sap_1', session_id: 'ses_tv', reason: 'collisions', collisions: [earlier()] }]));
			await fireEvent.click(screen.getByTestId('parked-note-replace'));
			await waitFor(() => expect(screen.getByTestId('parked-note-error')).toBeTruthy());
			expect(screen.getByRole('link', { name: 'Kolchak again' })).toHaveAttribute('href', '/jobs/job_other');
			expect(screen.queryByRole('link', { name: 'Kolchak S1D1' })).toBeNull();
			await fireEvent.click(screen.getByTestId('parked-note-replace'));
			expect(mockApply).toHaveBeenLastCalledWith('job_me', {
				session_id: 'ses_tv',
				overwrite: true,
				replace_job_ids: ['job_other']
			});
		});

		it('still transcoding: says so and offers no Replace', () => {
			renderNotes(
				ripped([
					{
						id: 'sap_1',
						session_id: 'ses_tv',
						reason: 'collisions',
						collisions: [earlier({ finished: false, transcoding: true, replaceable: false })]
					}
				])
			);
			expect(screen.getByText('TV Plex 1080p is held: its output already exists')).toBeTruthy();
			expect(screen.getByTestId('holding-job')).toHaveTextContent('holds these paths: it is still transcoding.');
			expect(screen.queryByTestId('parked-note-replace')).toBeNull();
		});

		it('offers no Replace to a viewer who may not apply', () => {
			renderNotes(
				ripped([{ id: 'sap_1', session_id: 'ses_tv', reason: 'collisions', collisions: [earlier()] }]),
				false
			);
			expect(screen.queryByTestId('parked-note-replace')).toBeNull();
		});
	});

	it('tracks that share a path: the path once, its tracks and the same Why, with no overwrite', () => {
		renderNotes(ripped([{ id: 'sap_1', session_id: 'ses_tv', reason: 'collisions', collisions: [shared()] }]), true, [
			{ id: 'trk_1', index: 1 },
			{ id: 'trk_2', index: 2 }
		]);
		expect(screen.getByText('TV Plex 1080p is held: its tracks would be written to one file')).toBeTruthy();
		expect(screen.getByText('Give the tracks their own names, then apply the session again.')).toBeTruthy();
		expect(screen.getByText('2 tracks would be written to one file, so nothing was queued.')).toBeTruthy();
		expect(screen.getAllByText('TV/Kolchak/Kolchak Disc 1.mkv')).toHaveLength(1);
		expect(screen.getByTestId('duplicate-collision-tracks')).toHaveTextContent('Tracks Track 1, Track 2');
		expect(screen.getByTestId('duplicate-collision-why')).toHaveTextContent(
			'Why Each has the filename override "Kolchak Disc 1", set by you.'
		);
		expect(screen.getByText('S01E01.mkv').tagName).toBe('CODE');
		expect(screen.queryByRole('list')).toBeNull();
		expect(screen.queryByTestId('parked-note-overwrite')).toBeNull();
	});

	it('a shared path beside an existing one: both, the existing one in the list', () => {
		renderNotes(
			ripped([{ id: 'sap_1', session_id: 'ses_tv', reason: 'collisions', collisions: [shared(), collision()] }])
		);
		expect(screen.getByTestId('duplicate-collision')).toBeTruthy();
		expect(screen.getAllByRole('listitem')).toHaveLength(1);
		expect(screen.getByText('(exists on disk)')).toBeTruthy();
		expect(screen.getByTestId('duplicate-collision-tracks')).toHaveTextContent('Tracks trk_1, trk_2');
	});

	it('a shared path stored with no cause or tracks still reads', () => {
		renderNotes(
			ripped([
				{
					id: 'sap_1',
					session_id: 'ses_tv',
					reason: 'collisions',
					collisions: [shared({ track_ids: undefined, cause: undefined })]
				}
			])
		);
		expect(screen.getByText('Two or more tracks would be written to one file, so nothing was queued.')).toBeTruthy();
		expect(screen.queryByTestId('duplicate-collision-why')).toBeNull();
		expect(screen.queryByTestId('duplicate-collision-tracks')).toBeNull();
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
		// A 409 that names no holding job keeps the plain label (the holder line needs the job).
		expect(screen.getByText('(queued/done in DB)')).toBeTruthy();
		expect(screen.queryByText('(exists on disk)')).toBeNull();
		// Overwrite cannot get past another job's output: the note says what can, and withdraws the offer.
		expect(
			screen.getByText("Another job holds this output. Remove that job's output, then apply the session again.")
		).toBeTruthy();
		expect(screen.queryByTestId('parked-note-overwrite')).toBeNull();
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
