// Reads the known scalar keys out of a job's freeform metadata_json.
import type { JobView } from '$lib/types/api.gen';

export interface JobMetadata {
	/** The job's external ids, by id key (`identity.external_ids`); absent when it has none. */
	external_ids?: Record<string, string>;
	/** The IMDb id: the cross-reference id every movie and TV provider knows. */
	imdb_id?: string;
	video_type?: string;
	season?: string;
	artist?: string;
	album?: string;
	pending_session_id?: string;
	titleCount?: number;
	/** The operator set the versions choice on the card, so it no longer follows the job's session. */
	versions_overridden?: boolean;
	/** The operator set how this disc rips, so it no longer follows the settings. */
	rip_method_overridden?: boolean;
}

function asScalarString(v: unknown): string | undefined {
	if (typeof v === 'string') return v;
	if (typeof v === 'number' && Number.isFinite(v)) return String(v);
	return undefined;
}

const MEDIA_TYPE_TO_VIDEO_TYPE: Record<string, string> = {
	tv: 'series'
};

function asRecord(v: unknown): Record<string, unknown> {
	return v && typeof v === 'object' && !Array.isArray(v) ? (v as Record<string, unknown>) : {};
}

// The id every movie and TV provider can look a work up by (the backend's cross-reference id).
export const CROSS_REFERENCE_ID = 'imdb';

function readExternalIds(ext: Record<string, unknown>): Pick<JobMetadata, 'external_ids' | 'imdb_id'> {
	const ids: Record<string, string> = {};
	for (const [key, raw] of Object.entries(ext)) {
		const value = asScalarString(raw);
		if (value) ids[key] = value;
	}
	if (Object.keys(ids).length === 0) return {};
	const imdb = ids[CROSS_REFERENCE_ID];
	return imdb === undefined ? { external_ids: ids } : { external_ids: ids, imdb_id: imdb };
}

function readVideoType(job: Pick<JobView, 'media_type'> | null | undefined): string | undefined {
	// job.media_type is the authoritative column (set at identify, correctable at resolve).
	if (!job?.media_type) return undefined;
	return MEDIA_TYPE_TO_VIDEO_TYPE[job.media_type] ?? job.media_type;
}

function readMusic(music: Record<string, unknown>): Pick<JobMetadata, 'artist' | 'album'> {
	const out: Pick<JobMetadata, 'artist' | 'album'> = {};
	const artist = asScalarString(music.artist);
	if (artist !== undefined) out.artist = artist;
	const album = asScalarString(music.album);
	if (album !== undefined) out.album = album;
	return out;
}

function countScanTitles(md: Record<string, unknown>): number | undefined {
	const scan = md.scan_result;
	if (!scan || typeof scan !== 'object') return undefined;
	const titles = (scan as Record<string, unknown>).titles;
	return Array.isArray(titles) ? titles.length : undefined;
}

/**
 * Read the known scalar keys out of a job's freeform `metadata_json`.
 * Every read is guarded so a missing or malformed blob yields `undefined`
 * for that key (never throws). Structured values (scan_result, tracks, raw)
 * are intentionally NOT surfaced here — they belong to the raw viewer.
 */
export function readJobMetadata(
	metadata_json: Record<string, unknown> | null | undefined,
	job?: Pick<JobView, 'season' | 'pending_session_id' | 'media_type'> | null
): JobMetadata {
	const md = (metadata_json ?? {}) as Record<string, unknown>;
	const out: JobMetadata = {};

	// season and pending_session_id are job COLUMNS.
	if (job?.season != null) out.season = String(job.season).padStart(2, '0');
	if (job?.pending_session_id) out.pending_session_id = job.pending_session_id;

	// External ids live under identity.external_ids, music naming under music.
	const identity = asRecord(md.identity);
	const ext = asRecord(identity.external_ids);
	const music = asRecord(md.music);

	Object.assign(out, readExternalIds(ext));
	const videoType = readVideoType(job);
	if (videoType !== undefined) out.video_type = videoType;
	Object.assign(out, readMusic(music));
	const titleCount = countScanTitles(md);
	if (titleCount !== undefined) out.titleCount = titleCount;
	const flags = asRecord(md.flags);
	if (flags.versions_overridden === true) out.versions_overridden = true;
	if (flags.rip_method_overridden === true) out.rip_method_overridden = true;

	return out;
}
