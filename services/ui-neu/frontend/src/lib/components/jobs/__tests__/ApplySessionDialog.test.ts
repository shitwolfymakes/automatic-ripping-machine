// Open arms the coverage tool reports that are Svelte's, not the component's:
// each session `<option value={s.id}>{s.name} ({s.media_type})` compiles to
// `(...) ?? ''` arms plus a select-sync `if`; ids, names and media types are
// strings.
import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest';
import { renderComponent, screen, fireEvent, cleanup, waitFor } from '$lib/testing/render';
import ApplySessionDialog from '../ApplySessionDialog.svelte';
import { isPassthroughSession } from '$lib/sessions/sessions';
import { createJob } from '../../../__fixtures__/job';
import { fetchSessions } from '$lib/api/sessions';
import { fetchRipPresets } from '$lib/api/rip-presets';
import { fetchTranscodePresets } from '$lib/api/transcode-presets';
import { applySession, fetchNamingPreview } from '$lib/api/jobs';
import { ApiError } from '$lib/api/client';
import { setTranscodeRuntimeEnabled } from '$lib/stores/config';
import type {
	SessionView,
	ApplySessionResponse,
	CollisionInfo,
	RipPresetView,
	TranscodePresetView
} from '$lib/types/api.gen';

vi.mock('$lib/api/sessions', () => ({
	fetchSessions: vi.fn()
}));
vi.mock('$lib/api/rip-presets', () => ({
	fetchRipPresets: vi.fn()
}));
vi.mock('$lib/api/transcode-presets', () => ({
	fetchTranscodePresets: vi.fn()
}));
vi.mock('$lib/api/jobs', () => ({
	applySession: vi.fn(),
	fetchNamingPreview: vi.fn()
}));

const fetchSessionsMock = vi.mocked(fetchSessions);
const fetchRipPresetsMock = vi.mocked(fetchRipPresets);
const fetchTranscodePresetsMock = vi.mocked(fetchTranscodePresets);
const applySessionMock = vi.mocked(applySession);
const fetchNamingPreviewMock = vi.mocked(fetchNamingPreview);

function createSession(overrides: Partial<SessionView> = {}): SessionView {
	return {
		id: 'ses_1',
		name: 'Session 1',
		media_type: 'movie',
		is_builtin: false,
		rip_preset_id: 'rip_1',
		transcode_preset_id: 'tx_1',
		output_path_template: '{title}/{title}.mkv',
		extras_templates: null,
		tick_one_version: true,
		overrides_json: null,
		music_tag_fields: [],
		music_cover_size: '500',
		music_cover_max_size: '2mb',
		music_genre_limit: '5',
		music_genre_min_usage: 90,
		remove_raw_on_complete: true,
		created_by_user_id: null,
		created_at: null,
		updated_at: null,
		...overrides
	};
}

function createRipPreset(overrides: Partial<RipPresetView> = {}): RipPresetView {
	return {
		id: 'rip_1',
		name: 'Rip Preset 1',
		media_type: 'movie',
		is_builtin: false,
		track_selection: 'longest',
		output_mode: 'mkv',
		track_filters_json: {},
		...overrides
	} as RipPresetView;
}

function createTranscodePreset(overrides: Partial<TranscodePresetView> = {}): TranscodePresetView {
	return {
		id: 'tx_1',
		name: 'Transcode Preset 1',
		media_type: 'movie',
		is_builtin: false,
		tool: 'handbrake',
		preset_ref: null,
		handbrake_settings: null,
		...overrides
	} as TranscodePresetView;
}

function makeApplyResp(): ApplySessionResponse {
	return {
		session_application: {} as ApplySessionResponse['session_application'],
		tasks: [],
		collisions: [],
		idempotent: false
	};
}

