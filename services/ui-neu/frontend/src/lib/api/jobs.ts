import type {
	AcceptIdentityRequest,
	ExternalIds,
	JobView,
	JobDetailView,
	TrackEditRequest,
	JobUpdateRequest,
	BulkDeleteJobsResponse,
	ProviderView,
	MetadataSearchResponse,
	MetadataReleaseDetail,
	JobNamingPreviewResponse,
	NamingPreviewResponse,
	NamingValidateResponse,
	NamingVariablesResponse,
	MediaType,
	MusicMeta,
	ResolveMatch,
	ResolveResponse,
	ApplySessionResponse,
	SessionApplicationView,
	ManualTriggerRequest,
	ManualTriggerResponse,
	RipAgainResponse,
	TrackStageView,
	TrackView,
	WholeDiscRipRequest
} from '$lib/types/api.gen';
import { apiFetch, apiFetchResponse, buildQuery, post } from './client';

// ---------------------------------------------------------------------------
// Job listing / detail
// ---------------------------------------------------------------------------

// GET /api/jobs supports status/drive_id/limit/offset only. Callers pass a thin local param type,
// mapping page→offset where possible and silently dropping the unsupported filters
// (page/per_page/search/sort/video_type/disctype/days).
interface FetchJobsParams {
	status?: string;
	drive_id?: string;
	limit?: number;
	offset?: number;
}

function jobsPath(params?: FetchJobsParams): string {
	const query = new URLSearchParams();
	if (params?.status) query.set('status', params.status);
	if (params?.drive_id) query.set('drive_id', params.drive_id);
	if (params?.limit !== undefined) query.set('limit', String(params.limit));
	if (params?.offset !== undefined) query.set('offset', String(params.offset));
	const qs = query.toString();
	return `/api/jobs${qs ? `?${qs}` : ''}`;
}

export function fetchJobs(params?: FetchJobsParams): Promise<JobView[]> {
	return apiFetch<JobView[]>(jobsPath(params));
}

interface JobsPage {
	jobs: JobView[];
	/** Jobs matching the filters across all pages (the `X-Total-Count` header). */
	total: number;
}

/** One page of jobs plus the filtered total, for paged lists. */
export async function fetchJobsPage(params?: FetchJobsParams): Promise<JobsPage> {
	const { data, headers } = await apiFetchResponse<JobView[]>(jobsPath(params));
	const header = Number(headers.get('X-Total-Count'));
	return { jobs: data, total: Number.isFinite(header) && header > 0 ? header : data.length };
}

// The Backend's per-request cap on `limit`.
const MAX_JOBS_PAGE = 500;

/** Every job matching `params`, paged through MAX_JOBS_PAGE at a time. For
 *  views that sort or filter client-side on fields the API can't order by. */
export async function fetchAllJobs(params?: Omit<FetchJobsParams, 'limit' | 'offset'>): Promise<JobsPage> {
	const jobs: JobView[] = [];
	for (;;) {
		const page = await fetchJobsPage({ ...params, limit: MAX_JOBS_PAGE, offset: jobs.length });
		jobs.push(...page.jobs);
		if (page.jobs.length === 0 || jobs.length >= page.total) break;
	}
	return { jobs, total: jobs.length };
}

export function fetchJob(id: string): Promise<JobDetailView> {
	return apiFetch<JobDetailView>(`/api/jobs/${id}`);
}

// What a confirmation said happens to the raw files, sent along so the action does just that even when the
// setting changed since this page read it. null (setting not known here) leaves it to the setting.
const rawQuery = (deleteRaw: boolean | null) => buildQuery({ delete_raw: deleteRaw });

export function abandonJob(id: string, deleteRaw: boolean | null): Promise<JobView> {
	const body = deleteRaw === null ? {} : { body: JSON.stringify({ delete_raw: deleteRaw }) };
	return apiFetch<JobView>(`/api/jobs/${id}/abandon`, { method: 'POST', ...body });
}

/** Cancel one title's rip while the job rips (D95); the ripper stops or skips it and marks it cancelled. */
/** Cancel one title's rip while the job rips; the ripper stops or skips it and marks it cancelled. */
export function cancelTrackRip(jobId: string, trackId: string): Promise<TrackView> {
	return apiFetch<TrackView>(`/api/jobs/${jobId}/tracks/${trackId}/cancel-rip`, { method: 'POST' });
}

export function cancelJobTranscodes(id: string): Promise<JobView> {
	return apiFetch<JobView>(`/api/jobs/${id}/cancel-transcodes`, { method: 'POST' });
}

