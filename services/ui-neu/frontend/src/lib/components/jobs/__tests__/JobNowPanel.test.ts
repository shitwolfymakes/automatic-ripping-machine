import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen } from '@testing-library/svelte';
import { createJob, createTrack } from '$lib/__fixtures__/job';
import type { JobProgressView, RailStage, Readout, SegmentState } from '$lib/jobs/progress';

const h = vi.hoisted(() => ({ live: { rip: null, transcode: null } as unknown, track: null as unknown }));

vi.mock('$lib/stores/job-live.svelte', async (importOriginal) => ({
	...(await importOriginal<typeof import('$lib/stores/job-live.svelte')>()),
	jobLive: { watch: vi.fn(() => () => {}), get: () => h.live, ripTrack: (id: string) => (id === 't2' ? h.track : null) }
}));

import JobNowPanel from '../JobNowPanel.svelte';

const STAGES: RailStage[] = ['identifying', 'waiting', 'ripping', 'transcoding', 'complete'];
const view = (states: SegmentState[], readout: Partial<Readout> = {}): JobProgressView => ({
	segments: STAGES.map((stage, i) => ({ stage, label: stage, state: states[i], pct: null, detail: '' })),
	readout: { tone: 'default', label: 'Working', detail: null, figure: null, ...readout }
});

afterEach(cleanup);

describe('JobNowPanel', () => {
	it('is a status region with one item per value, notes in their own span', () => {
		const { container } = render(JobNowPanel, {
			job: createJob({ status: 'created' }),
			tracks: [createTrack({ id: 't1', index: 1 })],
			view: view(['active', 'pending', 'pending', 'pending', 'pending'], { label: 'Scanning' })
		});
		const panel = screen.getByRole('status');
		expect(panel).toHaveClass('now-panel');
		const items = container.querySelectorAll('.now-panel-item');
		expect([...items].map((i) => i.querySelector('.now-panel-label')?.textContent)).toEqual([
			'Current step',
			'Now',
			'Titles',
			'Next'
		]);
		expect(items[2].querySelector('.now-panel-note')).toHaveTextContent('on the disc');
	});

	it.each([
		['warning', 'Done with gaps', 'partial'],
		['error', 'Failed during encode', 'failed']
	] as const)('carries the %s tone', (tone, label, last) => {
		render(JobNowPanel, {
			job: createJob({ status: 'ripped' }),
			tracks: [],
			view: view(['done', 'done', 'done', 'done', last], { tone, label })
		});
		expect(screen.getByRole('status')).toHaveAttribute('data-tone', tone);
	});

	it("names the ripping title from the rip sample and takes its progress from the title's own sample", () => {
		h.track = { pct: 25, bytesDone: null, bytesTotal: null };
		h.live = {
			rip: { pct: 50, trackId: 't2', bytesDone: null, bytesTotal: null, rateBps: null, etaSeconds: null },
			transcode: null
		};
		render(JobNowPanel, {
			job: createJob({ status: 'ripping' }),
			tracks: [createTrack({ id: 't2', index: 2, title: 'Two' })],
			view: view(['done', 'done', 'active', 'pending', 'pending'], { label: 'Ripping' })
		});
		expect(screen.getByText('2, Two')).toBeInTheDocument();
		expect(screen.getByText('25%')).toBeInTheDocument();
		expect(screen.queryByText('50%')).toBeNull();
	});
});
