// What the job page and review card say about the sessions parked on a job.
import type { CollisionInfo, JobView, ParkedApplicationView, ParkedReason } from '$lib/types/api.gen';
import { isPostRipStatus } from '$lib/jobs/status-groups';
import {
	hasCrossJobCollision,
	hasSharedPath,
	holdingJobs,
	replaceJobIds,
	type HoldingJobCopy
} from '$lib/sessions/apply-collisions';

function shortSessionId(id: string): string {
	return id.length > 15 ? `${id.slice(0, 15)}...` : id;
}

/** A session's name, else its id shortened. */
export function sessionDisplayName(id: string, names: Map<string, string>): string {
	return names.get(id) ?? shortSessionId(id);
}

function parkedSuffix(status: JobView['status']): string {
	if (status === 'failed') return 'not applied, the rip failed';
	if (status === 'abandoned') return 'not applied, the job was abandoned';
	return isPostRipStatus(status) ? 'waiting' : 'applies when the rip finishes';
}

/**
 * "Name[, Name], applies when the rip finishes" pre-rip, "..., waiting" post-rip,
 * "..., not applied, ..." once the rip failed or the job was abandoned; null if none parked.
 * Why a post-rip session waits is told by its note (parkedNotes).
 */
export function parkedSessionLine(
	job: Pick<JobView, 'parked_applications' | 'status'>,
	names: Map<string, string>
): string | null {
	const parked = job.parked_applications ?? [];
	if (parked.length === 0) return null;
	const label = parked.map((p) => sessionDisplayName(p.session_id, names)).join(', ');
	return `${label}, ${parkedSuffix(job.status)}`;
}

/** One parked session's note: why it is held and what releases it. */
export interface ParkedNote {
	/** The parked session application. */
	applicationId: string;
	sessionId: string;
	reason: ParkedReason;
	title: string;
	body: string;
	/** Where the operator releases it (Settings), when that is somewhere else. */
	link: { href: string; label: string } | null;
	/** The paths its outputs collide with (collisions only). */
	collisions: CollisionInfo[];
	/** Whether re-applying with overwrite can get past the collisions. */
	canOverwrite: boolean;
	/** The other jobs holding its paths, each said in its own line (collisions only). */
	holders: HoldingJobCopy[];
	/** The jobs Replace names when every other job holding a path is a replaceable earlier rip, else null. */
	replaceJobIds: string[] | null;
}

const TRANSCODING_SETTINGS = '/settings#transcoding';

function collisionsBody(collisions: CollisionInfo[], jobId: string, holders: HoldingJobCopy[] | null): string {
	if (hasSharedPath(collisions)) {
		return 'Give the tracks their own names, then apply the session again.';
	}
	if (holders && holders.length > 0) {
		// Each holding job's line says what it made and what can be done.
		return '';
	}
	if (hasCrossJobCollision(collisions, jobId)) {
		return "Another job holds this output. Remove that job's output, then apply the session again.";
	}
	return 'Overwrite the existing output, or remove it and apply the session again.';
}

function collisionsTitle(collisions: CollisionInfo[], name: string, replace: string[] | null): string {
	if (hasSharedPath(collisions)) return `${name} is held: its tracks would be written to one file`;
	if (replace) return `${name} is held: an earlier rip of this disc made these files`;
	return `${name} is held: its output already exists`;
}

function parkedNote(
	parked: ParkedApplicationView,
	reason: ParkedReason,
	name: string,
	jobId: string,
	collisions: CollisionInfo[]
): ParkedNote {
	const base = {
		applicationId: parked.id,
		sessionId: parked.session_id,
		reason,
		collisions: [],
		canOverwrite: false,
		holders: [],
		replaceJobIds: null
	};
	if (reason === 'transcode_disabled') {
		return {
			...base,
			title: `${name} is held: transcoding is off`,
			body: 'It queues when transcoding is switched on in',
			link: { href: TRANSCODING_SETTINGS, label: 'Settings > Transcoding' }
		};
	}
	if (reason === 'encoder_unavailable') {
		return {
			...base,
			title: `${name} is held: no GPU can run ${parked.encoder ?? 'its encoder'}`,
			body: 'It queues when a GPU that offers this encoder is enabled or probed in',
			link: { href: TRANSCODING_SETTINGS, label: 'Transcode GPUs' }
		};
	}
	const holders = holdingJobs(collisions, jobId);
	const replace = replaceJobIds(collisions, jobId);
	return {
		...base,
		title: collisionsTitle(collisions, name, replace),
		body: collisionsBody(collisions, jobId, holders),
		link: null,
		collisions,
		canOverwrite: !hasSharedPath(collisions) && !hasCrossJobCollision(collisions, jobId),
		holders: holders ?? [],
		replaceJobIds: replace
	};
}

/** The collisions a refused re-apply of a parked session came back with; none when it failed another way. */
export interface RefusedApply {
	applicationId: string;
	collisions: CollisionInfo[];
}

/** The collisions a parked session's note is written from: the ones its refused re-apply came back with, which
 * are newer, else the ones recorded when it parked. */
function collisionsNow(parked: ParkedApplicationView, refused: RefusedApply | null): CollisionInfo[] {
	if (refused?.applicationId === parked.id && refused.collisions.length > 0) return refused.collisions;
	return parked.collisions ?? [];
}

/** A note for each parked session held for a reason the operator can act on, oldest first. A note whose re-apply
 * was `refused` is written from the collisions that came back, its holders and actions included. */
export function parkedNotes(
	job: Pick<JobView, 'id' | 'parked_applications'>,
	names: Map<string, string>,
	refused: RefusedApply | null = null
): ParkedNote[] {
	return (job.parked_applications ?? []).flatMap((parked) => {
		if (!parked.reason) return [];
		const name = sessionDisplayName(parked.session_id, names);
		return [parkedNote(parked, parked.reason, name, job.id, collisionsNow(parked, refused))];
	});
}

/** Whether any parked session has a note (a reason the operator can act on). */
export function hasParkedNotes(job: Pick<JobView, 'parked_applications'>): boolean {
	return (job.parked_applications ?? []).some((parked) => parked.reason != null);
}
