// Reading the output-path collisions out of a session apply the server
// refused with a 409, and what the apply dialog and parked notes say of them.
import { ApiError } from '$lib/api/client';
import { sourceLabel } from '$lib/episodes/sources';
import { sourceWording } from '$lib/jobs/provenance';
import { formatShortDateTime } from '$lib/utils/format';
import type { CollisionCause, CollisionInfo, CollisionJob, TrackView } from '$lib/types/api.gen';

/** The 409 body's `detail.collisions`, or null for any other error. */
export function collisionsFromApplyError(e: unknown): CollisionInfo[] | null {
	if (e instanceof ApiError && e.status === 409 && e.body && typeof e.body === 'object') {
		const detail = (e.body as { detail?: { collisions?: CollisionInfo[] } }).detail;
		if (detail?.collisions) {
			return detail.collisions;
		}
	}
	return null;
}

/** The title a holding job is named by: its title, else "job <last 8 of its id>". */
function holderTitle(job: CollisionJob): string {
	return job.title?.trim() || `job ${job.id.slice(-8)}`;
}

/** How a collision's path is taken: by another job's output, a live task, a file on disk, or another track of the same apply. */
export function collisionLabel(c: CollisionInfo): string {
	if (c.reason === 'existing_task')
		return c.existing_job ? `made by ${holderTitle(c.existing_job)}` : 'queued/done in DB';
	if (c.reason === 'on_disk') return 'exists on disk';
	return 'duplicate within this apply';
}

/** " (file on disk)" for a path a task holds whose file is already there, else ''. */
export function fileOnDiskSuffix(c: CollisionInfo): string {
	return c.reason === 'existing_task' && c.on_filesystem ? ' (file on disk)' : '';
}

/**
 * True when another job holds one of the paths. The backend refuses
 * overwrite then (eviction only removes the applying job's own tasks), so
 * Overwrite is not offered; Replace may be (see replaceJobIds).
 */
export function hasCrossJobCollision(collisions: CollisionInfo[], jobId: string): boolean {
	return crossJob(collisions, jobId).length > 0;
}

function crossJob(collisions: CollisionInfo[], jobId: string): CollisionInfo[] {
	return collisions.filter((c) => c.existing_job_id != null && c.existing_job_id !== jobId);
}

/** What the dialog and parked note say of one other job holding paths the apply writes. */
export interface HoldingJobCopy {
	jobId: string;
	/** The job's title, linked to its page. */
	title: string;
	href: string;
	/** The sentence after the title: when it ripped, and what that means for the apply. */
	rest: string;
	replaceable: boolean;
}

/** When the job's rip finished; nothing for a job that did not rip. */
function rippedPhrase(job: CollisionJob): string {
	const when = job.ripped_at ? formatShortDateTime(job.ripped_at) : '';
	return when ? ` (ripped ${when})` : '';
}

/** Why a holding job's output can't be replaced: not this disc, a later rip of it, still transcoding, or it did
 * not finish (its rip or one of its transcodes at these paths failed). */
function holderNotReplaceableReason(job: CollisionJob): string {
	if (!job.same_disc) return "it doesn't match this disc";
	if (!job.earlier_rip_of_this_disc) return 'it is a later rip of this disc';
	if (job.transcoding) return 'it is still transcoding';
	return 'it did not finish';
}

function holdingJobCopy(job: CollisionJob): HoldingJobCopy {
	const base = {
		jobId: job.id,
		title: holderTitle(job),
		href: `/jobs/${job.id}`,
		replaceable: job.replaceable === true
	};
	if (base.replaceable) return { ...base, rest: `${rippedPhrase(job)} already made these files.` };
	const reason = holderNotReplaceableReason(job);
	return {
		...base,
		rest: `${rippedPhrase(job)} holds these paths: ${reason}. Change this session's template, or remove that job, then apply the session again.`
	};
}

/**
 * One entry per other job holding a path, in the order first met; [] when no
 * other job holds one. Null when a path another job holds was recorded
 * without that job (a collision stored before jobs were named): the generic
 * copy stands then.
 */
export function holdingJobs(collisions: CollisionInfo[], jobId: string): HoldingJobCopy[] | null {
	const held = crossJob(collisions, jobId);
	if (held.some((c) => !c.existing_job)) return null;
	const byId = new Map<string, HoldingJobCopy>();
	for (const c of held) {
		const job = c.existing_job as CollisionJob;
		if (!byId.has(job.id)) byId.set(job.id, holdingJobCopy(job));
	}
	return [...byId.values()];
}

/**
 * The jobs Replace names (`replace_job_ids`) when every path another job
 * holds is an earlier rip of this disc that finished, and no two tracks of
 * the apply share a path; null when Replace is not offered.
 */
export function replaceJobIds(collisions: CollisionInfo[], jobId: string): string[] | null {
	const held = crossJob(collisions, jobId);
	if (held.length === 0 || hasSharedPath(collisions)) return null;
	if (!held.every((c) => c.existing_job?.replaceable === true)) return null;
	return [...new Set(held.map((c) => c.existing_job?.id as string))];
}

