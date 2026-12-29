import type { JobView, RipInvocation, RipMethod } from '$lib/types/api.gen';
import { providerIdLink } from '$lib/settings/provider-labels';
import { metadataProviders } from '$lib/stores/metadata-providers.svelte';
import { statusLabel } from '$lib/jobs/status-format';
import { readJobMetadata, type JobMetadata } from '$lib/jobs/metadata';
import { discTypeLabel } from '$lib/jobs/type';
import { isAwaitingIdentity, isInProgress, isLive } from '$lib/jobs/status-groups';
import { parkedSessionLine } from '$lib/sessions/parked-session';
import { driveLabel } from '$lib/drives/name';
import type { DriveSummary } from '$lib/api/dashboard';

export type EditableJobField = 'year' | 'season' | 'disc_number' | 'disc_total';

export interface MetadataField {
	label: string;
	value: string;
	mono?: boolean;
	link?: string;
	isSelect?: boolean;
	empty?: boolean;
	/** The job field an admin edits in place in this cell. */
	edit?: EditableJobField;
	/** The CD music field an admin edits in place in this cell, as text. */
	textEdit?: 'artist' | 'album';
	/** The raw value the editor starts from ('' when unset); `value` stays the display form. */
	raw?: string;
}

const VIDEO_TYPE_LABELS: Record<string, string> = {
	movie: 'Movie',
	series: 'Series',
	music: 'Music',
	data: 'Data'
};

export function videoTypeLabel(vt: string | null | undefined): string {
	if (!vt) return 'Unknown';
	return VIDEO_TYPE_LABELS[vt.toLowerCase()] ?? vt;
}

const FIELD_GRID_WIDTH = 4;

/** An in-place-editable number cell: shows the number or '-', edits from the number or ''. */
function editableNumberField(label: string, edit: EditableJobField, value: number | null | undefined): MetadataField {
	return {
		label,
		value: value != null ? String(value) : '-',
		edit,
		raw: value != null ? String(value) : ''
	};
}

/** How the rip read the disc: "Full disc" or "Per title", and "(Auto)" when the job's method chose it. */
function ripMethodFact(invocation: RipInvocation, method: RipMethod | null | undefined): string {
	const read = invocation === 'per_title' ? 'Per title' : 'Full disc';
	return method === 'auto' ? `${read} (Auto)` : read;
}

function baseFields(job: JobView, drives?: Record<string, DriveSummary> | null): MetadataField[] {
	const fields: MetadataField[] = [
		{ label: 'Disc Type', value: discTypeLabel(job.disc_type) },
		{ label: 'Status', value: statusLabel(job.status) },
		editableNumberField('Year', 'year', job.year),
		{ label: 'Drive', value: driveLabel(job.drive_id, drives), mono: true }
	];
	if (job.rip_invocation) {
		fields.push({ label: 'Rip method', value: ripMethodFact(job.rip_invocation, job.rip_method) });
	}
	if (job.resumed_from_crash) {
		fields.push({ label: 'Recovery', value: 'Resumed from crash' });
	}
	if (job.rip_progress) {
		const { tracks_done, tracks_total } = job.rip_progress;
		fields.push({ label: 'Tracks', value: `${tracks_done} / ${tracks_total}` });
	}
	return fields;
}

function stateLabel(job: JobView, parked: string | null): string {
	if (isInProgress(job)) return 'In progress';
	if (!isLive(job)) return 'Finished';
	if (isAwaitingIdentity(job.status)) return 'Waiting for identity';
	return parked ? 'Waiting' : 'Waiting for session';
}

function stateFields(job: JobView, sessionNames?: Map<string, string>): MetadataField[] {
	// A ripped job that is waiting for the operator is live (it can still change)
	// but nothing is running, so it is neither "In progress" nor "Finished". A
	// job with a parked session is not waiting for one: the Session row below
	// names the session that is waiting.
	const parked = parkedSessionLine(job, sessionNames ?? new Map());
	const fields: MetadataField[] = [{ label: 'State', value: stateLabel(job, parked) }];
	if (parked) fields.push({ label: 'Session', value: parked });
	return fields;
}

