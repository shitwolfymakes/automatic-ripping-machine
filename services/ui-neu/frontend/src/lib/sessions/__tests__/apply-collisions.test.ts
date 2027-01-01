import { describe, it, expect } from 'vitest';
import { ApiError } from '$lib/api/client';
import {
	clearableTrackIds,
	collisionLabel,
	collisionsFromApplyError,
	duplicateCopy,
	fileOnDiskSuffix,
	hasCrossJobCollision,
	hasSharedPath,
	holdingJobs,
	offersEpisodeScreen,
	replaceJobIds,
	splitDuplicates,
	trackNames
} from '$lib/sessions/apply-collisions';
import { formatShortDateTime } from '$lib/utils/format';
import type { CollisionCause, CollisionInfo } from '$lib/types/api.gen';

const collision = { output_path: '/out/a.mkv', reason: 'on_disk' } as any;

describe('collisionsFromApplyError', () => {
	it('returns the collisions from a 409 body', () => {
		const e = new ApiError(409, 'Conflict', { detail: { collisions: [collision] } });
		expect(collisionsFromApplyError(e)).toEqual([collision]);
	});

	it('returns an empty collisions array from a 409 as it is', () => {
		const e = new ApiError(409, 'Conflict', { detail: { collisions: [] } });
		expect(collisionsFromApplyError(e)).toEqual([]);
	});

	it('returns null for a 409 whose detail has no collisions', () => {
		expect(collisionsFromApplyError(new ApiError(409, 'Conflict', { detail: {} }))).toBeNull();
	});

	it('returns null for a 409 with no detail', () => {
		expect(collisionsFromApplyError(new ApiError(409, 'Conflict', {}))).toBeNull();
	});

	it('returns null for a 409 with a null body', () => {
		expect(collisionsFromApplyError(new ApiError(409, 'Conflict', null))).toBeNull();
	});

	it('returns null for a 409 whose body is a string', () => {
		expect(collisionsFromApplyError(new ApiError(409, 'Conflict', 'nope'))).toBeNull();
	});

	it('returns null for a 500 even when the body has collisions', () => {
		const e = new ApiError(500, 'Server error', { detail: { collisions: [collision] } });
		expect(collisionsFromApplyError(e)).toBeNull();
	});

	it('returns null for a plain Error', () => {
		expect(collisionsFromApplyError(new Error('boom'))).toBeNull();
	});

	it('returns null for a non-Error', () => {
		expect(collisionsFromApplyError('boom')).toBeNull();
	});
});

describe('collision helpers', () => {
	const at = (over: Record<string, unknown>) =>
		({
			output_path: '/out/a.mkv',
			existing_task_id: null,
			on_filesystem: false,
			reason: 'existing_task',
			existing_job_id: null,
			...over
		}) as any;

	it.each([
		['existing_task', 'queued/done in DB'],
		['on_disk', 'exists on disk'],
		['duplicate_in_request', 'duplicate within this apply']
	] as const)('labels %s', (reason, label) => {
		expect(collisionLabel(at({ reason }))).toBe(label);
	});

	it('names the job that made a path another job holds', () => {
		expect(collisionLabel(at({ existing_job_id: 'job_x', existing_job: { id: 'job_x', title: 'Kolchak' } }))).toBe(
			'made by Kolchak'
		);
		expect(collisionLabel(at({ existing_job_id: 'job_x', existing_job: { id: 'job_untitled_12345678' } }))).toBe(
			'made by job 12345678'
		);
	});

	it('says a held path whose file is there is on disk', () => {
		expect(fileOnDiskSuffix(at({ on_filesystem: true }))).toBe(' (file on disk)');
		expect(fileOnDiskSuffix(at({ on_filesystem: false }))).toBe('');
		expect(fileOnDiskSuffix(at({ reason: 'on_disk', on_filesystem: true }))).toBe('');
	});

	it('finds a cross-job collision', () => {
		expect(hasCrossJobCollision([at({ existing_job_id: 'job_other' })], 'job_me')).toBe(true);
		expect(hasCrossJobCollision([at({ existing_job_id: 'job_me' }), at({})], 'job_me')).toBe(false);
	});

	it('finds a path two tracks share, whatever else holds it', () => {
		expect(hasSharedPath([at({ reason: 'duplicate_in_request' })])).toBe(true);
		expect(hasSharedPath([at({ reason: 'on_disk', track_ids: ['a', 'b'] })])).toBe(true);
		expect(hasSharedPath([at({ reason: 'existing_task', track_ids: ['a', 'b'] })])).toBe(true);
		expect(hasSharedPath([at({ reason: 'on_disk', track_ids: ['a'] })])).toBe(false);
		expect(hasSharedPath([at({ reason: 'on_disk' })])).toBe(false);
	});
});

