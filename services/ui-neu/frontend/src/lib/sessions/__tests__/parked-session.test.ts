import { describe, it, expect } from 'vitest';
import { hasParkedNotes, parkedNotes, parkedSessionLine, sessionDisplayName } from '../parked-session';
import type { CollisionInfo, ParkedApplicationView } from '$lib/types/api.gen';
import { formatShortDateTime } from '$lib/utils/format';

function parked(...sessionIds: string[]): ParkedApplicationView[] {
	return sessionIds.map((sessionId, n) => ({ id: `sap_${n}`, session_id: sessionId }));
}

function collision(over: Partial<CollisionInfo> = {}): CollisionInfo {
	return {
		output_path: 'TV/Kolchak/S01D01T01.mkv',
		existing_task_id: null,
		on_filesystem: true,
		reason: 'on_disk',
		existing_job_id: null,
		...over
	};
}

describe('sessionDisplayName', () => {
	const names = new Map([['ses_a', 'Plex 1080p']]);
	it('gives the name of a known session', () => {
		expect(sessionDisplayName('ses_a', names)).toBe('Plex 1080p');
	});
	it('shows an unknown short id as itself', () => {
		expect(sessionDisplayName('ses_b', names)).toBe('ses_b');
	});
	it('shortens an unknown id of 16 or more characters', () => {
		expect(sessionDisplayName('ses_0123456789abcdef', names)).toBe('ses_0123456789a...');
	});
});

describe('parkedSessionLine', () => {
	const names = new Map([['ses_a', 'Plex 1080p']]);
	it('null when nothing is parked', () => {
		expect(parkedSessionLine({ status: 'identified', parked_applications: [] }, names)).toBeNull();
	});
	it('null when the job has no parked_applications', () => {
		expect(parkedSessionLine({ status: 'identified' }, names)).toBeNull();
	});
	it('pre-rip: applies when the rip finishes', () => {
		expect(parkedSessionLine({ status: 'awaiting_review', parked_applications: parked('ses_a') }, names)).toBe(
			'Plex 1080p, applies when the rip finishes'
		);
	});
	it('failed or abandoned: never promises the rip will finish', () => {
		expect(parkedSessionLine({ status: 'failed', parked_applications: parked('ses_a') }, names)).toBe(
			'Plex 1080p, not applied, the rip failed'
		);
		expect(parkedSessionLine({ status: 'abandoned', parked_applications: parked('ses_a') }, names)).toBe(
			'Plex 1080p, not applied, the job was abandoned'
		);
	});
	it('post-rip: waiting, unknown ids shortened', () => {
		expect(
			parkedSessionLine({ status: 'ripped', parked_applications: parked('ses_a', 'ses_0123456789abcdefXYZ') }, names)
		).toBe('Plex 1080p, ses_0123456789a..., waiting');
	});
	it('unknown ids of 15 characters or fewer are shown in full', () => {
		expect(parkedSessionLine({ status: 'ripped', parked_applications: parked('ses_01234567890') }, names)).toBe(
			'ses_01234567890, waiting'
		);
	});
});

