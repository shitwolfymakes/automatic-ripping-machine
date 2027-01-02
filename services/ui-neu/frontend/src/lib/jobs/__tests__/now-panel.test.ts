import { describe, it, expect } from 'vitest';
import { nowItems, nowTone, type NowInput } from '../now-panel';
import { createJob, createTrack } from '$lib/__fixtures__/job';
import { jobProgress, type JobProgressView, type RailStage, type SegmentState, type Readout } from '../progress';
import { EMPTY_LIVE } from '$lib/stores/job-live.svelte';
import type { LiveSample } from '$lib/live/feeds';

const STAGES: RailStage[] = ['identifying', 'waiting', 'ripping', 'transcoding', 'complete'];

function view(states: SegmentState[], readout: Partial<Readout> = {}): JobProgressView {
	return {
		segments: STAGES.map((stage, i) => ({ stage, label: stage, state: states[i], pct: null, detail: '' })),
		readout: { tone: 'default', label: 'Working', detail: null, figure: null, ...readout }
	};
}

const sample = (over: Partial<LiveSample> = {}): LiveSample => ({
	pct: null,
	etaSeconds: null,
	fps: null,
	avgFps: null,
	pass: null,
	bytesDone: null,
	bytesTotal: null,
	rateBps: null,
	trackId: null,
	...over
});

const twentyTitles = Array.from({ length: 20 }, (_, i) => createTrack({ id: `t${i + 1}`, index: i + 1 }));

function input(over: Partial<NowInput>): NowInput {
	return {
		job: createJob({ status: 'created' }),
		tracks: twentyTitles,
		view: view(['active', 'pending', 'pending', 'pending', 'pending'], { label: "Waiting for MakeMKV's list" }),
		rip: null,
		...over
	};
}

const plan = (titles: number, size_bytes: number | null = null) => ({
	method: 'auto' as const,
	full_disc_percent: 50,
	disc_titles: 20,
	ticked_percent: 20,
	invocation: 'per_title' as const,
	forced_per_title: false,
	titles,
	size_bytes,
	min_length_seconds: 0
});

describe('nowItems before the rip', () => {
	it('reads as the design for the identifying movie: 20 titles, 9 to rip', () => {
		const items = nowItems(input({ job: createJob({ status: 'created', rip_plan: plan(9) }) }));
		expect(items).toEqual([
			{ label: 'Current step', value: 'Identifying' },
			{ label: 'Now', value: "Waiting for MakeMKV's list" },
			{ label: 'Titles', value: '20', note: 'on the disc' },
			{ label: 'To rip', value: '9', note: '11 skipped' },
			{ label: 'Next', value: 'Review and start' }
		]);
	});

	it('gives the size when every title rips and the size is known', () => {
		const items = nowItems(input({ job: createJob({ status: 'created', rip_plan: plan(20, 47_352_313_036) }) }));
		expect(items.find((i) => i.label === 'To rip')).toEqual({ label: 'To rip', value: '20', note: 'about 44.1 GB' });
	});

	it('leaves out To rip when there is no plan yet', () => {
		const items = nowItems(input({ job: createJob({ status: 'created', rip_plan: null }) }));
		expect(items.map((i) => i.label)).not.toContain('To rip');
	});

	it('names the wait and its detail while the job waits for review', () => {
		const items = nowItems(
			input({
				job: createJob({ status: 'awaiting_review' }),
				view: view(['done', 'active', 'pending', 'pending', 'pending'], {
					label: 'Waiting for review',
					detail: 'starts in 2m'
				})
			})
		);
		expect(items[0]).toEqual({ label: 'Current step', value: 'Waiting' });
		expect(items[1]).toEqual({ label: 'Now', value: 'Waiting for review', note: 'starts in 2m' });
		expect(items.at(-1)).toEqual({ label: 'Next', value: 'Review and start' });
	});

	it('says the rip starts next once the job is queued', () => {
		const items = nowItems(
			input({
				job: createJob({ status: 'identified' }),
				view: view(['done', 'active', 'pending', 'pending', 'pending'], { label: 'Queued' })
			})
		);
		expect(items.at(-1)).toEqual({ label: 'Next', value: 'Rip starts' });
	});
});

