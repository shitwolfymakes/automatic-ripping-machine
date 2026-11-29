import { describe, it, expect, vi, afterEach } from 'vitest';
import { renderComponent, screen, cleanup } from '$lib/testing/render';
import { EMPTY_LIVE } from '$lib/stores/job-live.svelte';

const live = vi.hoisted(() => ({ value: null as unknown }));

vi.mock('$lib/stores/job-live.svelte', async (importOriginal) => ({
	...(await importOriginal<typeof import('$lib/stores/job-live.svelte')>()),
	jobLive: { watch: () => () => {}, get: () => live.value }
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
	afterEach(() => cleanup());

	it('shows the disc-wide rip percent for a ripping job', () => {
		live.value = { ...EMPTY_LIVE, rip: sample(42) };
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
		live.value = { ...EMPTY_LIVE, rip: sample(42) };
		renderComponent(JobRow, { props: { job: createJob({ status: 'ripped' }) } });
		expect(screen.queryByText('42%')).not.toBeInTheDocument();
	});
});
