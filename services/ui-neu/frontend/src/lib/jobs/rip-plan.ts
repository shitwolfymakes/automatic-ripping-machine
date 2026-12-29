// What a rip writes versus what is ticked: the checkbox meaning, the totals line and the
// warning. Components render these; no decision lives in a template.
import { NOT_LISTED_LABEL } from './title-class';
import type { JobMetadata, JobStatus, JobView, RipInvocation, RipMethod, TrackView } from '$lib/types/api.gen';
import { formatBytes, formatTrackLength } from '$lib/utils/format';

export type TickMeaning = 'rip-and-transcode' | 'transcode-only' | 'not-ripped';

/** The job states before the rip starts: ticks still decide what rips, unless the method is `mkv all`. */
const PRE_RIP = new Set<JobStatus>(['created', 'awaiting_user_id', 'identified', 'awaiting_review']);

type PlanJob = Pick<JobView, 'rip_method' | 'rip_invocation' | 'status'>;

/** Start froze the ticks: the job recorded its invocation, or has left the pre-rip states. */
function isStarted(job: PlanJob): boolean {
	return job.rip_invocation != null || !PRE_RIP.has(job.status);
}

/** Before Start a tick decides whether the title rips, unless the method always reads the whole disc:
 *  per title reads only the ticked titles, and auto reads per title as soon as one is unticked. */
function ticksPickRips(job: PlanJob): boolean {
	return job.rip_method === 'auto' || job.rip_method === 'per_title';
}

/** What the title's tick does: rips and transcodes, only transcodes, or was never ripped. */
export function tickMeaning(track: Pick<TrackView, 'status'>, job: PlanJob): TickMeaning {
	if (track.status === 'skipped' || track.status === 'cancelled') return 'not-ripped';
	if (!isStarted(job) && ticksPickRips(job)) return 'rip-and-transcode';
	return 'transcode-only';
}

/** Whether the title's tick can change: MakeMKV lists it, and it was not left out of the rip. */
export function canTick(track: Pick<TrackView, 'status' | 'unrippable'>, job: PlanJob): boolean {
	return !track.unrippable && tickMeaning(track, job) !== 'not-ripped';
}

/** One title's new tick, as the job PATCH takes it. */
export interface TickEdit {
	track_id: string;
	excluded: boolean;
}

const TICK_TITLES: Record<TickMeaning, string> = {
	'rip-and-transcode': 'Rip and transcode this title',
	'transcode-only': 'Include this title in the transcode',
	'not-ripped': 'Not ripped: it was unticked or cancelled before it was read'
};

/** The checkbox's title text. */
export function tickTitle(meaning: TickMeaning): string {
	return TICK_TITLES[meaning];
}

/** A row's rip-state mark: a running rip, a failed one, or a note on what the rip does with the title. */
export interface RipMark {
	text: string;
	tone: 'ripping' | 'failed' | 'note';
	title: string | null;
}

/** What a title's rip state does to its episode row. */
export interface RowRipState {
	/** Why Include cannot be ticked (no file, and the current rip cannot make one); null when it can. */
	locked: string | null;
	mark: RipMark | null;
	/** The text the Output name cell shows instead of the name; null keeps the name. */
	noName: string | null;
}

type RowJob = PlanJob & { metadata_json: Pick<JobMetadata, 'rip_min_length_seconds'> };
type RowTrack = { status: TrackView['status']; excluded: boolean; seconds: number | null; unrippable?: boolean };

const NO_FILE = 'No file';
const NOT_TRANSCODED = 'Not transcoded';
const note = (text: string, title: string | null = null): RipMark => ({ text, tone: 'note', title });

/** Before Start: an unticked title of a per-title or auto method is never read (auto reads per title as soon as
 *  a title is unticked); a full-disc method still writes it. */
const UNTICKED_BEFORE_START: Partial<Record<RipMethod, RipMark>> = {
	per_title: note('skipped at Start', 'Start rips only the ticked titles'),
	auto: note('skipped at Start', 'With a title unticked, Start rips only the ticked titles'),
	mkv_all: note('rips, not transcoded', 'The whole disc is ripped; an unticked title is left out of the transcode')
};

/** A failed title shorter than the rip's minimum was never read: MakeMKV does not write it. */
function underMinimum(track: RowTrack, job: RowJob): number | null {
	const min = job.metadata_json.rip_min_length_seconds ?? null;
	return min != null && track.seconds != null && track.seconds < min ? min : null;
}