/** Two or more tracks of the apply resolve to the path, whatever else holds it (a file on disk, a live task):
 * Overwrite cannot separate them. A collision stored before the tracks were recorded counts by its reason. */
export function isSharedPath(c: CollisionInfo): boolean {
	return (c.track_ids?.length ?? 0) > 1 || c.reason === 'duplicate_in_request';
}

/** True when two tracks of the apply resolve to one path: Overwrite cannot help. */
export function hasSharedPath(collisions: CollisionInfo[]): boolean {
	return collisions.some(isSharedPath);
}

/** The collisions where two or more tracks of the apply share a path, and the rest. */
export function splitDuplicates(collisions: CollisionInfo[]): { duplicates: CollisionInfo[]; others: CollisionInfo[] } {
	return { duplicates: collisions.filter(isSharedPath), others: collisions.filter((c) => !isSharedPath(c)) };
}

/** What the dialog says of one path two or more tracks of the apply share, and what it offers. */
export interface DuplicateCopy {
	/** "N tracks would be written to one file, ..." */
	headline: string;
	/** Why the tracks share it, from the cause; null when the server sent none. */
	why: string | null;
	/** The file name the first track gets once the overrides are cleared; null when clearing would free nothing. */
	clearedName: string | null;
	/** How to give the tracks their own names from the template. */
	advice: string | null;
	overwriteNote: string;
	/** Reverting the overrides frees the path (the server sent the cleared name): only the operator's own overrides
	 * can be reverted, and only when the template then tells the tracks apart. */
	canClearOverrides: boolean;
	/** The episode screen changes what made the names equal (an override or the placement). */
	canOpenEpisodes: boolean;
}

/** ", set by you" or ", matched by TMDb" for a known source, ", from <its label>" for any other, '' for none. */
function sourcePhrase(source: string | null | undefined): string {
	if (!source) return '';
	return `, ${sourceWording(source) ?? `from ${sourceLabel(source)}`}`;
}

function whyOf(cause: CollisionCause): string {
	if (cause.field === 'custom_filename') {
		return `Each has the filename override "${cause.value ?? ''}"${sourcePhrase(cause.source)}. An override replaces the whole name the template builds.`;
	}
	if (cause.field === 'placement') {
		return `Each is placed on ${cause.value ?? 'the same episode'}${sourcePhrase(cause.source)}, so the template gives them one name.`;
	}
	if (cause.field === 'override_and_template') {
		return `A filename override names some of them "${cause.value ?? ''}"${sourcePhrase(cause.source)}, and the template gives the rest that name.`;
	}
	if (cause.template_has_track_token) {
		return `The session template names these tracks "${cause.value ?? ''}".`;
	}
	return `The session template names every track "${cause.value ?? ''}": it has no per-track token.`;
}

function fileName(path: string): string {
	return path.slice(path.lastIndexOf('/') + 1);
}

/** The copy for one path two or more tracks share (`isSharedPath`); `parked` when the apply landed and waits for
 * the rip. */
export function duplicateCopy(c: CollisionInfo, parked: boolean): DuplicateCopy {
	const n = c.track_ids?.length ?? 0;
	const tracks = n > 1 ? `${n} tracks` : 'Two or more tracks';
	const cause = c.cause ?? null;
	const field = cause?.field ?? null;
	return {
		headline: parked
			? `When the rip finishes, ${tracks.toLowerCase()} would be written to one file.`
			: `${tracks} would be written to one file, so nothing was queued.`,
		why: cause ? whyOf(cause) : null,
		clearedName: cause?.cleared_example ? fileName(cause.cleared_example) : null,
		advice:
			field === 'template' && !cause?.template_has_track_token
				? 'Pick a session whose template includes {track}, or rip with a single-track preset.'
				: null,
		overwriteNote: `Overwrite is not offered: it can't separate ${n > 1 ? `${n} files` : 'these files'}.`,
		canClearOverrides: field === 'custom_filename' && cause?.source === 'manual' && !!cause?.cleared_example,
		canOpenEpisodes: field === 'custom_filename' || field === 'placement' || field === 'override_and_template'
	};
}

/** "Track N" for each id, as the tracks table numbers them; an id the list does not hold shows as itself. */
export function trackNames(ids: string[], tracks: Pick<TrackView, 'id' | 'index'>[]): string[] {
	const byId = new Map(tracks.map((t) => [t.id, t]));
	return ids.map((id) => {
		const track = byId.get(id);
		return track ? `Track ${track.index}` : id;
	});
}

/** The tracks whose filename overrides Clear overrides and apply reverts: every track of a clearable duplicate. */
export function clearableTrackIds(collisions: CollisionInfo[]): string[] {
	const ids = collisions
		.filter((c) => isSharedPath(c) && duplicateCopy(c, false).canClearOverrides)
		.flatMap((c) => c.track_ids ?? []);
	return [...new Set(ids)];
}

/** Whether any duplicate is one the episode screen can fix. */
export function offersEpisodeScreen(collisions: CollisionInfo[]): boolean {
	return collisions.some((c) => isSharedPath(c) && duplicateCopy(c, false).canOpenEpisodes);
}
