// What the job page and review card say about the sessions parked on a job.
import type { CollisionInfo, JobView, ParkedApplicationView, ParkedReason } from '$lib/types/api.gen';
import { isPostRipStatus } from '$lib/jobs/status-groups';
import { explainNamingProblem } from '$lib/jobs/naming-problem';
import { humanizeMediaType } from '$lib/sessions/preset-labels';
import { plural } from '$lib/utils/plural';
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

/** The parked sessions' names, "Name[, Name]"; null if none parked. The job page's Session row and fact show
 *  only this: the status badge already says where the job stands, and Change opens the chooser. */
export function parkedSessionNames(
	job: Pick<JobView, 'parked_applications'>,
	names: Map<string, string>
): string | null {
	const parked = job.parked_applications ?? [];
	if (parked.length === 0) return null;
	return parked.map((p) => sessionDisplayName(p.session_id, names)).join(', ');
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
	const label = parkedSessionNames(job, names);
	return label == null ? null : `${label}, ${parkedSuffix(job.status)}`;
}

/** One parked session's note: why it is held and what releases it. Every note can be withdrawn. */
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

const CHOOSE_ANOTHER = 'Include a track, or choose another session.';

/** "a TV session", "an ISO session". */
function aSession(mediaType: string): string {
	const label = humanizeMediaType(mediaType);
	return `${/^[AEIOU]/i.test(label) ? 'an' : 'a'} ${label} session`;
}

function noOutputsBody(parked: ParkedApplicationView): string {
	const lines: string[] = [];
	const excluded = parked.excluded_count ?? 0;
	const unrouted = parked.unrouted_count ?? 0;
	if (excluded) lines.push(`${excluded} ${plural(excluded, 'track')} ${plural(excluded, 'is', 'are')} excluded.`);
	if (unrouted) {
		const session = parked.session_media_type ? aSession(parked.session_media_type) : 'this session';
		lines.push(`${unrouted} ${plural(unrouted, 'track')} ${plural(unrouted, "doesn't", "don't")} fit ${session}.`);
	}
	return [...lines, CHOOSE_ANOTHER].join(' ');
}

function mediaMismatchTitle(parked: ParkedApplicationView, name: string): string {
	if (!parked.session_media_type || !parked.job_media_type)
		return `${name} is held: its media type doesn't fit this job`;
	return `${name} is held: it is ${aSession(parked.session_media_type)} and this job is ${humanizeMediaType(parked.job_media_type)}`;
}

const DELETED: Record<NonNullable<ParkedApplicationView['missing']>, string> = {
	session: 'its session',
	rip_preset: 'its rip preset',
	transcode_preset: 'its transcode preset'
};

type NoteCopy = Pick<ParkedNote, 'title' | 'body' | 'link'>;

// The copy for a note its facts explain alone; null for collisions, which list paths and offer actions.
function plainCopy(parked: ParkedApplicationView, reason: ParkedReason, name: string): NoteCopy | null {
	switch (reason) {
		case 'transcode_disabled':
			return {
				title: `${name} is held: transcoding is off`,
				body: 'It queues when transcoding is switched on in',
				link: { href: TRANSCODING_SETTINGS, label: 'Settings > Transcoding' }
			};
		case 'encoder_unavailable':
			return {
				title: `${name} is held: no GPU can run ${parked.encoder ?? 'its encoder'}`,
				body: 'It queues when a GPU that offers this encoder is enabled or probed in',
				link: { href: TRANSCODING_SETTINGS, label: 'Transcode GPUs' }
			};
		case 'schema_pending':
			return {
				title: `${name} is held: waiting for the transcoder's HandBrake options`,
				body: 'It queues on its own once a transcoder reports them.',
				link: null
			};
		case 'ten_bit_unavailable':
			return {
				title: `${name} is held: no GPU has verified 10-bit ${parked.encoder ?? 'for its encoder'}`,
				body: 'Its profile requires 10-bit. It queues when a GPU with 10-bit is enabled or probed in',
				link: { href: TRANSCODING_SETTINGS, label: 'Transcode GPUs' }
			};
		case 'no_outputs':
			return { title: `${name} is held: no track gives it an output`, body: noOutputsBody(parked), link: null };
		case 'template':
			return {
				title: `${name} is held: its output path can't be filled`,
				body: parked.template_error ? explainNamingProblem(parked.template_error) : '',
				link: null
			};
		case 'media_mismatch':
			return {
				title: mediaMismatchTitle(parked, name),
				body: "Change the job's type, or choose another session.",
				link: null
			};
		case 'session_missing': {
			const what = parked.missing ? DELETED[parked.missing] : 'its session or one of its presets';
			return { title: `${name} is held: ${what} was deleted`, body: 'Withdraw it.', link: null };
		}
		case 'no_backup_track':
			return {
				title: `${name} is held: it files a disc backup, and this job was ripped as titles`,
				body: 'Choose a session for titles, or rip the disc again as a backup.',
				link: null
			};
		case 'collisions':
			return null;
		default:
			// A reason this UI does not know (a newer backend): the note still names the session and offers Withdraw.
			return { title: `${name} is held`, body: 'Apply the session again, or withdraw it.', link: null };
	}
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
	const plain = plainCopy(parked, reason, name);
	if (plain) return { ...base, ...plain };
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

/** The sessions parked on a job that can still apply; none on a failed or abandoned job, whose sessions are not applied. */
function standingParked(job: Pick<JobView, 'parked_applications' | 'status'>): ParkedApplicationView[] {
	if (job.status === 'failed' || job.status === 'abandoned') return [];
	return job.parked_applications ?? [];
}

/**
 * A note for each held parked session, oldest first, so each can be withdrawn: why it is held.
 * A session parked with nothing wrong (no reason: it applies when the rip finishes) gets no
 * note; the session line already says it is waiting, and `plainParked` lists it for its Withdraw.
 * A note whose re-apply was `refused` is written from the collisions that came back, its holders
 * and actions included.
 */
export function parkedNotes(
	job: Pick<JobView, 'id' | 'parked_applications' | 'status'>,
	names: Map<string, string>,
	refused: RefusedApply | null = null
): ParkedNote[] {
	return standingParked(job).flatMap((parked) =>
		parked.reason
			? [
					parkedNote(
						parked,
						parked.reason,
						sessionDisplayName(parked.session_id, names),
						job.id,
						collisionsNow(parked, refused)
					)
				]
			: []
	);
}

/** A session parked with nothing wrong: it has no note, and can still be withdrawn. */
export interface PlainParked {
	applicationId: string;
	name: string;
}

/** The sessions parked with nothing wrong, oldest first. */
export function plainParked(
	job: Pick<JobView, 'parked_applications' | 'status'>,
	names: Map<string, string>
): PlainParked[] {
	return standingParked(job)
		.filter((parked) => !parked.reason)
		.map((parked) => ({ applicationId: parked.id, name: sessionDisplayName(parked.session_id, names) }));
}

/** Whether any parked session has a note (a reason the operator can act on). */
export function hasParkedNotes(job: Pick<JobView, 'parked_applications'>): boolean {
	return (job.parked_applications ?? []).some((parked) => parked.reason != null);
}