describe('duplicate copy', () => {
	const dup = (cause: Partial<CollisionCause> | null, over: Partial<CollisionInfo> = {}): CollisionInfo => ({
		output_path: 'TV/Galactica/Season 04/Galactica Season 4 Disc 1.mkv',
		existing_task_id: null,
		on_filesystem: false,
		reason: 'duplicate_in_request',
		existing_job_id: null,
		track_ids: ['trk_0', 'trk_1', 'trk_2', 'trk_3', 'trk_4'],
		cause: cause ? { field: 'template', ...cause } : null,
		...over
	});

	it('a manual override: names it and its source, the cleared name, and offers both fixes', () => {
		const copy = duplicateCopy(
			dup({
				field: 'custom_filename',
				source: 'manual',
				value: 'Galactica Season 4 Disc 1',
				template_has_track_token: false,
				cleared_example: 'TV/Galactica/Season 04/Galactica - S04E01 - He That Believeth in Me.mkv'
			}),
			false
		);
		expect(copy).toEqual({
			headline: '5 tracks would be written to one file, so nothing was queued.',
			why: 'Each has the filename override "Galactica Season 4 Disc 1", set by you. An override replaces the whole name the template builds.',
			clearedName: 'Galactica - S04E01 - He That Believeth in Me.mkv',
			advice: null,
			overwriteNote: "Overwrite is not offered: it can't separate 5 files.",
			canClearOverrides: true,
			canOpenEpisodes: true
		});
	});

	it('a manual override whose clearing would free nothing: no cleared name, no clearing offered', () => {
		const copy = duplicateCopy(
			dup({ field: 'custom_filename', source: 'manual', value: 'Disc', cleared_example: null }),
			false
		);
		expect(copy.clearedName).toBeNull();
		expect(copy.canClearOverrides).toBe(false);
		expect(copy.canOpenEpisodes).toBe(true);
	});

	it('an override another source set: names the source, and offers no clearing', () => {
		const copy = duplicateCopy(dup({ field: 'custom_filename', source: 'placement:disc_map', value: 'Disc' }), false);
		expect(copy.why).toBe(
			'Each has the filename override "Disc", from TheDiscDB. An override replaces the whole name the template builds.'
		);
		expect(copy.canClearOverrides).toBe(false);
		expect(copy.canOpenEpisodes).toBe(true);
		expect(copy.clearedName).toBeNull();
	});

	it('an override from a source with no wording reads as its label', () => {
		const copy = duplicateCopy(dup({ field: 'custom_filename', source: 'src_other', value: 'Disc' }), false);
		expect(copy.why).toBe(
			'Each has the filename override "Disc", from src_other. An override replaces the whole name the template builds.'
		);
	});

	it('an override with no source and no value', () => {
		const copy = duplicateCopy(dup({ field: 'custom_filename' }), false);
		expect(copy.why).toBe(
			'Each has the filename override "". An override replaces the whole name the template builds.'
		);
		expect(copy.canClearOverrides).toBe(false);
	});

	it('a shared placement: names the episode and who placed it, no {track} advice', () => {
		const copy = duplicateCopy(
			dup({ field: 'placement', source: 'placement:episode_runtime:tmdb', value: 'S04E01' }),
			false
		);
		expect(copy.why).toBe('Each is placed on S04E01, matched by TMDb, so the template gives them one name.');
		expect(copy.advice).toBeNull();
		expect(copy.canClearOverrides).toBe(false);
		expect(copy.canOpenEpisodes).toBe(true);
	});

	it('a placement with no value or source', () => {
		const copy = duplicateCopy(dup({ field: 'placement' }), false);
		expect(copy.why).toBe('Each is placed on the same episode, so the template gives them one name.');
	});

	it('an override on some tracks that writes the name the template gives the rest: says so, offers the episode screen', () => {
		const copy = duplicateCopy(
			dup({ field: 'override_and_template', source: 'manual', value: 'Galactica - S04E02 - Ep 2.mkv' }),
			false
		);
		expect(copy.why).toBe(
			'A filename override names some of them "Galactica - S04E02 - Ep 2.mkv", set by you, and the template gives the rest that name.'
		);
		expect(copy.advice).toBeNull();
		expect(copy.canClearOverrides).toBe(false);
		expect(copy.canOpenEpisodes).toBe(true);
	});

	it('an override on some tracks with no value or source', () => {
		const copy = duplicateCopy(dup({ field: 'override_and_template' }), false);
		expect(copy.why).toBe('A filename override names some of them "", and the template gives the rest that name.');
	});

	it('a template with no per-track token: gives the {track} advice', () => {
		const copy = duplicateCopy(dup({ field: 'template', value: 'Galactica - Disc.mkv' }), false);
		expect(copy.why).toBe('The session template names every track "Galactica - Disc.mkv": it has no per-track token.');
		expect(copy.advice).toBe('Pick a session whose template includes {track}, or rip with a single-track preset.');
		expect(copy.canClearOverrides).toBe(false);
		expect(copy.canOpenEpisodes).toBe(false);
	});

	it('a template that has {track}: no advice', () => {
		const copy = duplicateCopy(dup({ field: 'template', value: 'x.mkv', template_has_track_token: true }), false);
		expect(copy.why).toBe('The session template names these tracks "x.mkv".');
		expect(copy.advice).toBeNull();
	});

	it('a template with no value', () => {
		expect(duplicateCopy(dup({ field: 'template' }), false).why).toBe(
			'The session template names every track "": it has no per-track token.'
		);
		expect(duplicateCopy(dup({ field: 'template', template_has_track_token: true }), false).why).toBe(
			'The session template names these tracks "".'
		);
	});

	it('parked: the headline is a warning about the rip', () => {
		expect(duplicateCopy(dup({ field: 'template' }), true).headline).toBe(
			'When the rip finishes, 5 tracks would be written to one file.'
		);
	});

	it('no cause and no track ids (stored before either): a plain headline and nothing to offer', () => {
		const copy = duplicateCopy(dup(null, { track_ids: [] }), false);
		expect(copy).toEqual({
			headline: 'Two or more tracks would be written to one file, so nothing was queued.',
			why: null,
			clearedName: null,
			advice: null,
			overwriteNote: "Overwrite is not offered: it can't separate these files.",
			canClearOverrides: false,
			canOpenEpisodes: false
		});
		expect(duplicateCopy(dup(null, { track_ids: undefined }), true).headline).toBe(
			'When the rip finishes, two or more tracks would be written to one file.'
		);
	});

	it('a cleared example with no folder is its own name', () => {
		expect(duplicateCopy(dup({ field: 'custom_filename', cleared_example: 'a.mkv' }), false).clearedName).toBe('a.mkv');
	});

	it('splits the shared paths from the other collisions', () => {
		const other = dup(null, { reason: 'on_disk', track_ids: ['a'] });
		const shared = dup({ field: 'template' });
		const sharedOnDisk = dup({ field: 'template' }, { reason: 'on_disk' });
		expect(splitDuplicates([other, shared, sharedOnDisk])).toEqual({
			duplicates: [shared, sharedOnDisk],
			others: [other]
		});
	});

	it('names tracks as the tracks table numbers them, an unknown id as itself', () => {
		expect(trackNames(['trk_2', 'trk_9'], [{ id: 'trk_2', index: 3 }])).toEqual(['Track 3', 'trk_9']);
	});

	it('clears the tracks of every manual-override duplicate, once each', () => {
		const clearable = { field: 'custom_filename', source: 'manual', cleared_example: 'x/E01.mkv' } as const;
		const manual = dup(clearable, { track_ids: ['a', 'b'] });
		const again = dup(clearable, { track_ids: ['b', 'c'] });
		const placed = dup({ field: 'placement' }, { track_ids: ['d', 'e'] });
		const onDisk = dup(clearable, { reason: 'on_disk', track_ids: ['f'] });
		const freesNothing = dup({ field: 'custom_filename', source: 'manual' }, { track_ids: ['g', 'h'] });
		const legacy = dup(clearable, { track_ids: undefined });
		expect(clearableTrackIds([manual, again, placed, onDisk, freesNothing, legacy])).toEqual(['a', 'b', 'c']);
	});

	it('offers the episode screen for an override or a placement only', () => {
		expect(offersEpisodeScreen([dup({ field: 'placement' })])).toBe(true);
		expect(offersEpisodeScreen([dup({ field: 'custom_filename' })])).toBe(true);
		expect(offersEpisodeScreen([dup({ field: 'override_and_template' })])).toBe(true);
		expect(offersEpisodeScreen([dup({ field: 'template' }), dup(null)])).toBe(false);
		expect(offersEpisodeScreen([dup({ field: 'placement' }, { reason: 'on_disk' })])).toBe(true);
		expect(offersEpisodeScreen([dup({ field: 'placement' }, { reason: 'on_disk', track_ids: ['a'] })])).toBe(false);
	});
});