// Library files are never removed.
export function deleteJob(id: string, deleteRaw: boolean | null): Promise<void> {
	return apiFetch<void>(`/api/jobs/${id}${rawQuery(deleteRaw)}`, { method: 'DELETE' });
}

export function bulkDeleteJobs(
	params: { job_ids?: string[]; status?: string },
	deleteRaw: boolean | null
): Promise<BulkDeleteJobsResponse> {
	return apiFetch<BulkDeleteJobsResponse>(`/api/jobs${rawQuery(deleteRaw)}`, {
		method: 'DELETE',
		body: JSON.stringify({ job_ids: params.job_ids ?? null, status: params.status ?? null })
	});
}

// ---------------------------------------------------------------------------
// Job / track edits — the bulk PATCH
// ---------------------------------------------------------------------------
//
// v3 collapses every per-job and per-track edit into ONE atomic call:
//   PATCH /api/jobs/{job_id}  body: JobUpdateRequest
//     { poster_url_manual?, tracks?: TrackEditRequest[] }
// A single-track edit is wrapped into the `tracks` array; there are no dedicated /tracks/:id
// endpoints. `track_id` selects the row, every other field is an optional operator edit (omitted=untouched, null=clear).

export function patchJob(jobId: string, body: JobUpdateRequest): Promise<JobView> {
	return apiFetch<JobView>(`/api/jobs/${jobId}`, {
		method: 'PATCH',
		body: JSON.stringify(body)
	});
}

// Clear the operator title override: `title` and `edition` are resolver-owned,
// so revert them (hands them back to the automatic sources) rather than
// pinning a manual null.
// year / imdb_id / poster_url are plain fields and are cleared with null.
export function clearTrackTitle(jobId: string, trackId: string): Promise<JobView> {
	return patchJob(jobId, {
		tracks: [{ track_id: trackId, year: null, imdb_id: null, poster_url: null, revert_fields: ['title', 'edition'] }]
	});
}

// Revert the filename override on each track (hands the name back to the
// template and the automatic sources), in one PATCH.
export function clearFilenameOverrides(jobId: string, trackIds: string[]): Promise<JobView> {
	return patchJob(jobId, {
		tracks: trackIds.map((trackId) => ({ track_id: trackId, revert_fields: ['custom_filename'] }))
	});
}

// Generic per-track field edit → same bulk-PATCH wrap.
export function updateTrack(
	jobId: string,
	trackId: string,
	data: Omit<TrackEditRequest, 'track_id'>
): Promise<JobView> {
	return patchJob(jobId, { tracks: [{ track_id: trackId, ...data }] });
}

// Job-level edit. v3 only accepts poster_url_manual on the JOB (title/year live
// behind identify/resolve). Pass through whatever maps; the rest is dropped.
export function updateJobTitle(jobId: string, data: { poster_url_manual?: string | null }): Promise<JobView> {
	return patchJob(jobId, { poster_url_manual: data.poster_url_manual ?? null });
}

// Header Movie | TV switch: the type alone; ids and title stay.
export function setJobMediaType(jobId: string, mediaType: 'movie' | 'tv'): Promise<JobView> {
	return patchJob(jobId, { media_type: mediaType });
}

// ---------------------------------------------------------------------------
// Identify / resolve + apply-session
// ---------------------------------------------------------------------------

export interface ResolveJobBody {
	title: string;
	year?: number | null;
	season?: number | null;
	disc_number?: number | null;
	disc_total?: number | null;
	media_type?: MediaType | null;
	music?: MusicMeta;
	external_ids?: ExternalIds | null;
	match?: ResolveMatch;
}

// v3 POST /api/jobs/{id}/resolve  body: ResolveRequest { title, year?, season?, disc_number?, disc_total?, media_type?, music? }.
// Stamps the chosen identity onto the job (status → identified). `year` defaults
// to null; `music`/`media_type` are only sent by callers that have something
// typed to say; `external_ids` and `match` carry a picked candidate (the free-form `metadata` bag is gone — unknown keys 422).
export function resolveJob(jobId: string, body: ResolveJobBody): Promise<ResolveResponse> {
	return post<ResolveResponse>(`/api/jobs/${jobId}/resolve`, buildResolvePayload(body));
}

// In wire order; a key the caller left undefined is not sent.
const OPTIONAL_RESOLVE_KEYS = [
	'season',
	'disc_number',
	'disc_total',
	'media_type',
	'music',
	'external_ids',
	'match'
] as const satisfies readonly (keyof ResolveJobBody)[];

