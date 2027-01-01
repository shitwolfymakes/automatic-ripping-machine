// What a rip writes versus what is ticked: the checkbox meaning, the totals line and the
// warning. Components render these; no decision lives in a template.
import type { JobStatus, JobView, RipInvocation, TrackView } from '$lib/types/api.gen';
import { formatBytes } from '$lib/utils/format';

export type TickMeaning = 'rip-and-transcode' | 'rip-unless-unticked' | 'transcode-only' | 'not-ripped';

/** The job states before the rip starts: ticks still decide what rips, unless the method is `mkv all`. */
const PRE_RIP = new Set<JobStatus>(['created', 'awaiting_user_id', 'identified', 'awaiting_review']);

type PlanJob = Pick<JobView, 'rip_method' | 'rip_invocation' | 'status'>;

/** Start froze the ticks: the job recorded its invocation, or has left the pre-rip states. A DVD/Blu-ray job
 *  started before MakeMKV's titles arrived is the exception: it is `ripping` with no invocation until the ripper's
 *  rip-start picks one, and until then its ticks still decide what rips. */
function isStarted(job: PlanJob): boolean {
	if (job.rip_invocation != null) return true;
	if (PRE_RIP.has(job.status)) return false;
	return job.status !== 'ripping' || job.rip_method == null;
}

/** Before Start a tick decides whether the title rips, unless the method always reads the whole disc:
 *  per title reads only the ticked titles, and auto reads per title as soon as one is unticked. */
function ticksPickRips(job: PlanJob): boolean {
	return job.rip_method === 'auto' || job.rip_method === 'per_title';
}

/** A track the ticks can leave out of the rip: a video title. A whole-disc track is read whole whatever the method;
 *  a row that names no kind (an episode row) is a video title. */
type PlanTrack = Pick<TrackView, 'status'> & Partial<Pick<TrackView, 'kind'>>;

function isVideoTitle(track: PlanTrack): boolean {
	return (track.kind ?? 'video_title') === 'video_title';
}

/** A per-title rip reads each title only when it reaches it: until then an untick skips the title's read, and a
 *  skipped title cannot be ticked again. */
function untickSkipsRip(track: PlanTrack, job: PlanJob): boolean {
	return job.status === 'ripping' && job.rip_invocation === 'per_title' && track.status === 'queued';
}

/** What the title's tick does: rips and transcodes (for good once a per-title rip is under way), only transcodes,
 *  or was never ripped. */
export function tickMeaning(track: PlanTrack, job: PlanJob): TickMeaning {
	if (track.status === 'skipped' || track.status === 'cancelled') return 'not-ripped';
	if (!isVideoTitle(track)) return 'transcode-only';
	if (untickSkipsRip(track, job)) return 'rip-unless-unticked';
	if (!isStarted(job) && ticksPickRips(job)) return 'rip-and-transcode';
	return 'transcode-only';
}

const TICK_TITLES: Record<TickMeaning, string> = {
	'rip-and-transcode': 'Rip and transcode this title',
	'rip-unless-unticked': 'Rip and transcode this title. Unticked now, it is not ripped and cannot be ticked again',
	'transcode-only': 'Include this title in the transcode',
	'not-ripped': 'Not ripped: unticked before a per-title rip reached it, or cancelled'
};

/** The checkbox's title text. */
export function tickTitle(meaning: TickMeaning): string {
	return TICK_TITLES[meaning];
}

export interface RipPlanSummary {
	/** Every title of the disc. */
	titles: number;
	/** Titles ticked (not left out of the transcode). */
	ticked: number;
	/** Bytes the rip writes, or null when any counted title has no size. */
	bytes: number | null;
	unticked: number;
	/** How the rip reads the disc: the invocation Start recorded, else the one Start would pick now. */
	mode: RipInvocation;
	/** The rip has started: the line then only speaks of the transcode. */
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
		ticked: ticked.length,
		bytes: totalBytes(mode === 'per_title' ? ticked : rippable),
		unticked,
		mode,
		started
	};
}

function sizeClause(bytes: number | null): string {
	return bytes == null ? '' : `, about ${formatBytes(bytes)}`;
}

/** The totals line: what the rip writes before Start, what transcodes after. */
export function ripPlanLine(s: RipPlanSummary): string {
	if (s.started) return `${s.ticked} of ${s.titles} titles transcode`;
	if (s.mode === 'per_title') return `Rips ${s.ticked} of ${s.titles} titles${sizeClause(s.bytes)}`;
	return `Rips all ${s.titles} titles${sizeClause(s.bytes)}. ${s.ticked} transcode.`;
}

/** Before Start, the notice for unticked titles an `mkv all` read still writes to raw; else null. */
export function ripPlanWarning(s: RipPlanSummary): string | null {
	if (s.started || s.mode !== 'mkv_all' || s.unticked === 0) return null;
	const size = s.bytes == null ? '' : ` (about ${formatBytes(s.bytes)})`;
	return `All ${s.titles} titles still rip${size}. Unticked titles are only left out of the transcode.`;
}