function discPositionFields(job: JobView, tv: boolean): MetadataField[] {
	// A TV job always offers its disc position and season, set in place; any
	// other job shows them once something set them.
	const fields: MetadataField[] = [];
	if (tv || job.disc_number != null) {
		fields.push(editableNumberField('Disc #', 'disc_number', job.disc_number));
	}
	if (tv || job.disc_total != null) {
		fields.push(editableNumberField('Disc total', 'disc_total', job.disc_total));
	}
	return fields;
}

function posterFields(job: JobView): MetadataField[] {
	if (job.poster_url_manual) return [{ label: 'Poster', value: 'Manual' }];
	if (job.poster_url) return [{ label: 'Poster', value: 'Auto' }];
	return [];
}

/** One cell per provider id the job has, in the provider list's order, labelled and linked as the list says. A CD
 * shows only the ids of music providers; a disc only those of the others. */
function externalIdFields(md: JobMetadata, discType: JobView['disc_type']): MetadataField[] {
	const ids = md.external_ids ?? {};
	const music = discType === 'cd';
	return metadataProviders.list
		.filter((p) => p.id_key && ids[p.id_key] && p.kinds.includes('music') === music)
		.map((p) => {
			const id = ids[p.id_key as string];
			return { label: p.id_label ?? p.label, value: id, link: providerIdLink(p, id, ids) };
		});
}

function metadataJsonFields(job: JobView, tv: boolean): MetadataField[] {
	const md = readJobMetadata(job.metadata_json, job);
	const fields: MetadataField[] = [];
	if (md.video_type) {
		fields.push({ label: 'Type', value: videoTypeLabel(md.video_type) });
	}
	fields.push(...externalIdFields(md, job.disc_type));
	if (tv || md.season) {
		fields.push({
			label: 'Season',
			value: md.season || '-',
			edit: 'season',
			raw: job.season != null ? String(job.season) : ''
		});
	}
	if (job.disc_type === 'cd') {
		// A CD always offers its artist and album, set in place.
		fields.push({ label: 'Artist', value: md.artist || '-', textEdit: 'artist', raw: md.artist ?? '' });
		fields.push({ label: 'Album', value: md.album || '-', textEdit: 'album', raw: md.album ?? '' });
	} else {
		if (md.artist) {
			fields.push({ label: 'Artist', value: md.artist });
		}
		if (md.album) {
			fields.push({ label: 'Album', value: md.album });
		}
	}
	// Scanned-title count: only when the base "Tracks" cell (rip_progress) is absent.
	if (!job.rip_progress && md.titleCount != null) {
		fields.push({ label: 'Titles', value: String(md.titleCount) });
	}
	return fields;
}

/** Fill the last grid row with empty cells so the rows are always full. */
function padToRow(fields: MetadataField[], width: number): MetadataField[] {
	const remainder = fields.length % width;
	if (remainder === 0) return fields;
	const padding: MetadataField[] = Array.from({ length: width - remainder }, () => ({
		label: '',
		value: '',
		empty: true
	}));
	return [...fields, ...padding];
}

// JobView exposes only a small set of fields. Richer metadata
// (video_type, label, devpath, crc_id, imdb_id, season,
// tvdb_id, artist/album, output paths, stop_time, job_length, …) is not carried
// by JobView, so those fields are dropped here rather than synthesized.
export function buildMetadataFields(
	job: JobView,
	drives?: Record<string, DriveSummary> | null,
	sessionNames?: Map<string, string>
): MetadataField[] {
	const tv = job.media_type === 'tv';
	const fields = [
		...baseFields(job, drives),
		...stateFields(job, sessionNames),
		...discPositionFields(job, tv),
		...posterFields(job),
		...metadataJsonFields(job, tv)
	];
	return padToRow(fields, FIELD_GRID_WIDTH);
}
