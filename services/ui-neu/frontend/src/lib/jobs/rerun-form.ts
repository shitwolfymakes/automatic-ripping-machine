// The match options of the source being previewed: its fields, and the match request they send.
import type { JobView, MatchRequest } from '$lib/types/api.gen';

/** The match options. An empty season or disc is null (unknown); a season of
 * 'scan' asks the source to try every season. */
export interface RerunForm {
	/** The provider id of the source being previewed. */
	source: string;
	season: number | 'scan' | null;
	disc: number | null;
	/** Empty means the backend's default. */
	tolerance: number | null;
}

/** The match request the form sends: its source, and each field the
 * operator set. A season of 'scan' asks the source to try every season. */
export function rerunRequest(form: RerunForm, apply: boolean): MatchRequest {
	const req: MatchRequest = { source: form.source, apply };
	if (form.season === 'scan') req.scan_seasons = true;
	else if (form.season != null) req.season = form.season;
	if (form.disc != null) req.disc_number = form.disc;
	if (form.tolerance != null) req.tolerance = form.tolerance;
	return req;
}

/** The options a source picked in the switcher previews with: the season
 * the applied source guessed, else the job's; and the job's disc. */
export function previewForm(
	source: string,
	guessedSeason: number | null,
	job: Pick<JobView, 'season' | 'disc_number'>
): RerunForm {
	return {
		source,
		season: guessedSeason ?? job.season ?? null,
		disc: job.disc_number ?? null,
		tolerance: null
	};
}

/** The form Fill the rest previews: the picker's source, the fill season
 * and the job's disc. */
export function fillRestForm(
	source: string,
	job: Pick<JobView, 'season' | 'disc_number'>,
	rows: { handSet: boolean; season: number | null }[]
): RerunForm {
	return { source, season: fillSeason(job, rows), disc: job.disc_number ?? null, tolerance: null };
}

/** The season to fill in: the job's, else the one season every hand-set row
 * was saved in; null (no season sent) when they disagree or none is known. */
function fillSeason(job: Pick<JobView, 'season'>, rows: { handSet: boolean; season: number | null }[]): number | null {
	if (job.season != null) return job.season;
	const held = new Set(rows.filter((r) => r.handSet).map((r) => r.season));
	const [only] = held;
	return held.size === 1 && only != null ? only : null;
}