// season/disc_number/disc_total are a classification like media_type on the
// Backend, not part of the identity statement: omitted keeps whatever value
// is already stored (a disc-hint source may have filled it before the
// operator ever edits the identity -- Review Focus 5), while an
// explicit `null` is the operator clearing it. `!== undefined` is the only
// way to tell "the caller didn't pass this" from "the caller passed null".
function buildResolvePayload(body: ResolveJobBody): Record<string, unknown> {
	const payload: Record<string, unknown> = {
		title: body.title,
		year: body.year ?? null
	};
	for (const key of OPTIONAL_RESOLVE_KEYS) {
		if (body[key] !== undefined) {
			payload[key] = body[key];
		}
	}
	return payload;
}

// v3 POST /api/jobs/manual  body: ManualTriggerRequest { drive_id, session_id? }.
// Kicks off a manual rip on the given drive, optionally pinning a transcode session.
export function triggerManual(body: ManualTriggerRequest): Promise<ManualTriggerResponse> {
	return post<ManualTriggerResponse>('/api/jobs/manual', body);
}

// v3 POST /api/jobs/{id}/transcode  body: ApplySessionRequest { session_id, overwrite, replace_job_ids }.
// Applies a transcode session to the job; `overwrite` defaults to false. `replace_job_ids` names the
// earlier rips of this disc whose output the apply replaces (needs overwrite); sent only when given.
export function applySession(
	jobId: string,
	body: { session_id: string; overwrite?: boolean; replace_job_ids?: string[] }
): Promise<ApplySessionResponse> {
	return post<ApplySessionResponse>(`/api/jobs/${jobId}/transcode`, {
		session_id: body.session_id,
		overwrite: body.overwrite ?? false,
		...(body.replace_job_ids?.length ? { replace_job_ids: body.replace_job_ids } : {})
	});
}

// v3 POST /api/jobs/{id}/transcode/{application_id}/cancel: withdraw a session parked on the job.
// It ends cancelled; the server refuses (409) one that is no longer parked or already has tasks.
export function withdrawParkedSession(jobId: string, applicationId: string): Promise<SessionApplicationView> {
	return post<SessionApplicationView>(`/api/jobs/${jobId}/transcode/${applicationId}/cancel`);
}

// ---------------------------------------------------------------------------
// Metadata search / lookup
// ---------------------------------------------------------------------------

/** Every metadata provider the backend has, in its order (see stores/metadata-providers). */
export function fetchMetadataProviders(): Promise<ProviderView[]> {
	return apiFetch<ProviderView[]>('/api/metadata/providers');
}

/** A title search; `provider` is a provider id from the provider list (else the Settings default). */
export function searchMetadata(
	query: string,
	type?: 'movie' | 'tv',
	provider?: string,
	page = 1
): Promise<MetadataSearchResponse> {
	const params = new URLSearchParams({ title: query });
	if (type) params.set('type', type);
	if (provider) params.set('provider', provider);
	if (page > 1) params.set('page', String(page));
	return apiFetch<MetadataSearchResponse>(`/api/metadata/search?${params}`);
}

// One title's full record for the match picker's detail pane (cached server side).
export function fetchMatchDetails(provider: string, type: 'movie' | 'tv', id: string): Promise<MetadataSearchResponse> {
	const params = new URLSearchParams({ provider, type, id });
	return apiFetch<MetadataSearchResponse>(`/api/metadata/details?${params}`);
}

// v3 lookup by IMDb id (or crc64). Returns the same candidate envelope.
export function fetchMediaDetail(imdbId: string): Promise<MetadataSearchResponse> {
	const params = new URLSearchParams({ imdb_id: imdbId });
	return apiFetch<MetadataSearchResponse>(`/api/metadata/lookup?${params}`);
}

// v3 music search: query + optional artist + track_count + Type/Format/Country/Status
// filters (Lucene narrowing).
export function searchMusicMetadata(
	query: string,
	opts?: {
		artist?: string;
		track_count?: number;
		release_type?: string;
		format?: string;
		country?: string;
		status?: string;
	},
	page = 1
): Promise<MetadataSearchResponse> {
	const params = new URLSearchParams({ query });
	if (opts?.artist) params.set('artist', opts.artist);
	if (opts?.track_count != null) params.set('track_count', String(opts.track_count));
	if (opts?.release_type) params.set('release_type', opts.release_type);
	if (opts?.format) params.set('format', opts.format);
	if (opts?.country) params.set('country', opts.country);
	if (opts?.status) params.set('status', opts.status);
	if (page > 1) params.set('page', String(page));
	return apiFetch<MetadataSearchResponse>(`/api/metadata/music/search?${params}`);
}

