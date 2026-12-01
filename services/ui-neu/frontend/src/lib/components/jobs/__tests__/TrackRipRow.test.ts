import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { renderComponent, screen, cleanup } from '$lib/testing/render';
import TrackRipRowHarness from './TrackRipRowHarness.svelte';
import { jobLive } from '$lib/stores/job-live.svelte';
import type { LiveSample } from '$lib/live/feeds';

const ripRead = vi.spyOn(jobLive, 'ripTrack');
const highWaterRead = vi.spyOn(jobLive, 'ripHighWater');
const noteRip = vi.spyOn(jobLive, 'noteRipPct');
const restartRip = vi.spyOn(jobLive, 'restartRipTrack');

const sampleOf = (over: Partial<LiveSample> = {}): LiveSample => ({
	pct: 42,
	etaSeconds: 600,
	fps: null,
	avgFps: null,
	pass: null,
	bytesDone: 420,
	bytesTotal: 1000,
	rateBps: 1_000_000,
	phase: null,
	trackId: 'trk_1',
	attempts: null,
	...over
});

function renderRow(video = true, attempts = 1) {
	return renderComponent(TrackRipRowHarness, { jobId: 'job_1', trackId: 'trk_1', attempts, video });
}

describe('TrackRipRow', () => {
	beforeEach(() => {
		ripRead.mockReset().mockReturnValue(null);
		highWaterRead.mockReset().mockReturnValue(undefined);
		noteRip.mockReset();
		restartRip.mockReset();
	});
	afterEach(cleanup);

	it('shows the track percent and time left under a Ripping label', () => {
		ripRead.mockReturnValue(sampleOf());
		renderRow();
		expect(screen.getByText('Ripping')).toBeTruthy();
		expect(screen.getByText('42%')).toBeTruthy();
		expect(screen.getByText('10m left')).toBeTruthy();
		expect(screen.getByTestId('track-rip-row')).toBeTruthy();
	});

	it('records the drawn percent against the track and attempt', () => {
		ripRead.mockReturnValue(sampleOf());
		renderRow(true, 2);
		expect(noteRip).toHaveBeenCalledWith('job_1', 'trk_1', 2, 42);
	});

	it('never draws below the high-water within the attempt', () => {
		ripRead.mockReturnValue(sampleOf({ pct: 30 }));
		highWaterRead.mockReturnValue({ attempts: 1, pct: 55 });
		renderRow();
		expect(screen.getByText('55%')).toBeTruthy();
	});

	it('starts over on a new attempt', () => {
		ripRead.mockReturnValue(sampleOf({ pct: 3 }));
		highWaterRead.mockReturnValue({ attempts: 1, pct: 90 });
		renderRow(true, 2);
		expect(screen.getByText('3%')).toBeTruthy();
	});

	it('waits for MakeMKV on a video disc with no sample', () => {
		renderRow(true);
		expect(screen.getByText('Waiting for MakeMKV')).toBeTruthy();
		expect(noteRip).not.toHaveBeenCalled();
	});

	it('waits for the next report on any other disc with no sample', () => {
		renderRow(false);
		expect(screen.getByText('Waiting for the next report')).toBeTruthy();
	});

	it('shows the transfer line with the speed when bytes and a rate are known', () => {
		ripRead.mockReturnValue(sampleOf());
		renderRow();
		expect(screen.getByText(/\/s/)).toBeTruthy();
	});

	it('does not restart the track on mount', () => {
		ripRead.mockReturnValue(sampleOf());
		renderRow(true, 2);
		expect(restartRip).not.toHaveBeenCalled();
	});

	it('restarts the track when attempts goes up', async () => {
		ripRead.mockReturnValue(sampleOf({ pct: 80 }));
		const { rerender } = renderRow(true, 1);
		expect(restartRip).not.toHaveBeenCalled();
		await rerender({ jobId: 'job_1', trackId: 'trk_1', attempts: 2, video: true });
		expect(restartRip).toHaveBeenCalledTimes(1);
		expect(restartRip).toHaveBeenCalledWith('trk_1');
	});
});