describe('nowItems during the rip', () => {
	const ripping = (rip: LiveSample | null, track: LiveSample | null = rip) =>
		input({
			job: createJob({
				status: 'ripping',
				rip_progress: { tracks_total: 6, tracks_done: 2, current_track_index: 4 } as never
			}),
			tracks: [createTrack({ id: 't4', index: 4, title: 'The Vampire' })],
			view: view(['done', 'done', 'active', 'pending', 'pending'], { label: 'Ripping', detail: 'title 3 of 6' }),
			rip,
			track
		});

	it('reads as the design for a rip with a live sample', () => {
		const items = nowItems(
			ripping(
				sample({
					pct: 19,
					bytesDone: 1.7 * 1024 ** 3,
					bytesTotal: 9.1 * 1024 ** 3,
					rateBps: 13 * 1024 ** 2,
					etaSeconds: 540,
					trackId: 't4'
				})
			)
		);
		expect(items).toEqual([
			{ label: 'Current step', value: 'Ripping' },
			{ label: 'Now ripping', value: '4, The Vampire' },
			{ label: 'Titles', value: '2 of 6 done' },
			{ label: 'Track progress', value: '19%', note: '1.7 GB of 9.1 GB' },
			{ label: 'Speed', value: '13 MB/s' },
			{ label: 'Time left', value: '9m' }
		]);
	});

	it('falls back to the readout before the first rip sample', () => {
		const items = nowItems(ripping(null));
		expect(items.map((i) => i.label)).toEqual(['Current step', 'Now', 'Titles']);
		expect(items[1]).toEqual({ label: 'Now', value: 'Ripping', note: 'title 3 of 6' });
		expect(JSON.stringify(items)).not.toMatch(/NaN|null|undefined/);
	});

	it('leaves out the columns a sample does not know', () => {
		const items = nowItems(ripping(sample({ trackId: 'gone' }), sample({ pct: 5 })));
		expect(items.map((i) => i.label)).toEqual(['Current step', 'Now', 'Titles', 'Track progress']);
		expect(items[3]).toEqual({ label: 'Track progress', value: '5%' });
	});
});

describe('nowItems after the rip', () => {
	it('shows the encode progress while transcoding', () => {
		const items = nowItems(
			input({
				job: createJob({ status: 'transcoding' } as never),
				view: view(['done', 'done', 'done', 'active', 'pending'], {
					label: 'Transcoding',
					detail: 'task 1 of 2',
					figure: '40%'
				})
			})
		);
		expect(items).toEqual([
			{ label: 'Current step', value: 'Transcoding' },
			{ label: 'Now', value: 'Transcoding', note: 'task 1 of 2' },
			{ label: 'Progress', value: '40%' }
		]);
	});

	it('says Complete for a finished job, also one done with gaps', () => {
		const done = nowItems(
			input({
				job: createJob({ status: 'complete' } as never),
				view: view(['done', 'done', 'done', 'done', 'done'], { label: 'Complete', detail: '4 tracks' })
			})
		);
		expect(done).toEqual([
			{ label: 'Current step', value: 'Complete' },
			{ label: 'Now', value: 'Complete', note: '4 tracks' }
		]);
		const gaps = nowItems(
			input({
				job: createJob({ status: 'transcode_failed' } as never),
				view: view(['done', 'done', 'done', 'done', 'partial'], { label: 'Done with gaps' })
			})
		);
		expect(gaps[0]).toEqual({ label: 'Current step', value: 'Complete' });
	});

	it('says Failed for a failed job', () => {
		const items = nowItems(
			input({
				job: createJob({ status: 'failed' }),
				view: view(['done', 'done', 'failed', 'pending', 'pending'], { label: 'Failed during rip' })
			})
		);
		expect(items[0]).toEqual({ label: 'Current step', value: 'Failed' });
	});

	it('names the step waiting on the operator', () => {
		const items = nowItems(
			input({
				job: createJob({ status: 'ripping' }),
				view: view(['attention', 'done', 'active', 'pending', 'pending'])
			})
		);
		expect(items[0]).toEqual({ label: 'Current step', value: 'Ripping' });
	});
});

describe('nowItems edge cases', () => {
	it('gives To rip with no note when every title rips and the size is unknown', () => {
		const items = nowItems(input({ job: createJob({ status: 'created', rip_plan: plan(20) }) }));
		expect(items.find((i) => i.label === 'To rip')).toEqual({ label: 'To rip', value: '20' });
	});

	it('names a ripping title with no title by its number, and skips a sample with no percent', () => {
		const items = nowItems(
			input({
				job: createJob({ status: 'ripping', rip_progress: null }),
				tracks: [createTrack({ id: 't7', index: 7, title: null })],
				view: view(['done', 'done', 'active', 'pending', 'pending'], { label: 'Ripping' }),
				rip: sample({ trackId: 't7' })
			})
		);
		expect(items).toEqual([
			{ label: 'Current step', value: 'Ripping' },
			{ label: 'Now ripping', value: '7' }
		]);
	});

	it('shows only the readout while transcoding with no figure', () => {
		const items = nowItems(
			input({
				job: createJob({ status: 'transcoding' } as never),
				view: view(['done', 'done', 'done', 'active', 'pending'], { label: 'Transcoding' })
			})
		);
		expect(items).toEqual([
			{ label: 'Current step', value: 'Transcoding' },
			{ label: 'Now', value: 'Transcoding' }
		]);
	});
});

