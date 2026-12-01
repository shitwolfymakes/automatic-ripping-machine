import { describe, it, expect, vi, afterEach } from 'vitest';
import { renderComponent, screen, cleanup, waitFor } from '$lib/testing/render';

type Handler = (env: { payload: Record<string, unknown> }) => void;
const handlers = new Map<string, Handler>();
vi.mock('$lib/api/ws', () => ({
	wsClient: {
		subscribe: (topic: string, h: Handler) => {
			handlers.set(topic, h);
			return () => handlers.delete(topic);
		}
	}
}));

const { jobLive } = await import('$lib/stores/job-live.svelte');
const { default: TrackRipRowHarness } = await import('./TrackRipRowHarness.svelte');

const tick = (trackPct: number) =>
	handlers.get('ripper.progress.job_1')?.({
		payload: { track_id: 'trk_1', progress_pct: 10, track_pct: trackPct }
	});

describe('TrackRipRow retry against the live store', () => {
	afterEach(() => {
		cleanup();
		handlers.clear();
	});

	it('starts a retried track over: no old-attempt percent, then its own reports', async () => {
		const off = jobLive.watch({ id: 'job_1', status: 'ripping' });
		const { rerender } = renderComponent(TrackRipRowHarness, {
			jobId: 'job_1',
			trackId: 'trk_1',
			attempts: 1,
			video: true
		});
		tick(80);
		expect(await screen.findByText('80%')).toBeTruthy();

		await rerender({ jobId: 'job_1', trackId: 'trk_1', attempts: 2, video: true });
		await waitFor(() => expect(screen.getByText('Waiting for MakeMKV')).toBeTruthy());
		expect(screen.queryByText('80%')).toBeNull();

		tick(5);
		expect(await screen.findByText('5%')).toBeTruthy();
		off();
	});
});