describe('ApplySessionDialog', () => {
	afterEach(() => {
		cleanup();
		vi.clearAllMocks();
	});

	beforeEach(() => {
		fetchRipPresetsMock.mockResolvedValue([createRipPreset()]);
		fetchTranscodePresetsMock.mockResolvedValue([createTranscodePreset()]);
		fetchNamingPreviewMock.mockResolvedValue({
			routed: true,
			job_output_dir: 'MysterySuspense',
			job_output_name: 'MysterySuspense',
			items: [
				{
					track_id: 'trk_1',
					track_number: 1,
					output_path: 'MysterySuspense/MysterySuspense - Track 01.mkv',
					output_dir: 'MysterySuspense',
					output_name: 'MysterySuspense - Track 01.mkv'
				}
			]
		});
	});

	it('closes on Cancel', async () => {
		fetchSessionsMock.mockResolvedValue([]);
		const onclose = vi.fn();
		renderComponent(ApplySessionDialog, { props: { job: createJob({ id: 'job_1' }), onclose, onapplied: vi.fn() } });
		await fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
		expect(onclose).toHaveBeenCalledTimes(1);
	});

	it('fetches sessions on mount and lists only the sessions the job is compatible with', async () => {
		fetchSessionsMock.mockResolvedValue([
			createSession({ id: 'ses_movie', name: 'Movie MKV', media_type: 'movie' }),
			createSession({ id: 'ses_tv', name: 'TV Episodes', media_type: 'tv' }),
			createSession({ id: 'ses_music', name: 'Music FLAC', media_type: 'music' }),
			createSession({ id: 'ses_data', name: 'Data ISO', media_type: 'data' })
		]);
		const job = createJob({ id: 'job_1', disc_type: 'bluray' });
		renderComponent(ApplySessionDialog, {
			props: { job, onclose: vi.fn(), onapplied: vi.fn() }
		});

		await waitFor(() => expect(fetchSessionsMock).toHaveBeenCalledTimes(1));
		await waitFor(() => {
			expect(screen.getByText(/Movie MKV/)).toBeInTheDocument();
		});
		expect(screen.getByText(/TV Episodes/)).toBeInTheDocument();
		expect(screen.getByText(/Data ISO/)).toBeInTheDocument();
		expect(screen.queryByText(/Music FLAC/)).not.toBeInTheDocument();
	});

	it('shows all sessions when the disc type maps to no media type (unknown)', async () => {
		fetchSessionsMock.mockResolvedValue([
			createSession({ id: 'ses_movie', name: 'Movie MKV', media_type: 'movie' }),
			createSession({ id: 'ses_music', name: 'Music FLAC', media_type: 'music' })
		]);
		const job = createJob({ id: 'job_u', disc_type: 'unknown' });
		renderComponent(ApplySessionDialog, {
			props: { job, onclose: vi.fn(), onapplied: vi.fn() }
		});

		await waitFor(() => {
			expect(screen.getByText(/Movie MKV/)).toBeInTheDocument();
		});
		expect(screen.getByText(/Music FLAC/)).toBeInTheDocument();
	});

	it('applies the selected session with overwrite:false and fires onapplied on success', async () => {
		fetchSessionsMock.mockResolvedValue([createSession({ id: 'ses_movie', name: 'Movie MKV' })]);
		applySessionMock.mockResolvedValue(makeApplyResp());
		const onapplied = vi.fn();
		const job = createJob({ id: 'job_1', disc_type: 'bluray' });
		renderComponent(ApplySessionDialog, {
			props: { job, onclose: vi.fn(), onapplied }
		});

		await waitFor(() => expect(screen.getByText(/Movie MKV/)).toBeInTheDocument());
		const select = screen.getByTestId('apply-session-select') as HTMLSelectElement;
		await fireEvent.change(select, { target: { value: 'ses_movie' } });
		await fireEvent.click(screen.getByTestId('apply-session-apply'));

		await waitFor(() => {
			expect(applySessionMock).toHaveBeenCalledWith('job_1', {
				session_id: 'ses_movie',
				overwrite: false
			});
			expect(onapplied).toHaveBeenCalledTimes(1);
		});
	});

	describe('a session applied before the rip whose outputs would collide (#864)', () => {
		const collisions: CollisionInfo[] = [
			{ output_path: 'TV/Kolchak/S01D01T01.mkv', existing_task_id: null, on_filesystem: true, reason: 'on_disk' }
		];
		const parkedResp = (): ApplySessionResponse => ({ ...makeApplyResp(), collisions });

		async function applyParked(onapplied = vi.fn()) {
			fetchSessionsMock.mockResolvedValue([createSession({ id: 'ses_tv', name: 'TV Plex' })]);
			renderComponent(ApplySessionDialog, {
				props: { job: createJob({ id: 'job_1', disc_type: 'bluray' }), onclose: vi.fn(), onapplied }
			});
			await waitFor(() => expect(screen.getByText(/TV Plex/)).toBeInTheDocument());
			await fireEvent.change(screen.getByTestId('apply-session-select'), { target: { value: 'ses_tv' } });
			await fireEvent.click(screen.getByTestId('apply-session-apply'));
			await waitFor(() => expect(screen.getByText('TV/Kolchak/S01D01T01.mkv')).toBeInTheDocument());
			return onapplied;
		}

		it('warns instead of closing, and Apply keeps the park', async () => {
			const resp = parkedResp();
			applySessionMock.mockResolvedValueOnce(resp);
			const onapplied = await applyParked();
			expect(onapplied).not.toHaveBeenCalled();
			await fireEvent.click(screen.getByTestId('apply-session-keep'));
			expect(onapplied).toHaveBeenCalledWith(resp);
		});

		it('closing by the scrim reports the park too', async () => {
			const resp = parkedResp();
			applySessionMock.mockResolvedValueOnce(resp);
			const onapplied = await applyParked();
			await fireEvent.click(screen.getByLabelText('Close dialog'));
			expect(onapplied).toHaveBeenCalledWith(resp);
		});

		it('Apply and overwrite re-applies with overwrite and closes', async () => {
			const again = parkedResp();
			applySessionMock.mockResolvedValueOnce(parkedResp()).mockResolvedValueOnce(again);
			const onapplied = await applyParked();
			await fireEvent.click(screen.getByTestId('apply-session-overwrite'));
			await waitFor(() => expect(onapplied).toHaveBeenCalledWith(again));
			expect(applySessionMock).toHaveBeenLastCalledWith('job_1', { session_id: 'ses_tv', overwrite: true });
		});
	});

	it("closes from a refused apply's collision list without reporting an apply", async () => {
		fetchSessionsMock.mockResolvedValue([createSession({ id: 'ses_movie', name: 'Movie MKV' })]);
		const collisions: CollisionInfo[] = [
			{ output_path: '/m/x.mkv', existing_task_id: null, on_filesystem: true, reason: 'on_disk' }
		];
		applySessionMock.mockRejectedValueOnce(new ApiError(409, 'API 409: Conflict', { detail: { collisions } }));
		const onclose = vi.fn();
		const onapplied = vi.fn();
		renderComponent(ApplySessionDialog, {
			props: { job: createJob({ id: 'job_1', disc_type: 'bluray' }), onclose, onapplied }
		});
		await waitFor(() => expect(screen.getByText(/Movie MKV/)).toBeInTheDocument());
		await fireEvent.change(screen.getByTestId('apply-session-select'), { target: { value: 'ses_movie' } });
		await fireEvent.click(screen.getByTestId('apply-session-apply'));
		await waitFor(() => expect(screen.getByText('/m/x.mkv')).toBeInTheDocument());
		await fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
		expect(onclose).toHaveBeenCalledTimes(1);
		expect(onapplied).not.toHaveBeenCalled();
	});

	it('renders the collision rows and an Overwrite button for an on_disk collision', async () => {
		fetchSessionsMock.mockResolvedValue([createSession({ id: 'ses_movie', name: 'Movie MKV' })]);
		const collisions: CollisionInfo[] = [
			{
				output_path: '/m/x.mkv',
				existing_task_id: null,
				on_filesystem: true,
				reason: 'on_disk'
			}
		];
		applySessionMock
			.mockRejectedValueOnce(
				new ApiError(409, 'API 409: Conflict', {
					detail: { message: 'collision', collisions }
				})
			)
			.mockResolvedValueOnce(makeApplyResp());
		const onapplied = vi.fn();
		const job = createJob({ id: 'job_1', disc_type: 'bluray' });
		renderComponent(ApplySessionDialog, {
			props: { job, onclose: vi.fn(), onapplied }
		});

		await waitFor(() => expect(screen.getByText(/Movie MKV/)).toBeInTheDocument());
		await fireEvent.change(screen.getByTestId('apply-session-select'), {
			target: { value: 'ses_movie' }
		});
		await fireEvent.click(screen.getByTestId('apply-session-apply'));

		await waitFor(() => {
			expect(screen.getByText('/m/x.mkv')).toBeInTheDocument();
			expect(screen.getByText(/exists on disk/)).toBeInTheDocument();
		});

		const overwrite = screen.getByTestId('apply-session-overwrite');
		expect(overwrite).toBeInTheDocument();
		await fireEvent.click(overwrite);

		await waitFor(() => {
			expect(applySessionMock).toHaveBeenLastCalledWith('job_1', {
				session_id: 'ses_movie',
				overwrite: true
			});
			expect(onapplied).toHaveBeenCalledTimes(1);
		});
	});

	it('shows a collision row another job holds without its id, and hides Overwrite', async () => {
		fetchSessionsMock.mockResolvedValue([createSession({ id: 'ses_movie', name: 'Movie MKV' })]);
		const collisions: CollisionInfo[] = [
			{
				output_path: '/m/x.mkv',
				existing_task_id: 'txt_1',
				on_filesystem: false,
				reason: 'existing_task',
				existing_job_id: 'job_01JZXR7K3M5Q8N4VWA0000000J'
			}
		];
		applySessionMock.mockRejectedValue(
			new ApiError(409, 'API 409: Conflict', {
				detail: { message: 'collision', collisions }
			})
		);
		const job = createJob({ id: 'job_1', disc_type: 'bluray' });
		renderComponent(ApplySessionDialog, {
			props: { job, onclose: vi.fn(), onapplied: vi.fn() }
		});

		await waitFor(() => expect(screen.getByText(/Movie MKV/)).toBeInTheDocument());
		await fireEvent.change(screen.getByTestId('apply-session-select'), {
			target: { value: 'ses_movie' }
		});
		await fireEvent.click(screen.getByTestId('apply-session-apply'));

		await waitFor(() => {
			expect(screen.getByText('/m/x.mkv')).toBeInTheDocument();
			expect(screen.getByText('(queued/done in DB)')).toBeInTheDocument();
		});

		// The backend refuses overwrite unconditionally on a cross-job
		// collision — offering the control would just loop the user into a
		// 409 every time, so it must be hidden with explanatory copy instead.
		expect(screen.queryByTestId('apply-session-overwrite')).not.toBeInTheDocument();
		expect(screen.getByTestId('cross-job-collision-notice')).toHaveTextContent(
			"Some outputs are owned by another job. Cancel, or delete that job's output first."
		);
	});

	it('replaces an earlier rip of this disc: re-applies with overwrite naming it', async () => {
		fetchSessionsMock.mockResolvedValue([createSession({ id: 'ses_movie', name: 'Movie MKV' })]);
		const collisions: CollisionInfo[] = [
			{
				output_path: '/m/x.mkv',
				existing_task_id: 'txt_1',
				on_filesystem: true,
				reason: 'existing_task',
				existing_job_id: 'job_0',
				existing_job: {
					id: 'job_0',
					title: 'Iron Man',
					created_at: null,
					same_disc: true,
					earlier_rip_of_this_disc: true,
					finished: true,
					replaceable: true
				}
			}
		];
		applySessionMock
			.mockRejectedValueOnce(new ApiError(409, 'API 409: Conflict', { detail: { message: 'collision', collisions } }))
			.mockResolvedValueOnce(makeApplyResp());
		const onapplied = vi.fn();
		const job = createJob({ id: 'job_1', disc_type: 'bluray' });
		renderComponent(ApplySessionDialog, { props: { job, onclose: vi.fn(), onapplied } });

		await waitFor(() => expect(screen.getByText(/Movie MKV/)).toBeInTheDocument());
		await fireEvent.change(screen.getByTestId('apply-session-select'), { target: { value: 'ses_movie' } });
		await fireEvent.click(screen.getByTestId('apply-session-apply'));
		await waitFor(() => expect(screen.getByTestId('apply-session-replace')).toBeInTheDocument());
		expect(screen.getByRole('link', { name: 'Iron Man' })).toHaveAttribute('href', '/jobs/job_0');

		await fireEvent.click(screen.getByTestId('apply-session-replace'));

		await waitFor(() => {
			expect(applySessionMock).toHaveBeenLastCalledWith('job_1', {
				session_id: 'ses_movie',
				overwrite: true,
				replace_job_ids: ['job_0']
			});
			expect(onapplied).toHaveBeenCalledTimes(1);
		});
	});

	it('keeps the Overwrite flow for a collision owned by the current job only', async () => {
		fetchSessionsMock.mockResolvedValue([createSession({ id: 'ses_movie', name: 'Movie MKV' })]);
		const collisions: CollisionInfo[] = [
			{
				output_path: '/m/mine.mkv',
				existing_task_id: 'txt_1',
				on_filesystem: false,
				reason: 'existing_task',
				existing_job_id: 'job_1'
			}
		];
		applySessionMock
			.mockRejectedValueOnce(
				new ApiError(409, 'API 409: Conflict', {
					detail: { message: 'collision', collisions }
				})
			)
			.mockResolvedValueOnce(makeApplyResp());
		const onapplied = vi.fn();
		const job = createJob({ id: 'job_1', disc_type: 'bluray' });
		renderComponent(ApplySessionDialog, {
			props: { job, onclose: vi.fn(), onapplied }
		});

		await waitFor(() => expect(screen.getByText(/Movie MKV/)).toBeInTheDocument());
		await fireEvent.change(screen.getByTestId('apply-session-select'), {
			target: { value: 'ses_movie' }
		});
		await fireEvent.click(screen.getByTestId('apply-session-apply'));

		await waitFor(() => {
			expect(screen.getByText('/m/mine.mkv')).toBeInTheDocument();
		});

		const overwrite = screen.getByTestId('apply-session-overwrite');
		expect(overwrite).toBeInTheDocument();
		expect(screen.queryByTestId('cross-job-collision-notice')).not.toBeInTheDocument();
		await fireEvent.click(overwrite);

		await waitFor(() => {
			expect(applySessionMock).toHaveBeenLastCalledWith('job_1', {
				session_id: 'ses_movie',
				overwrite: true
			});
			expect(onapplied).toHaveBeenCalledTimes(1);
		});
	});

	it('does not append an owner suffix when existing_job_id matches the current job or is unset', async () => {
		fetchSessionsMock.mockResolvedValue([createSession({ id: 'ses_movie', name: 'Movie MKV' })]);
		const collisions: CollisionInfo[] = [
			{
				output_path: '/m/mine.mkv',
				existing_task_id: 'txt_1',
				on_filesystem: false,
				reason: 'existing_task',
				existing_job_id: 'job_1'
			},
			{
				output_path: '/m/unknown.mkv',
				existing_task_id: null,
				on_filesystem: true,
				reason: 'on_disk',
				existing_job_id: null
			}
		];
		applySessionMock.mockRejectedValue(
			new ApiError(409, 'API 409: Conflict', {
				detail: { message: 'collision', collisions }
			})
		);
		const job = createJob({ id: 'job_1', disc_type: 'bluray' });
		renderComponent(ApplySessionDialog, {
			props: { job, onclose: vi.fn(), onapplied: vi.fn() }
		});

		await waitFor(() => expect(screen.getByText(/Movie MKV/)).toBeInTheDocument());
		await fireEvent.change(screen.getByTestId('apply-session-select'), {
			target: { value: 'ses_movie' }
		});
		await fireEvent.click(screen.getByTestId('apply-session-apply'));

		await waitFor(() => {
			expect(screen.getByText('/m/mine.mkv')).toBeInTheDocument();
		});
		expect(screen.queryByText(/in job/)).not.toBeInTheDocument();
	});

	it('hides the Overwrite button and shows the explanation for a duplicate_in_request collision', async () => {
		fetchSessionsMock.mockResolvedValue([createSession({ id: 'ses_movie', name: 'Movie MKV' })]);
		const collisions: CollisionInfo[] = [
			{
				output_path: '/m/dup.mkv',
				existing_task_id: null,
				on_filesystem: false,
				reason: 'duplicate_in_request'
			}
		];
		applySessionMock.mockRejectedValue(
			new ApiError(409, 'API 409: Conflict', {
				detail: { message: 'collision', collisions }
			})
		);
		const job = createJob({ id: 'job_1', disc_type: 'bluray' });
		renderComponent(ApplySessionDialog, {
			props: { job, onclose: vi.fn(), onapplied: vi.fn() }
		});

		await waitFor(() => expect(screen.getByText(/Movie MKV/)).toBeInTheDocument());
		await fireEvent.change(screen.getByTestId('apply-session-select'), {
			target: { value: 'ses_movie' }
		});
		await fireEvent.click(screen.getByTestId('apply-session-apply'));

		await waitFor(() => {
			expect(screen.getByText('/m/dup.mkv')).toBeInTheDocument();
		});
		expect(
			screen.getByText('Two or more tracks would be written to one file, so nothing was queued.')
		).toBeInTheDocument();
		expect(screen.queryByTestId('apply-session-overwrite')).not.toBeInTheDocument();
		expect(screen.getByText(/Overwrite is not offered/)).toBeInTheDocument();
	});

	it('shows recipe panel with rip preset name, transcode preset name, and resolved output path when a session is selected', async () => {
		fetchSessionsMock.mockResolvedValue([
			createSession({
				id: 'ses_movie',
				name: 'Movie MKV',
				media_type: 'movie',
				rip_preset_id: 'rip_1',
				transcode_preset_id: 'tx_1',
				output_path_template: '{title}/{title}.mkv'
			})
		]);
		fetchRipPresetsMock.mockResolvedValue([createRipPreset({ id: 'rip_1', name: 'MakeMKV All Titles' })]);
		fetchTranscodePresetsMock.mockResolvedValue([createTranscodePreset({ id: 'tx_1', name: 'H.265 1080p' })]);
		const job = createJob({ id: 'job_1', disc_type: 'bluray' });
		renderComponent(ApplySessionDialog, {
			props: { job, onclose: vi.fn(), onapplied: vi.fn() }
		});

		await waitFor(() => expect(screen.getByText(/Movie MKV/)).toBeInTheDocument());

		const select = screen.getByTestId('apply-session-select') as HTMLSelectElement;
		await fireEvent.change(select, { target: { value: 'ses_movie' } });

		await waitFor(() => {
			expect(screen.getByTestId('recipe-preview')).toBeInTheDocument();
			expect(screen.getByTestId('recipe-rip-preset')).toHaveTextContent('MakeMKV All Titles');
			expect(screen.getByTestId('recipe-transcode-preset')).toHaveTextContent('H.265 1080p');
			// The real resolver's answer for this job + session, not a sample.
			expect(screen.getByTestId('recipe-output-path')).toHaveTextContent(
				'MysterySuspense/MysterySuspense - Track 01.mkv'
			);
		});
		expect(fetchNamingPreviewMock).toHaveBeenCalledWith('job_1', 'ses_movie');
	});

	it('does not refetch the preview when the parent re-renders with a fresh job object (poll tick)', async () => {
		fetchSessionsMock.mockResolvedValue([createSession({ id: 'ses_movie', name: 'Movie MKV', media_type: 'movie' })]);
		const { rerender } = renderComponent(ApplySessionDialog, {
			props: { job: createJob({ id: 'job_1', disc_type: 'dvd' }), onclose: vi.fn(), onapplied: vi.fn() }
		});
		await waitFor(() => expect(screen.getByText(/Movie MKV/)).toBeInTheDocument());
		await fireEvent.change(screen.getByTestId('apply-session-select'), { target: { value: 'ses_movie' } });
		await waitFor(() => expect(fetchNamingPreviewMock).toHaveBeenCalledTimes(1));
		await rerender({ job: createJob({ id: 'job_1', disc_type: 'dvd' }), onclose: vi.fn(), onapplied: vi.fn() });
		await new Promise((r) => setTimeout(r, 30));
		expect(fetchNamingPreviewMock).toHaveBeenCalledTimes(1);
		expect(screen.getByTestId('recipe-output-path')).toHaveTextContent('MysterySuspense');
	});

	it('explains a missing token in plain words and blocks Apply', async () => {
		fetchSessionsMock.mockResolvedValue([
			createSession({
				id: 'ses_movie',
				name: 'Movie MKV',
				media_type: 'movie',
				output_path_template: '{title} ({year})/{title}.mkv'
			})
		]);
		fetchNamingPreviewMock.mockRejectedValue(
			new Error("track index=0: token {year} resolved empty against the job's metadata")
		);
		renderComponent(ApplySessionDialog, {
			props: { job: createJob({ id: 'job_1', disc_type: 'dvd' }), onclose: vi.fn(), onapplied: vi.fn() }
		});
		await waitFor(() => expect(screen.getByText(/Movie MKV/)).toBeInTheDocument());
		await fireEvent.change(screen.getByTestId('apply-session-select'), { target: { value: 'ses_movie' } });
		await waitFor(() => {
			expect(screen.getByTestId('recipe-output-problem')).toHaveTextContent(
				'This job has no year, so {year} in the output path cannot be filled.'
			);
			expect(screen.getByTestId('recipe-output-problem')).toHaveTextContent('marks it optional as {year?}');
		});
		expect(screen.getByTestId('apply-session-apply')).toBeDisabled();
	});

	it('shows "No transcode" in recipe panel for a session without a transcode preset', async () => {
		fetchSessionsMock.mockResolvedValue([
			createSession({
				id: 'ses_archive',
				name: 'Archive Only',
				media_type: 'movie',
				rip_preset_id: 'rip_1',
				transcode_preset_id: null,
				output_path_template: 'archive/{title}.mkv'
			})
		]);
		fetchRipPresetsMock.mockResolvedValue([createRipPreset({ id: 'rip_1', name: 'MakeMKV All Titles' })]);
		fetchTranscodePresetsMock.mockResolvedValue([]);
		const job = createJob({ id: 'job_1', disc_type: 'bluray' });
		renderComponent(ApplySessionDialog, {
			props: { job, onclose: vi.fn(), onapplied: vi.fn() }
		});

		await waitFor(() => expect(screen.getByText(/Archive Only/)).toBeInTheDocument());

		const select = screen.getByTestId('apply-session-select') as HTMLSelectElement;
		await fireEvent.change(select, { target: { value: 'ses_archive' } });

		await waitFor(() => {
			expect(screen.getByTestId('recipe-preview')).toBeInTheDocument();
			expect(screen.getByTestId('recipe-transcode-preset')).toHaveTextContent('No transcode');
		});
	});

	describe('isPassthroughSession', () => {
		it('is true for a session with no transcode preset', () => {
			expect(isPassthroughSession({ transcode_preset_id: null }, new Map())).toBe(true);
		});

		it("is true for a session whose preset's tool is 'none' (passthrough)", () => {
			const presetToolById = new Map([['tx_1', 'none']]);
			expect(isPassthroughSession({ transcode_preset_id: 'tx_1' }, presetToolById)).toBe(true);
		});

		it('is false for a session whose preset uses an encoding tool', () => {
			const presetToolById = new Map([['tx_1', 'handbrake']]);
			expect(isPassthroughSession({ transcode_preset_id: 'tx_1' }, presetToolById)).toBe(false);
		});

		it('is false for a session whose preset id is not in the map', () => {
			expect(isPassthroughSession({ transcode_preset_id: 'tx_missing' }, new Map())).toBe(false);
		});
	});

	describe('runtime-disabled transcoding (passthrough-only picker)', () => {
		afterEach(() => setTranscodeRuntimeEnabled(true));

		it('filters out encode sessions and shows the hint when transcoding is runtime-disabled', async () => {
			setTranscodeRuntimeEnabled(false);
			fetchSessionsMock.mockResolvedValue([
				createSession({ id: 'ses_encode', name: 'Encode Session', transcode_preset_id: 'tx_1' }),
				createSession({ id: 'ses_passthrough', name: 'Passthrough Session', transcode_preset_id: null })
			]);
			fetchTranscodePresetsMock.mockResolvedValue([
				createTranscodePreset({ id: 'tx_1', name: 'H.265 1080p', tool: 'handbrake' })
			]);
			const job = createJob({ id: 'job_1', disc_type: 'bluray' });
			renderComponent(ApplySessionDialog, {
				props: { job, onclose: vi.fn(), onapplied: vi.fn() }
			});

			await waitFor(() => expect(screen.getByText(/Passthrough Session/)).toBeInTheDocument());
			expect(screen.queryByText(/Encode Session/)).not.toBeInTheDocument();
			expect(screen.getByTestId('apply-session-passthrough-hint')).toHaveTextContent(
				'Transcoding is disabled; only passthrough sessions are listed.'
			);
		});

		it("lists a session whose preset's tool is 'none' as passthrough-compatible when runtime-disabled", async () => {
			setTranscodeRuntimeEnabled(false);
			fetchSessionsMock.mockResolvedValue([
				createSession({ id: 'ses_none_tool', name: 'None Tool Session', transcode_preset_id: 'tx_none' })
			]);
			fetchTranscodePresetsMock.mockResolvedValue([
				createTranscodePreset({ id: 'tx_none', name: 'No-op', tool: 'none' })
			]);
			const job = createJob({ id: 'job_1', disc_type: 'bluray' });
			renderComponent(ApplySessionDialog, {
				props: { job, onclose: vi.fn(), onapplied: vi.fn() }
			});

			await waitFor(() => expect(screen.getByText(/None Tool Session/)).toBeInTheDocument());
		});

		it('shows a loading affordance (not an empty list) while presets are still pending, then lists a preset-backed passthrough session once they resolve', async () => {
			setTranscodeRuntimeEnabled(false);
			fetchSessionsMock.mockResolvedValue([
				createSession({ id: 'ses_none_tool', name: 'None Tool Session', transcode_preset_id: 'tx_none' })
			]);
			let resolvePresets!: (v: TranscodePresetView[]) => void;
			fetchTranscodePresetsMock.mockImplementation(
				() =>
					new Promise<TranscodePresetView[]>((resolve) => {
						resolvePresets = resolve;
					})
			);
			const job = createJob({ id: 'job_1', disc_type: 'bluray' });
			renderComponent(ApplySessionDialog, {
				props: { job, onclose: vi.fn(), onapplied: vi.fn() }
			});

			// Sessions have resolved (mocked immediately) but presets are still
			// pending: the picker must show a loading affordance, not an empty
			// filtered list indistinguishable from "no passthrough sessions".
			await waitFor(() => expect(screen.getByTestId('apply-session-presets-loading')).toBeInTheDocument());
			expect(screen.queryByTestId('apply-session-select')).not.toBeInTheDocument();
			expect(screen.queryByTestId('apply-session-passthrough-hint')).not.toBeInTheDocument();

			resolvePresets([createTranscodePreset({ id: 'tx_none', name: 'No-op', tool: 'none' })]);

			await waitFor(() => expect(screen.getByText(/None Tool Session/)).toBeInTheDocument());
			expect(screen.queryByTestId('apply-session-presets-loading')).not.toBeInTheDocument();
			expect(screen.getByTestId('apply-session-passthrough-hint')).toBeInTheDocument();
		});

		it('does not show the hint and lists all matching sessions when transcoding is runtime-enabled', async () => {
			fetchSessionsMock.mockResolvedValue([
				createSession({ id: 'ses_encode', name: 'Encode Session', transcode_preset_id: 'tx_1' })
			]);
			const job = createJob({ id: 'job_1', disc_type: 'bluray' });
			renderComponent(ApplySessionDialog, {
				props: { job, onclose: vi.fn(), onapplied: vi.fn() }
			});

			await waitFor(() => expect(screen.getByText(/Encode Session/)).toBeInTheDocument());
			expect(screen.queryByTestId('apply-session-passthrough-hint')).not.toBeInTheDocument();
		});
	});

	it('surfaces a 422 "transcoding is disabled" detail string from the apply call verbatim', async () => {
		fetchSessionsMock.mockResolvedValue([createSession({ id: 'ses_movie', name: 'Movie MKV' })]);
		const detail = 'transcoding is disabled (Settings > Transcoding); only passthrough sessions can be applied';
		applySessionMock.mockRejectedValue(new ApiError(422, detail, { detail }));
		const job = createJob({ id: 'job_1', disc_type: 'bluray' });
		renderComponent(ApplySessionDialog, {
			props: { job, onclose: vi.fn(), onapplied: vi.fn() }
		});

		await waitFor(() => expect(screen.getByText(/Movie MKV/)).toBeInTheDocument());
		await fireEvent.change(screen.getByTestId('apply-session-select'), {
			target: { value: 'ses_movie' }
		});
		await fireEvent.click(screen.getByTestId('apply-session-apply'));

		await waitFor(() => {
			expect(screen.getByTestId('apply-session-error')).toHaveTextContent(detail);
		});
	});
});
