// Episode matching: the identity view, re-identify,
// match preview / apply, unpin, and a season's episode list for the picker.
import type {
	EpisodeListView,
	IdentityView,
	MatchPreview,
	MatchRequest,
	ReidentifyRequest,
	SeasonListView
} from '$lib/types/api.gen';
import { del, get, post } from './client';

export function fetchIdentity(jobId: string): Promise<IdentityView> {
	return get<IdentityView>(`/api/jobs/${jobId}/identity`);
}

/** Identify the job again from its stored scan; `discardManual` drops the operator's own edits too.
 * 409 while the job rips, 422 when it has no stored scan. */
export function reidentifyJob(jobId: string, discardManual: boolean): Promise<IdentityView> {
	return post<IdentityView>(`/api/jobs/${jobId}/identity/reidentify`, {
		discard_manual: discardManual
	} satisfies ReidentifyRequest);
}

export function matchIdentity(jobId: string, req: MatchRequest): Promise<MatchPreview> {
	return post<MatchPreview>(`/api/jobs/${jobId}/identity/match`, req);
}

export function unpinIdentity(jobId: string): Promise<IdentityView> {
	return del<IdentityView>(`/api/jobs/${jobId}/identity/pin`);
}

/** Clear episodes: forget the episode match so the placements come off the tracks. */
export function clearEpisodeMatch(jobId: string): Promise<IdentityView> {
	return del<IdentityView>(`/api/jobs/${jobId}/identity/match`);
}
/** A season's episodes from episode source `source` (a provider id from the provider list). */
export function fetchEpisodes(jobId: string, source: string, season: number): Promise<EpisodeListView> {
	return get<EpisodeListView>(`/api/jobs/${jobId}/identity/episodes?source=${source}&season=${season}`);
}

export function fetchSeasons(jobId: string, source: string): Promise<SeasonListView> {
	return get<SeasonListView>(`/api/jobs/${jobId}/identity/seasons?source=${source}`);
}
