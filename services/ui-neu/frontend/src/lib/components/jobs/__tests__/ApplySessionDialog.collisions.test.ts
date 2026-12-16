// The apply dialog's fixes for tracks that share an output path: Clear
// overrides and apply, and Open episode screen.
import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest';
import { renderComponent, screen, fireEvent, cleanup, waitFor } from '$lib/testing/render';
import ApplySessionDialog from '../ApplySessionDialog.svelte';
import { createJob } from '../../../__fixtures__/job';
import { fetchSessions } from '$lib/api/sessions';
import { fetchRipPresets } from '$lib/api/rip-presets';
import { fetchTranscodePresets } from '$lib/api/transcode-presets';
import { applySession, clearFilenameOverrides, fetchNamingPreview } from '$lib/api/jobs';
import { ApiError } from '$lib/api/client';
import type { ApplySessionResponse, CollisionInfo, SessionView } from '$lib/types/api.gen';

vi.mock('$lib/api/sessions', () => ({ fetchSessions: vi.fn() }));
vi.mock('$lib/api/rip-presets', () => ({ fetchRipPresets: vi.fn() }));
vi.mock('$lib/api/transcode-presets', () => ({ fetchTranscodePresets: vi.fn() }));
vi.mock('$lib/api/jobs', () => ({
	applySession: vi.fn(),
	clearFilenameOverrides: vi.fn(),
	fetchNamingPreview: vi.fn()
}));

const applyMock = vi.mocked(applySession);
const clearMock = vi.mocked(clearFilenameOverrides);

const SHARED: CollisionInfo = {
	output_path: 'TV/Show/Season 01/Show Disc 1.mkv',
	existing_task_id: null,
	on_filesystem: false,
	reason: 'duplicate_in_request',
	existing_job_id: null,
	track_ids: ['trk_a', 'trk_b'],
	cause: {
		field: 'custom_filename',
		source: 'manual',
		value: 'Show Disc 1',
		template_has_track_token: true,
		cleared_example: 'TV/Show/Season 01/Show - S01E01 - Pilot.mkv'
	}
};

function response(collisions: CollisionInfo[] = []): ApplySessionResponse {
	return {
		session_application: {} as ApplySessionResponse['session_application'],
		tasks: [],
		collisions,
		idempotent: false
	};
}

function refused(collisions: CollisionInfo[]): ApiError {
	return new ApiError(409, 'API 409: Conflict', { detail: { message: 'collision', collisions } });
}

async function openDialog(over: Record<string, unknown> = {}) {
	const onclose = vi.fn();
	const onapplied = vi.fn();
	const job = createJob({ id: 'job_1', disc_type: 'bluray', media_type: 'tv' });
	renderComponent(ApplySessionDialog, {
		props: {
			job,
			tracks: [
				{ id: 'trk_a', index: 1 },
				{ id: 'trk_b', index: 2 }
			],
			onclose,
			onapplied,
			...over
		}
	});
	await waitFor(() => expect(screen.getByText(/TV HEVC/)).toBeInTheDocument());
	await fireEvent.change(screen.getByTestId('apply-session-select'), { target: { value: 'ses_tv' } });
	await fireEvent.click(screen.getByTestId('apply-session-apply'));
	return { onclose, onapplied };
}

