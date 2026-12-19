// The job page's now panel (job editor design): a few labelled values under the stage rail saying where the job
// stands, what it is doing, and what comes next. Built from the rail's own view, the job, its tracks and the live
// rip sample; a value nobody knows yet is left out rather than shown empty.
import type { JobView, TrackView } from '$lib/types/api.gen';
import type { LiveSample } from '$lib/live/feeds';
import type { JobProgressView, RailStage, ReadoutTone } from '$lib/jobs/progress';
import { readJobMetadata } from '$lib/jobs/metadata';
import { effectiveJobStatus } from '$lib/jobs/status';
import { formatBytes, formatDuration } from '$lib/utils/format';

export interface NowItem {
	label: string;
	value: string;
	note?: string;
}

export interface NowInput {
	job: JobView;
	tracks: TrackView[];
	view: JobProgressView;
	rip: LiveSample | null;
}

const STEP_NAMES: Record<RailStage, string> = {
	identifying: 'Identifying',
	waiting: 'Waiting',
	ripping: 'Ripping',
	transcoding: 'Transcoding',
	complete: 'Complete'
};

/** The stage at work, else the one waiting on the operator; null once nothing is (done or failed). */
function workingStage(view: JobProgressView): RailStage | null {
	const seg = view.segments.find((s) => s.state === 'active') ?? view.segments.find((s) => s.state === 'attention');
	return seg?.stage ?? null;
}

function currentStep(view: JobProgressView, stage: RailStage | null): NowItem {
	if (stage) return { label: 'Current step', value: STEP_NAMES[stage] };
	const failed = view.segments.some((s) => s.state === 'failed');
	return { label: 'Current step', value: failed ? 'Failed' : 'Complete' };
}

/** The readout as an item: its label, with its detail as the note. */
function readoutItem(view: JobProgressView, label = 'Now'): NowItem {
	const { label: value, detail } = view.readout;
	return detail ? { label, value, note: detail } : { label, value };
}

function beforeRip({ job, tracks, view }: NowInput): NowItem[] {
	const total = readJobMetadata(job.metadata_json, job).titleCount ?? tracks.length;
	const items: NowItem[] = [readoutItem(view), { label: 'Titles', value: String(total), note: 'on the disc' }];
	const plan = job.rip_plan;
	if (plan) {
		const skipped = Math.max(0, total - plan.titles);
		const note = skipped > 0 ? `${skipped} skipped` : plan.size_bytes ? `about ${formatBytes(plan.size_bytes)}` : null;
		items.push(
			note ? { label: 'To rip', value: String(plan.titles), note } : { label: 'To rip', value: String(plan.titles) }
		);
	}
	const queued = effectiveJobStatus(job) === 'identified';
	items.push({ label: 'Next', value: queued ? 'Rip starts' : 'Review and start' });
	return items;
}

function ripTrackItem({ tracks, view, rip }: NowInput): NowItem {
	const track = rip?.trackId ? tracks.find((t) => t.id === rip.trackId) : undefined;
	if (!track) return readoutItem(view);
	return { label: 'Now ripping', value: track.title ? `${track.index}, ${track.title}` : String(track.index) };
}

function progressItem(rip: LiveSample): NowItem | null {
	if (rip.pct == null) return null;
	const value = `${Math.round(rip.pct)}%`;
	if (rip.bytesDone == null || rip.bytesTotal == null) return { label: 'Track progress', value };
	return { label: 'Track progress', value, note: `${formatBytes(rip.bytesDone)} of ${formatBytes(rip.bytesTotal)}` };
}

function duringRip(input: NowInput): NowItem[] {
	const { job, rip } = input;
	const items: NowItem[] = [ripTrackItem(input)];
	const rp = job.rip_progress;
	if (rp) items.push({ label: 'Titles', value: `${rp.tracks_done} of ${rp.tracks_total} done` });
	if (!rip) return items;
	const progress = progressItem(rip);
	if (progress) items.push(progress);
	if (rip.rateBps) items.push({ label: 'Speed', value: `${formatBytes(rip.rateBps)}/s` });
	if (rip.etaSeconds != null)
		items.push({ label: 'Time left', value: formatDuration(rip.etaSeconds, { coarse: true }) });
	return items;
}

function encoding({ view }: NowInput): NowItem[] {
	const figure = view.readout.figure;
	return figure ? [readoutItem(view), { label: 'Progress', value: figure }] : [readoutItem(view)];
}

/** The now panel's items for where the job stands. */
export function nowItems(input: NowInput): NowItem[] {
	const stage = workingStage(input.view);
	const step = currentStep(input.view, stage);
	if (stage === 'identifying' || stage === 'waiting') return [step, ...beforeRip(input)];
	if (stage === 'ripping') return [step, ...duringRip(input)];
	if (stage === 'transcoding') return [step, ...encoding(input)];
	return [step, readoutItem(input.view)];
}

/** The panel's tone: the readout's, so a warning or a failure keeps its colour. */
export function nowTone(view: JobProgressView): ReadoutTone {
	return view.readout.tone;
}