describe('parkedNotes', () => {
	const names = new Map([['ses_a', 'TV Plex 1080p']]);
	const job = (apps: ParkedApplicationView[]) => ({ id: 'job_me', parked_applications: apps });

	it('none without parked applications, or with no reason to act on', () => {
		expect(parkedNotes({ id: 'job_me' }, names)).toEqual([]);
		expect(parkedNotes(job([{ id: 'sap_1', session_id: 'ses_a', reason: null }]), names)).toEqual([]);
	});

	it("writes a note from the collisions a refused re-apply came back with, and leaves the other notes' alone", () => {
		const onDisk = {
			output_path: 'a.mkv',
			existing_task_id: null,
			on_filesystem: true,
			reason: 'on_disk'
		} as const;
		const held = { ...onDisk, reason: 'existing_task', existing_task_id: 'txt_1', existing_job_id: 'job_x' } as const;
		const apps: ParkedApplicationView[] = [
			{ id: 'sap_1', session_id: 'ses_a', reason: 'collisions', collisions: [onDisk] },
			{ id: 'sap_2', session_id: 'ses_a', reason: 'collisions', collisions: [onDisk] }
		];
		const [first, second] = parkedNotes(job(apps), names, { applicationId: 'sap_1', collisions: [held] });
		expect(first).toMatchObject({ collisions: [held], canOverwrite: false });
		expect(first.body).toBe("Another job holds this output. Remove that job's output, then apply the session again.");
		expect(second).toMatchObject({ collisions: [onDisk], canOverwrite: true });
	});

	it('keeps the recorded collisions when the re-apply failed with none to show', () => {
		const onDisk = { output_path: 'a.mkv', existing_task_id: null, on_filesystem: true, reason: 'on_disk' } as const;
		const apps: ParkedApplicationView[] = [
			{ id: 'sap_1', session_id: 'ses_a', reason: 'collisions', collisions: [onDisk] }
		];
		const [note] = parkedNotes(job(apps), names, { applicationId: 'sap_1', collisions: [] });
		expect(note.collisions).toEqual([onDisk]);
	});

	it('transcoding off: links to Settings > Transcoding', () => {
		const [note] = parkedNotes(job([{ id: 'sap_1', session_id: 'ses_a', reason: 'transcode_disabled' }]), names);
		expect(note).toEqual({
			applicationId: 'sap_1',
			sessionId: 'ses_a',
			reason: 'transcode_disabled',
			title: 'TV Plex 1080p is held: transcoding is off',
			body: 'It queues when transcoding is switched on in',
			link: { href: '/settings#transcoding', label: 'Settings > Transcoding' },
			collisions: [],
			canOverwrite: false,
			holders: [],
			replaceJobIds: null
		});
	});

	it('encoder unavailable: names the encoder and links to Transcode GPUs', () => {
		const [note] = parkedNotes(
			job([{ id: 'sap_1', session_id: 'ses_a', reason: 'encoder_unavailable', encoder: 'qsv_h265' }]),
			names
		);
		expect(note.title).toBe('TV Plex 1080p is held: no GPU can run qsv_h265');
		expect(note.body).toBe('It queues when a GPU that offers this encoder is enabled or probed in');
		expect(note.link).toEqual({ href: '/settings#transcoding', label: 'Transcode GPUs' });
	});

	it('encoder unavailable without a recorded encoder', () => {
		const [note] = parkedNotes(job([{ id: 'sap_1', session_id: 'ses_b', reason: 'encoder_unavailable' }]), names);
		expect(note.title).toBe('ses_b is held: no GPU can run its encoder');
	});

	it('collisions on disk: lists the paths and offers overwrite', () => {
		const c = collision();
		const [note] = parkedNotes(
			job([{ id: 'sap_1', session_id: 'ses_a', reason: 'collisions', collisions: [c] }]),
			names
		);
		expect(note.title).toBe('TV Plex 1080p is held: its output already exists');
		expect(note.body).toBe('Overwrite the existing output, or remove it and apply the session again.');
		expect(note.link).toBeNull();
		expect(note.collisions).toEqual([c]);
		expect(note.canOverwrite).toBe(true);
	});

	it('collisions held by another job: no overwrite', () => {
		const c = collision({ reason: 'existing_task', on_filesystem: false, existing_job_id: 'job_other' });
		const [note] = parkedNotes(
			job([{ id: 'sap_1', session_id: 'ses_a', reason: 'collisions', collisions: [c] }]),
			names
		);
		expect(note.body).toBe("Another job holds this output. Remove that job's output, then apply the session again.");
		expect(note.canOverwrite).toBe(false);
		expect(note.holders).toEqual([]);
		expect(note.replaceJobIds).toBeNull();
	});

	it('collisions held by an earlier rip of this disc: its own title, the holder and Replace', () => {
		const c = collision({
			reason: 'existing_task',
			existing_job_id: 'job_earlier',
			existing_job: {
				id: 'job_earlier',
				title: 'Kolchak S1D1',
				ripped_at: '2026-12-12T20:00:00Z',
				same_disc: true,
				earlier_rip_of_this_disc: true,
				finished: true,
				replaceable: true
			}
		});
		const [note] = parkedNotes(
			job([{ id: 'sap_1', session_id: 'ses_a', reason: 'collisions', collisions: [c] }]),
			names
		);
		expect(note.title).toBe('TV Plex 1080p is held: an earlier rip of this disc made these files');
		expect(note.body).toBe('');
		expect(note.holders).toEqual([
			{
				jobId: 'job_earlier',
				title: 'Kolchak S1D1',
				href: '/jobs/job_earlier',
				rest: ` (ripped ${formatShortDateTime('2026-12-12T20:00:00Z')}) already made these files.`,
				replaceable: true
			}
		]);
		expect(note.replaceJobIds).toEqual(['job_earlier']);
		expect(note.canOverwrite).toBe(false);
	});

	it('collisions held by a job that is not replaceable: the old title, the holder and no Replace', () => {
		const c = collision({
			reason: 'existing_task',
			existing_job_id: 'job_other',
			existing_job: { id: 'job_other', title: 'Night Gallery', earlier_rip_of_this_disc: false, finished: true }
		});
		const [note] = parkedNotes(
			job([{ id: 'sap_1', session_id: 'ses_a', reason: 'collisions', collisions: [c] }]),
			names
		);
		expect(note.title).toBe('TV Plex 1080p is held: its output already exists');
		expect(note.body).toBe('');
		expect(note.holders[0].rest).toBe(
			" holds these paths: it doesn't match this disc. Change this session's template, or remove that job, then apply the session again."
		);
		expect(note.replaceJobIds).toBeNull();
	});

	it('collisions between its own tracks: no overwrite', () => {
		const c = collision({ reason: 'duplicate_in_request', on_filesystem: false });
		const [note] = parkedNotes(
			job([{ id: 'sap_1', session_id: 'ses_a', reason: 'collisions', collisions: [c] }]),
			names
		);
		expect(note.title).toBe('TV Plex 1080p is held: its tracks would be written to one file');
		expect(note.body).toBe('Give the tracks their own names, then apply the session again.');
		expect(note.canOverwrite).toBe(false);
	});

	it('collisions between its own tracks on a path also on disk: no overwrite', () => {
		const c = collision({ track_ids: ['trk_1', 'trk_2'] });
		const [note] = parkedNotes(
			job([{ id: 'sap_1', session_id: 'ses_a', reason: 'collisions', collisions: [c] }]),
			names
		);
		expect(note.title).toBe('TV Plex 1080p is held: its tracks would be written to one file');
		expect(note.canOverwrite).toBe(false);
	});

	it('collisions without recorded paths', () => {
		const [note] = parkedNotes(job([{ id: 'sap_1', session_id: 'ses_a', reason: 'collisions' }]), names);
		expect(note.collisions).toEqual([]);
		expect(note.canOverwrite).toBe(true);
	});
});

describe('hasParkedNotes', () => {
	it('true only when a parked session has a reason', () => {
		expect(hasParkedNotes({})).toBe(false);
		expect(hasParkedNotes({ parked_applications: [{ id: 'sap_1', session_id: 'ses_a', reason: null }] })).toBe(false);
		expect(hasParkedNotes({ parked_applications: [{ id: 'sap_1', session_id: 'ses_a', reason: 'collisions' }] })).toBe(
			true
		);
	});
});