describe('ApplySessionDialog: tracks that share a path', () => {
	beforeEach(() => {
		vi.mocked(fetchSessions).mockResolvedValue([{ id: 'ses_tv', name: 'TV HEVC', media_type: 'tv' } as SessionView]);
		vi.mocked(fetchRipPresets).mockResolvedValue([]);
		vi.mocked(fetchTranscodePresets).mockResolvedValue([]);
		vi.mocked(fetchNamingPreview).mockResolvedValue({ routed: true, items: [] } as never);
	});

	afterEach(() => {
		cleanup();
		vi.clearAllMocks();
	});

	it('names the tracks that share the refused path', async () => {
		applyMock.mockRejectedValueOnce(refused([SHARED]));
		await openDialog();
		await waitFor(() => expect(screen.getByTestId('duplicate-collision')).toBeInTheDocument());
		expect(screen.getByTestId('duplicate-collision-tracks')).toHaveTextContent('Tracks Track 1, Track 2');
	});

	it('Clear overrides and apply reverts the overrides, then applies again and reports it', async () => {
		applyMock.mockRejectedValueOnce(refused([SHARED])).mockResolvedValueOnce(response());
		clearMock.mockResolvedValueOnce({} as never);
		const { onapplied } = await openDialog();
		await waitFor(() => expect(screen.getByTestId('apply-session-clear-overrides')).toBeInTheDocument());

		await fireEvent.click(screen.getByTestId('apply-session-clear-overrides'));

		await waitFor(() => expect(onapplied).toHaveBeenCalledWith(response()));
		expect(clearMock).toHaveBeenCalledWith('job_1', ['trk_a', 'trk_b']);
		expect(applyMock).toHaveBeenCalledTimes(2);
		expect(applyMock).toHaveBeenLastCalledWith('job_1', { session_id: 'ses_tv', overwrite: false });
		expect(clearMock.mock.invocationCallOrder[0]).toBeLessThan(applyMock.mock.invocationCallOrder[1]);
	});

	it('shows why clearing failed, and does not apply again', async () => {
		applyMock.mockRejectedValueOnce(refused([SHARED]));
		clearMock.mockRejectedValueOnce(new ApiError(422, 'no such track', { detail: 'no such track' }));
		const { onapplied } = await openDialog();
		await waitFor(() => expect(screen.getByTestId('apply-session-clear-overrides')).toBeInTheDocument());

		await fireEvent.click(screen.getByTestId('apply-session-clear-overrides'));

		await waitFor(() => expect(screen.getByTestId('apply-session-error')).toHaveTextContent('no such track'));
		expect(applyMock).toHaveBeenCalledTimes(1);
		expect(onapplied).not.toHaveBeenCalled();
		expect(screen.getByTestId('apply-session-clear-overrides')).not.toBeDisabled();
	});

	it('shows the paths that still collide after the overrides are cleared', async () => {
		const placed: CollisionInfo = {
			...SHARED,
			output_path: 'TV/Show/Season 01/Show - S01E01.mkv',
			cause: { field: 'placement', source: 'manual', value: 'S01E01' }
		};
		applyMock.mockRejectedValueOnce(refused([SHARED])).mockRejectedValueOnce(refused([placed]));
		clearMock.mockResolvedValueOnce({} as never);
		await openDialog();
		await waitFor(() => expect(screen.getByTestId('apply-session-clear-overrides')).toBeInTheDocument());

		await fireEvent.click(screen.getByTestId('apply-session-clear-overrides'));

		await waitFor(() =>
			expect(screen.getByTestId('duplicate-collision-why')).toHaveTextContent('Each is placed on S01E01')
		);
		expect(screen.queryByTestId('apply-session-clear-overrides')).toBeNull();
	});

	it('Open episode screen closes the dialog and opens the episodes', async () => {
		applyMock.mockRejectedValueOnce(refused([SHARED]));
		const onopenepisodes = vi.fn();
		const { onclose, onapplied } = await openDialog({ onopenepisodes });
		await waitFor(() => expect(screen.getByTestId('apply-session-open-episodes')).toBeInTheDocument());

		await fireEvent.click(screen.getByTestId('apply-session-open-episodes'));

		expect(onclose).toHaveBeenCalledTimes(1);
		expect(onapplied).not.toHaveBeenCalled();
		expect(onopenepisodes).toHaveBeenCalledTimes(1);
	});

	it('parked: Open episode screen reports the park, then opens the episodes', async () => {
		const parked = response([SHARED]);
		applyMock.mockResolvedValueOnce(parked);
		const onopenepisodes = vi.fn();
		const { onclose, onapplied } = await openDialog({ onopenepisodes });
		await waitFor(() => expect(screen.getByTestId('apply-session-open-episodes')).toBeInTheDocument());
		expect(screen.getByText('When the rip finishes, 2 tracks would be written to one file.')).toBeInTheDocument();

		await fireEvent.click(screen.getByTestId('apply-session-open-episodes'));

		expect(onapplied).toHaveBeenCalledWith(parked);
		expect(onclose).not.toHaveBeenCalled();
		expect(onopenepisodes).toHaveBeenCalledTimes(1);
	});

	it('offers no episode screen where the host has none', async () => {
		applyMock.mockRejectedValueOnce(refused([SHARED]));
		await openDialog();
		await waitFor(() => expect(screen.getByTestId('apply-session-clear-overrides')).toBeInTheDocument());
		expect(screen.queryByTestId('apply-session-open-episodes')).toBeNull();
	});
});
