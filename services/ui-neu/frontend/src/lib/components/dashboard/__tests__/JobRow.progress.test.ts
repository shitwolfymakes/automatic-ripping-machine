import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { renderComponent, screen, cleanup } from '$lib/testing/render';
import { EMPTY_LIVE } from '$lib/stores/job-live.svelte';

const h = vi.hoisted(() => ({ value: null as unknown, watch: vi.fn(), unwatch: vi.fn() }));

vi.mock('$lib/stores/job-live.svelte', async (importOriginal) => ({
	...(await importOriginal<typeof import('$lib/stores/job-live.svelte')>()),
	jobLive: { watch: h.watch, get: () => h.value }
}));

import JobRow from '../JobRow.svelte';
import { createJob } from '../../../__fixtures__/job';

const sample = (pct: number) => ({
	pct,
	etaSeconds: null,
	fps: null,
	avgFps: null,
	pass: null,
	bytesDone: null,
	bytesTotal: null,
	rateBps: null,
	phase: null,
	trackId: null
});

describe('JobRow progress', () => {
	beforeEach(() => {
		h.unwatch = vi.fn();
		h.watch.mockReset().mockImplementation(() => h.unwatch);
	});
	afterEach(() => cleanup());

	it('shows the disc-wide rip percent for a ripping job', () => {
		h.value = { ...EMPTY_LIVE, rip: sample(42) };
		renderComponent(JobRow, {
			props: {
				job: createJob({
					status: 'ripping',
					rip_progress: { tracks_total: 4, tracks_done: 1, current_track_index: 2 } as never
				})
			}
		});
		expect(screen.getByText('42%')).toBeInTheDocument();
	});

	it('shows no percent for a finished job', () => {
		h.value = { ...EMPTY_LIVE, rip: sample(42) };
		renderComponent(JobRow, { props: { job: createJob({ status: 'ripped' }) } });
		expect(screen.queryByText('42%')).not.toBeInTheDocument();
	});

	it('shows the current task percent under Transcode for a transcoding job', () => {
		h.value = { ...EMPTY_LIVE, transcode: sample(55) };
		renderComponent(JobRow, {
			props: {
				job: createJob({
					status: 'ripped',
					transcode_progress: { state: 'transcoding', percent: 10, tasks_total: 2, tasks_done: 0 } as never
				})
			}
		});
		expect(screen.getByText('55%').closest('[data-label="Transcode"]')).not.toBeNull();
	});

	it('watches a ripping job and stops when it unmounts', () => {
		h.value = EMPTY_LIVE;
		const { unmount } = renderComponent(JobRow, { props: { job: createJob({ id: 'j1', status: 'ripping' }) } });
		expect(h.watch).toHaveBeenCalledWith({ id: 'j1', status: 'ripping' });
		unmount();
		expect(h.unwatch).toHaveBeenCalledTimes(1);
	});

	it('re-watches when the status changes, not when only another field does', async () => {
		h.value = EMPTY_LIVE;
		const { rerender } = renderComponent(JobRow, { props: { job: createJob({ id: 'j1', status: 'ripping' }) } });
		await rerender({ job: createJob({ id: 'j1', status: 'ripping', title: 'Renamed' }) });
		expect(h.watch).toHaveBeenCalledTimes(1);
		await rerender({
			job: createJob({
				id: 'j1',
				status: 'ripped',
				transcode_progress: { state: 'transcoding', percent: 10, tasks_total: 2, tasks_done: 0 } as never
			})
		});
		expect(h.unwatch).toHaveBeenCalledTimes(1);
		expect(h.watch).toHaveBeenLastCalledWith({ id: 'j1', status: 'ripped' });
	});

	it('does not watch a job with nothing live to show', () => {
		h.value = EMPTY_LIVE;
		renderComponent(JobRow, { props: { job: createJob({ status: 'ripped' }) } });
		expect(h.watch).not.toHaveBeenCalled();
	});
});
