// Naming a version of the film: which tracks take an edition name, and the edit body the name saves as.
import type { JobView, TitleClass, TrackEditRequest, TrackView } from '$lib/types/api.gen';
import { effectiveJobStatus } from '$lib/jobs/status';
import { isManual } from './provenance';

/** What an edition name does; the backend keeps it in every file name of the version set. */
export const EDITION_HELP = 'Names this version in the rows and in output file names.';

const VERSION_CLASSES = new Set<TitleClass | null | undefined>(['edition', 'angle', 'subset', 'variant', 'view']);

/** The operator typed (or cleared) this track's edition, rather than it coming from the disc. */
export function editionEdited(track: Pick<TrackView, 'identity_provenance'> | undefined): boolean {
	return isManual(track?.identity_provenance, 'edition');
}

/**
 * A title that is one version of a film the disc holds more than once: an alternate, an edition, or the
 * pick the alternates point at. A title that already carries a name, or whose name the operator cleared,
 * stays nameable.
 */
export function canNameVersion(track: TrackView, tracks: readonly TrackView[]): boolean {
	if (track.edition || editionEdited(track) || VERSION_CLASSES.has(track.title_class)) return true;
	return tracks.some((t) => t.title_class_ref === track.source_ref && VERSION_CLASSES.has(t.title_class));
}

/** The edit a typed name saves as: the trimmed name, or a revert when it is blank. */
export function editionEdit(raw: string): Omit<TrackEditRequest, 'track_id'> {
	const name = raw.trim();
	return name ? { edition: name } : { revert_fields: ['edition'] };
}

/** The edit that blanks a track's edition: the operator's empty name, which wins over the disc's. */
export function editionClear(): Omit<TrackEditRequest, 'track_id'> {
	return { edition: '' };
}

// Once the transcode has started, the name is in the output path already: the edition no longer changes.
const TRANSCODE_STARTED = new Set(['transcoding', 'complete', 'transcode_failed', 'transcode_cancelled']);

/** The job's transcode has started (or ended), so an edition can no longer be edited. */
export function editionLocked(job: Pick<JobView, 'status' | 'transcode_progress'>): boolean {
	return TRANSCODE_STARTED.has(effectiveJobStatus(job));
}