export function fetchMusicDetail(releaseId: string): Promise<MetadataReleaseDetail> {
	return apiFetch<MetadataReleaseDetail>(`/api/metadata/music/${releaseId}`);
}

// ---------------------------------------------------------------------------
// Naming (note the reshaped request/response contracts)
// ---------------------------------------------------------------------------

// v3 per-job naming preview: { routed, job_output_dir, job_output_name, items[] };
// routed is false (and items empty) while no session is routed to the job.
export function fetchNamingPreview(jobId: string, sessionId?: string): Promise<JobNamingPreviewResponse> {
	const qs = sessionId ? `?session_id=${encodeURIComponent(sessionId)}` : '';
	return apiFetch<JobNamingPreviewResponse>(`/api/jobs/${jobId}/naming-preview${qs}`, {
		signal: AbortSignal.timeout(5000)
	});
}

// v3 POST /api/naming/preview renders a single template → { rendered }.
export function namingPreview(
	template: string,
	mediaType: MediaType,
	variables?: Record<string, string>,
	hasTranscodePreset = false
): Promise<NamingPreviewResponse> {
	return apiFetch<NamingPreviewResponse>('/api/naming/preview', {
		method: 'POST',
		body: JSON.stringify({
			template,
			media_type: mediaType,
			has_transcode_preset: hasTranscodePreset,
			variables: variables ?? {}
		})
	});
}

// v3 POST /api/naming/validate → { valid }.
export function validatePattern(
	template: string,
	mediaType: MediaType,
	hasTranscodePreset = false
): Promise<NamingValidateResponse> {
	return apiFetch<NamingValidateResponse>('/api/naming/validate', {
		method: 'POST',
		body: JSON.stringify({ template, media_type: mediaType, has_transcode_preset: hasTranscodePreset })
	});
}

// v3 GET /api/naming/variables → { variables: { group: NamingVariable[] } }.
export function fetchNamingVariables(): Promise<NamingVariablesResponse> {
	return apiFetch<NamingVariablesResponse>('/api/naming/variables');
}

// Re-queue a failed staging copy with a fresh attempt budget.
export function retryTrackStage(jobId: string, trackId: string): Promise<TrackStageView> {
	return post<TrackStageView>(`/api/jobs/${jobId}/tracks/${trackId}/stage/retry`);
}

// on_previously_ripped: rip a ripped job's disc again. Starts a held copy of
// the disc if one is waiting, otherwise lets the next insert through once.
export function ripAgain(id: string): Promise<RipAgainResponse> {
	return apiFetch<RipAgainResponse>(`/api/jobs/${id}/rip-again`, { method: 'POST' });
}

// Apply the match the identify report holds for review (the media type's
// auto-apply switch is off), or one of its candidates (`alternative`, an index
// into the report's `candidates`). Answers like resolve; 409 when none is held, 422 when a shortlist
// gets no valid row, 502 when the provider cannot return the row again.
export function acceptIdentitySuggestion(jobId: string, alternative?: number): Promise<ResolveResponse> {
	return post<ResolveResponse>(
		`/api/jobs/${jobId}/identity/accept`,
		alternative === undefined ? undefined : ({ alternative } satisfies AcceptIdentityRequest)
	);
}

// Timed review gate: operator Start for a disc held in awaiting_review.
// Transitions AWAITING_REVIEW -> RIPPING and unblocks the parked ripper.
export function startWaitingJob(id: string): Promise<JobView> {
	return apiFetch<JobView>(`/api/jobs/${id}/rip-start-review`, { method: 'POST' });
}

// Timed review gate: per-job pause/resume. paused=true freezes this disc's
// countdown; paused=false resumes with a fresh countdown.
export function pauseWaitingJob(id: string, paused = true): Promise<JobView> {
	return apiFetch<JobView>(`/api/jobs/${id}/review-pause?paused=${paused}`, { method: 'POST' });
}

// Read the titles of a disc MakeMKV could not read again. 409 while a read is
// already pending, 400 when the drive's last heartbeat has no disc ready.
export function retryTitlesRead(id: string): Promise<JobView> {
	return post<JobView>(`/api/jobs/${id}/titles/retry`);
}

// Rip a disc MakeMKV could not read whole with dd: as a data disc or as one
// ISO image. Only for a disc held at the review gate.
export function ripWholeDisc(id: string, copyAs: WholeDiscRipRequest['copy_as']): Promise<JobView> {
	return post<JobView>(`/api/jobs/${id}/rip-whole-disc`, { copy_as: copyAs } satisfies WholeDiscRipRequest);
}
