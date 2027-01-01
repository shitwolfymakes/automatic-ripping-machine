// The job page's now panel (job editor design): a few labelled values under the stage rail saying where the job
// stands, what it is doing, and what comes next. Built from the rail's own view, the job, its tracks and the live
// rip sample; a value nobody knows yet is left out rather than shown empty.
import type { JobView, TrackView } from '$lib/types/api.gen';
import type { LiveSample } from '$lib/live/feeds';
import type { JobProgressView, ReadoutTone } from '$lib/jobs/progress';
import { statusLabel } from '$lib/jobs/status-format';
import { readJobMetadata } from '$lib/jobs/metadata';
import { effectiveJobStatus } from '$lib/jobs/status';
import { previouslyRippedJobId } from '$lib/jobs/review';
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
	/** The whole rip's live sample (it names the title being ripped). */
	rip: LiveSample | null;
	/** The ripping title's own live sample. */
	track?: LiveSample | null;
}

type Phase = 'before' | 'decision' | 'rip' | 'encode' | 'after';

// Where each job status stands: the panel's step name and which columns it shows. Keyed on the status, not the
// rail's segments: the rail puts a queued job on Rip and a ripped one on Encode, which are not the step it is on.
const STEPS: Record<string, { step: string; phase: Phase }> = {
	created: { step: 'Identifying', phase: 'before' },
	preparing: { step: 'Identifying', phase: 'before' },
	awaiting_user_id: { step: 'Waiting', phase: 'before' },
	awaiting_review: { step: 'Waiting', phase: 'before' },
	identified: { step: 'Waiting', phase: 'before' },
	ripping: { step: 'Ripping', phase: 'rip' },
	ripped: { step: 'Ripped', phase: 'after' },
	ripped_partial: { step: 'Ripped', phase: 'after' },
	ripped_awaiting_identify: { step: 'Ripped', phase: 'after' },
	transcoding: { step: 'Transcoding', phase: 'encode' },
	complete: { step: 'Complete', phase: 'after' },
	transcode_failed: { step: 'Failed', phase: 'after' },
	transcode_cancelled: { step: 'Cancelled', phase: 'after' },
	failed: { step: 'Failed', phase: 'after' },
	abandoned: { step: 'Abandoned', phase: 'after' }
};

type Step = { step: string; phase: Phase };

/** A review held because the disc was ripped before: the operator decides, so the step is theirs. */
const DECISION: Step = { step: 'Waiting on you', phase: 'decision' };

/** Whether the job waits at review on the operator's decision about an earlier rip. */
function isDecision(job: JobView, status: string): boolean {
	return status === 'awaiting_review' && !!previouslyRippedJobId(job);
}

/** The status's step and phase; a transcode that left gaps is Complete, as the rail's Done-with-gaps readout says. */
function stepOf(job: JobView, status: string, view: JobProgressView): Step {
	if (isDecision(job, status)) return DECISION;
	const known = STEPS[status] ?? { step: statusLabel(status), phase: 'after' };
	const gaps = status === 'transcode_failed' && view.segments.some((s) => s.state === 'partial');
	return gaps ? { step: 'Complete', phase: 'after' } : known;
}

/** The readout as an item: its label, with its detail as the note. */
function readoutItem(view: JobProgressView, label = 'Now'): NowItem {
	const { label: value, detail } = view.readout;
	return detail ? { label, value, note: detail } : { label, value };
}

/** The disc's title count and the rip plan's share of it; nothing before the scan has listed any titles. */
function discItems({ job, tracks }: NowInput): NowItem[] {
	const total = readJobMetadata(job.metadata_json, job).titleCount ?? tracks.length;
	const items: NowItem[] = [];
	if (total > 0) items.push({ label: 'Titles', value: String(total), note: 'on the disc' });
	const plan = job.rip_plan;
	if (plan) {
		const skipped = Math.max(0, total - plan.titles);
		const note = skipped > 0 ? `${skipped} skipped` : plan.size_bytes ? `about ${formatBytes(plan.size_bytes)}` : null;
		items.push(
			note ? { label: 'To rip', value: String(plan.titles), note } : { label: 'To rip', value: String(plan.titles) }
		);
	}
	return items;
}

function beforeRip(input: NowInput): NowItem[] {
	const queued = effectiveJobStatus(input.job) === 'identified';
	return [
		readoutItem(input.view),
		...discItems(input),
		{ label: 'Next', value: queued ? 'Rip starts' : 'Review and start' }
	];
}

/** The decision banner says what is happening, so the panel has no Now cell: the disc's facts, then the choice. */
function decision(input: NowInput): NowItem[] {
	return [...discItems(input), { label: 'Next', value: 'Rip again or abandon' }];
}

function ripTrackItem({ tracks, view, rip }: NowInput): NowItem {
	const track = rip?.trackId ? tracks.find((t) => t.id === rip.trackId) : undefined;
	if (!track) return readoutItem(view);
	return { label: 'Now ripping', value: track.title ? `${track.index}, ${track.title}` : String(track.index) };
}

function progressItem(rip: LiveSample | null): NowItem | null {
	if (rip?.pct == null) return null;
	const value = `${Math.round(rip.pct)}%`;
	if (rip.bytesDone == null || rip.bytesTotal == null) return { label: 'Track progress', value };
	return { label: 'Track progress', value, note: `${formatBytes(rip.bytesDone)} of ${formatBytes(rip.bytesTotal)}` };
}

/** The whole rip's percent, for a rip whose title has no sample of its own (a data disc, a disc backup, some CDs). */
function ripProgressItem(rip: LiveSample): NowItem | null {
	return rip.pct == null ? null : { label: 'Rip progress', value: `${Math.round(rip.pct)}%` };
}

function duringRip(input: NowInput): NowItem[] {
	const { job, rip, track } = input;
	const items: NowItem[] = [ripTrackItem(input)];
	const rp = job.rip_progress;
	if (rp) items.push({ label: 'Titles', value: `${rp.tracks_done} of ${rp.tracks_total} done` });
	if (!rip) return items;
	// Track progress is the ripping title's own sample; without one the whole rip's percent stands in, under its
	// own label. Speed and time left are the whole rip's.
	const progress = progressItem(track ?? null) ?? ripProgressItem(rip);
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
	const status = effectiveJobStatus(input.job);
	const { step, phase } = stepOf(input.job, status, input.view);
	const current: NowItem = { label: 'Current step', value: step };
	if (phase === 'before') return [current, ...beforeRip(input)];
	if (phase === 'decision') return [current, ...decision(input)];
	if (phase === 'rip') return [current, ...duringRip(input)];
	if (phase === 'encode') return [current, ...encoding(input)];
	return [current, readoutItem(input.view)];
}

/** The panel's tone: the readout's, so a warning or a failure keeps its colour. */
export function nowTone(view: JobProgressView): ReadoutTone {
	return view.readout.tone;
}