describe('nowTone', () => {
	it('is the readout tone', () => {
		expect(nowTone(view(['done', 'done', 'done', 'done', 'partial'], { tone: 'warning' }))).toBe('warning');
	});
});

// The rail's own view for a status, as the page builds it.
const realView = (status: string) =>
	jobProgress(createJob({ status } as never), EMPTY_LIVE, { now: 0, reviewWaitSeconds: 60, rippingPaused: false });
const forStatus = (status: string, over: Partial<NowInput> = {}) =>
	nowItems(input({ job: createJob({ status } as never), view: realView(status), ...over }));

describe("nowItems from the rail's real view", () => {
	it('a queued job is waiting, and the rip starts next', () => {
		const items = forStatus('identified');
		expect(items[0]).toEqual({ label: 'Current step', value: 'Waiting' });
		expect(items.at(-1)).toEqual({ label: 'Next', value: 'Rip starts' });
	});

	it.each(['ripped', 'ripped_partial', 'ripped_awaiting_identify'])(
		'a %s job is Ripped, with no before-rip columns',
		(status) => {
			const items = forStatus(status, { job: createJob({ status, rip_plan: plan(9) } as never) });
			expect(items[0]).toEqual({ label: 'Current step', value: 'Ripped' });
			expect(items.map((i) => i.label)).toEqual(['Current step', 'Now']);
		}
	);

	it.each([
		['transcode_cancelled', 'Cancelled'],
		['abandoned', 'Abandoned'],
		['failed', 'Failed'],
		['transcode_failed', 'Failed'],
		['complete', 'Complete']
	])('a %s job reads %s', (status, step) => {
		expect(forStatus(status)[0]).toEqual({ label: 'Current step', value: step });
	});

	it('a disc ripped before waits on the operator: no Now cell, and Rip again or abandon next', () => {
		const job = createJob({ status: 'awaiting_review', metadata_json: { previously_ripped: { job_id: 'j0' } } });
		const items = nowItems(
			input({
				job,
				view: view(['done', 'attention', 'pending', 'pending', 'pending'], {
					label: 'Waiting on you',
					detail: 'Needs your decision'
				})
			})
		);
		expect(items[0]).toEqual({ label: 'Current step', value: 'Waiting on you' });
		expect(items.map((i) => i.label)).not.toContain('Now');
		expect(items.at(-1)).toEqual({ label: 'Next', value: 'Rip again or abandon' });
	});

	it('an awaiting-review job is Waiting with Review and start next', () => {
		const items = forStatus('awaiting_review');
		expect(items[0]).toEqual({ label: 'Current step', value: 'Waiting' });
		expect(items.at(-1)).toEqual({ label: 'Next', value: 'Review and start' });
	});

	it('an unknown status reads in its own words', () => {
		expect(forStatus('some_new_state')[0]).toEqual({ label: 'Current step', value: 'Some New State' });
	});
});

describe('nowItems fixes', () => {
	it('leaves out Titles while the disc is still being scanned', () => {
		const items = forStatus('created', { tracks: [] });
		expect(items.map((i) => i.label)).not.toContain('Titles');
	});

	it("takes Track progress from the ripping title's own sample, not the whole rip", () => {
		const items = nowItems(
			input({
				job: createJob({ status: 'ripping', rip_progress: null }),
				tracks: [createTrack({ id: 't4', index: 4, title: 'Four' })],
				view: realView('ripping'),
				rip: sample({ pct: 60, trackId: 't4', rateBps: 1024 ** 2 }),
				track: sample({ pct: 19, bytesDone: 1024 ** 3, bytesTotal: 2 * 1024 ** 3 })
			})
		);
		expect(items.find((i) => i.label === 'Track progress')).toEqual({
			label: 'Track progress',
			value: '19%',
			note: '1 GB of 2 GB'
		});
		expect(items.find((i) => i.label === 'Speed')).toEqual({ label: 'Speed', value: '1 MB/s' });
	});

	it("shows the whole rip's percent, under its own label, when the title has no sample of its own", () => {
		const items = nowItems(
			input({
				job: createJob({ status: 'ripping', rip_progress: null }),
				view: realView('ripping'),
				rip: sample({ pct: 59.6, trackId: 't4' }),
				track: null
			})
		);
		expect(items.map((i) => i.label)).not.toContain('Track progress');
		expect(items.find((i) => i.label === 'Rip progress')).toEqual({ label: 'Rip progress', value: '60%' });
	});

	it('shows no percent before the rip reports one', () => {
		const items = nowItems(
			input({
				job: createJob({ status: 'ripping', rip_progress: null }),
				view: realView('ripping'),
				rip: sample({ trackId: 't4' }),
				track: null
			})
		);
		expect(items.map((i) => i.label).filter((label) => label.endsWith('progress'))).toEqual([]);
	});
});
