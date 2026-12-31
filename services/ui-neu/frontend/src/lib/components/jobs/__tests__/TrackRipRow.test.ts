import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { renderComponent, screen, cleanup } from '$lib/testing/render';
import TrackRipRowHarness from './TrackRipRowHarness.svelte';
import { jobLive } from '$lib/stores/job-live.svelte';
import type { LiveSample } from '$lib/live/feeds';

const ripRead = vi.spyOn(jobLive, 'ripTrack');
const highWaterRead = vi.spyOn(jobLive, 'ripHighWater');
const noteRip = vi.spyOn(jobLive, 'noteRipPct');
const jobLiveGet = vi.spyOn(jobLive, 'get');
const sendsTrackFigures = vi.spyOn(jobLive, 'ripSendsTrackFigures');

const sampleOf = (over: Partial<LiveSample> = {}): LiveSample => ({
	pct: 42,
	etaSeconds: 600,
	fps: null,
	avgFps: null,
	pass: null,
	bytesDone: 420,
	bytesTotal: 1000,
	rateBps: 1_000_000,
	trackId: 'trk_1',
	attempts: 1,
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
		jobLiveGet.mockReset().mockReturnValue({ rip: null, transcode: null });
		sendsTrackFigures.mockReset().mockReturnValue(false);
	});
	afterEach(cleanup);

	it('draws the rip icon in the Ripping label, as the status map says', () => {
		renderRow();
		const strong = screen.getByText('Ripping').closest('strong')!;
		expect(strong.querySelector('svg')).toHaveAttribute('data-icon', 'rip');
	});

	it('shows the track percent and time left under a Ripping label', () => {
		ripRead.mockReturnValue(sampleOf());
		renderRow();
		expect(screen.getByText('Ripping')).toBeTruthy();
		expect(screen.getByText('42%')).toBeTruthy();
		expect(screen.getByText('10m left')).toBeTruthy();
		expect(screen.getByTestId('track-rip-row')).toBeTruthy();
	});

	it('records the drawn percent against the track and attempt', () => {
		ripRead.mockReturnValue(sampleOf({ attempts: 2 }));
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
		ripRead.mockReturnValue(sampleOf({ pct: 3, attempts: 2 }));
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

	it('waits, and seeds no high-water, on a replayed sample from an earlier attempt', () => {
		ripRead.mockReturnValue(sampleOf({ pct: 80, attempts: 1 }));
		renderRow(true, 2);
		expect(screen.getByText('Waiting for MakeMKV')).toBeTruthy();
		expect(screen.queryByText('80%')).toBeNull();
		expect(noteRip).not.toHaveBeenCalled();
	});

	it('waits on a sample that names no attempt', () => {
		ripRead.mockReturnValue(sampleOf({ attempts: null }));
		renderRow(false, 1);
		expect(screen.getByText('Waiting for the next report')).toBeTruthy();
		expect(noteRip).not.toHaveBeenCalled();
	});

	it("draws the current attempt's own sample once it arrives", () => {
		ripRead.mockReturnValue(sampleOf({ pct: 5, attempts: 2 }));
		renderRow(true, 2);
		expect(screen.getByText('5%')).toBeTruthy();
		expect(noteRip).toHaveBeenCalledWith('job_1', 'trk_1', 2, 5);
	});

	it('shows a sample one attempt ahead of the row while the page catches up', () => {
		ripRead.mockReturnValue(sampleOf({ pct: 7, attempts: 2 }));
		renderRow(true, 1);
		expect(screen.getByText('7%')).toBeTruthy();
		expect(noteRip).toHaveBeenCalledWith('job_1', 'trk_1', 2, 7);
	});

	it('shows a first attempt sample before the row has counted it (0 -> 1)', () => {
		ripRead.mockReturnValue(sampleOf({ pct: 9, attempts: 1 }));
		renderRow(true, 0);
		expect(screen.getByText('9%')).toBeTruthy();
	});

	it('ignores a stale sample from below the row attempt', () => {
		ripRead.mockReturnValue(sampleOf({ pct: 80, attempts: 1 }));
		renderRow(true, 3);
		expect(screen.queryByText('80%')).toBeNull();
		expect(noteRip).not.toHaveBeenCalled();
	});

	it('draws the job-level sample naming the track when it has no per-track sample, and notes no high-water', () => {
		jobLiveGet.mockReturnValue({ rip: sampleOf({ pct: 30, attempts: undefined }), transcode: null });
		renderRow(false, 1);
		expect(screen.getByText('30%')).toBeTruthy();
		expect(noteRip).not.toHaveBeenCalled();
	});

	it('keeps waiting on a stale per-track sample even when the job-level report names the track', () => {
		ripRead.mockReturnValue(sampleOf({ pct: 80, attempts: 1 }));
		sendsTrackFigures.mockReturnValue(true);
		jobLiveGet.mockReturnValue({ rip: sampleOf({ pct: 30, attempts: undefined }), transcode: null });
		renderRow(true, 2);
		expect(screen.getByText('Waiting for MakeMKV')).toBeTruthy();
		expect(screen.queryByText('30%')).toBeNull();
	});

	// #833: a MakeMKV title rip names each new title with the disc-wide fraction before its first track_pct.
	it('waits on a new title of a rip that sends per-track figures, not drawing the disc-wide percent', () => {
		sendsTrackFigures.mockReturnValue(true);
		jobLiveGet.mockReturnValue({ rip: sampleOf({ pct: 62, attempts: undefined }), transcode: null });
		renderRow(true, 1);
		expect(sendsTrackFigures).toHaveBeenCalledWith('job_1');
		expect(screen.getByText('Waiting for MakeMKV')).toBeTruthy();
		expect(screen.queryByText('62%')).toBeNull();
	});

	it('records nothing for a current sample that has no percent yet', () => {
		ripRead.mockReturnValue(sampleOf({ pct: null }));
		renderRow(true, 1);
		expect(noteRip).not.toHaveBeenCalled();
	});
});