describe('holding jobs and Replace', () => {
	const RIPPED = '2026-12-12T20:00:00Z';
	const ripped = formatShortDateTime(RIPPED);
	const job = (over: Record<string, unknown> = {}) => ({
		id: 'job_earlier',
		title: 'Kolchak S1D1',
		created_at: '2026-12-12T19:00:00Z',
		ripped_at: RIPPED,
		same_disc: true,
		earlier_rip_of_this_disc: true,
		finished: true,
		replaceable: true,
		...over
	});
	const held = (over: Record<string, unknown> = {}, path = 'TV/Kolchak/S01E01.mkv') =>
		({
			output_path: path,
			existing_task_id: 'txt_1',
			on_filesystem: true,
			reason: 'existing_task',
			existing_job_id: 'job_earlier',
			existing_job: job(over),
			track_ids: ['trk_1']
		}) as CollisionInfo;

	it('a finished earlier rip of this disc already made the files, and Replace names it once', () => {
		const collisions = [held(), held({}, 'TV/Kolchak/S01E02.mkv')];
		expect(holdingJobs(collisions, 'job_me')).toEqual([
			{
				jobId: 'job_earlier',
				title: 'Kolchak S1D1',
				href: '/jobs/job_earlier',
				rest: ` (ripped ${ripped}) already made these files.`,
				replaceable: true
			}
		]);
		expect(replaceJobIds(collisions, 'job_me')).toEqual(['job_earlier']);
	});

	it('an earlier rip still transcoding holds the paths, and Replace is not offered', () => {
		const collisions = [held({ finished: false, transcoding: true, replaceable: false })];
		expect(holdingJobs(collisions, 'job_me')?.[0].rest).toBe(
			` (ripped ${ripped}) holds these paths: it is still transcoding. Change this session's template, or remove that job, then apply the session again.`
		);
		expect(replaceJobIds(collisions, 'job_me')).toBeNull();
	});

	it('a job that does not match this disc holds the paths, and Replace is not offered', () => {
		const collisions = [held({ same_disc: false, earlier_rip_of_this_disc: false, replaceable: false })];
		expect(holdingJobs(collisions, 'job_me')?.[0].rest).toBe(
			` (ripped ${ripped}) holds these paths: it doesn't match this disc. Change this session's template, or remove that job, then apply the session again.`
		);
		expect(replaceJobIds(collisions, 'job_me')).toBeNull();
	});

	it('a later rip of this disc holds the paths, and Replace is not offered', () => {
		const collisions = [held({ earlier_rip_of_this_disc: false, replaceable: false })];
		expect(holdingJobs(collisions, 'job_me')?.[0].rest).toBe(
			` (ripped ${ripped}) holds these paths: it is a later rip of this disc. Change this session's template, or remove that job, then apply the session again.`
		);
		expect(replaceJobIds(collisions, 'job_me')).toBeNull();
	});

	it('an earlier rip that did not finish holds the paths, and Replace is not offered', () => {
		const collisions = [held({ ripped_at: null, finished: false, replaceable: false })];
		expect(holdingJobs(collisions, 'job_me')?.[0].rest).toBe(
			" holds these paths: it did not finish. Change this session's template, or remove that job, then apply the session again."
		);
		expect(replaceJobIds(collisions, 'job_me')).toBeNull();
	});

	it('dates the rip by when it finished, not by when the job was made', () => {
		expect(holdingJobs([held({ ripped_at: null })], 'job_me')?.[0].rest).toBe(' already made these files.');
		expect(holdingJobs([held({ created_at: null })], 'job_me')?.[0].rest).toBe(
			` (ripped ${ripped}) already made these files.`
		);
	});

	it('one holder that is not replaceable keeps Replace from the others', () => {
		const other = { ...held({ id: 'job_other', earlier_rip_of_this_disc: false, replaceable: false }, 'b.mkv') };
		other.existing_job_id = 'job_other';
		expect(holdingJobs([held(), other], 'job_me')?.map((h) => h.jobId)).toEqual(['job_earlier', 'job_other']);
		expect(replaceJobIds([held(), other], 'job_me')).toBeNull();
	});

	it('a collision stored without its holding job keeps the generic copy', () => {
		const old = { ...held(), existing_job: undefined };
		expect(holdingJobs([old], 'job_me')).toBeNull();
		expect(replaceJobIds([old], 'job_me')).toBeNull();
		expect(collisionLabel(old)).toBe('queued/done in DB');
	});

	it('no other job holding a path: no holders and no Replace', () => {
		const own = { ...held(), existing_job_id: 'job_me', existing_job: null };
		expect(holdingJobs([own], 'job_me')).toEqual([]);
		expect(replaceJobIds([own], 'job_me')).toBeNull();
	});

	it('two tracks sharing a path keep Replace away', () => {
		const dup = {
			...held(),
			reason: 'duplicate_in_request',
			existing_job_id: null,
			existing_job: null
		} as CollisionInfo;
		expect(replaceJobIds([held(), dup], 'job_me')).toBeNull();
	});
});