function failedState(track: RowTrack, job: RowJob): RowRipState {
	const min = underMinimum(track, job);
	if (min == null) {
		const mark: RipMark = { text: 'rip failed', tone: 'failed', title: null };
		return { locked: 'Rip failed: there is no file to transcode.', mark, noName: null };
	}
	const length = formatTrackLength(min);
	return {
		locked: `Not ripped: shorter than the ${length} minimum this rip used.`,
		mark: note(`not ripped: under ${length}`),
		noName: NO_FILE
	};
}

/** The row's Include lock, Match-column mark and Output name cell for the title's rip state; `ripPct` is the
 *  live percent of a title being ripped, null before its first report. */
export function rowRipState(track: RowTrack, job: RowJob, ripPct: number | null): RowRipState {
	if (track.unrippable) return { locked: NOT_LISTED_LABEL, mark: note("can't rip", NOT_LISTED_LABEL), noName: NO_FILE };
	switch (track.status) {
		case 'in_progress': {
			const text = ripPct == null ? 'ripping' : `ripping ${Math.round(ripPct)}%`;
			return { locked: null, mark: { text, tone: 'ripping', title: null }, noName: null };
		}
		case 'skipped':
			return {
				locked: 'Not ripped: it was unticked at Start. Rip the disc again to get it.',
				mark: note('not ripped'),
				noName: NO_FILE
			};
		case 'cancelled':
			return {
				locked: 'Not ripped: its rip was cancelled. Rip the disc again to get it.',
				mark: note('not ripped'),
				noName: NO_FILE
			};
		case 'failed':
			return failedState(track, job);
	}
	if (!track.excluded) return { locked: null, mark: null, noName: null };
	if (!isStarted(job)) {
		const mark = job.rip_method ? (UNTICKED_BEFORE_START[job.rip_method] ?? null) : null;
		return { locked: null, mark, noName: NOT_TRANSCODED };
	}
	const mark = track.status === 'done' ? note('ripped, not transcoded') : note('not transcoded');
	return { locked: null, mark, noName: null };
}

export interface RipPlanSummary {
	/** Every title of the disc. */
	titles: number;
	/** Bytes the rip writes, or null when any counted title has no size. */
	bytes: number | null;
	unticked: number;
	/** How the rip reads the disc: the invocation Start recorded, else the one Start would pick now. */
	mode: RipInvocation;
	/** The rip has started: ticks then only decide the transcode. */
	started: boolean;
}

/** The invocation the rip runs. After Start, the one the job recorded; before it, the one Start picks
 *  (the backend's `choose_invocation`): per title for the per-title method, or in auto while a title is unticked. */
function invocationOf(job: PlanJob, started: boolean, unticked: number): RipInvocation {
	if (started) return job.rip_invocation ?? 'mkv_all';
	if (job.rip_method === 'per_title' || (job.rip_method === 'auto' && unticked > 0)) return 'per_title';
	return 'mkv_all';
}

function sizeOf(track: TrackView): number | null {
	return track.size_bytes ?? track.expected_size_bytes ?? null;
}

/** The sum of the sizes, or null when one is unknown (never estimated). */
function totalBytes(tracks: readonly TrackView[]): number | null {
	let sum = 0;
	for (const track of tracks) {
		const size = sizeOf(track);
		if (size == null) return null;
		sum += size;
	}
	return sum;
}

/** The plan of a DVD/Blu-ray rip; null for a CD, a data disc or a whole-disc track. A title MakeMKV cannot rip
 *  is left out: no read writes it, and Start's choice of invocation does not count it as unticked. */
export function ripPlanSummary(tracks: readonly TrackView[], job: PlanJob): RipPlanSummary | null {
	const rippable = tracks.filter((t) => !t.unrippable);
	if (rippable.length === 0 || tracks.some((t) => t.kind !== 'video_title')) return null;
	const ticked = rippable.filter((t) => !t.excluded);
	const unticked = rippable.length - ticked.length;
	const started = isStarted(job);
	const mode = invocationOf(job, started, unticked);
	return {
		titles: rippable.length,
		bytes: totalBytes(mode === 'per_title' ? ticked : rippable),
		unticked,
		mode,
		started
	};
}

/** Before Start, the notice for unticked titles an `mkv all` read still writes to raw; else null. */
export function ripPlanWarning(s: RipPlanSummary): string | null {
	if (s.started || s.mode !== 'mkv_all' || s.unticked === 0) return null;
	const size = s.bytes == null ? '' : ` (about ${formatBytes(s.bytes)})`;
	return `All ${s.titles} titles still rip${size}. Unticked titles are only left out of the transcode.`;
}
